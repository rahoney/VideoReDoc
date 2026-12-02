"""CUDA runtime library path helpers for the WSL Python environment."""

import sysconfig
from pathlib import Path


def build_library_path(env_prefix: Path, existing: str = "") -> str:
    """Prefer pip-provided NVIDIA libraries over same-name env-level copies."""
    purelib = Path(sysconfig.get_paths().get("purelib", ""))
    preferred_dirs = [
        purelib / "nvidia" / "cublas" / "lib",
        purelib / "nvidia" / "cudnn" / "lib",
        purelib / "nvidia" / "cuda_runtime" / "lib",
    ]
    fallback_dirs = [
        Path(env_prefix) / "lib",
        Path("/usr/lib/wsl/lib"),
    ]

    ordered: list[str] = []
    for path in [*preferred_dirs, *fallback_dirs]:
        if path.is_dir() and str(path) not in ordered:
            ordered.append(str(path))
    for item in existing.split(":"):
        if item and item not in ordered:
            ordered.append(item)
    return ":".join(ordered)
