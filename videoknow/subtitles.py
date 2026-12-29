"""Standalone SRT subtitle extraction and optional LLM translation."""

from __future__ import annotations

from contextlib import nullcontext
import json
import os
from pathlib import Path
import re

import pysrt

from .cancel import check_cancelled
from .config import (
    DEFAULT_SYNTHESIS,
    OUTPUT_LANGUAGES,
    SPEECH_LANGUAGES,
    SUBTITLE_LANGUAGES,
    SYNTHESIS_MODELS,
    normalize_document_tags,
    output_language_names,
    synthesis_model,
)
from .media import probe, probe_media
from .paths import DEFAULT_ASSETS, resolve_stt_model
from .pipeline.route import Budget
from .pipeline.synthesis import call_cli
from .storage import atomic_text, file_hash, output_lock, write_json
from .stt import transcript

_WINDOWS_RESERVED_NAME_RE = re.compile(
    r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])",
    re.IGNORECASE,
)
_EXPORT_NAME_LENGTH = 120
_CHUNK_MAX_CUES = 80
_CHUNK_MAX_CHARS = 6000
_CONTEXT_CUES = 3


def _windows_reserved_name(name: str) -> bool:
    return _WINDOWS_RESERVED_NAME_RE.fullmatch(name.partition(".")[0].rstrip(" ")) is not None


def _export_name_byte_limit(directory: Path) -> int:
    parent = next((path for path in (directory, *directory.parents) if path.is_dir()), None)
    try:
        limit = os.pathconf(parent, "PC_NAME_MAX") if parent is not None else -1
    except (OSError, ValueError):
        limit = -1
    return limit if limit > 0 else 255


def detect_srt_language(srt_path: Path, quality_json: Path | None = None) -> str | None:
    """Infer the primary spoken language from STT metadata or SRT script heuristics."""
    if quality_json is not None and quality_json.is_file():
        try:
            quality = json.loads(quality_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            quality = {}
        lang = quality.get("language")
        if isinstance(lang, str) and lang in SPEECH_LANGUAGES and lang != "auto":
            return lang
        detected = quality.get("detected_speech_seconds")
        if isinstance(detected, dict) and detected:
            best_lang, best_sec = max(
                ((k, float(v)) for k, v in detected.items() if isinstance(k, str)),
                key=lambda item: item[1],
                default=("", 0.0),
            )
            if best_sec > 0 and best_lang in SPEECH_LANGUAGES and best_lang != "auto":
                return best_lang
    try:
        subs = pysrt.open(str(srt_path), encoding="utf-8")
    except Exception:
        return None
    sample = " ".join(sub.text for sub in subs[:120])
    if not sample.strip():
        return None
    hangul = len(re.findall(r"[\uac00-\ud7af]", sample))
    kana = len(re.findall(r"[\u3040-\u30ff]", sample))
    cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    arabic = len(re.findall(r"[\u0600-\u06ff]", sample))
    letters = len(re.findall(r"[A-Za-z]", sample))
    total = hangul + kana + cjk + arabic + letters
    if total == 0:
        return None
    if hangul / total >= 0.25:
        return "ko"
    if kana / total >= 0.10:
        return "ja"
    if arabic / total >= 0.25:
        return "ar"
    if cjk / total >= 0.30 and kana == 0:
        return "zh"
    return None


def needs_translation(source_lang: str | None, target_lang: str) -> bool:
    """Return True when the extracted SRT must be translated into target_lang."""
    if target_lang == "original":
        return False
    if source_lang is None:
        return True
    if source_lang == target_lang:
        return False
    return True


def subtitle_export_filename(
    video_name: str,
    lang_tag: str | None,
    *,
    custom_name: str | None = None,
    byte_limit: int = 255,
) -> str:
    """Return a Windows-safe .srt filename for root-level export."""
    if custom_name is not None:
        cleaned = custom_name.strip()
        if cleaned.lower().endswith(".srt"):
            cleaned = cleaned[:-4].rstrip(" .")
        if (
            not cleaned
            or len(cleaned) + 4 > _EXPORT_NAME_LENGTH
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', cleaned)
            or cleaned != cleaned.strip(" .")
            or _windows_reserved_name(cleaned)
            or len(os.fsencode(cleaned + ".srt")) > byte_limit
        ):
            raise ValueError("Windows에 저장할 수 있는 자막 파일 이름을 입력하세요")
        return cleaned + ".srt"

    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(video_name).stem)
    stem = stem.strip(" .") or "subtitle"
    if _windows_reserved_name(stem):
        stem = "_" + stem
    tag = f".{lang_tag}" if lang_tag and lang_tag != "original" else ""
    suffix = f"{tag}.srt"
    max_stem_chars = max(1, _EXPORT_NAME_LENGTH - len(suffix))
    stem = stem[:max_stem_chars]
    while stem and len(os.fsencode(stem + suffix)) > byte_limit:
        stem = stem[:-1]
    stem = stem.rstrip(" .") or "subtitle"
    if _windows_reserved_name(stem):
        stem = "_" + stem
    return stem + suffix


def resolve_subtitle_export_path(
    export_dir: Path,
    video_name: str,
    lang_tag: str | None,
    *,
    custom_name: str | None = None,
) -> Path:
    """Return a non-colliding .srt path directly inside export_dir."""
    export_dir.mkdir(parents=True, exist_ok=True)
    byte_limit = _export_name_byte_limit(export_dir)
    base_name = subtitle_export_filename(
        video_name, lang_tag, custom_name=custom_name, byte_limit=byte_limit
    )
    candidate = export_dir / base_name
    if not candidate.exists():
        return candidate
    if custom_name is not None:
        raise ValueError(f"같은 이름의 자막 파일이 이미 있습니다: {base_name}")
    stem = base_name[:-4]
    index = 2
    while True:
        suffix = f"-{index}.srt"
        trimmed = stem
        while trimmed and len(os.fsencode(trimmed + suffix)) > byte_limit:
            trimmed = trimmed[:-1]
        candidate = export_dir / f"{trimmed or 'subtitle'}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def export_subtitle_file(source_srt: Path, target_path: Path) -> str:
    """Atomically write the SRT file to target_path and return its SHA-256 hash."""
    if not source_srt.is_file():
        raise FileNotFoundError(f"내보낼 자막 파일을 찾을 수 없습니다: {source_srt}")
    target_path.parent.mkdir(parents=True, exist_ok=True)
    text = source_srt.read_text(encoding="utf-8")
    atomic_text(target_path, text)
    return file_hash(target_path)


def verify_subtitle_export(destination: Path, expected_hash: str | None = None) -> str:
    """Verify an exported single .srt file exists and matches expected_hash if provided."""
    if not destination.is_file() or destination.suffix.lower() != ".srt":
        raise FileNotFoundError("최종 저장된 자막 파일을 찾을 수 없습니다")
    actual = file_hash(destination)
    if expected_hash and actual != expected_hash:
        raise ValueError("최종 저장된 자막 파일이 변경되었습니다")
    return actual


def _batch_cues(cues: list[dict]) -> list[list[dict]]:
    batches: list[list[dict]] = []
    current: list[dict] = []
    chars = 0
    for item in cues:
        item_len = len(item["text"]) + 24
        if current and (len(current) >= _CHUNK_MAX_CUES or chars + item_len > _CHUNK_MAX_CHARS):
            batches.append(current)
            current = []
            chars = 0
        current.append(item)
        chars += item_len
    if current:
        batches.append(current)
    return batches


def _translation_prompt(
    batch: list[dict],
    target_language: str,
    context_before: list[dict],
    *,
    strict_retry: bool = False,
) -> str:
    en_name, _, native_name = output_language_names(target_language)
    script_note = ""
    if target_language == "zh-Hans":
        script_note = " Use Simplified Chinese (简体中文) characters strictly."
    elif target_language == "zh-Hant":
        script_note = " Use Traditional Chinese (繁體中文) characters strictly."
    retry_note = (
        "\nIMPORTANT RETRY: Return EVERY single input `id` exactly once as a non-empty string."
        if strict_retry
        else ""
    )
    ctx_block = ""
    if context_before:
        ctx_block = (
            "\nRead-only previous subtitle lines for context and consistent terminology "
            "(DO NOT include these in output):\n"
            + json.dumps(context_before, ensure_ascii=False)
            + "\n"
        )
    payload = json.dumps(batch, ensure_ascii=False)
    return (
        f"You are a professional subtitle translator. Translate the subtitle cues below into "
        f"{en_name} ({native_name}).{script_note}\n"
        "Rules:\n"
        "1. Preserve the exact `id` for every cue. Never merge, split, skip, or reorder cues.\n"
        "2. Keep each subtitle natural, concise, and faithful to the speaker's meaning, numbers, and proper nouns.\n"
        "3. Preserve intentional line breaks only when helpful; keep formatting clean plain text.\n"
        "4. If a cue is already naturally in the target language, keep or lightly polish it cleanly.\n"
        "5. Do not use any tools, files, web, or commands. Reply with ONLY valid JSON in the exact format:\n"
        '{"items":[{"id":1,"text":"..."}]}\n'
        f"{retry_note}"
        f"{ctx_block}"
        "\nSubtitle cues to translate:\n"
        f"{payload}\n"
    )


def _extract_translated_map(response: object, expected_ids: list[int]) -> dict[int, str] | None:
    if isinstance(response, dict):
        items = response.get("items")
    elif isinstance(response, list):
        items = response
    else:
        return None
    if not isinstance(items, list):
        return None
    mapping: dict[int, str] = {}
    for entry in items:
        if not isinstance(entry, dict):
            return None
        cue_id = entry.get("id")
        text = entry.get("text")
        if isinstance(cue_id, bool) or not isinstance(cue_id, int):
            return None
        if not isinstance(text, str):
            return None
        mapping[cue_id] = text.strip()
    if set(mapping.keys()) != set(expected_ids):
        return None
    return mapping


def _translate_batch(
    batch: list[dict],
    context_before: list[dict],
    chunk_dir: Path,
    *,
    target_language: str,
    backend: str,
    model: str,
    effort: str,
    call_fn=call_cli,
    depth: int = 0,
) -> dict[int, str]:
    expected_ids = [item["id"] for item in batch]
    prompt = _translation_prompt(batch, target_language, context_before)
    try:
        response = call_fn(chunk_dir, prompt, Budget(), model, effort, backend=backend)
        parsed = _extract_translated_map(response, expected_ids)
    except (json.JSONDecodeError, ValueError):
        parsed = None
    if parsed is not None:
        return parsed

    retry_prompt = _translation_prompt(batch, target_language, context_before, strict_retry=True)
    try:
        retry_response = call_fn(chunk_dir / "retry", retry_prompt, Budget(), model, effort, backend=backend)
        parsed = _extract_translated_map(retry_response, expected_ids)
    except (json.JSONDecodeError, ValueError):
        parsed = None
    if parsed is not None:
        return parsed

    if len(batch) > 1 and depth < 3:
        mid = len(batch) // 2
        left = _translate_batch(
            batch[:mid],
            context_before,
            chunk_dir / "left",
            target_language=target_language,
            backend=backend,
            model=model,
            effort=effort,
            call_fn=call_fn,
            depth=depth + 1,
        )
        left_ctx = [
            {"id": item["id"], "text": left[item["id"]] or item["text"]}
            for item in batch[max(0, mid - _CONTEXT_CUES):mid]
        ]
        right = _translate_batch(
            batch[mid:],
            left_ctx,
            chunk_dir / "right",
            target_language=target_language,
            backend=backend,
            model=model,
            effort=effort,
            call_fn=call_fn,
            depth=depth + 1,
        )
        return {**left, **right}

    raise ValueError(f"자막 번역 응답 형식이 일치하지 않습니다 (chunk {chunk_dir.name})")


def translate_srt(
    source_srt: Path,
    dest_srt: Path,
    work_dir: Path,
    *,
    target_language: str,
    backend: str,
    model: str,
    effort: str,
    stage=None,
    call_fn=call_cli,
) -> Path:
    """Translate an SRT file while preserving all cue indices and timestamps."""
    if target_language not in OUTPUT_LANGUAGES:
        raise ValueError("지원하지 않는 자막 번역 언어입니다")
    subs = pysrt.open(str(source_srt), encoding="utf-8")
    if not subs:
        atomic_text(dest_srt, "")
        return dest_srt

    cues = [{"id": idx + 1, "text": sub.text} for idx, sub in enumerate(subs)]
    batches = _batch_cues(cues)
    translated: dict[int, str] = {}
    stage_ctx = stage("자막 번역", "cloud") if stage else nullcontext(lambda done, total: None)
    with stage_ctx as report:
        done = 0
        total = len(cues)
        report(0, total)
        prev_context: list[dict] = []
        for idx, batch in enumerate(batches):
            check_cancelled()
            chunk_dir = work_dir / "translate" / f"chunk-{idx:04d}"
            chunk_map = _translate_batch(
                batch,
                prev_context,
                chunk_dir,
                target_language=target_language,
                backend=backend,
                model=model,
                effort=effort,
                call_fn=call_fn,
            )
            translated.update(chunk_map)
            prev_context = [
                {"id": item["id"], "text": chunk_map[item["id"]] or item["text"]}
                for item in batch[-_CONTEXT_CUES:]
            ]
            done += len(batch)
            report(done, total)

    out_subs = pysrt.SubRipFile()
    for idx, sub in enumerate(subs):
        cue_id = idx + 1
        new_text = translated.get(cue_id) or sub.text
        out_subs.append(
            pysrt.SubRipItem(
                index=cue_id,
                start=sub.start,
                end=sub.end,
                text=new_text,
            )
        )
    out_subs.clean_indexes()
    tmp_path = dest_srt.with_suffix(".tmp.srt")
    dest_srt.parent.mkdir(parents=True, exist_ok=True)
    out_subs.save(str(tmp_path), encoding="utf-8")
    tmp_path.replace(dest_srt)
    return dest_srt


def prepare_subtitle(
    video: Path,
    out: Path,
    *,
    srt: Path | None = None,
    language: str = "auto",
    output_language: str = "original",
    profile: str = "general",
    audio_preset: str = "clean",
    use_local_stt: bool = True,
    stt_python: Path | None = None,
    stt_model: str = "large-v3",
    synthesis_profile: str = DEFAULT_SYNTHESIS,
    assets: Path = DEFAULT_ASSETS,
    document_tags: dict | None = None,
    quality_hint_json: Path | None = None,
    progress=lambda stage: None,
    stage=None,
) -> dict:
    """Extract (or validate supplied) SRT locally and write subtitle_plan.json."""
    video, out = Path(video).resolve(), Path(out).resolve()
    synthesis_model(synthesis_profile)
    if language not in SPEECH_LANGUAGES:
        raise ValueError("지원하지 않는 전사 언어입니다")
    if output_language not in SUBTITLE_LANGUAGES:
        raise ValueError("지원하지 않는 자막 언어입니다")
    if audio_preset not in ("clean", "boost", "voice", "strong"):
        raise ValueError("지원하지 않는 오디오 프리셋입니다")
    if not video.is_file():
        raise ValueError(f"영상 파일을 찾을 수 없습니다: {video}")
    stt_model = resolve_stt_model(assets, stt_model)

    normalized_tags = normalize_document_tags(document_tags)
    if srt is not None:
        duration = probe(video)
        media = None
        effective_lang = "auto"
        effective_preset = "clean"
        effective_local_stt = False
    else:
        media = probe_media(video)
        duration = media["duration"]
        effective_lang = language
        effective_preset = audio_preset
        effective_local_stt = use_local_stt

    settings: dict = {
        "language": effective_lang,
        "profile": profile,
        "audio_preset": effective_preset,
        "ko_correction": False,
        "o_model": "gpt-6.1-sol",
        "effort": "low",
    }
    if profile == "general" and normalized_tags["topics"]:
        settings["topics"] = list(normalized_tags["topics"])

    with output_lock(out / "stt"):
        final_srt, identity = transcript(
            video,
            out / "stt",
            duration,
            Path(srt) if srt else None,
            settings,
            stt_python,
            stt_model,
            progress,
            stage=stage,
            media=media,
            use_local_stt=effective_local_stt,
        )

    quality_file = final_srt.parent / "quality.json"
    quality_source = quality_file if identity.get("mode") == "generated" else quality_hint_json
    source_lang = detect_srt_language(final_srt, quality_source)
    if source_lang is None and effective_lang != "auto":
        source_lang = effective_lang
    elif source_lang is None and language != "auto":
        source_lang = language
    translate_needed = needs_translation(source_lang, output_language)
    try:
        cue_count = len(pysrt.open(str(final_srt), encoding="utf-8"))
    except Exception:
        cue_count = 0
    if cue_count == 0:
        translate_needed = False

    lang_tag = source_lang if output_language == "original" else output_language
    plan = {
        "source_srt": str(final_srt),
        "source_srt_sha256": file_hash(final_srt),
        "source_lang": source_lang,
        "target_language": output_language,
        "lang_tag": lang_tag,
        "needs_translation": translate_needed,
        "synthesis_profile": synthesis_profile,
        "mode": identity.get("mode"),
        "cue_count": cue_count,
    }
    write_json(out / "subtitle_plan.json", plan)
    return plan


def finish_subtitle(out: Path, *, stage=None, call_fn=call_cli) -> tuple[Path, dict]:
    """Complete optional translation from subtitle_plan.json and return (final_srt, plan)."""
    out = Path(out).resolve()
    plan = json.loads((out / "subtitle_plan.json").read_text(encoding="utf-8"))
    source_srt = Path(plan["source_srt"])
    if not plan.get("needs_translation"):
        write_json(
            out / "subtitle_result.json",
            {
                "srt": str(source_srt),
                "sha256": file_hash(source_srt),
                "lang_tag": plan.get("lang_tag"),
                "translated": False,
            },
        )
        return source_srt, plan

    _, backend, model, effort = synthesis_model(plan.get("synthesis_profile", DEFAULT_SYNTHESIS))
    translated_path = out / "translated.srt"
    translate_srt(
        source_srt,
        translated_path,
        out,
        target_language=plan["target_language"],
        backend=backend,
        model=model,
        effort=effort,
        stage=stage,
        call_fn=call_fn,
    )
    write_json(
        out / "subtitle_result.json",
        {
            "srt": str(translated_path),
            "sha256": file_hash(translated_path),
            "lang_tag": plan.get("lang_tag"),
            "translated": True,
        },
    )
    return translated_path, plan


def configure(commands):
    parser = commands.add_parser(
        "subtitle", help="영상 → 로컬 전사(+선택 번역) → SRT 자막 파일 생성"
    )
    parser.add_argument("video", type=Path)
    parser.add_argument("--out", required=True, type=Path, help="작업 및 출력 폴더 경로")
    parser.add_argument("--srt", type=Path, help="기존 SRT를 제공해 바로 번역")
    parser.add_argument("--language", choices=SPEECH_LANGUAGES, default="auto")
    parser.add_argument(
        "--output-language",
        choices=SUBTITLE_LANGUAGES,
        default="original",
        help="출력 자막 언어 (original은 번역 없이 원문 유지)",
    )
    parser.add_argument(
        "--audio-preset", choices=("clean", "boost", "voice", "strong"), default="clean"
    )
    parser.add_argument(
        "--use-local-stt",
        action="store_true",
        default=True,
        help="내장 텍스트 자막이 있어도 로컬 STT로 전사",
    )
    parser.add_argument(
        "--allow-embedded-subtitles",
        action="store_true",
        help="영상 내장 텍스트 자막이 있으면 우선 활용",
    )
    parser.add_argument("--stt-python", type=Path)
    parser.add_argument("--stt-model", default="large-v3")
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS)
    parser.add_argument(
        "--synthesis-profile", choices=SYNTHESIS_MODELS, default=DEFAULT_SYNTHESIS
    )


def run_subtitle_cli(
    video: Path,
    out: Path,
    *,
    srt: Path | None = None,
    language: str = "auto",
    output_language: str = "original",
    audio_preset: str = "clean",
    use_local_stt: bool = True,
    allow_embedded_subtitles: bool = False,
    stt_python: Path | None = None,
    stt_model: str = "large-v3",
    assets: Path = DEFAULT_ASSETS,
    synthesis_profile: str = DEFAULT_SYNTHESIS,
    progress=lambda stage: None,
) -> dict:
    work = Path(out).resolve() / ".work"
    plan = prepare_subtitle(
        video,
        work,
        srt=srt,
        language=language,
        output_language=output_language,
        audio_preset=audio_preset,
        use_local_stt=False if allow_embedded_subtitles else use_local_stt,
        stt_python=stt_python,
        stt_model=stt_model,
        synthesis_profile=synthesis_profile,
        assets=assets,
        progress=progress,
    )
    final_srt, plan = finish_subtitle(work)
    target = resolve_subtitle_export_path(Path(out).resolve(), video.name, plan.get("lang_tag"))
    checksum = export_subtitle_file(final_srt, target)
    return {
        "status": "complete",
        "srt": str(target),
        "sha256": checksum,
        "source_lang": plan.get("source_lang"),
        "target_language": plan.get("target_language"),
        "translated": bool(plan.get("needs_translation")),
        "cue_count": plan.get("cue_count", 0),
    }
