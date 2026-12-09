"""Sentence vectors for searching the document library by meaning.

The model runs inside this process. Questions use the CPU, which needs no GPU memory and so never competes with video
processing. Indexing may use the GPU while no video is processed: there it was about nine times as fast.
"""

from __future__ import annotations

from pathlib import Path
from threading import Lock
import time

from .config import ROOT

# Vectors of another model cannot be compared, so the name is part of every stored key.
MODEL_NAME = "embeddinggemma-2-q4"
MODEL_FILES = ("model_q4.onnx", "model_q4.onnx_data", "tokenizer.json")
MODEL_DIR = ROOT / "data" / "o-assets" / "models" / "embeddinggemma-2"
_MAX_TOKENS = 2048
_THREADS = 4
_IDLE_SECONDS = 600
# The rest of a 4 GiB card stays free for the video models.
_GPU_MEMORY = 1 << 30


class Embedder:
    """Loads the model at the first use and lets go of it after ten idle minutes."""

    def __init__(self, folder: Path = MODEL_DIR, *, gpu: bool = False):
        self.folder = folder
        self.gpu = gpu
        self._lock = Lock()
        self._loaded = None
        self._used = 0.0

    @property
    def installed(self) -> bool:
        return all((self.folder / name).is_file() for name in MODEL_FILES)

    def _load(self):
        import onnxruntime
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_file(str(self.folder / "tokenizer.json"))
        tokenizer.no_padding()
        tokenizer.enable_truncation(_MAX_TOKENS)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = _THREADS
        options.log_severity_level = 3
        providers: list = ["CPUExecutionProvider"]
        if self.gpu:
            if hasattr(onnxruntime, "preload_dlls"):
                onnxruntime.preload_dlls()
            providers.insert(0, ("CUDAExecutionProvider", {"gpu_mem_limit": str(_GPU_MEMORY)}))
        session = onnxruntime.InferenceSession(str(self.folder / MODEL_FILES[0]), options, providers=providers)
        if self.gpu and session.get_providers()[0] != "CUDAExecutionProvider":
            # ONNX Runtime falls back to the CPU without saying so.
            raise RuntimeError("CUDA 실행기를 쓸 수 없습니다")
        return tokenizer, session

    def _run(self, text: str):
        import numpy as np

        with self._lock:
            if self._loaded is None:
                self._loaded = self._load()
            tokenizer, session = self._loaded
            ids = np.array([tokenizer.encode(text).ids], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": np.ones_like(ids)}
            for item in session.get_inputs():
                if item.name not in feed:  # pictures and sound, which this program does not use
                    feed[item.name] = np.zeros((0, item.shape[1]), dtype=np.float32)
            vector = session.run(["sentence_embedding"], feed)[0][0].astype(np.float32)
            self._used = time.monotonic()
        return vector / np.linalg.norm(vector)

    def query(self, text: str):
        return self._run(f"task: search result | query: {text}")

    def passage(self, title: str, text: str):
        return self._run(f"title: {title} | text: {text}")

    def rest(self) -> None:
        with self._lock:
            if self._loaded is not None and time.monotonic() - self._used > _IDLE_SECONDS:
                self._loaded = None

    def unload(self) -> None:
        with self._lock:
            self._loaded = None
