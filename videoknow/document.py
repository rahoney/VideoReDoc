"""One video to a self-contained, time-indexed reading package."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

from .config import (
    DEFAULT_OCR_LANGUAGE,
    DEFAULT_OUTPUT_LANGUAGE,
    DEFAULT_SYNTHESIS,
    DOCUMENT_TAGS,
    OCR_LANGUAGES,
    OUTPUT_LANGUAGES,
    ROOT,
    SPEECH_LANGUAGES,
    SYNTHESIS_MODELS,
    normalize_document_tags,
    synthesis_model,
)
from .media import probe, probe_media
from .plan_o.cli import run as analyze_document
from .plan_o.local import capture_candidates
from .storage import digest, document_contract, file_hash, output_lock
from .stt import transcript


def configure(commands):
    parser = commands.add_parser(
        "document", help="영상 → 로컬 전사·화면 분석 → 지식 문서"
    )
    parser.add_argument("video", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--srt", type=Path, help="제공한 SRT를 그대로 사용")
    parser.add_argument(
        "--language", choices=SPEECH_LANGUAGES, default="auto"
    )
    parser.add_argument(
        "--output-language",
        choices=OUTPUT_LANGUAGES,
        default=DEFAULT_OUTPUT_LANGUAGE,
        help="최종 문서 출력 언어",
    )
    parser.add_argument(
        "--ocr-language",
        choices=OCR_LANGUAGES,
        default=DEFAULT_OCR_LANGUAGE,
        help="로컬 OCR 문자셋 모델 (auto, ko, multi)",
    )
    parser.add_argument("--profile", choices=("general", "none", "stock"), default="general")
    parser.add_argument(
        "--audio-preset", choices=("clean", "boost", "voice", "strong"), default="clean"
    )
    parser.add_argument(
        "--ko-correction",
        action="store_true",
        help="한국어 STT 의심 구간의 추가 Codex 텍스트 교정",
    )
    parser.add_argument(
        "--use-local-stt",
        action="store_true",
        help="내장 텍스트 자막이 있어도 로컬 STT로 전사",
    )
    parser.add_argument(
        "--stt-python", type=Path, help="faster-whisper가 설치된 Python"
    )
    parser.add_argument(
        "--stt-model", default="large-v3", help="설치된 모델 이름 또는 로컬 가중치 경로"
    )
    parser.add_argument("--assets", type=Path, default=ROOT / "data/o-assets")
    parser.add_argument("--synthesis-profile", choices=SYNTHESIS_MODELS, default=DEFAULT_SYNTHESIS,
                        help="최종 문서 정리에 사용할 CLI 모델")
    parser.add_argument(
        "--sample-seconds",
        type=int,
        choices=(60, 120),
        help="전체 대사를 유지하고 화면만 지정 간격과 분할 경계에서 표본 추출",
    )
    parser.add_argument(
        "--prepare-only", action="store_true", help="로컬 추출과 문서 구성 계획까지 실행"
    )
    parser.add_argument(
        "--topic",
        action="append",
        choices=[tag_id for tag_id, _ in DOCUMENT_TAGS["topics"]],
        dest="topics",
        help="문서화 주제 태그 (복수 지정 가능)",
    )
    parser.add_argument(
        "--format",
        choices=[tag_id for tag_id, _ in DOCUMENT_TAGS["formats"]],
        dest="doc_format",
        help="문서화 형식 태그 (대표 1개)",
    )
    parser.add_argument(
        "--screen",
        action="append",
        choices=[tag_id for tag_id, _ in DOCUMENT_TAGS["screens"]],
        dest="screens",
        help="문서화 주요 화면 태그 (복수 지정 가능)",
    )


def document(
    video,
    out,
    *,
    srt=None,
    language="auto",
    profile="general",
    audio_preset="clean",
    ko_correction=False,
    use_local_stt=False,
    stt_python=None,
    stt_model="large-v3",
    synthesis_profile=DEFAULT_SYNTHESIS,
    assets=ROOT / "data/o-assets",
    prepare_only=False,
    sample_seconds=None,
    document_tags=None,
    tag_hint=None,
    progress=lambda stage: None,
    stage=None,
    defer_synthesis=False,
    output_language=DEFAULT_OUTPUT_LANGUAGE,
    ocr_language=DEFAULT_OCR_LANGUAGE,
):
    """Return the reader entry path (or plan.json for a local preparation)."""
    video, out = Path(video).resolve(), Path(out).resolve()
    _, backend, model, effort = synthesis_model(synthesis_profile)
    if language not in SPEECH_LANGUAGES or profile not in (
        "general",
        "none",
        "stock",
    ):
        raise ValueError("지원하지 않는 전사 언어 또는 프로필입니다")
    if output_language not in OUTPUT_LANGUAGES:
        raise ValueError("지원하지 않는 출력 언어입니다")
    if ocr_language not in OCR_LANGUAGES:
        raise ValueError("지원하지 않는 OCR 언어입니다")
    if audio_preset not in (
        "clean",
        "boost",
        "voice",
        "strong",
    ) or sample_seconds not in (None, 60, 120):
        raise ValueError("지원하지 않는 오디오 프리셋 또는 화면 표본 간격입니다")
    if not video.is_file():
        raise ValueError(f"영상 파일을 찾을 수 없습니다: {video}")
    if srt is not None and (
        language != "auto"
        or profile != "general"
        or ko_correction
        or audio_preset != "clean"
        or use_local_stt
    ):
        raise ValueError("기존 자막 사용 시 전사·교정 옵션을 제거하세요")
    if profile == "stock" and language not in ("ko", "en"):
        raise ValueError("주식 사전은 --language ko 또는 en과 함께 사용하세요")
    if prepare_only and ko_correction:
        raise ValueError(
            "--prepare-only는 로컬 처리만 수행합니다. --ko-correction을 제거하세요"
        )
    existing_contract = document_contract(out)
    allow_unknown_tags = tag_hint is not None or existing_contract.is_file()
    normalized_tags = normalize_document_tags(document_tags, allow_unknown=allow_unknown_tags)
    if stt_model == "large-v3" and (Path(assets) / "stt" / stt_model).is_dir():
        stt_model = str(Path(assets) / "stt" / stt_model)
    if srt is not None:
        duration = probe(video)
        media = None
    else:
        media = probe_media(video)
        duration = media["duration"]
    settings = dict(
        language=language,
        profile=profile,
        audio_preset=audio_preset,
        ko_correction=ko_correction,
        o_model="gpt-6.1-sol",
        effort="low",
    )
    if profile == "general" and normalized_tags["topics"]:
        settings["topics"] = list(normalized_tags["topics"])
    with output_lock(out / "stt"), ExitStack() as stack:
        capture = None
        if stage and sample_seconds is None and not (out / "local/local-input.json").exists():
            executor = stack.enter_context(ThreadPoolExecutor(max_workers=1))
            capture = executor.submit(capture_candidates, video, duration, out / "local", stage)
        final, identity = transcript(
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
            use_local_stt=use_local_stt,
        )
        progress(
            "로컬 화면 추출 및 문서 구성 계획"
            if prepare_only or defer_synthesis
            else "로컬 화면 추출 및 문서 작성"
        )
        metadata = {
            "mode": identity["mode"],
            "video_sha256": identity["video"],
            "srt_sha256": file_hash(final),
            "duration_seconds": duration,
            "screen_sample_seconds": sample_seconds,
        }
        if identity["mode"] == "embedded" and "embedded_subtitle" in identity:
            metadata["embedded_subtitle"] = identity["embedded_subtitle"]
        speech = {"metadata": metadata}
        if identity["mode"] == "generated":
            metadata.update(json.loads((final.parent / "quality.json").read_text()))
            metadata["model_sha256"] = identity["runtime"]["weights"]["model.bin"]
            metadata["profile"] = profile
            speech["first_pass"] = final.parent / "first-pass.json"
            metadata["first_pass_sha256"] = file_hash(speech["first_pass"])
        analyze_document(
            video=video,
            srt=final,
            out=out,
            assets=Path(assets),
            prepare_only=prepare_only or defer_synthesis,
            model=model,
            effort=effort,
            backend=backend,
            speech=speech,
            sample_seconds=sample_seconds,
            stage=stage,
            captured=capture.result() if capture else None,
            document_tags=normalized_tags,
            tag_hint=tag_hint,
            output_language=output_language,
            ocr_language=ocr_language,
        )
        prepared = prepare_only or defer_synthesis
        progress("준비 완료" if prepared else "문서 완료")
    return out / ("plan.json" if prepared else "document/knowledge.md")


def finish_document(out, *, stage=None):
    """Synthesize previously prepared local evidence without loading a GPU model."""
    out = Path(out).resolve()
    source = out / "local/scene_data.json"
    evidence = json.loads(source.read_text())
    receipt = json.loads((out / "local/extraction.json").read_text())
    if digest(evidence) != receipt["sha256"]:
        raise ValueError("로컬 추출 해시가 일치하지 않습니다")
    settings = json.loads(document_contract(out).read_text())
    metadata = settings["speech"]
    speech = {"metadata": metadata}
    if metadata["mode"] == "generated":
        stt = out / "stt"
        completed = json.loads((stt / "completed.json").read_text())
        first_pass = (stt / completed["transcript"]).parent / "first-pass.json"
        if file_hash(first_pass) != metadata["first_pass_sha256"]:
            raise ValueError("첫 전사 결과 해시가 일치하지 않습니다")
        speech["first_pass"] = first_pass
    budget = settings.get("budget", {})
    return analyze_document(
        source=source, duration=settings["duration_seconds"], out=out,
        model=settings["model"], effort=settings["effort"], backend=settings.get("backend", "codex"),
        input_char_limit=budget.get("chars"), context_tokens=budget.get("context_tokens"),
        output_tokens=budget.get("output_tokens"), overlap_minutes=settings.get("overlap_minutes", 3),
        force_split=settings.get("force_split", False), speech=speech, stage=stage,
        document_tags=settings.get("document_tags"), tag_hint=settings.get("tag_hint"),
        video_name=settings.get("video_name"),
        resume_prepared=True,
        output_language=settings.get("output_language", DEFAULT_OUTPUT_LANGUAGE),
    )
