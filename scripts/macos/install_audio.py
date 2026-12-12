"""Install MLX speech in the current VideoReDoc runtime, separate from PyTorch environments."""
import hashlib
from pathlib import Path
import subprocess

from huggingface_hub import snapshot_download

REPO = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16"
REVISION = "1eccf1cb2519b5a4e8a95b5f0544f3303568164f"
WEIGHTS = {
    "model.safetensors": "d7c7ed3e3464e3e59de0f955b3755891fa8319ff061c3f0307fe2e1343bc122d",
    "speech_tokenizer/model.safetensors": "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258",
}


def install():
    env = Path(".venv-mlx-tts")
    python = env / "bin/python"
    marker = env / ".ready"
    model = Path("data/assets/tts/qwen3-0.6b-mlx")
    if not python.is_file():
        subprocess.run(["uv", "venv", "--managed-python", "--python", "3.12", env], check=True)
    marker.unlink(missing_ok=True)
    subprocess.run(["uv", "pip", "install", "--python", python, "mlx-audio==0.6.10", "mlx==0.32.5",
                    "transformers==5.27.1", "soundfile==0.14.0"], check=True)
    subprocess.run(["uv", "pip", "check", "--python", python], check=True)
    snapshot_download(REPO, revision=REVISION, local_dir=model, max_workers=3,
                      allow_patterns=["*.json", "*.safetensors", "*.txt"])
    for name, expected in WEIGHTS.items():
        with (model / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                raise RuntimeError(f"Qwen3-TTS 파일 검증 실패 {model / name}")
    subprocess.run([python, "videoknow/tts_worker.py", "--check-mlx"], check=True)
    marker.write_text(REVISION + "\n", encoding="utf-8")


if __name__ == "__main__":
    install()
