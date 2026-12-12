#!/usr/bin/env python3
"""Download and verify local runtime assets (VLM GGUFs, library search model, RapidOCR ONNX, llama-server, Whisper STT)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

# Direct execution must use this checkout even before the package is installed.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from videoknow.paths import DEFAULT_ASSETS, ROOT, llama_directory

LLAMA_RELEASE = "b12110"
LLAMA_BASE_URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_RELEASE}"
MAC_ARM64_SHA256 = "4f5b8de12e0b9516658ca6a5764c6ffb3d7c659c3dd538556b1413c7b4050662"
LLAMA_LINUX_X64_ARCHIVES = {
    "cuda12": f"llama-{LLAMA_RELEASE}-bin-ubuntu-cuda-12.8-x64.tar.gz",
    "cuda13": f"llama-{LLAMA_RELEASE}-bin-ubuntu-cuda-13.4-x64.tar.gz",
    "cpu": f"llama-{LLAMA_RELEASE}-bin-ubuntu-x64.tar.gz",
}

STT_REPO_ID = "Systran/faster-whisper-large-v3"
STT_REQUIRED_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.json")


@dataclass(frozen=True)
class HfAsset:
    repo_id: str
    remote_name: str
    local_name: str
    sha256: str


@dataclass(frozen=True)
class UrlAsset:
    filename: str
    url: str
    sha256: str
    also_copy_to_models: bool = False


# Models in <assets>/models: four for reading the screen, then the one that searches the document library by meaning.
VLM_ASSETS: tuple[HfAsset, ...] = (
    HfAsset(
        repo_id="openbmb/MiniCPM-V-4.7-1B-gguf",
        remote_name="MiniCPM-V-4_7-1B-Q4_K_M.gguf",
        local_name="MiniCPM-V-4_7-1B-Q4_K_M.gguf",
        sha256="f18f594747e5317ab490cff9c06339c9cfb89acbe2f02ebc48a4e167bc23576d",
    ),
    HfAsset(
        repo_id="openbmb/MiniCPM-V-4.7-1B-gguf",
        remote_name="mmproj-model-f16.gguf",
        local_name="minicpm-mmproj-model-f16.gguf",
        sha256="fb9cc047a3cdad5317fd8433a4aeda2d22f00f02ca4bd93b34ad84165b25a900",
    ),
    HfAsset(
        repo_id="LiquidAI/LFM3-VL-2B-GGUF",
        remote_name="LFM3-VL-2B-Q4_K_M.gguf",
        local_name="LFM3-VL-2B-Q4_K_M.gguf",
        sha256="56dac2e192ff0d9ab8507f4f1aeb4aed0463449bbbefaac79497f041c95f21eb",
    ),
    HfAsset(
        repo_id="LiquidAI/LFM3-VL-2B-GGUF",
        remote_name="mmproj-LFM3-VL-2B-F16.gguf",
        local_name="lfm-mmproj-F16.gguf",
        sha256="1d8e6e58eefc093e09d6332f081516e1ddbd5b35cfca7f35463fb270db230b1e",
    ),
    HfAsset(
        repo_id="onnx-community/embeddinggemma-2-ONNX",
        remote_name="onnx/model_q4.onnx",
        local_name="embeddinggemma-2/model_q4.onnx",
        sha256="f9eeba97acddf139b8ee2ddf04bc30dceafa88de93fadf74d7644e0d61a477a9",
    ),
    HfAsset(
        repo_id="onnx-community/embeddinggemma-2-ONNX",
        remote_name="onnx/model_q4.onnx_data",
        local_name="embeddinggemma-2/model_q4.onnx_data",
        sha256="c3975f2d1ab7a1878ae31a7d7a9b7804a827aff3800b60dfceafce21cac3df49",
    ),
    HfAsset(
        repo_id="onnx-community/embeddinggemma-2-ONNX",
        remote_name="tokenizer.json",
        local_name="embeddinggemma-2/tokenizer.json",
        sha256="4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
    ),
)

OCR_ASSETS: tuple[UrlAsset, ...] = (
    UrlAsset(
        filename="PP-OCRv6_det_small.onnx",
        url="https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6/det/PP-OCRv6_det_small.onnx",
        sha256="090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    ),
    UrlAsset(
        filename="ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        url="https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        sha256="e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    ),
    UrlAsset(
        filename="korean_PP-OCRv5_rec_mobile.onnx",
        url="https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/korean_PP-OCRv5_rec_mobile.onnx",
        sha256="cd6e2ea50f6943ca7271eb8c56a877a5a90720b7047fe9c41a2e541a25773c9b",
        also_copy_to_models=True,
    ),
    UrlAsset(
        filename="PP-OCRv6_rec_small.onnx",
        url="https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6/rec/PP-OCRv6_rec_small.onnx",
        sha256="6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    ),
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rapidocr_models_dir() -> Path:
    import rapidocr

    return Path(rapidocr.__file__).parent / "models"


def detect_llama_backend(requested: str) -> str:
    if requested != "auto":
        return requested
    if sys.platform == "darwin":
        return "metal"
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        probe = subprocess.run([nvidia_smi, "-L"], capture_output=True, check=False)
        if probe.returncode == 0 and probe.stdout.strip():
            return "cuda12"
    return "cpu"


def llama_archive_url(backend: str, *, system: str | None = None, machine: str | None = None) -> str:
    sys_name = (system or platform.system()).lower()
    arch = (machine or platform.machine()).lower()
    if sys_name == "darwin" and arch == "arm64" and backend == "metal":
        return f"{LLAMA_BASE_URL}/llama-{LLAMA_RELEASE}-bin-macos-arm64.tar.gz"
    if sys_name != "linux" or arch not in ("x86_64", "amd64"):
        raise RuntimeError(
            f"자동 llama-server 다운로드는 Linux x86_64(WSL 포함)와 Apple Silicon만 지원합니다 (현재: {sys_name}/{arch}). "
            f"https://github.com/ggml-org/llama.cpp/releases/tag/{LLAMA_RELEASE} 에서 직접 내려받아 "
            "선택한 자산 폴더의 llama/ 에 배치하세요."
        )
    archive = LLAMA_LINUX_X64_ARCHIVES.get(backend)
    if not archive:
        raise ValueError(f"지원하지 않는 llama 백엔드: {backend}")
    return f"{LLAMA_BASE_URL}/{archive}"


def download_url(url: str, dest: Path, *, expected_sha256: str | None = None) -> None:
    import requests

    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=dest.parent)
    tmp_path = Path(tmp_name)
    os.close(fd)
    try:
        digest = hashlib.sha256()
        with requests.get(url, stream=True, timeout=(30, 300)) as response:
            response.raise_for_status()
            with tmp_path.open("wb") as out:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    out.write(chunk)
                    digest.update(chunk)
        actual = digest.hexdigest()
        if expected_sha256 and actual != expected_sha256:
            raise ValueError(
                f"SHA-256 불일치 ({dest.name}): expected={expected_sha256}, actual={actual}"
            )
        os.replace(tmp_path, dest)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _safe_extract_llama_archive(archive_path: Path, dest_dir: Path) -> None:
    """Extract a llama.cpp tarball safely into dest_dir, flattening one top-level folder."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".llama-extract-", dir=dest_dir.parent) as stage:
        stage_root = Path(stage).resolve()
        with tarfile.open(archive_path, "r:*") as tar:
            members = tar.getmembers()
            for member in members:
                rel = Path(member.name)
                if rel.is_absolute() or ".." in rel.parts:
                    raise ValueError(f"안전하지 않은 아카이브 경로: {member.name}")
                target = (stage_root / rel).resolve()
                if target != stage_root and not target.is_relative_to(stage_root):
                    raise ValueError(f"아카이브 경로 이탈: {member.name}")
                if member.issym() or member.islnk():
                    link_target = Path(member.linkname)
                    if link_target.is_absolute() or ".." in link_target.parts:
                        raise ValueError(f"안전하지 않은 심볼릭 링크: {member.name} -> {member.linkname}")
            tar.extractall(stage_root, members=members, filter="fully_trusted")

        entries = [p for p in stage_root.iterdir() if not p.name.startswith(".")]
        source_root = entries[0] if len(entries) == 1 and entries[0].is_dir() else stage_root
        if not (source_root / "llama-server").is_file():
            matches = list(stage_root.rglob("llama-server"))
            if not matches:
                raise ValueError("아카이브에서 llama-server 실행 파일을 찾지 못했습니다")
            source_root = matches[0].parent

        for item in source_root.iterdir():
            dest_item = dest_dir / item.name
            if dest_item.exists() or dest_item.is_symlink():
                if dest_item.is_dir() and not dest_item.is_symlink():
                    shutil.rmtree(dest_item)
                else:
                    dest_item.unlink()
            shutil.move(str(item), str(dest_item))

        server_bin = dest_dir / "llama-server"
        server_bin.chmod(server_bin.stat().st_mode | 0o755)


def ensure_vlm_models(assets: Path, *, check_only: bool = False, force: bool = False) -> list[str]:
    models_dir = assets / "models"
    issues: list[str] = []
    for item in VLM_ASSETS:
        dest = models_dir / item.local_name
        if not force and dest.is_file() and sha256_file(dest) == item.sha256:
            print(f"[OK] 모델: {dest}")
            continue
        if check_only:
            status = "해시 불일치" if dest.is_file() else "누락"
            issues.append(f"모델 {status}: {dest}")
            continue
        from huggingface_hub import hf_hub_download

        print(f"[DL] 모델: {item.repo_id}/{item.remote_name} -> {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        cached = Path(hf_hub_download(repo_id=item.repo_id, filename=item.remote_name))
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=models_dir)
        tmp_path = Path(tmp_name)
        os.close(fd)
        try:
            shutil.copy2(cached, tmp_path)
            actual = sha256_file(tmp_path)
            if actual != item.sha256:
                raise ValueError(
                    f"SHA-256 불일치 ({item.local_name}): expected={item.sha256}, actual={actual}"
                )
            os.replace(tmp_path, dest)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        print(f"[OK] 모델: {dest}")
    return issues


def ensure_ocr_models(
    assets: Path,
    *,
    ocr_dir: Path | None = None,
    check_only: bool = False,
    force: bool = False,
) -> list[str]:
    target_dir = ocr_dir or rapidocr_models_dir()
    backup_dir = assets / "models"
    issues: list[str] = []
    for item in OCR_ASSETS:
        dest = target_dir / item.filename
        backup = backup_dir / item.filename
        if not force and dest.is_file() and sha256_file(dest) == item.sha256:
            print(f"[OK] OCR: {dest}")
            if not check_only and item.also_copy_to_models and (
                not backup.is_file() or sha256_file(backup) != item.sha256
            ):
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, backup)
            continue
        if check_only:
            status = "해시 불일치" if dest.is_file() else "누락"
            issues.append(f"OCR {status}: {dest}")
            continue
        target_dir.mkdir(parents=True, exist_ok=True)
        if not force and item.also_copy_to_models and backup.is_file() and sha256_file(backup) == item.sha256:
            print(f"[CP] OCR: {backup} -> {dest}")
            shutil.copy2(backup, dest)
        else:
            print(f"[DL] OCR: {item.url} -> {dest}")
            download_url(item.url, dest, expected_sha256=item.sha256)
            if item.also_copy_to_models:
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, backup)
        print(f"[OK] OCR: {dest}")
    return issues


def ensure_llama_server(
    assets: Path,
    *,
    backend: str = "auto",
    check_only: bool = False,
    force: bool = False,
) -> list[str]:
    llama_dir = llama_directory(assets)
    server_bin = llama_dir / "llama-server"
    if not force and server_bin.is_file() and os.access(server_bin, os.X_OK):
        print(f"[OK] llama-server: {server_bin}")
        return []
    if check_only:
        return [f"llama-server 누락 또는 실행 권한 없음: {server_bin}"]
    chosen = detect_llama_backend(backend)
    url = llama_archive_url(chosen)
    print(f"[DL] llama.cpp ({LLAMA_RELEASE}, {chosen}): {url}")
    assets.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".llama-dl-", dir=assets) as tmp:
        archive = Path(tmp) / Path(url).name
        download_url(url, archive, expected_sha256=MAC_ARM64_SHA256 if chosen == "metal" else None)
        _safe_extract_llama_archive(archive, llama_dir)
    print(f"[OK] llama-server: {server_bin}")
    return []


def ensure_stt_model(assets: Path, *, check_only: bool = False, force: bool = False) -> list[str]:
    stt_dir = assets / "stt" / "large-v3"
    missing = [name for name in STT_REQUIRED_FILES if not (stt_dir / name).is_file()]
    if not force and not missing:
        print(f"[OK] Whisper STT: {stt_dir}")
        return []
    if check_only:
        return [f"Whisper STT 누락 ({', '.join(missing)}): {stt_dir}"]
    from huggingface_hub import snapshot_download

    print(f"[DL] Whisper STT: {STT_REPO_ID} -> {stt_dir}")
    stt_dir.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=STT_REPO_ID, local_dir=str(stt_dir))
    still_missing = [name for name in STT_REQUIRED_FILES if not (stt_dir / name).is_file()]
    if still_missing:
        raise RuntimeError(f"Whisper STT 다운로드 불완전: {', '.join(still_missing)}")
    print(f"[OK] Whisper STT: {stt_dir}")
    return []


GPU_OCR_PROBE = r"""
import io, json
from contextlib import redirect_stdout
try:
    import numpy as np
    from PIL import Image, ImageDraw
    from videoknow.pipeline import local, ocr_device as d
    s = d.static_status()
    if s.device == "cuda":
        s = d.library_status()
    if s.device == "cuda":
        log = io.StringIO()
        with redirect_stdout(log):
            engine = local.ocr_engine(use_cuda=True)
            s = d.session_status(engine)
            if s.device == "cuda":
                image = Image.new("RGB", (320, 80), "white")
                ImageDraw.Draw(image).text((10, 30), "OCR 123", fill="black")
                engine(np.asarray(image))
        if s.device != "cuda":
            s.reason = (s.reason or "") + d.cause_from_log(log.getvalue())
    out = {"device": s.device, "reason": s.reason, "fix": s.fix}
except Exception as error:
    out = {"device": "cpu", "reason": f"GPU OCR 시험 실패: {error}", "fix": []}
print("GPU_OCR_STATUS " + json.dumps(out, ensure_ascii=False))
"""


def probe_gpu_ocr() -> dict:
    """Run a real CUDA OCR in a fresh interpreter, so new packages are seen."""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH")])))
    done = subprocess.run(
        [sys.executable, "-c", GPU_OCR_PROBE],
        capture_output=True, text=True, env=env, timeout=600, check=False,
    )
    for line in done.stdout.splitlines():
        if line.startswith("GPU_OCR_STATUS "):
            return json.loads(line.split(" ", 1)[1])
    tail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["출력 없음"]
    return {"device": "cpu", "reason": f"GPU OCR 시험 프로세스 오류: {tail[0]}", "fix": []}


def ensure_gpu_ocr(*, check_only: bool = False) -> list[str]:
    """Make RapidOCR run on CUDA when an NVIDIA driver is present."""
    if not shutil.which("nvidia-smi"):
        print("[--] GPU OCR: NVIDIA 드라이버가 없어 OCR은 CPU로 실행합니다.")
        return []
    status = probe_gpu_ocr()
    if status["device"] != "cuda" and status["fix"] and not check_only:
        for step in status["fix"]:
            print(f"[FIX] GPU OCR: python -m pip {' '.join(step)}")
            subprocess.run([sys.executable, "-m", "pip", *step], check=True)
        status = probe_gpu_ocr()
    if status["device"] == "cuda":
        print("[OK] GPU OCR: CUDA 세션에서 OCR 실행 확인")
        return []
    fix = " && ".join("python -m pip " + " ".join(step) for step in status["fix"])
    return [f"GPU OCR: {status['reason']}" + (f" 해결: {fix}" if fix else "")]


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="VideoReDoc 로컬 모델·OCR·llama-server 자산을 다운로드하고 검증합니다.",
    )
    parser.add_argument("--assets", type=Path, default=DEFAULT_ASSETS, help="자산 저장 폴더 (기본: %(default)s)")
    parser.add_argument(
        "--llama-backend",
        choices=("auto", "cuda12", "cuda13", "cpu", "metal"),
        default="auto",
        help="llama-server 배포본 선택 (기본: auto)",
    )
    parser.add_argument("--skip-vlm", action="store_true", help="화면 분석 모델(GGUF 4종)과 문서 의미 검색 모델 건너뛰기")
    parser.add_argument("--skip-ocr", action="store_true", help="RapidOCR ONNX 3종 건너뛰기")
    parser.add_argument("--skip-llama", action="store_true", help="llama-server 바이너리 건너뛰기")
    parser.add_argument("--skip-stt", action="store_true", help="Whisper large-v3 사전 다운로드 건너뛰기")
    parser.add_argument(
        "--skip-gpu-ocr", action="store_true", help="NVIDIA GPU OCR 확인과 onnxruntime-gpu 교체 건너뛰기"
    )
    parser.add_argument("--check", action="store_true", help="다운로드 없이 자산 존재·SHA-256만 검증")
    parser.add_argument("--force", action="store_true", help="기존 파일이 있어도 다시 다운로드")
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args(argv)
    assets = args.assets.resolve()
    issues: list[str] = []
    if not args.skip_llama:
        issues.extend(ensure_llama_server(assets, backend=args.llama_backend, check_only=args.check, force=args.force))
    if not args.skip_vlm:
        issues.extend(ensure_vlm_models(assets, check_only=args.check, force=args.force))
    if not args.skip_ocr:
        issues.extend(ensure_ocr_models(assets, check_only=args.check, force=args.force))
    if not args.skip_gpu_ocr and sys.platform != "darwin":
        issues.extend(ensure_gpu_ocr(check_only=args.check))
    if not args.skip_stt:
        issues.extend(ensure_stt_model(assets, check_only=args.check, force=args.force))
    if issues:
        print("\n[누락 또는 손상된 자산]", file=sys.stderr)
        for item in issues:
            print(f" - {item}", file=sys.stderr)
        return 1
    print("\n모든 로컬 자산 점검을 완료했습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
