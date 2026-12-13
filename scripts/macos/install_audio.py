"""Install MLX speech in the current VideoReDoc runtime, using the main Python environment."""
import hashlib
from pathlib import Path
import subprocess
import sys

from huggingface_hub import snapshot_download

REPO = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-bf16"
REVISION = "1eccf1cb2519b5a4e8a95b5f0544f3303568164f"
WEIGHTS = {
    "model.safetensors": "d7c7ed3e3464e3e59de0f955b3755891fa8319ff061c3f0307fe2e1343bc122d",
    "speech_tokenizer/model.safetensors": "836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258",
}


def install():
    marker = Path(sys.prefix) / ".tts-ready"
    model = Path("data/assets/tts/qwen3-0.6b-mlx")
    marker.unlink(missing_ok=True)
    snapshot_download(REPO, revision=REVISION, local_dir=model, max_workers=3,
                      allow_patterns=["*.json", "*.safetensors", "*.txt"])
    for name, expected in WEIGHTS.items():
        with (model / name).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                raise RuntimeError(f"Qwen3-TTS 파일 검증 실패 {model / name}")
    subprocess.run([sys.executable, "videoknow/tts_worker.py", "--check-mlx"], check=True)
    marker.write_text(REVISION + "\n", encoding="utf-8")


if __name__ == "__main__":
    install()
