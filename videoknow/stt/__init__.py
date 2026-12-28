"""Prepare or reuse a transcript without importing GPU libraries in the main process."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import ExitStack, suppress
from pathlib import Path

from .. import pipeline
from ..assemble import read_srt
from ..cancel import JobCancelled, check_cancelled, current_cancel_token, run_cancellable, terminate_process_group
from ..config import ROOT
from ..media import TEXT_SUBTITLE_CODECS, executable, probe_media
from ..storage import atomic_bytes, digest, file_hash, write_json
from .stt_audio import video_audio_filters

STT = Path(__file__).parent
_FORCED_TITLE = re.compile(r"\b(forced|signs?|songs?)\b|강제", re.IGNORECASE)
_SILENCE_START_RE = re.compile(r"silence_start:\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)")
_LONG_EDGE_GAP_SECONDS = 60.0
_LONG_INTERNAL_GAP_SECONDS = 90.0
_MIN_PROBED_GAP_SECONDS = 2.0
_SILENCE_MIN_SECONDS = 0.04
_GAP_BOUNDARY_TOLERANCE_SECONDS = 0.25


def _embedded_meta(candidate):
    return {
        "stream_index": candidate["index"],
        "codec_name": candidate["codec_name"],
        "language": candidate["language"],
        "raw_language": candidate.get("raw_language"),
        "title": candidate.get("title"),
        "default": candidate["default"],
        "forced": candidate["forced"],
    }


def select_embedded_candidate(
    subtitle_streams,
    language="auto",
    *,
    audio_language=None,
    has_audio=True,
):
    """Pick a single trustworthy embedded text subtitle stream, or None when ambiguous."""
    candidates = [
        s for s in subtitle_streams
        if s.get("codec_name") in TEXT_SUBTITLE_CODECS
        and not s.get("forced")
        and not _FORCED_TITLE.search(s.get("title") or "")
    ]
    if language != "auto":
        candidates = [s for s in candidates if s.get("language") == language]
    elif has_audio:
        if audio_language == "ambiguous":
            return None
        if audio_language is not None:
            candidates = [s for s in candidates if s.get("language") == audio_language]
        else:
            # When audio language is unknown, only consider explicitly marked default tracks.
            candidates = [s for s in candidates if s.get("default")]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    defaults = [s for s in candidates if s.get("default")]
    if len(defaults) == 1:
        return defaults[0]
    return None


def cue_coverage_stats(cues, duration):
    if not cues or duration <= 0:
        d = float(max(0.0, duration))
        return {
            "covered": 0.0,
            "span": 0.0,
            "leading_gap": d,
            "trailing_gap": d,
            "max_internal_gap": 0.0,
            "gaps": [(0.0, d, "leading")] if d > 0 else [],
        }
    intervals = sorted(
        (max(0.0, c["t"]), min(duration, c["end"]))
        for c in cues
        if c["end"] > c["t"]
    )
    if not intervals:
        d = float(duration)
        return {
            "covered": 0.0,
            "span": 0.0,
            "leading_gap": d,
            "trailing_gap": d,
            "max_internal_gap": 0.0,
            "gaps": [(0.0, d, "leading")],
        }
    merged = [list(intervals[0])]
    for start, end in intervals[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    covered = sum(end - start for start, end in merged)
    span = merged[-1][1] - merged[0][0]
    leading_gap = merged[0][0]
    trailing_gap = max(0.0, duration - merged[-1][1])
    gaps = []
    if leading_gap > 0:
        gaps.append((0.0, merged[0][0], "leading"))
    for i in range(len(merged) - 1):
        gaps.append((merged[i][1], merged[i + 1][0], "internal"))
    if trailing_gap > 0:
        gaps.append((merged[-1][1], float(duration), "trailing"))
    max_internal_gap = max(
        (merged[i + 1][0] - merged[i][1] for i in range(len(merged) - 1)),
        default=0.0,
    )
    return {
        "covered": covered / duration,
        "span": span / duration,
        "leading_gap": leading_gap,
        "trailing_gap": trailing_gap,
        "max_internal_gap": max_internal_gap,
        "gaps": gaps,
    }


def _audio_silences(video, duration, *, audio_stream_index=None, timeout=15, normalize=True):
    """Read silence intervals for the STT audio track, in video time."""
    try:
        cmd = [executable("ffmpeg"), "-hide_banner", "-nostats", "-v", "info", "-xerror", "-i", str(video)]
        if audio_stream_index is not None:
            cmd += ["-map", f"0:{audio_stream_index}"]
        filters = video_audio_filters("clean" if normalize else None)
        noise_floor = "-45dB" if normalize else "-120dB"
        filters.extend((
            "aformat=sample_fmts=flt:sample_rates=16000:channel_layouts=mono", "apad",
            f"silencedetect=n={noise_floor}:d={_SILENCE_MIN_SECONDS}",
        ))
        cmd += [
            "-vn", "-sn", "-dn", "-progress", "pipe:1",
            "-af", ",".join(filters),
            "-t", f"{duration:.6f}", "-f", "null", "-",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True, text=True, check=True, timeout=timeout,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    progress = [line.removeprefix("out_time_us=") for line in proc.stdout.splitlines()
                if line.startswith("out_time_us=")]
    reached = max((int(stamp) for stamp in progress if stamp.isdigit()), default=0)
    if reached <= 0 or reached / 1_000_000 < duration - 0.1:
        return None
    silences = []
    start = None
    for line in proc.stderr.splitlines():
        if match := _SILENCE_START_RE.search(line):
            start = max(0.0, float(match.group(1)))
        elif start is not None and (match := _SILENCE_END_RE.search(line)):
            end = min(duration, float(match.group(1)))
            if end > start:
                silences.append((start, end))
            start = None
    if start is not None and start < duration:
        silences.append((start, duration))
    return silences


def _uncovered_audio(gaps, silences):
    """Yield each gap's active audio duration by intersecting the ordered intervals."""
    index = 0
    for start, end, kind in gaps:
        covered_by_silence = 0.0
        while index < len(silences):
            quiet_start, quiet_end = silences[index]
            if quiet_start >= end:
                break
            covered_by_silence += max(0.0, min(end, quiet_end) - max(start, quiet_start))
            if quiet_end > end:
                break
            index += 1
        yield end - start, kind, max(0.0, end - start - covered_by_silence)


def _gaps_have_audio(gaps, silences, allowance, edge_limit, internal_limit):
    total_active = 0.0
    for length, kind, active in _uncovered_audio(gaps, silences):
        limit = internal_limit if kind == "internal" else edge_limit
        total_active += active
        if total_active >= allowance or (length > limit and active >= min(5.0, length * 0.25)):
            return True
    return False


def extract_embedded_subtitle(
    video,
    stream,
    duration,
    has_audio,
    *,
    timeout=15,
    audio_stream_index=None,
):
    """Extract a single embedded text subtitle track to SRT bytes, or return None on doubt."""
    with tempfile.TemporaryDirectory(prefix="videoknow-sub-") as tmp:
        target = Path(tmp) / "embedded.srt"
        try:
            subprocess.run(
                [
                    executable("ffmpeg"), "-v", "error", "-y",
                    "-i", str(video),
                    "-map", f"0:{stream['index']}",
                    "-c:s", "srt", str(target),
                ],
                capture_output=True, text=True, check=True, timeout=timeout,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        if not _valid_embedded_subtitle(
            target, video, duration, has_audio, audio_stream_index=audio_stream_index, timeout=timeout,
        ):
            return None
        return target.read_bytes()


def _valid_embedded_subtitle(srt, video, duration, has_audio, *, audio_stream_index=None, timeout=15):
    """Apply the same coverage policy to newly extracted and saved subtitle bytes."""
    try:
        cues = read_srt(srt)
    except (OSError, ValueError):
        return False
    if not cues or not any(c["text"].strip() for c in cues):
        return False
    if any(c["t"] >= duration or c["end"] > duration + 0.001 for c in cues):
        return False
    if not has_audio:
        return True

    stats = cue_coverage_stats([cue for cue in cues if cue["text"].strip()], duration)
    if stats["covered"] < 0.25:
        return False
    edge_limit = max(20.0, duration * 0.25)
    gap_limit = max(30.0, duration * 0.35)
    if duration >= 20 and (
        stats["span"] < 0.60
        or stats["leading_gap"] > edge_limit
        or stats["trailing_gap"] > edge_limit
        or stats["max_internal_gap"] > gap_limit
    ):
        return False
    # Scale the audio probe cutoff down for short clips. Leave normal pauses
    # below the minimum alone and preserve the absolute caps for long videos.
    probe_edge = min(_LONG_EDGE_GAP_SECONDS, max(_MIN_PROBED_GAP_SECONDS, duration * 0.25))
    probe_internal = min(_LONG_INTERNAL_GAP_SECONDS, max(_MIN_PROBED_GAP_SECONDS, duration * 0.35))
    gaps = stats["gaps"]
    # Sum the measured audio across gaps, including short inter-cue margins.
    allowance = min(5.0, max(2.0, duration * 0.10)) + _GAP_BOUNDARY_TOLERANCE_SECONDS
    longest_gap = max(stats["leading_gap"], stats["trailing_gap"])
    if (
        sum(end - start for start, end, _ in gaps) < allowance
        and longest_gap <= probe_edge and stats["max_internal_gap"] <= probe_internal
    ):
        return True
    # A quick scan close to digital zero can establish silent gaps even in long files.
    # For gaps that contain a signal, measure it with the same gain as local STT.
    for normalize in (False, True):
        silences = _audio_silences(
            video, duration, audio_stream_index=audio_stream_index, timeout=timeout, normalize=normalize,
        )
        if silences is None:
            return False
        if not _gaps_have_audio(gaps, silences, allowance, probe_edge, probe_internal):
            return True
    return False


def worker_python(override):
    if override or os.environ.get("VIDEOKNOW_STT_PYTHON"):
        return Path(override or os.environ["VIDEOKNOW_STT_PYTHON"]).absolute()
    if importlib.util.find_spec("faster_whisper"):
        return Path(sys.executable)
    sibling = Path(sys.prefix).parent / "vasic311/bin/python"
    if sibling.is_file():
        return sibling
    raise ValueError(
        "STT 의존성을 설치하거나 --stt-python으로 설치된 Python을 지정하세요"
    )


def worker(python, *args, log=None, report=None):
    env = os.environ.copy()
    bins = [str(python.parent)]
    with suppress(OSError):
        bins.append(str(python.resolve().parent))
    bins.append(str(Path(sys.base_prefix) / "bin"))
    with suppress(ValueError):
        bins.append(str(Path(executable("ffmpeg")).parent))
    if env.get("PATH"):
        bins.append(env["PATH"])
    env["PATH"] = os.pathsep.join(dict.fromkeys(bins))
    command = [str(python), "-m", "videoknow.stt", *map(str, args)]
    token = current_cancel_token()
    if token is not None:
        token.check()
    if report is not None and log is not None:
        total = None
        proc = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=True,
        )
        if token is not None:
            token.register_proc(proc)
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if token is not None:
                    token.check()
                log.write(line)
                log.flush()
                match = re.search(r"\[STT 진행률\] .*?\((\d+)/(\d+),", line)
                if match:
                    current, total = map(int, match.groups())
                    report(current - 1, total)
            code = proc.wait()
            if token is not None:
                token.check()
        except JobCancelled:
            terminate_process_group(proc, grace=1.5)
            raise
        finally:
            if token is not None:
                token.unregister_proc(proc)
            if proc.poll() is None:
                terminate_process_group(proc, grace=1.0)
        if code:
            raise RuntimeError(f"STT 작업 실패 ({code}): {log.name}")
        if total is not None:
            report(total, total)
        return None
    proc = run_cancellable(
        command,
        check=False,
        cwd=ROOT,
        env=env,
        stdout=log or subprocess.PIPE,
        stderr=log or subprocess.PIPE,
        text=True,
    )
    if proc.returncode:
        details = log.name if log else proc.stderr.strip()
        raise RuntimeError(f"STT 작업 실패 ({proc.returncode}): {details}")
    return proc.stdout


def verify_reusable_stt_dir(
    stt_dir,
    video,
    duration,
    srt,
    settings,
    stt_python,
    stt_model,
    *,
    video_sha256=None,
    media=None,
    use_local_stt=False,
):
    """Return (saved_contract, saved_receipt) iff stt_dir is a hash-verified exact match for reuse."""
    stt_dir = Path(stt_dir)
    contract = stt_dir / "input.json"
    receipt = stt_dir / "completed.json"
    if not contract.is_file() or not receipt.is_file():
        return None
    try:
        saved_contract = json.loads(contract.read_text(encoding="utf-8"))
        saved_receipt = json.loads(receipt.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved_contract, dict) or not isinstance(saved_receipt, dict):
        return None

    expected_video_sha = video_sha256 or file_hash(video)
    if saved_contract.get("video") != expected_video_sha or saved_contract.get("duration") != duration:
        return None

    saved_mode = saved_contract.get("mode")
    if srt is not None:
        if saved_mode != "provided" or saved_contract.get("srt") != file_hash(srt):
            return None
        expected_identity = {"video": expected_video_sha, "duration": duration, "mode": "provided", "srt": saved_contract["srt"]}
    else:
        info = media if media is not None else probe_media(video)
        has_audio = bool(info.get("has_audio"))
        audio_language = info.get("primary_audio_language")
        audio_streams = info.get("audio_streams") or []
        audio_stream_index = None
        if len(audio_streams) == 1:
            audio_stream_index = audio_streams[0].get("index")
        elif len(audio_streams) > 1:
            defaults = [a for a in audio_streams if a.get("default")]
            if len(defaults) == 1:
                audio_stream_index = defaults[0].get("index")
        allow_embedded = (
            not use_local_stt
            and settings["profile"] in ("general", "none")
            and settings["audio_preset"] == "clean"
            and not settings["ko_correction"]
        )
        candidate = (
            select_embedded_candidate(
                info.get("subtitle_streams", []),
                settings["language"],
                audio_language=audio_language,
                has_audio=has_audio,
            )
            if allow_embedded
            else None
        )
        if saved_mode == "embedded":
            if (
                not allow_embedded
                or candidate is None
                or saved_contract.get("embedded_subtitle") != _embedded_meta(candidate)
            ):
                return None
            expected_identity = saved_contract
        elif saved_mode == "no_audio":
            if has_audio or candidate is not None:
                return None
            expected_identity = {"video": expected_video_sha, "duration": duration, "mode": "no_audio"}
        elif saved_mode == "generated":
            if not has_audio or saved_contract.get("settings") != settings:
                return None
            if candidate is not None:
                # If embedded subtitles are currently eligible and valid, generated STT would not match transcript().
                if extract_embedded_subtitle(
                    video, candidate, duration, has_audio, audio_stream_index=audio_stream_index
                ) is not None:
                    return None
            python = worker_python(stt_python)
            model = Path(stt_model)
            model_name = str(model.resolve()) if model.is_dir() else stt_model
            expected_identity = {
                "video": expected_video_sha,
                "duration": duration,
                "mode": "generated",
                "settings": settings,
                "runtime": json.loads(worker(python, "inspect", model_name)),
                "implementation": {
                    str(p.relative_to(STT)): file_hash(p)
                    for p in sorted(STT.rglob("*"))
                    if p.suffix in (".py", ".json", ".txt")
                },
            }
            if settings["ko_correction"]:
                pipeline_dir = Path(pipeline.__file__).parent
                expected_identity["correction_runtime"] = {
                    p.name: file_hash(p) for p in sorted(pipeline_dir.glob("*.py"))
                }
        else:
            return None

    if saved_contract != expected_identity:
        return None
    files = saved_receipt.get("files")
    transcript_rel = saved_receipt.get("transcript")
    if (
        saved_receipt.get("input_sha256") != digest(saved_contract)
        or not isinstance(files, dict)
        or not isinstance(transcript_rel, str)
        or transcript_rel not in files
    ):
        return None
    for name, checksum in files.items():
        path = stt_dir / name
        if not path.is_file() or not path.resolve().is_relative_to(stt_dir.resolve()):
            return None
        if file_hash(path) != checksum:
            return None
    if saved_mode == "embedded":
        saved_srt = stt_dir / transcript_rel
        if file_hash(saved_srt) != saved_contract.get("srt"):
            return None
        if not _valid_embedded_subtitle(
            saved_srt, video, duration, has_audio, audio_stream_index=audio_stream_index
        ):
            return None
    return saved_contract, saved_receipt


def transcript(
    video,
    out,
    duration,
    srt,
    settings,
    stt_python,
    stt_model,
    progress,
    *,
    stage=None,
    media=None,
    use_local_stt=False,
):
    from hashlib import sha256

    contract = out / "input.json"
    receipt = out / "completed.json"
    identity = {"video": file_hash(video), "duration": duration}
    python = None
    embedded_bytes = None
    if srt is not None:
        identity.update(mode="provided", srt=file_hash(srt))
    else:
        info = media if media is not None else probe_media(video)
        has_audio = bool(info.get("has_audio"))
        audio_language = info.get("primary_audio_language")
        audio_streams = info.get("audio_streams") or []
        audio_stream_index = None
        if len(audio_streams) == 1:
            audio_stream_index = audio_streams[0].get("index")
        elif len(audio_streams) > 1:
            defaults = [a for a in audio_streams if a.get("default")]
            if len(defaults) == 1:
                audio_stream_index = defaults[0].get("index")
        allow_embedded = (
            not use_local_stt
            and settings["profile"] in ("general", "none")
            and settings["audio_preset"] == "clean"
            and not settings["ko_correction"]
        )
        candidate = (
            select_embedded_candidate(
                info.get("subtitle_streams", []),
                settings["language"],
                audio_language=audio_language,
                has_audio=has_audio,
            )
            if allow_embedded
            else None
        )
        # The receipt establishes file integrity. Current coverage is checked separately.
        if allow_embedded and contract.exists() and receipt.exists():
            saved_contract = json.loads(contract.read_text())
            if (
                saved_contract.get("mode") == "embedded"
                and saved_contract.get("video") == identity["video"]
                and saved_contract.get("duration") == duration
                and candidate is not None
                and saved_contract.get("embedded_subtitle") == _embedded_meta(candidate)
            ):
                saved = json.loads(receipt.read_text())
                if (
                    saved.get("input_sha256") != digest(saved_contract)
                    or saved.get("transcript") not in saved.get("files", {})
                ):
                    raise ValueError("완료한 전사의 입력 또는 자막 명세가 일치하지 않습니다")
                for name, checksum in saved["files"].items():
                    if file_hash(out / name) != checksum:
                        raise ValueError(f"전사 결과 해시 불일치: {name}")
                saved_srt = out / saved["transcript"]
                if file_hash(saved_srt) != saved_contract.get("srt"):
                    raise ValueError("전사 결과 해시 불일치: embedded.srt")
                if not _valid_embedded_subtitle(
                    saved_srt, video, duration, has_audio, audio_stream_index=audio_stream_index,
                ):
                    raise ValueError(
                        "저장한 내장 자막이 현재 공백 검사 기준을 충족하지 않습니다. "
                        "같은 영상을 새 작업(새 출력 경로)으로 등록해 로컬 STT를 사용하세요."
                    )
                progress("검증한 자막 재사용")
                return saved_srt, saved_contract
        if candidate is not None:
            embedded_bytes = extract_embedded_subtitle(
                video,
                candidate,
                duration,
                has_audio,
                audio_stream_index=audio_stream_index,
            )
            if embedded_bytes is not None:
                identity.update(
                    mode="embedded",
                    embedded_subtitle=_embedded_meta(candidate),
                    srt=sha256(embedded_bytes).hexdigest(),
                )
        if embedded_bytes is None:
            identity["mode"] = "generated" if has_audio else "no_audio"
            if has_audio:
                python = worker_python(stt_python)
                progress("전사 모델과 입력 확인")
                model = Path(stt_model)
                model_name = str(model.resolve()) if model.is_dir() else stt_model
                identity.update(
                    settings=settings,
                    runtime=json.loads(worker(python, "inspect", model_name)),
                    implementation={
                        str(p.relative_to(STT)): file_hash(p)
                        for p in sorted(STT.rglob("*"))
                        if p.suffix in (".py", ".json", ".txt")
                    },
                )
                if settings["ko_correction"]:
                    pipeline_dir = Path(pipeline.__file__).parent
                    identity["correction_runtime"] = {
                        p.name: file_hash(p) for p in sorted(pipeline_dir.glob("*.py"))
                    }
    if contract.exists() and json.loads(contract.read_text()) != identity:
        raise ValueError(
            "영상·자막·전사 설정이 달라졌습니다. 새 출력 경로를 사용하세요"
        )
    if not contract.exists():
        if any(p.name != ".writer.lock" for p in out.iterdir()):
            raise ValueError(
                "기존 전사 파일의 입력 명세가 없습니다. 새 출력 경로를 사용하세요"
            )
        write_json(contract, identity)
    if receipt.exists():
        saved = json.loads(receipt.read_text())
        if (
            saved["input_sha256"] != digest(identity)
            or saved["transcript"] not in saved["files"]
        ):
            raise ValueError("완료한 전사의 입력 또는 자막 명세가 일치하지 않습니다")
        for name, checksum in saved["files"].items():
            if file_hash(out / name) != checksum:
                raise ValueError(f"전사 결과 해시 불일치: {name}")
        progress("검증한 자막 재사용")
        return out / saved["transcript"], identity
    if python is None:
        if srt is not None:
            progress("제공 자막 사용")
            final = out / "source.srt"
            atomic_bytes(final, srt.read_bytes())
        elif embedded_bytes is not None:
            progress("내장 자막 사용")
            final = out / "embedded.srt"
            atomic_bytes(final, embedded_bytes)
        else:
            progress("음성 트랙 없음")
            final = out / "source.srt"
            atomic_bytes(final, b"")
        track = [final]
    else:
        attempts = [
            int(p.name[8:]) for p in out.glob("attempt-*") if p.name[8:].isdigit()
        ]
        work = out / f"attempt-{1 + max(attempts, default=0)}"
        work.mkdir()
        job = dict(
            settings,
            video=str(video),
            work=str(work),
            duration=duration,
            model=identity["runtime"]["path"],
        )
        write_json(work / "job.json", job)
        with ExitStack() as stack:
            report = None
            if stage:
                if settings["ko_correction"]:
                    stack.enter_context(stage("교정 호출 대기", "cloud"))
                report = stack.enter_context(stage("음성 전사", "gpu"))
            progress("로컬 음성 전사")
            log = stack.enter_context((work / "worker.log").open("x"))
            if report is None:
                worker(python, "transcribe", work / "job.json", log=log)
            else:
                worker(python, "transcribe", work / "job.json", log=log, report=report)
        final = work / "transcript.srt"
        track = [p for p in work.iterdir() if p.suffix in {".srt", ".json", ".tsv"}]
    if final.stat().st_size:
        try:
            cues = read_srt(final)
            if any(c["t"] >= duration or c["end"] > duration + 0.001 for c in cues):
                raise ValueError("영상 길이를 벗어난 자막입니다")
        except (ValueError, UnicodeDecodeError) as exc:
            if srt is not None:
                raise ValueError(f"등록한 자막(SRT)을 확인하세요: {exc}") from exc
            raise
    write_json(
        receipt,
        {
            "input_sha256": digest(identity),
            "transcript": str(final.relative_to(out)),
            "files": {str(p.relative_to(out)): file_hash(p) for p in track},
        },
    )
    return final, identity
