"""Shared local model paths for the installer, CLI and web workspace."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def default_assets(root: Path) -> Path:
    """Prefer the current layout. Never move, merge or redownload a legacy installation on import."""
    current = root / "data" / "assets"
    legacy = root / "data" / "o-assets"
    if not current.exists() and legacy.is_dir():
        return legacy
    return current


DEFAULT_ASSETS = default_assets(ROOT)


def resolve_stt_model(assets: Path, model: str) -> str:
    """Use the bundled default when present, keeping explicit model names and paths intact."""
    if model == "large-v3":
        bundled = Path(assets) / "stt" / model
        if bundled.is_dir():
            return str(bundled)
    return model


def llama_directory(assets: Path) -> Path:
    """Keep the Metal runtime separate from any WSL installation."""
    return assets / ("llama-macos-arm64" if sys.platform == "darwin" else "llama")
