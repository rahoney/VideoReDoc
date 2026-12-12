"""Decide whether RapidOCR can run on CUDA, say why not, and name the fix.

The checks run from cheap to costly so the GUI process never creates a CUDA
context: the driver and package checks run anywhere, while the library load and
session check run only inside the spawned OCR worker or in setup.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

# Verified on Linux/WSL x86-64, Python 3.14, CUDA 12 driver, GTX 1650 SUPER.
GPU_PACKAGES = {
    "onnxruntime-gpu": "1.24.4",
    "nvidia-cufft-cu12": "11.4.1.4",
    "nvidia-curand-cu12": "10.3.10.19",
}
# Shared libraries the CUDA provider needs, by the pip package that ships them.
# Versions match requirements.txt or GPU_PACKAGES.
LIBRARY_PACKAGES = {
    "libcublas": "nvidia-cublas-cu12==12.9.3.13",
    "libcublasLt": "nvidia-cublas-cu12==12.9.3.13",
    "libcudart": "nvidia-cuda-runtime-cu12==12.9.79",
    "libcudnn": "nvidia-cudnn-cu12==9.28.1.4",
    "libcufft": "nvidia-cufft-cu12==11.4.1.4",
    "libcurand": "nvidia-curand-cu12==10.3.10.19",
    "libnvrtc": "nvidia-cuda-nvrtc-cu12==12.9.86",
}
CUDA_PROVIDER = "CUDAExecutionProvider"


@dataclass
class Status:
    device: str  # "cuda" or "cpu"
    reason: str | None = None
    # pip argument lists, run in order with `python -m pip`.
    fix: list[list[str]] = field(default_factory=list)

    @property
    def fixable(self) -> bool:
        return bool(self.fix)

    def fix_text(self) -> str:
        return " && ".join("python -m pip " + " ".join(step) for step in self.fix)


def _installed(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _gpu_install(*, uninstall: list[str]) -> list[list[str]]:
    steps = [["uninstall", "-y", *uninstall]] if uninstall else []
    steps.append(["install", *(f"{name}=={pin}" for name, pin in GPU_PACKAGES.items())])
    return steps


def static_status() -> Status:
    """Driver and package checks; no CUDA library is loaded."""
    if not shutil.which("nvidia-smi"):
        return Status("cpu", "NVIDIA 드라이버(nvidia-smi)가 없어 OCR은 CPU로 실행합니다.")
    cpu_pkg, gpu_pkg = _installed("onnxruntime"), _installed("onnxruntime-gpu")
    if cpu_pkg and gpu_pkg:
        return Status(
            "cpu",
            f"onnxruntime {cpu_pkg}와 onnxruntime-gpu {gpu_pkg}가 같은 모듈을 덮어써 GPU 실행기를 믿을 수 없습니다.",
            _gpu_install(uninstall=["onnxruntime", "onnxruntime-gpu"]),
        )
    if not gpu_pkg:
        return Status(
            "cpu",
            "CPU용 onnxruntime만 설치되어 있습니다." if cpu_pkg else "onnxruntime이 설치되어 있지 않습니다.",
            _gpu_install(uninstall=["onnxruntime"] if cpu_pkg else []),
        )
    try:
        import onnxruntime as ort

        providers = ort.get_available_providers()
    except Exception as error:  # noqa: BLE001 - any import failure means a broken install
        return Status(
            "cpu",
            f"onnxruntime을 불러오지 못했습니다: {error}",
            _gpu_install(uninstall=["onnxruntime-gpu"]),
        )
    if CUDA_PROVIDER not in providers:
        return Status(
            "cpu",
            f"onnxruntime-gpu {gpu_pkg}에 {CUDA_PROVIDER}가 없습니다: {providers}",
            _gpu_install(uninstall=["onnxruntime-gpu"]),
        )
    return Status("cuda")


def missing_library_fix(message: str) -> list[list[str]]:
    names = sorted({m.split(".so")[0] for m in re.findall(r"lib[\w+-]+\.so[.\d]*", message)})
    packages = sorted({LIBRARY_PACKAGES[n] for n in names if n in LIBRARY_PACKAGES})
    return [["install", *packages]] if packages else []


def library_status() -> Status:
    """Load the CUDA provider library; run only in a worker or in setup."""
    import ctypes

    import onnxruntime as ort

    if hasattr(ort, "preload_dlls"):
        ort.preload_dlls()
    provider = Path(ort.__file__).parent / "capi" / "libonnxruntime_providers_cuda.so"
    if not provider.is_file():
        return Status(
            "cpu",
            f"CUDA 실행기 파일이 없습니다: {provider}",
            _gpu_install(uninstall=["onnxruntime-gpu"]),
        )
    try:
        ctypes.CDLL(str(provider))
    except OSError as error:
        return Status(
            "cpu",
            f"CUDA 실행기가 필요한 라이브러리를 찾지 못했습니다: {error}",
            missing_library_fix(str(error)),
        )
    return Status("cuda")


def cause_from_log(log: str) -> str:
    """ONNX Runtime prints the CUDA fallback cause instead of raising it."""
    match = re.search(
        r"CUDA failure \d+: [^;\n]+|[^\n]*out of memory[^\n]*|Failed to load library[^\n]*", log
    )
    return f" 원인: {match.group(0).strip()[:200]}" if match else ""


def session_status(engine) -> Status:
    """Check that RapidOCR's own sessions really run on CUDA (rapidocr 3.10)."""
    loaders = ("_load_det_model", "_load_cls_model", "_load_rec_model")
    used = {}
    for loader in loaders:
        load = getattr(engine, loader, None)
        if load is None:
            continue
        session = getattr(getattr(load(), "session", None), "session", None)
        providers = session.get_providers() if session is not None else []
        if providers:
            used[loader[6:9]] = providers[0]
    missing = sorted({loader[6:9] for loader in loaders} - set(used))
    if missing:
        return Status("cpu", f"OCR 세션 실행기를 확인할 수 없습니다: {missing}")
    off = {name: provider for name, provider in used.items() if provider != CUDA_PROVIDER}
    if off:
        return Status("cpu", f"OCR 세션이 CUDA 대신 다른 실행기를 사용했습니다: {off}")
    return Status("cuda")
