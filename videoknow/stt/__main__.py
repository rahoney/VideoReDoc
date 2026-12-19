"""Private worker. Exiting the process releases Whisper before the visual models load."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from contextlib import suppress
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from ..media import executable
from ..storage import digest, file_hash, write_json
from .cuda_runtime import build_library_path


def _pkg_version(name):
    try:
        return version(name)
    except PackageNotFoundError:
        if name == "onnxruntime":
            return version("onnxruntime-gpu")
        raise


def model_identity(name):
    import faster_whisper
    from faster_whisper.utils import download_model

    from .engine import COMPUTE_TYPE, DEVICE

    folder = Path(name)
    if not folder.is_dir():
        folder = Path(download_model(name, local_files_only=True))
    folder = folder.resolve()
    assets = {p.name: file_hash(p) for p in sorted(folder.iterdir()) if p.is_file()}
    vad = Path(faster_whisper.__file__).parent / "assets"
    return {
        "path": str(folder),
        **(
            {"device": DEVICE, "compute_type": COMPUTE_TYPE}
            if sys.platform == "darwin"
            else {}
        ),
        "weights": assets,
        "vad": {p.name: file_hash(p) for p in sorted(vad.glob("*.onnx"))},
        "packages": {
            p: _pkg_version(p)
            for p in ("faster-whisper", "ctranslate2", "onnxruntime", "pysrt", "av")
        },
        "ffmpeg": subprocess.check_output(
            [executable("ffmpeg"), "-version"], text=True
        ).splitlines()[0],
    }


def transcribe(job):
    import pysrt

    from .engine import TranscriptionOptions, _load_whisper_model, transcribe_media_file
    from .korean_correct import correct_korean_srt
    from .profiles import get_auto_prompts, get_initial_prompt
    from .stt_quality_ko import audit_srt_file_ko
    from .subtitle_stitcher import process_srt_file
    from .subtitle_timing import sanitize_srt_file

    video, out = Path(job["video"]), Path(job["work"])
    topics = job.get("topics") or []
    options = TranscriptionOptions(
        job["model"],
        job["language"],
        job["audio_preset"],
        get_initial_prompt(job["language"], job["profile"], topics=topics),
        out.parent / "chunks",
        initial_prompts_by_language=(
            get_auto_prompts(job["profile"], topics=topics)
            if job["language"] == "auto"
            else {}
        ),
    )
    model = _load_whisper_model(options)
    clean = transcribe_media_file(model, video, out, options)
    stitched, final = out / "stitched.srt", out / "transcript.srt"
    lang = options.language
    if lang in ("ko", "ja"):
        process_srt_file(clean, stitched, is_korean=lang == "ko")
    else:
        shutil.copyfile(clean, stitched)
    use_ko_stock_lexicon = lang == "ko" and (
        job["profile"] == "stock" or (job["profile"] == "general" and "stock" in topics)
    )
    if (
        lang == "ko"
        and stitched.stat().st_size
        and (job["ko_correction"] or use_ko_stock_lexicon)
    ):
        from ..pipeline.route import Budget
        from ..pipeline.synthesis import codex

        def review(prompt):
            response = codex(
                out / "correction" / digest(prompt),
                prompt,
                Budget(),
                job["o_model"],
                job["effort"],
            )
            return json.dumps(response, ensure_ascii=False)

        correct_korean_srt(
            stitched,
            final,
            out / "correction.tsv",
            profile="stock" if use_ko_stock_lexicon else job["profile"],
            review=review if job["ko_correction"] else None,
        )
    else:
        shutil.copyfile(stitched, final)
    sanitize_srt_file(final)
    subs = pysrt.open(str(final), encoding="utf-8")
    duration_ms = round(job["duration"] * 1000)
    for sub in subs:
        sub.end.ordinal = min(sub.end.ordinal, duration_ms)
    subs = pysrt.SubRipFile(items=[s for s in subs if s.start < s.end])
    subs.clean_indexes()
    subs.save(str(final), encoding="utf-8")
    if lang == "ko":
        audit_srt_file_ko(final, out / "quality.tsv", stock=use_ko_stock_lexicon)
    end = 0
    gaps = []
    for sub in subs:
        if sub.start.ordinal - end >= 30000:
            gaps.append([end / 1000, sub.start.ordinal / 1000])
        end = max(end, sub.end.ordinal)
    if duration_ms - end >= 30000:
        gaps.append([end / 1000, duration_ms / 1000])
    write_json(
        out / "quality.json",
        {
            "language": lang,
            "detected_speech_seconds": options.detected_languages,
            "cue_count": len(subs),
            "gaps_at_least_30s": gaps,
        },
    )


def _ensure_media_path() -> None:
    with suppress(ValueError):
        ff_dir = str(Path(executable("ffmpeg")).parent)
        cur = os.environ.get("PATH", "")
        parts = cur.split(os.pathsep) if cur else []
        if ff_dir not in parts:
            os.environ["PATH"] = os.pathsep.join((ff_dir, cur)) if cur else ff_dir


def main():
    _ensure_media_path()
    if sys.argv[1] == "inspect":
        print(json.dumps(model_identity(sys.argv[2])))
        return
    if sys.platform.startswith("linux"):
        libs = build_library_path(
            Path(sys.prefix), os.environ.get("LD_LIBRARY_PATH", "")
        )
        if libs != os.environ.get("LD_LIBRARY_PATH", ""):
            os.environ["LD_LIBRARY_PATH"] = libs
            os.execv(
                sys.executable, [sys.executable, "-m", "videoknow.stt", *sys.argv[1:]]
            )
    transcribe(json.loads(Path(sys.argv[2]).read_text()))


if __name__ == "__main__":
    main()
