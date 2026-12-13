"""Speak a script in cloned voices with Qwen3-TTS on the GPU and write one WAV file.

Runs in a child process of the application (MLX on Apple Silicon, PyTorch on Linux):
    python tts_worker.py < job.json
job.json: {"out": "/path/file.wav", "language": "Korean",
           "voices": {"anchor_m": {"audio": "/path/anchor_m.flac", "text": "what the reference recording says"}},
           "lines": [{"voice": "anchor_m", "text": "..."}]}
Each voice is cloned from its reference recording (in-context, so the clone keeps the recording's accent and pace).
Prints "progress <done> <total>" lines as it goes and "ok <seconds>" at the end.
"""

import json
import os
from pathlib import Path
import re
import sys

MODEL = "Qwen/Qwen3-TTS-12Hz-0.6B-Base"
FRAMES_PER_SECOND = 12.5
PAUSE = 0.35  # seconds of silence between turns
BREATH = 0.15  # between parts of one long turn
FADE = 0.02  # seconds faded out at the end of each part, so a part never stops with a click
LONGEST = 220  # characters spoken at once; longer turns are split at sentence ends
# Sampling as in the voice tests. Below about 0.5 the model tends to run on past the end of the text.
TEMPERATURE = 0.9


def pieces(text):
    """A turn as parts short enough to speak at once, cut at sentence ends where it can be."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= LONGEST:
        return [text] if text else []
    parts, current = [], ""
    for sentence in re.split(r"(?<=[.!?。！？])\s+", text):
        while len(sentence) > LONGEST:  # one very long sentence: cut at the last comma or space in reach
            cut = max(sentence.rfind(",", 0, LONGEST), sentence.rfind(" ", 0, LONGEST))
            cut = cut + 1 if cut > LONGEST // 2 else LONGEST
            if current:
                parts.append(current)
                current = ""
            parts.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if current and len(current) + 1 + len(sentence) > LONGEST:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def most_frames(text):
    """A cap on generated frames: well over a slow reading of the text (12.5 frames a second, about 3.5 characters
    a second in Korean or Chinese). A generation that reaches it has lost its way (the model can keep going long
    after the text ends) and is tried again."""
    return int(100 + 5 * len(text))


def torch_speaker(job):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import torch
    from huggingface_hub import snapshot_download
    from qwen_tts import Qwen3TTSModel

    # A repo ID can make the tokenizer query the hub even with cached weights.
    try:
        model_dir = snapshot_download(MODEL, local_files_only=True)
    except FileNotFoundError as exc:
        raise RuntimeError("로컬 음성 모델이 없습니다. 기본 설치를 다시 실행하세요.") from exc
    # Half precision overflows on this model (NaN probabilities); bf16 keeps float32's range.
    dtype = torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else torch.float32
    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    model = Qwen3TTSModel.from_pretrained(model_dir, device_map=device, dtype=dtype, attn_implementation="sdpa")
    prompts = {
        name: model.create_voice_clone_prompt(ref_audio=voice["audio"], ref_text=voice["text"])
        for name, voice in job["voices"].items()
    }

    def speak(voice, text, cap, seed):
        torch.manual_seed(seed)
        wavs, rate = model.generate_voice_clone(text=[text], language=[job["language"]], voice_clone_prompt=prompts[voice],
                                                max_new_tokens=cap, temperature=TEMPERATURE, subtalker_temperature=TEMPERATURE)
        return wavs[0], rate

    return speak


def mlx_speaker(job):
    # Only the installer downloads weights. Never contact the hub during synthesis.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    import mlx.core as mx
    import numpy as np
    from mlx_audio.tts.utils import load_model

    path = Path(__file__).resolve().parents[1] / "data/assets/tts/qwen3-0.6b-mlx"
    if not mx.metal.is_available() or mx.default_device() != mx.gpu:
        raise RuntimeError("MLX Metal GPU를 사용할 수 없습니다.")
    model = load_model(str(path))
    if not model.speech_tokenizer.has_encoder or model.speaker_encoder is None:
        raise RuntimeError("Qwen3-TTS 음성 복제 모델이 불완전합니다.")
    print(f"MLX {mx.default_device()}", flush=True)

    def speak(voice, text, cap, seed):
        ref = job["voices"][voice]
        mx.random.seed(seed)
        results = model.generate(text=text, lang_code=job["language"].lower(), ref_audio=ref["audio"],
                                 ref_text=ref["text"], temperature=TEMPERATURE, max_tokens=cap)
        samples = [np.asarray(part.audio, dtype=np.float32).reshape(-1) for part in results]
        return np.concatenate(samples), model.sample_rate

    return speak


def main():
    import numpy as np
    import soundfile as sf

    if sys.argv[1:] == ["--install-torch"]:
        from huggingface_hub import snapshot_download

        snapshot_download(MODEL)
        # A successful dependency check alone cannot detect model loading errors.
        torch_speaker({"voices": {}})
        return
    if sys.argv[1:] == ["--check-mlx"]:
        mlx_speaker({})
        return
    job = json.load(sys.stdin)
    use_mlx = sys.platform == "darwin"
    speak = mlx_speaker(job) if use_mlx else torch_speaker(job)

    items = []  # (turn index, voice, text)
    for turn, line in enumerate(job["lines"]):
        for part in pieces(line["text"]):
            items.append((turn, line["voice"], part))
    total = len(items)
    print(f"progress 0 {total}", flush=True)
    sound, rate = [], 24000
    # One line at a time: two or more at once go past 4 GB of graphics memory and become slower, not faster.
    for i, (_, voice, text) in enumerate(items):
        cap = most_frames(text)
        for attempt in range(2):
            samples, rate = speak(voice, text, cap, 1000 * attempt + i)
            wav = np.asarray(samples, dtype=np.float32)
            if not wav.size or not np.isfinite(wav).all() or not np.any(wav):
                raise ValueError("음성 모델이 유효한 오디오를 생성하지 못했습니다.")
            if len(wav) / rate * FRAMES_PER_SECOND < cap - 2:
                break
            print(f"line {i + 1} ran past {cap} frames; trying again", flush=True)
        fade = min(len(wav), int(rate * FADE))
        if fade:
            wav[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        sound.append(wav)
        print(f"progress {i + 1} {total}", flush=True)

    joined = []
    for i, wav in enumerate(sound):
        if i:
            gap = PAUSE if items[i][0] != items[i - 1][0] else BREATH
            joined.append(np.zeros(int(rate * gap), dtype=np.float32))
        joined.append(wav)
    audio = np.concatenate(joined)
    sf.write(job["out"], audio, rate)
    print(f"ok {len(audio) / rate:.1f}", flush=True)


if __name__ == "__main__":
    main()
