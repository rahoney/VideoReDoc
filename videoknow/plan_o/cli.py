"""Prepare and synthesize time-indexed video documents."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict
from functools import partial
from pathlib import Path

from .. import document_notes
from ..config import (
    DEFAULT_OCR_LANGUAGE,
    DEFAULT_OUTPUT_LANGUAGE,
    DOCUMENT_MODEL,
    OCR_LANGUAGES,
    OUTPUT_LANGUAGES,
    document_tag_prompt_hint,
    has_document_tags,
    normalize_document_tags,
)
from ..media import probe
from ..storage import digest, document_contract, output_lock, write_json
from .local import extract, read_json
from .route import Budget, checked_source, plan, split
from .synthesis import call_cli, execute, write_bundle

ROOT = Path(__file__).resolve().parents[2]


def configure(commands):
    parser = commands.add_parser(
        "analyze-document", help="기존 자막 또는 화면 관측으로 영상 문서 작성"
    )
    incoming = parser.add_mutually_exclusive_group(required=True)
    incoming.add_argument("--video", type=Path)
    incoming.add_argument("--source", type=Path, help="로컬 STT/OCR scene_data.json")
    parser.add_argument("--srt", type=Path, help="--video와 함께 기존 STT SRT 자막")
    parser.add_argument(
        "--duration", type=float, help="추출 JSON에 영상 길이가 없을 때 초 단위 길이"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--assets", type=Path, default=ROOT / "data/o-assets")
    parser.add_argument(
        "--prepare-only", action="store_true", help="추출 및 입력 경로 검사만 수행"
    )
    parser.add_argument(
        "--force-split", action="store_true", help="전편 경로가 들어와도 구간 경로 시험"
    )
    parser.add_argument("--overlap-minutes", type=int, choices=(3, 4, 5), default=3)
    parser.add_argument("--input-char-limit", type=int, default=1_048_576)
    parser.add_argument("--context-tokens", type=int, default=872_000)
    parser.add_argument("--output-tokens", type=int, default=32_000)
    parser.add_argument("--model", default=DOCUMENT_MODEL)
    parser.add_argument("--effort", choices=("low", "medium", "high"), default="low")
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


def run(
    video=None,
    source=None,
    srt=None,
    duration=None,
    out=None,
    assets=ROOT / "data/o-assets",
    prepare_only=False,
    force_split=False,
    overlap_minutes=3,
    input_char_limit=None,
    context_tokens=None,
    output_tokens=None,
    model=DOCUMENT_MODEL,
    effort="low",
    backend="codex",
    speech=None,
    sample_seconds=None,
    stage=None,
    captured=None,
    document_tags=None,
    tag_hint=None,
    video_name=None,
    resume_prepared=False,
    output_language=DEFAULT_OUTPUT_LANGUAGE,
    ocr_language=DEFAULT_OCR_LANGUAGE,
):
    if output_language not in OUTPUT_LANGUAGES:
        raise ValueError("지원하지 않는 출력 언어입니다")
    if ocr_language not in OCR_LANGUAGES:
        raise ValueError("지원하지 않는 OCR 언어입니다")
    if (video is None) == (source is None) or out is None:
        raise ValueError("영상 또는 추출 JSON 하나와 출력 경로가 필요합니다")
    if source and srt or video and not srt:
        raise ValueError("--srt는 --video와 함께 사용합니다")
    if video and duration is not None:
        raise ValueError("--video의 영상 길이는 자동으로 측정합니다")
    if context_tokens is None:
        # Use a conservative routing budget for alternative providers.
        context_tokens = Budget.context_tokens if backend == "codex" else 200_000
    if input_char_limit is None:
        input_char_limit = Budget.chars
    if output_tokens is None:
        output_tokens = Budget.output_tokens
    if (
        input_char_limit < 2048
        or output_tokens < 1
        or context_tokens <= 32_000 + output_tokens
    ):
        raise ValueError("입력 또는 모델 문맥 예산이 너무 작습니다")
    budget = Budget(input_char_limit, context_tokens, output_tokens)
    overlap = overlap_minutes * 60
    out = out.resolve()
    with output_lock(out):
        if video:
            length = probe(video)
            speech_meta = (speech or {}).get("metadata") if isinstance(speech, dict) else None
            speech_language = None
            if isinstance(speech_meta, dict):
                speech_language = speech_meta.get("language") or (
                    speech_meta.get("embedded_subtitle") or {}
                ).get("language")
            raw = extract(
                video.resolve(),
                srt.resolve(),
                length,
                out / "local",
                assets.resolve(),
                sample_seconds,
                stage=stage,
                captured=captured,
                ocr_language=ocr_language,
                speech_language=speech_language,
            )
        else:
            raw = read_json(source)
            length = duration if duration is not None else raw.get("duration_seconds")
            if length is None:
                raise ValueError(
                    "추출 JSON의 duration_seconds 또는 --duration이 필요합니다"
                )
        data = checked_source(raw, length)
        settings = {
            "source_sha256": digest(data),
            "duration_seconds": length,
            "model": model,
            "effort": effort,
            "overlap_minutes": overlap_minutes,
            "budget": asdict(budget),
            "force_split": force_split,
            "implementation": {
                p.name: digest(p.read_text())
                for p in (*sorted(Path(__file__).parent.glob("*.py")), Path(document_notes.__file__))
            },
        }
        contract = document_contract(out)
        existing_contract = read_json(contract) if contract.exists() else None
        allow_unknown = tag_hint is not None or (
            isinstance(existing_contract, dict) and "document_tags" in existing_contract
        )
        normalized_tags = normalize_document_tags(document_tags, allow_unknown=allow_unknown)
        effective_tags = normalized_tags if has_document_tags(normalized_tags) else None
        if tag_hint is None:
            if (
                isinstance(existing_contract, dict)
                and effective_tags is not None
                and existing_contract.get("document_tags") == effective_tags
                and existing_contract.get("output_language", DEFAULT_OUTPUT_LANGUAGE) == output_language
                and isinstance(existing_contract.get("tag_hint"), str)
            ):
                tag_hint = existing_contract["tag_hint"]
            else:
                tag_hint = (
                    document_tag_prompt_hint(normalized_tags, output_language=output_language)
                    if effective_tags
                    else ""
                )
        elif not isinstance(tag_hint, str):
            raise ValueError("문서화 태그 힌트 형식 오류")
        if backend != "codex":
            settings["backend"] = backend
        if output_language != DEFAULT_OUTPUT_LANGUAGE:
            settings["output_language"] = output_language
        if speech:
            settings["speech"] = speech["metadata"]
        if effective_tags:
            settings["document_tags"] = effective_tags
            settings["tag_hint"] = tag_hint
        effective_video_name = video_name or (Path(video).name if video else None)
        if effective_video_name:
            settings["video_name"] = effective_video_name
        execution_out = out
        if existing_contract is not None and existing_contract != settings:
            # A prepared source may be synthesized by updated code only when
            # its data and frozen request settings still match.
            if (
                not resume_prepared
                or source is None
                or (out / "result.json").exists()
                or dict(existing_contract, implementation=settings["implementation"]) != settings
            ):
                raise ValueError(
                    "기존 작업의 입력이나 설정이 달라졌습니다. 새로운 출력 경로를 사용하세요"
                )
            execution_out = out / "synthesis-attempts" / digest(settings)[:20]
            retry_contract = document_contract(execution_out)
            if retry_contract.exists() and read_json(retry_contract) != settings:
                raise ValueError("합성 재시도 입력 명세가 일치하지 않습니다")
        windows = (
            split(
                data,
                0,
                length,
                overlap,
                budget,
                tag_hint=tag_hint,
                output_language=output_language,
            )
            if force_split
            else plan(
                data,
                length,
                overlap,
                budget,
                tag_hint=tag_hint,
                output_language=output_language,
            )
        )
        execution = {
            "plan": "document",
            "duration_seconds": length,
            "source_sha256": settings["source_sha256"],
            "remote_images": 0,
            "estimated_tokens": True,
            "windows": [asdict(w) for w in windows],
        }
        if effective_video_name:
            execution["video_name"] = effective_video_name
        if execution_out != out:
            execution["synthesis_attempt"] = execution_out.relative_to(out).as_posix()
        write_json(document_contract(execution_out), settings)
        write_json(execution_out / "plan.json", execution)
        if prepare_only:
            return dict(execution, status="prepared")
        with (stage("최종 문서 정리", "cloud") if stage else nullcontext()) as report:
            if execution_out != out:
                attempts_root = out / "synthesis-attempts"

                def caller(directory, prompt, request_budget, request_model, request_effort):
                    rel = directory.relative_to(execution_out)
                    prior_dirs = [out / rel]
                    if attempts_root.is_dir():
                        prior_dirs.extend(
                            attempt / rel
                            for attempt in sorted(attempts_root.iterdir())
                            if attempt.is_dir() and attempt != execution_out
                        )
                    return call_cli(
                        directory, prompt, request_budget, request_model, request_effort,
                        backend=backend, previous=prior_dirs,
                    )

                result = execute(
                    data,
                    windows,
                    execution_out,
                    overlap,
                    budget,
                    model,
                    effort,
                    caller=caller,
                    progress=report,
                    tag_hint=tag_hint,
                    output_language=output_language,
                )
            elif backend == "codex":
                result = execute(
                    data,
                    windows,
                    out,
                    overlap,
                    budget,
                    model,
                    effort,
                    progress=report,
                    tag_hint=tag_hint,
                    output_language=output_language,
                )
            else:
                result = execute(
                    data,
                    windows,
                    out,
                    overlap,
                    budget,
                    model,
                    effort,
                    caller=partial(call_cli, backend=backend),
                    progress=report,
                    tag_hint=tag_hint,
                    output_language=output_language,
                )
        write_bundle(
            out / "document",
            result,
            data,
            speech,
            document_tags=effective_tags,
            stage=stage,
            output_language=output_language,
        )
        result_files = [
            str(f.relative_to(out))
            for f in sorted((out / "document").iterdir())
            if f.is_file()
        ]
        execution.update(
            status="complete",
            output=result_files,
            windows=[asdict(w) for w, _ in result],
        )
        write_json(out / "result.json", execution)
        return execution
