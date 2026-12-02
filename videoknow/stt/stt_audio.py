import os
import subprocess
from pathlib import Path

AUDIO_PRESETS = {
    "clean": "aresample=16000,loudnorm=I=-18:TP=-2:LRA=11",
    "boost": ("aresample=16000,dynaudnorm=f=150:g=15,volume=12dB,alimiter=limit=0.95"),
    "voice": (
        "highpass=f=80,"
        "lowpass=f=8000,"
        "afftdn=nf=-25,"
        "dynaudnorm=f=150:g=15,"
        "acompressor=threshold=-24dB:ratio=3:attack=5:release=80,"
        "volume=11dB,"
        "alimiter=limit=0.95"
    ),
    "strong": (
        "highpass=f=120,"
        "lowpass=f=6500,"
        "afftdn=nf=-30,"
        "dynaudnorm=f=120:g=20,"
        "acompressor=threshold=-30dB:ratio=4:attack=3:release=120,"
        "volume=16dB,"
        "alimiter=limit=0.92"
    ),
}


def video_audio_filters(preset: str | None) -> list[str]:
    """Keep the input timeline, including leading silence and timestamp gaps."""
    filters = ["aresample=async=1:first_pts=0"]
    if preset is not None:
        filters.append(AUDIO_PRESETS[preset])
    return filters


def preset_stem(base: str, preset: str) -> str:
    return base if preset == "clean" else f"{base}.{preset}"


def wav_path_for(output_dir: Path, base: str, preset: str) -> Path:
    return output_dir / f"{preset_stem(base, preset)}.16k.wav"


def extract_wav(
    input_path: Path, wav_path: Path, preset: str, force: bool = False
) -> None:
    if not force and wav_path.exists() and wav_path.stat().st_size > 100:
        return
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    # Keep .wav as the final suffix so FFmpeg can infer the output format.
    temp_wav = wav_path.with_name(f".{wav_path.stem}.tmp.wav")
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-sn",
        "-dn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        "-af",
        ",".join(video_audio_filters(preset)),
        str(temp_wav),
    ]
    try:
        subprocess.run(cmd, check=True)
        if temp_wav.exists() and temp_wav.stat().st_size > 100:
            os.replace(temp_wav, wav_path)
        else:
            raise RuntimeError(f"FFmpeg produced invalid WAV: {temp_wav}")
    except Exception:
        if temp_wav.exists():
            temp_wav.unlink()
        raise
