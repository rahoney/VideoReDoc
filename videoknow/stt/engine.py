#!/usr/bin/env python3
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import pysrt

from ..storage import digest, file_hash, write_json

try:
    from faster_whisper import WhisperModel
    from faster_whisper.audio import decode_audio
    from faster_whisper.vad import VadOptions, get_speech_timestamps
except ImportError:
    WhisperModel = None
    decode_audio = None
    VadOptions = None
    get_speech_timestamps = None
from .stt_audio import extract_wav, preset_stem, wav_path_for
from .stt_hallucination import SUPPORTED_LANGUAGES, find_suspects, group_windows
from .stt_quality import audit_srt_file

# ===== 설정 =====
if sys.platform == "darwin":
    import ctranslate2

    DEVICE = "mps" if ctranslate2.get_mps_device_count() else "cpu"
    COMPUTE_TYPE = "float16" if DEVICE == "mps" else "float32"
else:
    DEVICE = "cuda"
    COMPUTE_TYPE = "int8_float16"

BEAM_SIZE = 4
TEMPERATURE = 0
VAD_THRESHOLD = 0.35
VAD_MIN_SPEECH_MS = 200
VAD_MIN_SILENCE_MS = 400
VAD_MAX_SPEECH_S = 40
NO_SPEECH_THRESHOLD = 0.80
STT_OVERLAP_S = 3.5

MAX_SEGMENT_S = 12
SPLIT_SEGMENT_S = 6
SPLIT_MAX_WORD_GAP_S = 2.5
MIN_JA_CHARS = 1
DUP_SIM_THRESHOLD = 0.97
MAX_REPEAT_RUN = 3


@dataclass
class TranscriptionOptions:
    model: str
    language: str
    audio_preset: str
    initial_prompt: str
    chunk_cache: Path
    detected_languages: dict[str, float] = field(default_factory=dict)
    initial_prompts_by_language: dict[str, str] = field(default_factory=dict)
    device: str = DEVICE
    compute_type: str = COMPUTE_TYPE
    stt_chunk_sec: float = 32.0
    stt_overlap_sec: float = STT_OVERLAP_S
    vad_threshold: float = VAD_THRESHOLD
    vad_min_speech_ms: int = VAD_MIN_SPEECH_MS
    vad_min_silence_ms: int = VAD_MIN_SILENCE_MS
    no_speech_threshold: float = NO_SPEECH_THRESHOLD
    vad_srt_rescue: bool = True
    vad_srt_rescue_padding_sec: float = 2.0
    hallucination_filter: bool = True
    max_compression_ratio: float = 2.4
    max_no_speech_prob: float = 0.65
    min_avg_logprob: float = -0.7
    max_seg_sec: float = MAX_SEGMENT_S
    split_seg_sec: float = SPLIT_SEGMENT_S
    split_max_word_gap_sec: float = SPLIT_MAX_WORD_GAP_S
    min_ja_chars: int = MIN_JA_CHARS
    split_long_segments: bool = True
    dedup: bool = False
    drop_long_segments: bool = False
    confidence_filter: bool = False
    stt_quality_audit: bool = True
    force_audio: bool = False


def _has_min_chars(t: str, min_chars: int, language: str = "ja") -> bool:
    if language == "ja":
        # Hiragana, Katakana, Kanji
        chars = re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]", t)
    elif language == "ko":
        # Hangul Syllables, Jamo, Compatibility Jamo
        chars = re.findall(r"[\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f]", t)
    else:
        chars = re.findall(r"[a-zA-Z0-9\uac00-\ud7a3\u3040-\u30ff\u4e00-\u9fff]", t)
    return len(chars) >= min_chars or sum(c.isalnum() for c in t) >= min_chars


def _norm_for_dup(s: str, language: str = "ja") -> str:
    s = re.sub(r"\s+", " ", s).strip()
    if language == "ja":
        s = re.sub(r"[^\u3040-\u30ff\u4e00-\u9fff0-9 ]", "", s)
    elif language == "ko":
        s = re.sub(r"[^\uac00-\ud7a3\u1100-\u11ff\u3130-\u318f0-9a-zA-Z ]", "", s)
    else:
        s = re.sub(r"[^\w0-9 ]", "", s)
    return s


def _report_text(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().replace("\t", " ")


def _sub_time(seconds: float) -> pysrt.SubRipTime:
    return pysrt.SubRipTime.from_ordinal(max(0, int(round(seconds * 1000))))


def _load_json_segments(json_path: Path | None) -> list[dict]:
    if not json_path or not json_path.exists():
        return []
    try:
        import json

        data = json.loads(json_path.read_text(encoding="utf-8"))
        segments = data.get("segments", [])
        return segments if isinstance(segments, list) else []
    except Exception:
        return []


def _seconds_to_time(seconds: float) -> pysrt.SubRipTime:
    return pysrt.SubRipTime.from_ordinal(max(0, int(round(seconds * 1000))))


def _shift_sub_time(t: pysrt.SubRipTime, offset_sec: float) -> pysrt.SubRipTime:
    return _seconds_to_time((t.ordinal / 1000.0) + offset_sec)


def _save_srt_atomic(subs: pysrt.SubRipFile, srt_path: Path | str) -> None:
    """Atomically save pysrt SubRipFile to prevent incomplete files on interruption."""
    target = Path(srt_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_path = target.with_name(f".{target.name}.tmp")
    try:
        subs.save(str(temp_path), encoding="utf-8")
        os.replace(temp_path, str(target))
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        raise


def _load_whisper_model(args: TranscriptionOptions) -> WhisperModel:
    """
    Load large-v3 only once and reuse it for every chunk.

    num_workers=1 is intentional for a 4GB GTX 1650 Super:
    parallel workers can increase memory use without helping a single-file,
    sequential transcription workflow enough to justify the VRAM cost.
    """
    print(
        f"[Whisper] 모델 1회 로딩: {args.model} / {args.device} / {args.compute_type}",
        file=sys.stderr,
        flush=True,
    )

    return WhisperModel(
        args.model,
        device=args.device,
        compute_type=args.compute_type,
        num_workers=1,
    )


def _segment_to_dict(seg) -> dict:
    words = []
    if getattr(seg, "words", None):
        for word in seg.words:
            prob = getattr(word, "probability", None)
            words.append(
                {
                    "word": str(getattr(word, "word", "")),
                    "start": float(getattr(word, "start", 0.0)),
                    "end": float(getattr(word, "end", 0.0)),
                    "probability": float(prob) if prob is not None else 1.0,
                }
            )
    start = float(getattr(seg, "start", 0.0))
    end = float(getattr(seg, "end", 0.0))
    # Word timestamps are more precise than Whisper's segment boundaries.  Keep
    # the segment fallback only when word alignment is unavailable.
    timed_words = [word for word in words if word["end"] >= word["start"]]
    if timed_words:
        start = timed_words[0]["start"]
        end = timed_words[-1]["end"]

    return {
        "id": int(getattr(seg, "id", 0)),
        "seek": int(getattr(seg, "seek", 0)),
        "start": start,
        "end": end,
        "text": str(getattr(seg, "text", "")).strip(),
        "tokens": list(getattr(seg, "tokens", []) or []),
        "temperature": float(getattr(seg, "temperature", TEMPERATURE)),
        "avg_logprob": float(getattr(seg, "avg_logprob", 0.0)),
        "compression_ratio": float(getattr(seg, "compression_ratio", 0.0)),
        "no_speech_prob": float(getattr(seg, "no_speech_prob", 0.0)),
        "words": words,
    }


def _write_transcription_files(
    wav_path: Path,
    output_dir: Path,
    segments_data: list[dict],
    output_format: str,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    srt_path = output_dir / f"{wav_path.stem}.srt"
    json_path = output_dir / f"{wav_path.stem}.json"

    if output_format in ("all", "srt"):
        subs = pysrt.SubRipFile()
        for seg in segments_data:
            text = str(seg.get("text", "")).strip()
            if not text:
                continue
            subs.append(
                pysrt.SubRipItem(
                    index=0,
                    start=_seconds_to_time(float(seg.get("start", 0.0))),
                    end=_seconds_to_time(float(seg.get("end", 0.0))),
                    text=text,
                )
            )
        subs.clean_indexes()
        _save_srt_atomic(subs, srt_path)

    if output_format in ("all", "json"):
        text = " ".join(
            str(seg.get("text", "")).strip()
            for seg in segments_data
            if str(seg.get("text", "")).strip()
        )
        json_path.write_text(
            json.dumps(
                {"text": text, "segments": segments_data},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )


def _detect_chunk_language(
    model: WhisperModel,
    wav_path: Path,
    *,
    vad_filter: bool,
    vad_parameters: dict | None,
) -> str | None:
    """Detect spoken language before applying a language-specific prompt in auto mode."""
    detect = getattr(model, "detect_language", None)
    if not callable(detect):
        return None
    try:
        from faster_whisper import decode_audio

        audio = decode_audio(str(wav_path))
        lang, prob, _ = detect(audio, vad_filter=vad_filter, vad_parameters=vad_parameters)
        if isinstance(lang, str) and lang and float(prob) >= 0.50:
            return lang
    except Exception:
        return None
    return None


def _transcribe_with_alignment_fallback(
    model: WhisperModel,
    audio_path: Path,
    *,
    label: str = "",
    **kwargs,
) -> tuple[list[dict], Any]:
    """Consume model.transcribe safely, falling back to word_timestamps=False on faster-whisper's empty-alignment IndexError."""
    try:
        segments, info = model.transcribe(str(audio_path), **kwargs)
        return [_segment_to_dict(seg) for seg in segments], info
    except IndexError as exc:
        if not kwargs.get("word_timestamps") or "boolean index" not in str(exc):
            raise
        tag = f" ({label})" if label else ""
        print(
            f"[Whisper] 단어 정렬 IndexError{tag}, word_timestamps=False로 재시도: {exc}",
            flush=True,
        )
        fallback_kwargs = dict(kwargs, word_timestamps=False)
        segments, info = model.transcribe(str(audio_path), **fallback_kwargs)
        duration = float(getattr(info, "duration", 0.0) or 0.0)
        clamped: list[dict] = []
        for seg in segments:
            item = _segment_to_dict(seg)
            if duration > 0:
                if item["start"] >= duration:
                    continue
                if item["end"] > duration:
                    item["end"] = duration
            clamped.append(item)
        return clamped, info


def _run_whisper(
    model: WhisperModel,
    wav_path: Path,
    output_dir: Path,
    args: TranscriptionOptions,
    output_format: str = "all",
    *,
    vad_filter: bool = True,
    rescue: bool = False,
) -> str:
    """
    Direct faster-whisper call.

    This replaces `whisper-ctranslate2` subprocess launches, so the model remains
    resident in VRAM across all 300-second chunks.  Inference stays sequential.
    """
    vad_parameters = None
    if vad_filter:
        speech_pad = 200 if args.language == "ko" else 400
        vad_parameters = {
            "threshold": args.vad_threshold,
            "min_speech_duration_ms": args.vad_min_speech_ms,
            "min_silence_duration_ms": args.vad_min_silence_ms,
            "max_speech_duration_s": VAD_MAX_SPEECH_S,
            # Generous speech padding for Japanese dialogue (400ms), tighter for Korean stock (200ms).
            "speech_pad_ms": speech_pad,
        }

    whisper_lang = None if args.language == "auto" else args.language
    prompt = args.initial_prompt
    if whisper_lang is None and args.initial_prompts_by_language:
        detected = _detect_chunk_language(
            model, wav_path, vad_filter=vad_filter, vad_parameters=vad_parameters
        )
        if detected:
            whisper_lang = detected
            prompt = args.initial_prompts_by_language.get(detected, "")
    segments_data, info = _transcribe_with_alignment_fallback(
        model,
        wav_path,
        label=wav_path.name,
        language=whisper_lang,
        task="transcribe",
        beam_size=5 if rescue else BEAM_SIZE,
        temperature=TEMPERATURE,
        repetition_penalty=1.08,
        no_repeat_ngram_size=4,
        compression_ratio_threshold=args.max_compression_ratio,
        log_prob_threshold=-1.2 if rescue else -1.0,
        no_speech_threshold=0.85 if rescue else args.no_speech_threshold,
        condition_on_previous_text=False,
        initial_prompt=prompt,
        word_timestamps=True,
        vad_filter=vad_filter,
        vad_parameters=vad_parameters,
        hallucination_silence_threshold=None,
    )
    if args.language == "auto" and not rescue and segments_data:
        counts = args.detected_languages
        counts[info.language] = counts.get(info.language, 0) + sum(
            seg["end"] - seg["start"] for seg in segments_data
        )
    _write_transcription_files(wav_path, output_dir, segments_data, output_format)

    duration = float(getattr(info, "duration", 0.0) or 0.0)
    after_vad = float(getattr(info, "duration_after_vad", duration) or duration)
    print(
        f"[Whisper] {wav_path.name}: {len(segments_data)} segments"
        f" / audio {duration:.1f}s / after VAD {after_vad:.1f}s",
        flush=True,
    )
    return ""


def _probe_duration(input_wav: Path) -> float:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(input_wav),
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    return float(result.stdout.strip())


def _split_wav(
    input_wav: Path,
    chunks_dir: Path,
    chunk_sec: float,
    force: bool,
    overlap_sec: float = 0.0,
) -> list[tuple[Path, float]]:
    """
    Split WAV into sequential chunks with optional overlap.

    Example: chunk_sec=300, overlap_sec=10
      0-300, 290-590, 580-880, ...

    Returns (chunk_path, start_offset_seconds).
    """
    if chunk_sec <= 0:
        raise ValueError("chunk_sec must be > 0")
    if overlap_sec < 0:
        raise ValueError("overlap_sec must be >= 0")
    if overlap_sec >= chunk_sec:
        raise ValueError("overlap_sec must be smaller than chunk_sec")

    chunks_dir.mkdir(parents=True, exist_ok=True)
    duration = _probe_duration(input_wav)
    step_sec = chunk_sec - overlap_sec

    entries: list[tuple[Path, float]] = []
    start_sec = 0.0
    chunk_i = 0

    while start_sec < duration - 0.01:
        out = chunks_dir / f"{input_wav.stem}.chunk{chunk_i:03d}.wav"
        remaining = duration - start_sec
        this_len = min(chunk_sec, remaining)

        if force or not out.exists() or out.stat().st_size <= 100:
            # Keep .wav as the final suffix so FFmpeg can infer the output format.
            temp_out = out.with_name(f".{out.stem}.tmp.wav")
            cmd = [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{start_sec:.3f}",
                "-i",
                str(input_wav),
                "-t",
                f"{this_len:.3f}",
                "-c",
                "copy",
                str(temp_out),
            ]
            try:
                subprocess.run(cmd, check=True)
                if temp_out.exists() and temp_out.stat().st_size > 100:
                    os.replace(temp_out, out)
                else:
                    raise RuntimeError(f"Failed to extract chunk WAV: {temp_out}")
            except Exception:
                if temp_out.exists():
                    temp_out.unlink()
                raise

        entries.append((out, start_sec))

        # The current chunk already reaches the end of the source.
        if start_sec + chunk_sec >= duration:
            break

        start_sec += step_sec
        chunk_i += 1

    return entries


def _segment_center(seg: dict) -> float:
    return (float(seg.get("start", 0.0)) + float(seg.get("end", 0.0))) / 2.0


def _apply_overlap_ownership(
    chunk_segments: list[tuple[float, float, list[dict]]],
) -> list[dict]:
    """Keep a segment from the chunk that owns its centre time.

    At a 300s / 10s-overlap boundary, chunks share 290–300s.  The midpoint is
    295s: centres before it use the earlier chunk, and centres at/after it use
    the later chunk.  No text similarity is used.
    """
    ordered = sorted(chunk_segments, key=lambda item: item[0])
    owned: list[dict] = []
    for i, (start, end, segments) in enumerate(ordered):
        left_boundary = right_boundary = None
        if i > 0 and ordered[i - 1][1] > start:
            left_boundary = (ordered[i - 1][1] + start) / 2.0
        if i + 1 < len(ordered) and end > ordered[i + 1][0]:
            right_boundary = (end + ordered[i + 1][0]) / 2.0
        for seg in segments:
            centre = _segment_center(seg)
            if left_boundary is not None and centre < left_boundary:
                continue
            if right_boundary is not None and centre >= right_boundary:
                continue
            owned.append(seg)
    return sorted(owned, key=lambda seg: (float(seg["start"]), float(seg["end"])))


def _write_merged_outputs(segments: list[dict], out_srt: Path, out_json: Path) -> None:
    merged_segments = sorted(
        segments,
        key=lambda seg: (float(seg.get("start", 0.0)), float(seg.get("end", 0.0))),
    )
    merged_subs = pysrt.SubRipFile()
    for seg in merged_segments:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        merged_subs.append(
            pysrt.SubRipItem(
                index=0,
                start=_seconds_to_time(float(seg["start"])),
                end=_seconds_to_time(float(seg["end"])),
                text=text,
            )
        )
    merged_subs.clean_indexes()
    _save_srt_atomic(merged_subs, out_srt)
    out_json.write_text(
        json.dumps(
            {
                "text": " ".join(
                    str(seg.get("text", "")).strip()
                    for seg in merged_segments
                    if str(seg.get("text", "")).strip()
                ),
                "segments": merged_segments,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _filter_hallucinations(
    model: WhisperModel,
    input_wav: Path,
    out_srt: Path,
    out_json: Path,
    args: TranscriptionOptions,
    report_path: Path,
) -> int:
    """Detect hallucinated segments and re-transcribe their window WITHOUT the prompt.

    A flagged segment is replaced by whatever real speech the clean re-transcription
    finds there.  It is dropped only when the re-transcription finds nothing usable
    (i.e. it was invented over silence/music), so real speech is never just deleted.
    Returns the number of replaced/removed segments.
    """
    language = args.language
    if language not in SUPPORTED_LANGUAGES:
        return 0
    segments = _load_json_segments(out_json)
    if not segments:
        return 0
    prompt = getattr(args, "initial_prompt", "") or ""
    suspects = find_suspects(segments, language, prompt)
    if not suspects:
        return 0

    windows = group_windows(suspects)
    print(
        f"[환각 필터] 의심 구간 {len(suspects)}개 → 재전사 윈도우 {len(windows)}개",
        flush=True,
    )
    whisper_lang = None if language == "auto" else language
    pad = 3.0
    drop_idx: set[int] = set()
    new_segments: list[dict] = []
    lines = ["start\tend\treason\toriginal_text\taction\tnew_text"]

    with tempfile.TemporaryDirectory(prefix="halluc_") as tmp:
        for n, group in enumerate(windows, start=1):
            w_start = min(x.start for x in group)
            w_end = max(x.end for x in group)
            clip_start = max(0.0, w_start - pad)
            clip_path = Path(tmp) / f"win_{n:03d}.wav"
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-ss",
                        f"{clip_start:.3f}",
                        "-i",
                        str(input_wav),
                        "-t",
                        f"{w_end + pad - clip_start:.3f}",
                        "-ac",
                        "1",
                        "-ar",
                        "16000",
                        "-c:a",
                        "pcm_s16le",
                        str(clip_path),
                    ],
                    check=True,
                )
                segs, _ = _transcribe_with_alignment_fallback(
                    model,
                    clip_path,
                    label=f"hallucination-window-{n}",
                    language=whisper_lang,
                    task="transcribe",
                    beam_size=5,
                    temperature=TEMPERATURE,
                    repetition_penalty=1.08,
                    no_repeat_ngram_size=4,
                    compression_ratio_threshold=args.max_compression_ratio,
                    log_prob_threshold=-1.2,
                    no_speech_threshold=args.no_speech_threshold,
                    condition_on_previous_text=False,
                    initial_prompt=None,  # the prompt is what often causes the echo
                    word_timestamps=True,
                    vad_filter=True,
                    vad_parameters={
                        "threshold": args.vad_threshold,
                        "min_speech_duration_ms": args.vad_min_speech_ms,
                        "min_silence_duration_ms": 300,
                        "max_speech_duration_s": VAD_MAX_SPEECH_S,
                        "speech_pad_ms": 300,
                    },
                    hallucination_silence_threshold=None,
                )
                redo: list[dict] = []
                for d in segs:
                    d = dict(d)
                    d["start"] += clip_start
                    d["end"] += clip_start
                    for word in d.get("words", []):
                        word["start"] += clip_start
                        word["end"] += clip_start
                    mid = (d["start"] + d["end"]) / 2.0
                    # pad is recognition context only; keep what lies in the window
                    if not (w_start - 0.5 <= mid <= w_end + 0.5):
                        continue
                    if not d["text"].strip() or find_suspects([d], language, ""):
                        continue  # still hallucinated -> nothing real here
                    redo.append(d)
            except Exception as exc:  # keep the original on any failure
                print(
                    f"[환각 필터] 윈도우 {n} 재전사 실패, 원본 유지: {exc}", flush=True
                )
                for x in group:
                    lines.append(
                        f"{x.start:.2f}\t{x.end:.2f}\t{x.reason}\t{_report_text(x.text)}\tkept(error)\t"
                    )
                continue

            for x in group:
                drop_idx.add(x.index)
                lines.append(
                    f"{x.start:.2f}\t{x.end:.2f}\t{x.reason}\t{_report_text(x.text)}"
                    f"\t{'replaced' if redo else 'removed'}\t"
                    f"{_report_text(' '.join(r['text'] for r in redo))[:300]}"
                )
            new_segments.extend(redo)
            print(
                f"[환각 필터] {w_start:.1f}-{w_end:.1f}s: "
                f"{'재전사 ' + str(len(redo)) + '개로 교체' if redo else '실제 음성 없음 → 제거'}",
                flush=True,
            )

    if not drop_idx:
        report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 0
    kept = [seg for i, seg in enumerate(segments) if i not in drop_idx]
    _write_merged_outputs(kept + new_segments, out_srt, out_json)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(drop_idx)


def _vad_speech_without_srt(
    input_wav: Path, srt_path: Path, args: TranscriptionOptions
) -> list[tuple[float, float]]:
    """
    Silero VAD가 speech로 판단했지만 SRT가 충분히 덮지 못한 구간을 찾는다.

    SRT와 조금이라도 겹친다고 전체 speech 구간을 제외하지 않고,
    실제로 SRT가 덮지 못한 부분이 0.8초 이상일 때만 Rescue 후보로 만든다.
    """
    MIN_UNCOVERED_SPEECH_S = 0.8

    audio = decode_audio(str(input_wav), sampling_rate=16000)
    speech_pad = 200 if args.language == "ko" else 400
    vad_options = VadOptions(
        threshold=args.vad_threshold,
        min_speech_duration_ms=args.vad_min_speech_ms,
        min_silence_duration_ms=args.vad_min_silence_ms,
        max_speech_duration_s=VAD_MAX_SPEECH_S,
        speech_pad_ms=speech_pad,
    )
    speech = get_speech_timestamps(audio, vad_options, sampling_rate=16000)
    captions = [
        (sub.start.ordinal / 1000.0, sub.end.ordinal / 1000.0)
        for sub in pysrt.open(str(srt_path), encoding="utf-8")
        if sub.text.strip()
    ]

    uncovered: list[tuple[float, float]] = []
    for region in speech:
        speech_start = region["start"] / 16000.0
        speech_end = region["end"] / 16000.0

        # 현재 VAD speech 구간과 실제로 겹치는 SRT 구간만 수집
        overlaps = []
        for cap_start, cap_end in captions:
            start = max(speech_start, cap_start)
            end = min(speech_end, cap_end)
            if end > start:
                overlaps.append((start, end))

        overlaps.sort()

        # SRT가 하나도 없으면 전체 speech 구간이 후보
        if not overlaps:
            if speech_end - speech_start >= MIN_UNCOVERED_SPEECH_S:
                uncovered.append((speech_start, speech_end))
            continue

        # 겹치는 SRT들을 합치면서 실제 미커버 구간 계산
        merged = []
        for start, end in overlaps:
            if not merged or start > merged[-1][1]:
                merged.append([start, end])
            else:
                merged[-1][1] = max(merged[-1][1], end)

        cursor = speech_start
        for covered_start, covered_end in merged:
            gap = covered_start - cursor
            if gap >= MIN_UNCOVERED_SPEECH_S:
                uncovered.append((cursor, covered_start))
            cursor = max(cursor, covered_end)

        # 마지막 SRT 이후에 남은 speech
        if speech_end - cursor >= MIN_UNCOVERED_SPEECH_S:
            uncovered.append((cursor, speech_end))

    return uncovered


def _rescue_uncovered_vad_speech(
    model: WhisperModel,
    input_wav: Path,
    srt_path: Path,
    args: TranscriptionOptions,
    rescue_dir: Path,
    report_path: Path,
) -> list[dict]:
    """Retry only VAD speech regions that have no SRT coverage, with VAD off."""
    candidates = _vad_speech_without_srt(input_wav, srt_path, args)
    rescue_dir.mkdir(parents=True, exist_ok=True)
    report_lines = ["speech_start\tspeech_end\tclip_start\tclip_end\trescued_segments"]
    rescued: list[dict] = []

    for index, (speech_start, speech_end) in enumerate(candidates, start=1):
        clip_start = max(0.0, speech_start - args.vad_srt_rescue_padding_sec)
        clip_end = speech_end + args.vad_srt_rescue_padding_sec
        clip_path = rescue_dir / f"rescue_{index:03d}_{speech_start:.3f}s.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{clip_start:.3f}",
                "-i",
                str(input_wav),
                "-t",
                f"{clip_end - clip_start:.3f}",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(clip_path),
            ],
            check=True,
        )
        print(
            f"[VAD/SRT rescue] {index}/{len(candidates)}: "
            f"speech {speech_start:.2f}-{speech_end:.2f}s (VAD OFF)",
            flush=True,
        )
        whisper_lang = None if args.language == "auto" else args.language
        segments, _ = _transcribe_with_alignment_fallback(
            model,
            clip_path,
            label=f"vad-rescue-{index}",
            language=whisper_lang,
            task="transcribe",
            beam_size=5,
            temperature=TEMPERATURE,
            repetition_penalty=1.08,
            no_repeat_ngram_size=4,
            compression_ratio_threshold=args.max_compression_ratio,
            log_prob_threshold=-1.2,
            no_speech_threshold=0.85,
            condition_on_previous_text=False,
            initial_prompt=args.initial_prompt,
            word_timestamps=True,
            vad_filter=False,
            hallucination_silence_threshold=None,
        )
        selected_words: list[dict] = []
        fallback_segments: list[dict] = []
        template: dict | None = None
        for data in segments:
            data = dict(data)
            data["start"] += clip_start
            data["end"] += clip_start
            for word in data.get("words", []):
                word["start"] += clip_start
                word["end"] += clip_start
            if template is None:
                template = data
            if data.get("words"):
                # The ±2s context is only for recognition.  Keep only words that
                # actually fall inside the uncovered VAD speech interval.
                selected_words.extend(
                    word
                    for word in data.get("words", [])
                    if speech_start
                    <= (float(word["start"]) + float(word["end"])) / 2.0
                    <= speech_end
                )
            else:
                mid = (float(data["start"]) + float(data["end"])) / 2.0
                if speech_start <= mid <= speech_end and str(data.get("text", "")).strip():
                    fallback_segments.append(data)

        if selected_words and template is not None:
            selected_words.sort(
                key=lambda word: (float(word["start"]), float(word["end"]))
            )
            rescue_segment = dict(template)
            rescue_segment["words"] = selected_words
            rescue_segment["start"] = max(
                float(selected_words[0]["start"]),
                speech_start,
            )
            rescue_segment["end"] = min(
                float(selected_words[-1]["end"]),
                speech_end,
            )
            rescue_segment["text"] = "".join(
                str(word.get("word", "")) for word in selected_words
            ).strip()
            if rescue_segment["text"]:
                rescued.append(rescue_segment)
                count = 1
            else:
                count = 0
        elif fallback_segments:
            for seg in fallback_segments:
                seg["start"] = max(float(seg["start"]), speech_start)
                seg["end"] = min(float(seg["end"]), speech_end)
                rescued.append(seg)
            count = len(fallback_segments)
        else:
            count = 0
        report_lines.append(
            f"{speech_start:.3f}\t{speech_end:.3f}\t{clip_start:.3f}\t{clip_end:.3f}\t{count}"
        )

    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    return rescued


def _looks_like_short_vocalization(text: str) -> bool:
    """짧은 신음/감탄성 발성인지 보수적으로 판단한다.

    이런 자막은 Rescue 중복 제거 대상에서 제외한다.
    """
    norm = _norm_for_dup(text).replace(" ", "")
    if not norm:
        return False

    # 1~2글자는 무조건 보존
    if len(norm) <= 2:
        return True

    vocal_chars = set(
        "あいうえおんはふひへほぁぃぅぇぉっーアイウエオンハフヒヘホァィゥェォッー"
    )
    return len(norm) <= 6 and all(ch in vocal_chars for ch in norm)


def _filter_rescue_duplicates(
    base_segments: list[dict],
    rescued_segments: list[dict],
) -> list[dict]:
    """Remove only Rescue captions that clearly duplicate an existing caption.

    Short vocalizations and interjections are always preserved.
    """
    kept: list[dict] = []
    removed = 0

    for rescue in rescued_segments:
        rescue_text = str(rescue.get("text", "")).strip()
        rescue_norm = _norm_for_dup(rescue_text).replace(" ", "")
        if not rescue_norm:
            continue

        if len(rescue_norm) < 3 or _looks_like_short_vocalization(rescue_text):
            kept.append(rescue)
            continue

        rescue_start = float(rescue.get("start", 0.0))
        rescue_end = float(rescue.get("end", rescue_start))
        rescue_duration = max(0.001, rescue_end - rescue_start)
        duplicate = False

        for base in base_segments:
            base_start = float(base.get("start", 0.0))
            base_end = float(base.get("end", base_start))
            overlap = max(
                0.0, min(rescue_end, base_end) - max(rescue_start, base_start)
            )

            # Rescue 자막의 60% 이상이 기존 자막과 겹칠 때만 검사
            if overlap / rescue_duration < 0.60:
                continue

            base_norm = _norm_for_dup(str(base.get("text", ""))).replace(" ", "")
            if not base_norm:
                continue

            if (
                rescue_norm in base_norm
                or SequenceMatcher(None, rescue_norm, base_norm).ratio() >= 0.88
            ):
                duplicate = True
                break

        if duplicate:
            removed += 1
        else:
            kept.append(rescue)

    if removed:
        print(f"[VAD/SRT rescue] 명백한 중복 Rescue {removed}개 제거", flush=True)
    return kept


def _merge_chunk_outputs(
    chunk_entries: list[tuple[Path, float]],
    out_srt: Path,
    out_json: Path,
) -> list[dict]:
    chunk_segments: list[tuple[float, float, list[dict]]] = []

    for wav, offset in chunk_entries:
        json_path = wav.parent / f"{wav.stem}.json"
        srt_path = wav.parent / f"{wav.stem}.srt"
        segments_for_chunk: list[dict] = []

        if json_path.exists() and json_path.stat().st_size > 0:
            try:
                data = json.loads(json_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}

            for seg in data.get("segments", []) if isinstance(data, dict) else []:
                if not isinstance(seg, dict):
                    continue
                shifted = dict(seg)
                shifted["start"] = float(shifted.get("start", 0.0)) + offset
                shifted["end"] = float(shifted.get("end", 0.0)) + offset

                words = shifted.get("words", [])
                if isinstance(words, list):
                    shifted_words = []
                    for word in words:
                        if not isinstance(word, dict):
                            continue
                        shifted_word = dict(word)
                        if "start" in shifted_word:
                            shifted_word["start"] = (
                                float(shifted_word["start"]) + offset
                            )
                        if "end" in shifted_word:
                            shifted_word["end"] = float(shifted_word["end"]) + offset
                        shifted_words.append(shifted_word)
                    shifted["words"] = shifted_words

                segments_for_chunk.append(shifted)

        # Compatibility fallback if only an SRT exists.
        elif srt_path.exists() and srt_path.stat().st_size > 0:
            for sub in pysrt.open(str(srt_path), encoding="utf-8"):
                segments_for_chunk.append(
                    {
                        "start": sub.start.ordinal / 1000.0 + offset,
                        "end": sub.end.ordinal / 1000.0 + offset,
                        "text": sub.text,
                        "words": [],
                        "avg_logprob": 0.0,
                        "no_speech_prob": 0.0,
                        "compression_ratio": 0.0,
                    }
                )

        chunk_duration = _probe_duration(wav)
        chunk_segments.append((offset, offset + chunk_duration, segments_for_chunk))

    merged_segments = _apply_overlap_ownership(chunk_segments)
    _write_merged_outputs(merged_segments, out_srt, out_json)
    return merged_segments


def _transcribe_chunk(
    model: WhisperModel,
    chunk_wav: Path,
    offset_sec: float,
    args: TranscriptionOptions,
) -> list[tuple[Path, float]]:
    """Transcribe one validated-size chunk without changing its parameters."""
    receipt = args.chunk_cache / (file_hash(chunk_wav) + ".json")
    if receipt.exists():
        saved = json.loads(receipt.read_text())
        payload = saved["payload"]
        if digest(payload) != saved["sha256"]:
            raise ValueError(f"전사 조각 해시 불일치: {receipt}")
        _write_transcription_files(
            chunk_wav, chunk_wav.parent, payload["segments"], "all"
        )
        for lang, seconds in payload["language_seconds"].items():
            args.detected_languages[lang] = (
                args.detected_languages.get(lang, 0) + seconds
            )
        print(f"[STT] 검증한 조각 재사용: {chunk_wav.name}", flush=True)
        return [(chunk_wav, offset_sec)]
    before = args.detected_languages.copy()

    _run_whisper(
        model,
        chunk_wav,
        chunk_wav.parent,
        args,
        output_format="all",
        vad_filter=True,
    )
    segments = json.loads(chunk_wav.with_suffix(".json").read_text())["segments"]
    payload = {
        "segments": segments,
        "language_seconds": {
            lang: seconds - before.get(lang, 0)
            for lang, seconds in args.detected_languages.items()
            if seconds != before.get(lang, 0)
        },
    }
    write_json(receipt, {"payload": payload, "sha256": digest(payload)})
    return [(chunk_wav, offset_sec)]


def _is_soft_split_boundary(
    word_text: str,
    cur_word_end: float,
    next_word: dict | None,
    language: str = "ja",
) -> bool:
    """Check if the current word boundary is a natural linguistic cut point."""
    # 1. Punctuation at end of current word
    if re.search(r"[。！？!?\.\n]$", word_text):
        return True

    # 2. Comma or pause punctuation
    if re.search(r"[,、]$", word_text):
        return True

    # 3. Next word starts with whitespace (Korean word boundary / 어절 경계)
    if next_word is not None:
        next_text = str(next_word.get("text", next_word.get("word", "")))
        next_start = float(next_word.get("start", 0.0))
        gap = next_start - cur_word_end
        if next_text.startswith(" ") or next_text.startswith("\n"):
            # Korean sentence ending morphemes
            if language == "ko":
                if re.search(
                    r"(?:습니다|해요|이다|이죠|네요|거든요|까요|니까|겠죠|세요|합시다|합니다|됩니다|옵니다|갔다|왔다|했다|한다|본다|사고|팔고|치고|있고|먹고|보고|주고|되며|하며|이고|이라|으로|에서|한테|에게|까지|부터|마저|조차)$",
                    word_text.strip(),
                ):
                    return True
            return True

        # Silence gap between words (> 250ms)
        if gap >= 0.25:
            return True

    return False


def _split_words_to_subs(
    sub: pysrt.SubRipItem,
    words: list[dict],
    target_sec: float,
    max_word_gap_sec: float,
    max_sec: float = MAX_SEGMENT_S,
    language: str = "ja",
) -> list[pysrt.SubRipItem]:
    cleaned_words = []
    for word in words:
        text = str(word.get("word", word.get("text", "")))
        if not text.strip():
            continue
        try:
            start = float(word.get("start"))
            end = float(word.get("end"))
        except (TypeError, ValueError):
            continue
        if end < start:
            continue
        try:
            prob = float(word.get("probability", 1.0))
        except (TypeError, ValueError):
            prob = 1.0
        cleaned_words.append({"start": start, "end": end, "text": text, "prob": prob})

    if len(cleaned_words) < 2:
        return [sub]

    groups = []
    cur_group = [cleaned_words[0]]
    for word in cleaned_words[1:]:
        gap = word["start"] - cur_group[-1]["end"]
        if gap > max_word_gap_sec:
            groups.append(cur_group)
            cur_group = []
        cur_group.append(word)
    groups.append(cur_group)

    # Whisper sometimes leaves one or two leading characters at the start of a
    # long hallucinated span and puts the rest of the phrase near the real
    # speech. Keep the text, but attach it to the next timed group.
    merged_groups = []
    pending_prefix = ""
    for idx, group in enumerate(groups):
        if pending_prefix:
            group = [dict(group[0], text=pending_prefix + group[0]["text"])] + group[1:]
            pending_prefix = ""
        has_next = idx < len(groups) - 1
        text = "".join(w["text"] for w in group)
        if (
            has_next
            and len(text) > 3
            and len(group) > 1
            and len(group[-1]["text"]) == 1
        ):
            pending_prefix += group[-1]["text"]
            group = group[:-1]
        text = "".join(w["text"] for w in group)
        duration = group[-1]["end"] - group[0]["start"]
        if has_next and len(text) <= 2 and duration <= 1.5:
            pending_prefix += text
            continue
        merged_groups.append(group)
    if pending_prefix:
        if merged_groups:
            last = merged_groups[-1]
            last[-1] = dict(last[-1], text=last[-1]["text"] + pending_prefix)
        else:
            return [sub]

    chunks = []
    for group in merged_groups:
        cur_words = []
        cur_start = group[0]["start"]
        for idx, word in enumerate(group):
            start = word["start"]
            end = word["end"]
            text = word["text"]
            next_w = group[idx + 1] if idx + 1 < len(group) else None

            cur_words.append(word)
            dur = end - cur_start

            # Soft-Limit: Wait for a natural boundary between target_sec and max_sec
            if dur >= target_sec:
                is_boundary = _is_soft_split_boundary(
                    text, end, next_w, language=language
                )
                reached_max = dur >= max_sec
                ends_punct = bool(re.search(r"[。！？!?\.]$", text))

                if ends_punct or (
                    is_boundary
                    and (next_w is None or str(next_w.get("text", "")).startswith(" "))
                ):
                    c_text = "".join(str(w["text"]) for w in cur_words).strip()
                    if c_text:
                        chunks.append((cur_start, end, c_text))
                    cur_words = []
                    if next_w is not None:
                        cur_start = float(next_w["start"])
                elif reached_max:
                    c_text = "".join(str(w["text"]) for w in cur_words).strip()
                    if c_text:
                        chunks.append((cur_start, end, c_text))
                    cur_words = []
                    if next_w is not None:
                        cur_start = float(next_w["start"])

        if cur_words:
            c_text = "".join(str(w["text"]) for w in cur_words).strip()
            if c_text:
                chunks.append((cur_start, float(cur_words[-1]["end"]), c_text))

    split_subs = []
    for start, end, text in chunks:
        item = pysrt.SubRipItem(
            index=0,
            start=_sub_time(start),
            end=_sub_time(end),
            text=text.strip(),
        )
        if item.text:
            split_subs.append(item)
    return split_subs or [sub]


def _split_long_segments(
    subs: pysrt.SubRipFile,
    segments: list[dict],
    max_seg_sec: float,
    split_seg_sec: float,
    split_max_word_gap_sec: float,
    skip_indexes: set[int],
    language: str = "ja",
) -> tuple[pysrt.SubRipFile, list[str]]:
    out = pysrt.SubRipFile()
    report = []
    for i, sub in enumerate(subs):
        if i in skip_indexes:
            continue
        dur_s = (sub.end.ordinal - sub.start.ordinal) / 1000.0
        seg = segments[i] if i < len(segments) else {}
        words = seg.get("words", []) if isinstance(seg, dict) else []
        if dur_s > max_seg_sec and isinstance(words, list):
            split_subs = _split_words_to_subs(
                sub,
                words,
                split_seg_sec,
                split_max_word_gap_sec,
                max_sec=max_seg_sec,
                language=language,
            )
            changed_timing = len(split_subs) == 1 and (
                split_subs[0].start.ordinal != sub.start.ordinal
                or split_subs[0].end.ordinal != sub.end.ordinal
            )
            if len(split_subs) > 1 or changed_timing:
                report.append(
                    f"{sub.index}\t{sub.start}\t{sub.end}\t{dur_s:.3f}"
                    f"\tsplit_long_segment: parts={len(split_subs)}, target={split_seg_sec:.3f}s"
                    f"\t{_report_text(sub.text)}"
                )
                out.extend(split_subs)
                continue
        out.append(sub)
    out.clean_indexes()
    return out, report


def _ensure_min_subtitle_duration(
    subs: pysrt.SubRipFile,
    min_duration_sec: float = 0.4,
) -> None:
    """0초 또는 지나치게 짧은 자막의 표시시간을 확보한다.

    다음/이전 자막을 침범하지 않는 범위에서 최대 0.4초까지 늘린다.
    """
    min_ms = int(round(min_duration_sec * 1000))
    for i, sub in enumerate(subs):
        start_ms = sub.start.ordinal
        end_ms = sub.end.ordinal
        if end_ms - start_ms >= min_ms:
            continue

        # 먼저 뒤쪽으로 늘린다.
        target_end = start_ms + min_ms
        if i + 1 < len(subs):
            next_start = subs[i + 1].start.ordinal
            target_end = min(target_end, max(start_ms, next_start - 1))
        if target_end > end_ms:
            sub.end = pysrt.SubRipTime.from_ordinal(target_end)

        # 그래도 0.4초가 안 되면 앞쪽도 조금 늘린다.
        current_duration = sub.end.ordinal - sub.start.ordinal
        if current_duration < min_ms:
            desired_start = sub.end.ordinal - min_ms
            if i > 0:
                prev_end = subs[i - 1].end.ordinal
                desired_start = max(desired_start, prev_end + 1)
            else:
                desired_start = max(0, desired_start)
            if desired_start < sub.start.ordinal:
                sub.start = pysrt.SubRipTime.from_ordinal(desired_start)


def clean_srt(
    srt_path: Path,
    json_path: Path | None,
    report_path: Path,
    max_seg_sec: float,
    split_seg_sec: float,
    split_max_word_gap_sec: float,
    min_ja_chars: int,
    dedup: bool,
    drop_long_segments: bool,
    split_long_segments: bool,
    confidence_filter: bool,
    max_no_speech_prob: float,
    min_avg_logprob: float,
    max_compression_ratio: float,
    language: str = "ja",
) -> None:
    subs = pysrt.open(str(srt_path), encoding="utf-8")
    segments = _load_json_segments(json_path)
    drops_by_json = set()
    json_drop_reasons: dict[int, str] = {}
    if confidence_filter and segments:
        try:
            for idx, seg in enumerate(segments):
                no_speech_prob = float(seg.get("no_speech_prob", 0.0))
                avg_logprob = float(seg.get("avg_logprob", 0.0))
                comp_ratio = float(seg.get("compression_ratio", 0.0))
                if (
                    no_speech_prob > max_no_speech_prob
                    and avg_logprob < min_avg_logprob
                ) or comp_ratio > max_compression_ratio:
                    drops_by_json.add(idx)
                    json_drop_reasons[idx] = (
                        "confidence"
                        f": no_speech_prob={no_speech_prob:.3f},"
                        f" avg_logprob={avg_logprob:.3f},"
                        f" compression_ratio={comp_ratio:.3f}"
                    )
        except Exception:
            # If JSON is malformed or unexpected, skip confidence filtering.
            drops_by_json = set()
            json_drop_reasons = {}

    report_lines = ["index\tstart\tend\tduration_sec\treason\ttext"]
    for i, reason in json_drop_reasons.items():
        if i >= len(subs):
            continue
        sub = subs[i]
        dur_s = (sub.end.ordinal - sub.start.ordinal) / 1000.0
        report_lines.append(
            f"{sub.index}\t{sub.start}\t{sub.end}\t{dur_s:.3f}\t{reason}\t{_report_text(sub.text)}"
        )

    split_report = []
    if split_long_segments and not drop_long_segments and segments:
        subs, split_report = _split_long_segments(
            subs,
            segments,
            max_seg_sec,
            split_seg_sec,
            split_max_word_gap_sec,
            drops_by_json,
            language=language,
        )
    elif drops_by_json:
        subs[:] = [sub for i, sub in enumerate(subs) if i not in drops_by_json]
        subs.clean_indexes()

    drop_reasons: dict[int, str] = {}

    for i in range(len(subs)):
        sub = subs[i]
        dur_s = (sub.end.ordinal - sub.start.ordinal) / 1000.0
        if drop_long_segments and dur_s > max_seg_sec:
            drop_reasons[i] = (
                f"long_segment: duration={dur_s:.3f}s > {max_seg_sec:.3f}s"
            )
            continue
        if (
            not _has_min_chars(sub.text, min_ja_chars, language=language)
            and dur_s >= 2.0
        ):
            drop_reasons[i] = (
                f"few_chars: min_chars={min_ja_chars}, lang={language}, duration={dur_s:.3f}s"
            )

    if dedup:
        for i in range(1, len(subs)):
            if i in drop_reasons or (i - 1) in drop_reasons:
                continue
            prev = _norm_for_dup(subs[i - 1].text, language=language)
            cur = _norm_for_dup(subs[i].text, language=language)
            if prev and cur and len(prev) >= 6 and len(cur) >= 6:
                if SequenceMatcher(None, prev, cur).ratio() >= DUP_SIM_THRESHOLD:
                    drop_reasons[i] = "dedup: similar_to_previous"

        # Remove long runs of identical text (even short) after the first
        run_text = ""
        run_len = 0
        for i in range(len(subs)):
            cur = (
                ""
                if i in drop_reasons
                else _norm_for_dup(subs[i].text, language=language)
            )
            if cur and cur == run_text:
                run_len += 1
            else:
                run_text = cur
                run_len = 1 if cur else 0
            if run_len >= MAX_REPEAT_RUN:
                drop_reasons[i] = f"dedup: repeated_run_len={run_len}"

    report_lines.extend(split_report)
    for i, sub in enumerate(subs):
        if i not in drop_reasons:
            continue
        dur_s = (sub.end.ordinal - sub.start.ordinal) / 1000.0
        text = _report_text(sub.text)
        report_lines.append(
            f"{sub.index}\t{sub.start}\t{sub.end}\t{dur_s:.3f}\t{drop_reasons[i]}\t{text}"
        )
        sub.text = ""

    subs[:] = [s for s in subs if s.text.strip()]
    subs.clean_indexes()

    # 짧은 신음/감탄사도 영상에서 읽을 수 있도록 최소 표시시간을 확보한다.
    _ensure_min_subtitle_duration(subs, min_duration_sec=0.4)

    _save_srt_atomic(subs, srt_path)
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")


def transcribe_media_file(
    model: WhisperModel,
    input_path: Path,
    output_dir: Path,
    args: TranscriptionOptions,
) -> Path:
    """Transcribe a single media file using an already loaded WhisperModel instance."""
    input_path = Path(input_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    if args.stt_chunk_sec > 0 and args.stt_overlap_sec >= args.stt_chunk_sec:
        raise ValueError("--stt-overlap-sec must be smaller than --stt-chunk-sec")

    base = input_path.stem
    out_base = preset_stem(base, args.audio_preset)
    input_wav = wav_path_for(output_dir, base, args.audio_preset)

    extract_wav(input_path, input_wav, args.audio_preset, force=args.force_audio)

    out_srt = output_dir / f"{out_base}.16k.srt"
    out_json = output_dir / f"{out_base}.16k.json"
    raw_srt = output_dir / f"{out_base}.16k.raw.srt"
    clean_report = output_dir / f"{out_base}.16k.clean_report.tsv"
    quality_report = output_dir / f"{out_base}.16k.stt_quality_report.tsv"
    vad_srt_rescue_report = output_dir / f"{out_base}.16k.vad_srt_rescue_report.tsv"

    if args.stt_chunk_sec and args.stt_chunk_sec > 0:
        chunk_tag = (
            str(int(args.stt_chunk_sec))
            if args.stt_chunk_sec.is_integer()
            else f"{args.stt_chunk_sec:g}"
        )
        overlap_tag = (
            str(int(args.stt_overlap_sec))
            if args.stt_overlap_sec.is_integer()
            else f"{args.stt_overlap_sec:g}"
        )
        chunks_dir = output_dir / f"{out_base}.16k.chunks_{chunk_tag}s_ov{overlap_tag}s"

        split_entries = _split_wav(
            input_wav,
            chunks_dir,
            args.stt_chunk_sec,
            force=args.force_audio,
            overlap_sec=args.stt_overlap_sec,
        )
        if not split_entries:
            raise RuntimeError(f"no STT chunks generated for {input_wav}")

        chunk_entries: list[tuple[Path, float]] = []
        total = len(split_entries)

        for chunk_i, (chunk_wav, offset_sec) in enumerate(split_entries):
            print(
                f"[STT 진행률] {(chunk_i + 1) / total * 100:.1f}% "
                f"({chunk_i + 1}/{total}, start={offset_sec:.1f}s)",
                flush=True,
            )
            chunk_entries.extend(
                _transcribe_chunk(
                    model,
                    chunk_wav,
                    offset_sec,
                    args,
                )
            )

        _merge_chunk_outputs(chunk_entries, out_srt, out_json)

    else:
        _run_whisper(
            model,
            input_wav,
            output_dir,
            args,
            output_format="all",
            vad_filter=True,
        )
        generated_srt = output_dir / f"{input_wav.stem}.srt"
        generated_json = output_dir / f"{input_wav.stem}.json"

        # Preserve the naming convention used by the rest of this project.
        if generated_srt != out_srt and generated_srt.exists():
            out_srt.write_text(
                generated_srt.read_text(encoding="utf-8"), encoding="utf-8"
            )
        if generated_json != out_json and generated_json.exists():
            out_json.write_text(
                generated_json.read_text(encoding="utf-8"), encoding="utf-8"
            )

        if not out_srt.exists() or out_srt.stat().st_size == 0:
            raise RuntimeError(f"STT failed to create SRT: {out_srt}")

    if args.language == "auto" and args.detected_languages:
        args.language = max(args.detected_languages, key=args.detected_languages.get)
    # Preserve the first-pass speech and words before any rescue or correction.
    shutil.copyfile(out_srt, output_dir / "first-pass.srt")
    shutil.copyfile(out_json, output_dir / "first-pass.json")
    if args.vad_srt_rescue:
        rescued_segments = _rescue_uncovered_vad_speech(
            model,
            input_wav,
            out_srt,
            args,
            output_dir / f"{out_base}.16k.vad_srt_rescue",
            vad_srt_rescue_report,
        )
        if rescued_segments:
            base_segments = _load_json_segments(out_json)
            rescued_segments = _filter_rescue_duplicates(
                base_segments,
                rescued_segments,
            )

        if rescued_segments:
            _write_merged_outputs(
                base_segments + rescued_segments,
                out_srt,
                out_json,
            )

    if args.hallucination_filter:
        _filter_hallucinations(
            model,
            input_wav,
            out_srt,
            out_json,
            args,
            output_dir / f"{out_base}.16k.hallucination_report.tsv",
        )

    raw_srt.write_text(out_srt.read_text(encoding="utf-8"), encoding="utf-8")

    if (args.split_long_segments or args.confidence_filter) and (
        not out_json.exists() or out_json.stat().st_size == 0
    ):
        _run_whisper(
            model,
            input_wav,
            output_dir,
            args,
            output_format="json",
            vad_filter=True,
        )
        generated_json = output_dir / f"{input_wav.stem}.json"
        if generated_json != out_json and generated_json.exists():
            out_json.write_text(
                generated_json.read_text(encoding="utf-8"), encoding="utf-8"
            )

    clean_srt(
        out_srt,
        out_json,
        clean_report,
        args.max_seg_sec,
        args.split_seg_sec,
        args.split_max_word_gap_sec,
        args.min_ja_chars,
        args.dedup,
        args.drop_long_segments,
        args.split_long_segments,
        args.confidence_filter,
        args.max_no_speech_prob,
        args.min_avg_logprob,
        args.max_compression_ratio,
        language=args.language,
    )

    if args.stt_quality_audit:
        audit_srt_file(
            out_srt,
            quality_report,
            language=args.language,
        )

    return out_srt
