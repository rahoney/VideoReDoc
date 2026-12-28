"""Local video + existing STT extraction. Image requests are loopback only."""

from __future__ import annotations

import base64
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from itertools import pairwise
import io
import json
import math
import multiprocessing
import os
import shutil
import site
import socket
import subprocess
import sys
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path

from ..assemble import read_srt
from ..cancel import check_cancelled, current_cancel_token, terminate_process_group
from ..paths import llama_directory
from ..media import prepare_frames
from ..storage import atomic_text, digest, file_hash, write_json
from ..vlm import parse_json
from .ocr_text import GUTTER_MIN_LINES, line_number_gutters as _line_number_gutters  # noqa: F401
from .local_prompts import CLASSIFY, CLASSIFY_SCHEMA, PROMPT, response_schema
from .scene_evidence import (
    Observation,
    band_caption_tokens,
    camera_scene_equivalent,
    camera_token_norm,
    caption_tokens,
    content_ocr_compatible,
    detect_caption_band,
    ocr_key,
    same_except_captions,
    speech_text,
    text_bounds,
    translated_caption_tokens,
)

MODELS = {
    "classify": ("MiniCPM-V-4_7-1B-Q4_K_M.gguf", "minicpm-mmproj-model-f16.gguf", 4096),
    "meaning": ("LFM3-VL-2B-Q4_K_M.gguf", "lfm-mmproj-F16.gguf", 8192),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def runtime_files(assets):
    return [
        llama_directory(assets) / "llama-server",
        *[
            assets / "models" / name
            for weight, projector, _ in MODELS.values()
            for name in (weight, projector)
        ],
    ]


@contextmanager
def server(assets, kind, folder):
    import requests

    session = requests.Session()
    session.trust_env = False
    bin_dir = llama_directory(assets)
    weight, projector, context = MODELS[kind]
    # Use a new port to avoid sending video frames to another service.
    with socket.socket() as selector:
        selector.bind(("127.0.0.1", 0))
        port = selector.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    if sys.platform != "darwin":
        libs = [str(bin_dir), "/usr/lib/wsl/lib"]
        for pkg in site.getsitepackages():
            libs.extend(
                str(Path(pkg) / "nvidia" / n / "lib") for n in ("cuda_runtime", "cublas")
            )
        if env.get("LD_LIBRARY_PATH"):
            libs.append(env["LD_LIBRARY_PATH"])
        env["LD_LIBRARY_PATH"] = ":".join(libs)
    cmd = [
        str(bin_dir / "llama-server"),
        "-m",
        str(assets / "models" / weight),
        "--mmproj",
        str(assets / "models" / projector),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-c",
        str(context),
        "-t",
        "6",
        "-ngl",
        "99",
        "--parallel",
        "1",
    ]
    log = folder / f"{kind}-{time.time_ns()}.log"
    token = current_cancel_token()
    if token is not None:
        token.check()
    with log.open("x") as output:
        proc = subprocess.Popen(
            cmd, stdout=output, stderr=subprocess.STDOUT, env=env, start_new_session=True
        )
        if token is not None:
            token.register_proc(proc)
        try:
            until = time.monotonic() + 180
            while time.monotonic() < until:
                if token is not None:
                    token.check()
                if proc.poll() is not None:
                    raise RuntimeError(f"로컬 {kind} 모델 시작 실패: {log}")
                model = None
                try:
                    if (
                        session.get(
                            url + "/health", timeout=2, allow_redirects=False
                        ).status_code
                        == 200
                    ):
                        models = session.get(
                            url + "/v1/models", timeout=5, allow_redirects=False
                        )
                        models.raise_for_status()
                        model = models.json()["data"][0]["id"]
                except requests.RequestException:
                    if token is not None:
                        token.check()
                    if proc.poll() is not None:
                        raise RuntimeError(f"로컬 {kind} 모델 종료: {log}") from None
                if model is not None:
                    yield (session, url, model, folder / "responses" / kind)
                    return
                time.sleep(0.5)
            raise RuntimeError(f"로컬 {kind} 모델 준비 시간 초과: {log}")
        finally:
            session.close()
            if token is not None:
                token.unregister_proc(proc)
            if proc.poll() is None:
                terminate_process_group(proc, grace=3.0)


def local_image(path, max_size=1024):
    from PIL import Image

    with Image.open(path) as img:
        image = img.convert("RGB")
    image.thumbnail((max_size, max_size))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return {
        "type": "image_url",
        "image_url": {
            "url": "data:image/png;base64,"
            + base64.b64encode(buffer.getvalue()).decode()
        },
    }


def ask(client, content, limit, schema=None):
    check_cancelled()
    session, url, model, responses = client
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.1,
        "max_tokens": limit,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if schema:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "scene_meaning", "strict": True, "schema": schema},
        }
    directory = responses / digest(body)
    receipt = directory / "complete.json"
    if receipt.exists():
        saved = read_json(receipt)
        raw = directory / saved["file"]
        if file_hash(raw) != saved["sha256"]:
            raise ValueError(f"로컬 응답 해시 불일치: {raw}")
        return parse_json(
            read_json(raw)["choices"][0]["message"]["content"], whole=True
        )
    response = session.post(
        url + "/v1/chat/completions", json=body, timeout=600, allow_redirects=False
    )
    raw = directory / f"response-{time.time_ns()}.json"
    atomic_text(raw, response.text)
    if response.status_code != 200:
        raise RuntimeError(f"로컬 분석 HTTP 오류 {response.status_code}: {raw}")
    result = response.json()["choices"][0]
    if result.get("finish_reason") == "length":
        raise ValueError("로컬 모델 출력 길이 초과")
    parsed = parse_json(result["message"]["content"], whole=True)
    if not isinstance(parsed, dict):
        raise ValueError("로컬 분석 JSON 객체가 필요합니다")
    write_json(receipt, {"file": raw.name, "sha256": file_hash(raw)})
    return parsed


def candidate_times(video, duration):
    from .visual import decode_window, persistent_edge_mask, state_candidates

    if duration < 1:
        return [0.0]
    # A 1.0-1.5s panel, menu or record card is still a static state. Raising
    # the hold to 1.5s dropped cited screens; min_blocks/mask kept them.
    settings = {
        "minimum_hold_seconds": 1.0,
        "min_blocks": 4,
        "motion_sample_seconds": 4.0,
    }
    # 120 seconds bounds the decoded arrays even for multi-hour videos.
    targets = {float(t) for t in range(0, math.ceil(duration), 30) if t < duration}
    targets.add(math.floor(max(0, duration - 1) * 10) / 10)
    for start in range(0, math.ceil(duration), 120):
        check_cancelled()
        if duration - start < 1:
            break
        frames = decode_window(
            video, max(0, start - 2), min(start + 122, duration), settings
        )
        # Each window masks only the edge chatter it shows itself. A union of
        # earlier windows grew to 20-25% of broadcast frames and never shrank.
        mask = persistent_edge_mask(frames, settings)
        states, _ = state_candidates(
            frames,
            start=max(0, start - 2),
            settings=settings,
            mask=mask,
        )
        targets.update(
            s["time_seconds"]
            for s in states
            if start <= s["time_seconds"] < min(start + 120, duration)
        )
    return sorted(targets)


def sample_times(duration, cues, period):
    from .route import boundary

    if period not in (60, 120):
        raise ValueError("표본 간격은 60초 또는 120초입니다")
    times = set(range(0, math.ceil(duration), period))
    times.add(math.floor(max(0, duration - 1) * 10) / 10)
    start = 0
    while start + 1500 < duration:
        start = boundary({"cues": cues}, start, start + 1500)
        times.update(
            round(start + delta, 1)
            for delta in (-25, 25)
            if 0 <= start + delta < duration - 1
        )
    return sorted(times)


def capture_candidates(video, duration, folder, stage=None, times=None):
    with (stage("화면 캡처", "cpu") if stage else nullcontext()) as report:
        times = candidate_times(video, duration) if times is None else times
        prepare_frames(video, folder / "frames", times, width=1600, progress=report)
    return times


def read_frame_tokens(engine, path):
    values = engine(str(path))
    if values.txts is None:
        return []
    return [
        {"text": t, "score": float(s), "box": b.tolist()}
        for t, s, b in zip(values.txts, values.scores, values.boxes)
        if t.strip()
    ]


_WORKER_OCR_ENGINE = None
_WORKER_OCR_STATUS = None


def _ocr_worker_init(threads: int, use_cuda: bool = False, ocr_language: str = "ko"):
    global _WORKER_OCR_ENGINE, _WORKER_OCR_STATUS
    if not use_cuda:
        _WORKER_OCR_ENGINE = (
            ocr_engine(threads=threads)
            if ocr_language == "ko"
            else ocr_engine(threads=threads, ocr_language=ocr_language)
        )
        return
    import io
    from contextlib import redirect_stdout

    from .ocr_device import Status, cause_from_log, library_status, session_status

    # ONNX Runtime silently falls back to CPU when the CUDA provider cannot
    # load, so the worker proves CUDA before reading any frame.
    log = io.StringIO()
    try:
        status = library_status()
        if status.device == "cuda":
            with redirect_stdout(log):
                engine = (
                    ocr_engine(threads=threads, use_cuda=True)
                    if ocr_language == "ko"
                    else ocr_engine(threads=threads, use_cuda=True, ocr_language=ocr_language)
                )
                status = session_status(engine)
            if status.device == "cuda":
                _WORKER_OCR_ENGINE = engine
    except Exception as error:
        status = Status("cpu", f"CUDA OCR 엔진을 만들지 못했습니다: {error}")
    if status.device != "cuda":
        status.reason = (status.reason or "") + cause_from_log(log.getvalue())
    sys.stdout.write(log.getvalue())
    _WORKER_OCR_STATUS = status


def _ocr_worker_status():
    status = _WORKER_OCR_STATUS
    return {"device": status.device, "reason": status.reason, "fix": status.fix}


def _ocr_worker_read(path_str: str):
    return read_frame_tokens(_WORKER_OCR_ENGINE, Path(path_str))


_WARNED_GPU_OCR: set[str] = set()


def warn_gpu_ocr(reason, fix=()):
    """Print why an NVIDIA machine runs OCR on CPU, once per reason."""
    if not reason or reason in _WARNED_GPU_OCR:
        return
    _WARNED_GPU_OCR.add(reason)
    hint = "python3 scripts/setup_assets.py로 자동 수정할 수 있습니다." if fix else ""
    print(f"[GPU OCR 사용 불가] {reason} {hint}".rstrip(), file=sys.stderr, flush=True)


def _ocr_workers() -> int:
    return min(4, max(1, (os.cpu_count() or 2) // 2))


def ocr_cuda_available() -> bool:
    """True when the NVIDIA driver, onnxruntime-gpu and its CUDA provider are present."""
    from .ocr_device import static_status

    return static_status().device == "cuda"


def _can_spawn() -> bool:
    main_file = getattr(sys.modules.get("__main__"), "__file__", None)
    return bool(main_file and Path(main_file).is_file())


def gpu_ocr_status():
    """Device chosen before OCR; the spawned worker still proves CUDA itself."""
    from .ocr_device import Status, static_status

    if ocr_engine is not _DEFAULT_OCR_ENGINE or read_frame_tokens is not _DEFAULT_READ_FRAME_TOKENS:
        return Status("cpu")
    if not _can_spawn():
        return Status("cpu", "주 실행 파일이 없어 GPU OCR 작업자를 만들 수 없습니다.")
    return static_status()


def gpu_ocr_enabled() -> bool:
    """Same decision for the OCR run and the recorded `ocr_device`."""
    status = gpu_ocr_status()
    if status.device != "cuda" and shutil.which("nvidia-smi"):
        warn_gpu_ocr(status.reason, status.fix)
    return status.device == "cuda"


def _pkg_version(name: str) -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version(name)
    except PackageNotFoundError:
        if name == "onnxruntime":
            return version("onnxruntime-gpu")
        raise


def _visual_thumb(path: Path):
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        return np.asarray(image.convert("L").resize((640, 360)), dtype=np.uint8)


def _is_text_dense(tokens) -> bool:
    return len(tokens) >= 20 and sum(len(t["text"]) for t in tokens) >= 180


def _text_mask(tokens, size, shape, pad=2):
    """OCR boxes in frame pixels, scaled onto a comparison thumbnail."""
    import numpy as np

    height, width = shape
    scale_x, scale_y = width / size[0], height / size[1]
    mask = np.zeros(shape, dtype=bool)
    for token in tokens:
        xs = [point[0] for point in token["box"]]
        ys = [point[1] for point in token["box"]]
        left = max(0, math.floor(min(xs) * scale_x) - pad)
        top = max(0, math.floor(min(ys) * scale_y) - pad)
        right = min(width, math.ceil(max(xs) * scale_x) + pad)
        bottom = min(height, math.ceil(max(ys) * scale_y) + pad)
        mask[top:bottom, left:right] = True
    return mask


# Chart marks added beside OCR text changed 2-5 blocks in saved videos, but a
# pointer or hover move also changed 1-2. On a data screen a missed mark loses
# evidence, so any second outside block keeps LFM there.
OUTSIDE_TEXT_BLOCKS = 1
# Share of mostly-digit tokens (axis ticks, values, dates) that marks a chart or
# table. Cited charts and tables in saved videos had 0.20-0.83; UI screens whose
# outside changes were pointers, outlines and dropdowns had 0.00-0.09.
DATA_SCREEN_RATIO = 0.15


def _is_numeric_token(text: str) -> bool:
    alnum = [c for c in text if c.isalnum()]
    return bool(alnum) and sum(c.isdecimal() for c in alnum) * 2 >= len(alnum)


def _is_data_screen(tokens) -> bool:
    gutter = _line_number_gutters(tokens)
    kept = [t for i, t in enumerate(tokens) if i not in gutter]
    if not kept:
        return False
    return sum(_is_numeric_token(t["text"]) for t in kept) >= DATA_SCREEN_RATIO * len(kept)


def _material_pip_mask(material_entries):
    """Detect a persistent corner presenter PIP webcam across same-slide material pairs.

    Grows via corner-seeded connected components within bounded corner envelopes
    after excluding OCR text boxes, so larger presenter heads/shoulders are covered
    while chart marks and bottom-center captions are never masked.
    """
    import numpy as np

    from .visual import SETTINGS, changed_blocks

    height, width = SETTINGS["height"], SETTINGS["width"]
    rows, cols = SETTINGS["rows"], SETTINGS["columns"]
    bh, bw = height // rows, width // cols
    pair_blocks = []
    for (ta, tsa, toka, sa), (tb, tsb, tokb, sb) in pairwise(material_entries):
        if tsb - tsa > 30.0 or ta.shape != (height, width) or tb.shape != (height, width):
            continue
        tmask = _text_mask(toka, sa, tb.shape) | _text_mask(tokb, sb, tb.shape)
        nb, md = changed_blocks(ta, tb, tmask, SETTINGS)
        if nb >= 48 or md >= 0.09:
            continue
        delta = (np.abs(tb.astype(np.int16) - ta.astype(np.int16)) > SETTINGS["pixel_delta"]) & ~tmask
        blk = delta.reshape(rows, bh, cols, bw).mean(axis=(1, 3)) > SETTINGS["block_fraction"]
        pair_blocks.append(blk)
    mask = np.zeros((height, width), dtype=bool)
    if len(pair_blocks) < 6:
        return mask
    freq = np.mean(pair_blocks, axis=0)
    corner_specs = (
        ((0, 5, 0, 5), (0, 7, 0, 8)),
        ((0, 5, cols - 5, cols), (0, 7, cols - 8, cols)),
        ((6, rows, 0, 5), (4, rows, 0, 8)),
        ((6, rows, cols - 5, cols), (4, rows, cols - 8, cols)),
    )
    hot = np.zeros((rows, cols), dtype=bool)
    for (sr0, sr1, sc0, sc1), (er0, er1, ec0, ec1) in corner_specs:
        if int((freq[sr0:sr1, sc0:sc1] >= 0.25).sum()) < 3:
            continue
        comp = np.zeros((rows, cols), dtype=bool)
        queue: deque[tuple[int, int]] = deque()
        for r in range(sr0, sr1):
            for c in range(sc0, sc1):
                if freq[r, c] >= 0.25:
                    comp[r, c] = True
                    queue.append((r, c))
        while queue:
            r, c = queue.popleft()
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = r + dr, c + dc
                if er0 <= nr < er1 and ec0 <= nc < ec1 and not comp[nr, nc] and freq[nr, nc] >= 0.18:
                    comp[nr, nc] = True
                    queue.append((nr, nc))
        # Dilate by 1 block inside the same corner envelope to cover moving head/shoulder edges.
        dil = comp.copy()
        for r, c in zip(*np.where(comp)):
            for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                nr, nc = r + dr, c + dc
                if er0 <= nr < er1 and ec0 <= nc < ec1:
                    dil[nr, nc] = True
        hot |= dil
    if 0 < int(hot.sum()) <= (rows * cols) // 4:
        for r, c in zip(*np.where(hot)):
            mask[r * bh : (r + 1) * bh, c * bw : (c + 1) * bw] = True
    return mask


def _caption_thumb_mask(tokens, caption_indices, size, shape, pad=6):
    import numpy as np

    if not caption_indices:
        return np.zeros(shape, dtype=bool)
    selected = [tokens[i] for i in sorted(caption_indices) if 0 <= i < len(tokens)]
    return _text_mask(selected, size, shape, pad=pad) if selected else np.zeros(shape, dtype=bool)


def _content_tokens(tokens, caption_indices, size, pip_mask):
    h_th, w_th = pip_mask.shape
    width, height = max(size[0], 1), max(size[1], 1)
    kept = []
    for index, token in enumerate(tokens):
        if index in caption_indices:
            continue
        left, top, right, bottom = text_bounds(token)
        cx = min(w_th - 1, max(0, int((left + right) / 2 * w_th / width)))
        cy = min(h_th - 1, max(0, int((top + bottom) / 2 * h_th / height)))
        if not pip_mask[cy, cx]:
            kept.append(token)
    return kept


def _is_static_view_repeat(
    prev_thumb,
    curr_thumb,
    prev_time: float,
    curr_time: float,
    prev_tokens,
    curr_tokens,
    size,
    *,
    prev_captions=frozenset(),
    curr_captions=frozenset(),
    pip_mask=None,
    max_gap: float = 90.0,
) -> bool:
    import numpy as np

    from .visual import SETTINGS, changed_blocks

    if curr_time < prev_time or curr_time - prev_time > max_gap:
        return False
    if prev_thumb.shape != curr_thumb.shape:
        return False
    base_pip = pip_mask if pip_mask is not None else np.zeros(curr_thumb.shape, dtype=bool)
    ignore = (
        base_pip
        | _caption_thumb_mask(prev_tokens, prev_captions, size, curr_thumb.shape)
        | _caption_thumb_mask(curr_tokens, curr_captions, size, curr_thumb.shape)
    )
    raw_diff = np.abs(curr_thumb.astype(np.int16) - prev_thumb.astype(np.int16))[~ignore]
    if not raw_diff.size or float(raw_diff.mean()) >= 2.5:
        return False
    nb_c, md_c = changed_blocks(prev_thumb, curr_thumb, ignore, SETTINGS)
    if nb_c > 3 or md_c >= 0.02:
        return False
    text_and_ignore = (
        _text_mask(prev_tokens, size, curr_thumb.shape)
        | _text_mask(curr_tokens, size, curr_thumb.shape)
        | ignore
    )
    outside_nb, _ = changed_blocks(prev_thumb, curr_thumb, text_and_ignore, SETTINGS)
    if outside_nb > OUTSIDE_TEXT_BLOCKS:
        return False
    prev_ctoks = _content_tokens(prev_tokens, prev_captions, size, base_pip)
    curr_ctoks = _content_tokens(curr_tokens, curr_captions, size, base_pip)
    return content_ocr_compatible(prev_ctoks, curr_ctoks)


def _is_incremental_text_edit(
    prev_thumb, curr_thumb, prev_time: float, curr_time: float, prev_tokens, curr_tokens,
    size, *, pip_mask=None,
) -> bool:
    import numpy as np

    from .visual import SETTINGS, changed_blocks

    if curr_time - prev_time > 45.0:
        return False
    if not (_is_text_dense(prev_tokens) and _is_text_dense(curr_tokens)):
        return False
    base_mask = pip_mask if pip_mask is not None else np.zeros(curr_thumb.shape, dtype=bool)
    n_blocks, mean_delta = changed_blocks(prev_thumb, curr_thumb, base_mask, SETTINGS)
    if n_blocks >= 32 or mean_delta >= 0.06:
        return False
    if not (_is_data_screen(prev_tokens) or _is_data_screen(curr_tokens)):
        # On UI, code and document screens the text carries the content; small
        # changes beside it were pointers, hovers, outlines and dropdown edges.
        return True
    # OCR keeps edited text, not a mark drawn beside it; such views still get LFM.
    # Ignore any proven corner presenter PIP so moving heads do not re-trigger LFM on static charts.
    text = (
        _text_mask(prev_tokens, size, curr_thumb.shape)
        | _text_mask(curr_tokens, size, curr_thumb.shape)
        | base_mask
    )
    outside, _ = changed_blocks(prev_thumb, curr_thumb, text, SETTINGS)
    return outside <= OUTSIDE_TEXT_BLOCKS


def _mark_incremental_material_edits(scenes, *, thumbs=None, caption_band=None, cues=None):
    """Mark incremental text edits and static visual material repeats as ocr_only."""
    resolved_thumbs = dict(thumbs) if thumbs is not None else {}
    material_entries = []
    for path, _, data in scenes:
        if data["classification"].get("category") != "material":
            continue
        scene_id = data["scene_id"]
        thumb = resolved_thumbs.get(scene_id)
        if thumb is None:
            thumb = _visual_thumb(path)
            resolved_thumbs[scene_id] = thumb
        material_entries.append(
            (thumb, data["time_seconds"], data["ocr_tokens"], (data["width"], data["height"]))
        )
    pip_mask = _material_pip_mask(material_entries)
    if caption_band is None and len(scenes) >= 12:
        caption_band = detect_caption_band(
            [(data["ocr_tokens"], (data["width"], data["height"])) for _, _, data in scenes]
        )
    spoken = (
        [(c["t"], c["end"], speech_text(c["text"], transcript=True)) for c in cues]
        if cues is not None
        else None
    )
    last_detailed = None
    for _, nearby, data in scenes:
        classification = data["classification"]
        if classification.get("category") != "material":
            last_detailed = None
            continue
        tokens = data["ocr_tokens"]
        size = (data["width"], data["height"])
        at = data["time_seconds"]
        curr_thumb = resolved_thumbs[data["scene_id"]]
        if spoken is not None:
            speech = "".join(line for st, en, line in spoken if st <= at + 4 and en >= at - 4)
        else:
            speech = "".join(
                speech_text(c["text"], transcript=True)
                for c in nearby
                if c["t"] <= at + 4 and c["end"] >= at - 4
            )
        curr_caps = (
            caption_tokens(tokens, size, speech)
            | translated_caption_tokens(tokens, size, speech)
            | band_caption_tokens(tokens, size, caption_band)
        )
        skip = False
        if last_detailed is not None and last_detailed["size"] == size:
            pair_cap_mask = _caption_thumb_mask(
                last_detailed["tokens"], last_detailed["captions"], size, curr_thumb.shape
            ) | _caption_thumb_mask(tokens, curr_caps, size, curr_thumb.shape)
            if _is_text_dense(last_detailed["tokens"]) and _is_text_dense(tokens):
                skip = _is_incremental_text_edit(
                    last_detailed["thumb"],
                    curr_thumb,
                    last_detailed["time"],
                    at,
                    last_detailed["tokens"],
                    tokens,
                    size,
                    pip_mask=pip_mask | pair_cap_mask,
                )
            if not skip:
                skip = _is_static_view_repeat(
                    last_detailed["thumb"],
                    curr_thumb,
                    last_detailed["time"],
                    at,
                    last_detailed["tokens"],
                    tokens,
                    size,
                    prev_captions=last_detailed["captions"],
                    curr_captions=curr_caps,
                    pip_mask=pip_mask,
                    max_gap=90.0,
                )
        if skip and last_detailed is not None:
            classification["evidence_mode"] = "ocr_only"
            classification["same_view_as"] = last_detailed["scene_id"]
        else:
            last_detailed = {
                "thumb": curr_thumb,
                "time": at,
                "scene_id": data["scene_id"],
                "tokens": tokens,
                "captions": curr_caps,
                "size": size,
            }


def _pool_ocr(paths, total, done, report, *, workers, use_cuda, ocr_language="ko"):
    """OCR in spawned workers; returns None when a CUDA worker cannot prove CUDA."""
    check_cancelled()
    results: dict[Path, list] = {}
    # A spawned worker isolates CUDA VRAM and releases 100% of GPU memory on exit
    # before MiniCPM-V / LFM3-VL load on constrained GPUs.
    ctx = multiprocessing.get_context("spawn")
    executor = ProcessPoolExecutor(
        max_workers=workers,
        mp_context=ctx,
        initializer=_ocr_worker_init,
        initargs=(2, use_cuda, ocr_language),
    )
    cancelled = False
    try:
        if use_cuda:
            status = executor.submit(_ocr_worker_status).result()
            if status["device"] != "cuda":
                return None, status
        futures = {executor.submit(_ocr_worker_read, str(p)): p for p in paths}
        for fut in as_completed(futures):
            check_cancelled()
            results[futures[fut]] = fut.result()
            done += 1
            if report:
                report(done, total)
        return results, {"device": "cuda" if use_cuda else "cpu", "reason": None, "fix": []}
    except BaseException:
        cancelled = True
        for proc in list(getattr(executor, "_processes", {}).values()):
            try:
                proc.terminate()
            except OSError:
                pass
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    finally:
        if not cancelled:
            executor.shutdown(wait=True)


def frame_observations(
    frame_dir, times, cues, report, *, use_cuda=None, device=None, ocr_language="ko"
):
    import numpy as np
    from PIL import Image

    paths = [frame_dir / f"t{at:07.1f}.webp" for at in times]
    precomputed: dict[Path, list] | None = None
    can_spawn = _can_spawn()
    unpatched = (
        ocr_engine is _DEFAULT_OCR_ENGINE
        and read_frame_tokens is _DEFAULT_READ_FRAME_TOKENS
    )
    gpu_ocr = (ocr_cuda_available() if use_cuda is None else bool(use_cuda)) and can_spawn and unpatched
    workers = _ocr_workers()
    used = {"device": "cpu", "reason": None, "fix": []}
    if can_spawn and unpatched and (gpu_ocr or (workers > 1 and len(paths) >= 16)):
        unique_paths: list[Path] = []
        prev_bytes: bytes | None = None
        for p in paths:
            cur_bytes = p.read_bytes()
            if prev_bytes is None or cur_bytes != prev_bytes:
                unique_paths.append(p)
            prev_bytes = cur_bytes
        skipped = len(paths) - len(unique_paths)
        if report and skipped:
            report(skipped, len(times))
        fallback = None
        pool_kwargs = {} if ocr_language == "ko" else {"ocr_language": ocr_language}
        if gpu_ocr:
            precomputed, used = _pool_ocr(
                unique_paths,
                len(times),
                skipped,
                report,
                workers=1,
                use_cuda=True,
                **pool_kwargs,
            )
            if precomputed is None:
                fallback = dict(used, device="cpu")
                warn_gpu_ocr(used["reason"], used["fix"])
        if precomputed is None and workers > 1 and len(paths) >= 16:
            precomputed, used = _pool_ocr(
                unique_paths,
                len(times),
                skipped,
                report,
                workers=workers,
                use_cuda=False,
                **pool_kwargs,
            )
        if fallback is not None:
            used = fallback
    if device is not None:
        device.update(used)

    def _new_engine():
        return ocr_engine() if ocr_language == "ko" else ocr_engine(ocr_language=ocr_language)

    engine = None if precomputed is not None else _new_engine()
    spoken = [(c["t"], c["end"], speech_text(c["text"], transcript=True)) for c in cues]
    observations = []
    previous_pixels, anchor_pixels, tokens = None, None, []
    for index, (at, path) in enumerate(zip(times, paths), 1):
        check_cancelled()
        with Image.open(path) as image:
            size = image.size
            pixels = np.asarray(image.convert("RGB"))
        repeated = previous_pixels is not None and np.array_equal(previous_pixels, pixels)
        if not repeated:
            if precomputed is not None and path in precomputed:
                tokens = precomputed[path]
            else:
                if engine is None:
                    engine = _new_engine()
                tokens = read_frame_tokens(engine, path)
        speech = "".join(line for start, end, line in spoken if start <= at + 4 and end >= at - 4)
        captions = caption_tokens(tokens, size, speech)
        translated = set() if captions else translated_caption_tokens(tokens, size, speech)
        current = Observation(path, at, at, 1, size, tokens, captions, translated)
        # An identical image can still change from a caption to independent
        # evidence when it stays on screen outside the matching speech.
        if (
            repeated
            and captions == observations[-1].captions
            and translated == observations[-1].translated_captions
        ):
            prior = observations[-1]
            prior.last = at
            prior.count += 1
        elif anchor_pixels is not None and same_except_captions(
            anchor_pixels, pixels, observations[-1], current
        ):
            prior = observations[-1]
            prior.last = at
            prior.count += 1
        else:
            observations.append(current)
            anchor_pixels = pixels
        previous_pixels = pixels
        if report and precomputed is None:
            report(index, len(times))
    return observations


def selected_scenes(
    video, duration, cues, folder, assets, period=None, *, stage=None, captured=None, gpu_ocr=None,
    ocr_device=None, ocr_language="ko",
):
    times = captured
    if times is None:
        times = capture_candidates(
            video, duration, folder, stage,
            sample_times(duration, cues, period) if period else None,
        )
    if not times:
        return []
    use_gpu_ocr = gpu_ocr_enabled() if gpu_ocr is None else bool(gpu_ocr)
    with (stage("OCR", "gpu" if use_gpu_ocr else "cpu") if stage else nullcontext()) as report:
        observations = frame_observations(
            folder / "frames",
            times,
            cues,
            report,
            use_cuda=use_gpu_ocr,
            device=ocr_device,
            ocr_language=ocr_language,
        )
    obs_thumbs = [_visual_thumb(obs.path) for obs in observations]
    obs_pip_mask = _material_pip_mask(
        [(th, obs.first, obs.tokens, obs.size) for th, obs in zip(obs_thumbs, observations)]
    )
    caption_band = detect_caption_band([(obs.tokens, obs.size) for obs in observations])
    can_reuse_classify = bool(obs_pip_mask.any() or caption_band is not None)
    scenes = []
    thumbs_by_id = {}
    previous_camera = None
    prev_classified = None
    recent_camera_angles: deque[list] = deque(maxlen=6)
    camera_text_counts: Counter[str] = Counter()
    text = {"type": "text", "text": CLASSIFY}
    with (
        (stage("화면 분류", "gpu") if stage else nullcontext()) as report,
        server(assets, "classify", folder) as client,
    ):
        for i, (obs, th) in enumerate(zip(observations, obs_thumbs), 1):
            check_cancelled()
            obs_caps = (
                obs.captions
                | obs.translated_captions
                | band_caption_tokens(obs.tokens, obs.size, caption_band)
            )
            if (
                can_reuse_classify
                and prev_classified is not None
                and prev_classified["size"] == obs.size
                and prev_classified["classification"].get("category") in ("material", "camera")
                and _is_static_view_repeat(
                    prev_classified["thumb"],
                    th,
                    prev_classified["time"],
                    obs.first,
                    prev_classified["tokens"],
                    obs.tokens,
                    obs.size,
                    prev_captions=prev_classified["captions"],
                    curr_captions=obs_caps,
                    pip_mask=obs_pip_mask,
                    max_gap=30.0,
                )
            ):
                classification = dict(prev_classified["classification"])
            else:
                try:
                    classification = ask(
                        client, [local_image(obs.path, max_size=512), text], 64, CLASSIFY_SCHEMA
                    )
                except ValueError as exc:
                    classification = {
                        "category": "unclear",
                        "observations": str(exc),
                    }
                prev_classified = {
                    "thumb": th,
                    "time": obs.first,
                    "tokens": obs.tokens,
                    "captions": obs_caps,
                    "size": obs.size,
                    "classification": dict(classification),
                }
            if report:
                report(i, len(observations))
            camera = classification == {"category": "camera"}
            tokens = obs.camera_tokens if camera else obs.tokens
            if camera and not tokens:
                previous_camera = None
                continue
            if camera:
                key = ocr_key(tokens, obs.size)
                seen_norms = {
                    norm
                    for tok in tokens
                    if (norm := camera_token_norm(tok["text"]))
                }
                if previous_camera:
                    previous_key, previous_row = previous_camera
                    recent_tokens = [tok for angle in recent_camera_angles for tok in angle]
                    if (
                        obs.first - previous_row["classification"]["last_observed_seconds"] <= 8
                        and (
                            key == previous_key
                            or camera_scene_equivalent(
                                recent_tokens or previous_row["ocr_tokens"],
                                tokens,
                                camera_text_counts,
                                size=obs.size,
                            )
                        )
                    ):
                        previous_row["classification"]["last_observed_seconds"] = obs.last
                        previous_row["classification"]["observation_count"] += obs.count
                        camera_text_counts.update(seen_norms)
                        continue
                camera_text_counts.update(seen_norms)
                recent_camera_angles.append(tokens)
            # Retain the original representative timestamp and its speech context.
            nearby = [c for c in cues if c["t"] <= obs.first + 8 and c["end"] >= obs.first - 8]
            classification = dict(classification)
            if obs.count > 1 or camera:
                classification.update(last_observed_seconds=obs.last, observation_count=obs.count)
            scene_id = f"S{len(scenes) + 1:04d}"
            if camera:
                classification["evidence_mode"] = "ocr_only"
            data = {
                "scene_id": scene_id,
                "time_seconds": obs.first,
                "classification": classification,
                "cue_ids": [c["cue_id"] for c in nearby],
                "width": obs.size[0],
                "height": obs.size[1],
                "ocr_tokens": tokens,
                "local_meaning": {},
            }
            scenes.append((obs.path, nearby, data))
            thumbs_by_id[scene_id] = th
            previous_camera = (key, data) if camera else None
    _mark_incremental_material_edits(
        scenes, thumbs=thumbs_by_id, caption_band=caption_band, cues=cues
    )
    return scenes


def resolve_ocr_language(ocr_language: str = "auto", *, speech_language: str | None = None, cues=None) -> str:
    """Resolve 'auto' to 'ko' (Korean+English PP-OCRv5) or 'multi' (50-lang CJK/Latin PP-OCRv6)."""
    if ocr_language in ("ko", "multi"):
        return ocr_language
    if ocr_language != "auto":
        raise ValueError("지원하지 않는 OCR 언어입니다")
    if speech_language and speech_language != "auto":
        return "ko" if speech_language == "ko" else "multi"
    if cues:
        hangul = 0
        other_cjk = 0
        non_ws = 0
        for cue in cues:
            for ch in cue.get("text", ""):
                if ch.isspace():
                    continue
                non_ws += 1
                code = ord(ch)
                if 0xAC00 <= code <= 0xD7A3 or 0x1100 <= code <= 0x11FF or 0x3130 <= code <= 0x318F:
                    hangul += 1
                elif 0x3040 <= code <= 0x30FF or 0x4E00 <= code <= 0x9FFF:
                    other_cjk += 1
        if non_ws > 0:
            if hangul > 0 and hangul >= other_cjk:
                return "ko"
            return "multi"
    return "ko"


def ocr_files(ocr_language: str = "ko"):
    import rapidocr

    if ocr_language not in ("ko", "multi"):
        raise ValueError("지원하지 않는 OCR 언어입니다")
    root = Path(rapidocr.__file__).parent / "models"
    rec_model = (
        "PP-OCRv6_rec_small.onnx"
        if ocr_language == "multi"
        else "korean_PP-OCRv5_rec_mobile.onnx"
    )
    files = {
        "Det": "PP-OCRv6_det_small.onnx",
        "Cls": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "Rec": rec_model,
    }
    missing = [root / p for p in files.values() if not (root / p).is_file()]
    if missing:
        raise ValueError(f"로컬 OCR 모델 필요: {missing}")
    return {role: root / name for role, name in files.items()}


def ocr_engine(threads: int = 2, *, use_cuda: bool = False, ocr_language: str = "ko"):
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    if ocr_language not in ("ko", "multi"):
        raise ValueError("지원하지 않는 OCR 언어입니다")
    resolved_files = ocr_files() if ocr_language == "ko" else ocr_files(ocr_language)
    if ocr_language == "multi":
        rec_params = {
            "Rec.lang_type": LangRec.CH,
            "Rec.ocr_version": OCRVersion.PPOCRV6,
            "Rec.model_type": ModelType.SMALL,
        }
    else:
        rec_params = {
            "Rec.lang_type": LangRec.KOREAN,
            "Rec.ocr_version": OCRVersion.PPOCRV5,
            "Rec.model_type": ModelType.MOBILE,
        }
    params = {
        "Global.text_score": 0.0,
        "Global.log_level": "warning",
        "EngineConfig.onnxruntime.use_cuda": bool(use_cuda),
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        **rec_params,
        **{f"{role}.model_path": str(path) for role, path in resolved_files.items()},
    }
    if use_cuda:
        import onnxruntime as ort

        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls()
        # Cap GPU arena to 2 GiB so OCR runs safely on 4 GiB GPUs.
        params["EngineConfig.onnxruntime.cuda_ep_cfg.gpu_mem_limit"] = 2 * 1024 * 1024 * 1024
    return RapidOCR(params=params)


_DEFAULT_OCR_ENGINE = ocr_engine
_DEFAULT_READ_FRAME_TOKENS = read_frame_tokens


def meanings(client, scenes):
    keys = (
        "observed_facts",
        "speech_relationship",
        "conditions_and_results",
        "uncertainties",
        "ocr_requests",
    )
    ids = [row for _, _, row in scenes]
    cues = {c["cue_id"]: c for _, nearby, _ in scenes for c in nearby}
    content = [
        {
            "type": "text",
            "text": PROMPT + "\n" + json.dumps(list(cues.values()), ensure_ascii=False),
        }
    ]
    for path, _, row in scenes:
        content += [
            {
                "type": "text",
                "text": f"Scene {row['scene_id']} at {row['time_seconds']} seconds",
            },
            local_image(path),
        ]
    result = ask(client, content, 3200, response_schema(ids)).get("analyses", {})
    if set(result) != {row["scene_id"] for row in ids}:
        raise ValueError("로컬 의미 분석 장면 ID 불일치")
    for row in ids:
        value = result[row["scene_id"]]
        if (
            not isinstance(value, dict)
            or set(value) != set(keys)
            or any(
                not isinstance(value[k], list)
                or any(not isinstance(x, str) for x in value[k])
                for k in keys
            )
        ):
            raise ValueError("로컬 의미 분석 필드 불일치")
    for row in ids:
        row["local_meaning"] = result[row["scene_id"]]


def comparable_local_identity(value: dict) -> dict:
    """Normalize local extraction identity for reuse checks (ignoring ocr_device)."""
    return {k: v for k, v in value.items() if k != "ocr_device"}


def build_local_identity(
    video,
    srt,
    duration,
    assets,
    period=None,
    *,
    captured=None,
    ocr_language="auto",
    speech_language=None,
    cues=None,
    video_sha256=None,
    srt_sha256=None,
):
    """Build the canonical local extraction input contract shared by extract() and reuse."""
    from ..media import executable

    files = runtime_files(assets)
    if any(not f.is_file() for f in files):
        raise ValueError(f"화면 분석 모델과 llama-server 설치를 확인하세요: {assets}")
    cue_list = cues if cues is not None else [{"cue_id": i, **c} for i, c in enumerate(read_srt(srt), 1)]
    resolved_ocr = resolve_ocr_language(
        ocr_language, speech_language=speech_language, cues=cue_list
    )
    resolved_ocr_files = ocr_files() if resolved_ocr == "ko" else ocr_files(resolved_ocr)
    gpu_ocr = gpu_ocr_enabled()
    identity = {
        # Records the device that produced this extraction. CPU and CUDA gave the
        # same text and boxes (scores within 1e-4), so a finished extraction is
        # reused on either device and the comparison below leaves this key out.
        "ocr_device": "cuda" if gpu_ocr else "cpu",
        "ocr_weights": {k: file_hash(p) for k, p in resolved_ocr_files.items()},
        "packages": {
            p: _pkg_version(p) for p in ("rapidocr", "onnxruntime", "Pillow", "numpy")
        },
        "ffmpeg": file_hash(executable("ffmpeg")),
        "video": video_sha256 or file_hash(video),
        "srt": srt_sha256 or file_hash(srt),
        "sample_seconds": period,
        "captured_seconds": list(captured) if captured is not None else None,
        "duration": duration,
        "assets": {str(f.relative_to(assets)): file_hash(f) for f in files},
        "implementation": {
            f: file_hash(Path(__file__).with_name(f))
            for f in ("local.py", "scene_evidence.py", "visual.py", "local_prompts.py")
        },
    }
    if resolved_ocr != "ko":
        identity["ocr_language"] = resolved_ocr
    return identity, cue_list, resolved_ocr, gpu_ocr


def extract(
    video,
    srt,
    duration,
    folder,
    assets,
    period=None,
    *,
    stage=None,
    captured=None,
    ocr_language="auto",
    speech_language=None,
):
    check_cancelled()
    if not srt.is_file():
        raise ValueError("STT 자막 SRT 파일이 필요합니다")
    source_file = folder / "scene_data.json"
    contract = folder / "local-input.json"
    previous = read_json(contract) if contract.exists() else None
    if captured is None and previous is not None:
        # GUI retries omit capture once the input contract has been written.
        captured = previous.get("captured_seconds")
    identity, cues, resolved_ocr, gpu_ocr = build_local_identity(
        video,
        srt,
        duration,
        assets,
        period,
        captured=captured,
        ocr_language=ocr_language,
        speech_language=speech_language,
    )

    if previous is not None and comparable_local_identity(previous) != comparable_local_identity(identity):
        raise ValueError("로컬 입력이 변경되었습니다. 새로운 출력 경로를 사용하세요")
    receipt = folder / "extraction.json"
    if source_file.exists():
        data = read_json(source_file)
        if (
            not contract.exists()
            or not receipt.exists()
            or digest(data) != read_json(receipt)["sha256"]
        ):
            raise ValueError(
                "로컬 추출 해시를 확인할 수 없습니다. 새 출력 경로를 사용하세요"
            )
        return data
    write_json(contract, identity)
    used = {}
    scenes = selected_scenes(
        video,
        duration,
        cues,
        folder,
        assets,
        period,
        stage=stage,
        captured=captured,
        gpu_ocr=gpu_ocr,
        ocr_device=used,
        ocr_language=resolved_ocr,
    )
    if used.get("device", identity["ocr_device"]) != identity["ocr_device"]:
        # The worker could not prove CUDA and OCR ran on CPU instead.
        identity["ocr_device"] = used["device"]
        write_json(contract, identity)
    detailed = [item for item in scenes if item[2]["classification"].get("evidence_mode") != "ocr_only"]
    if detailed:
        with (
            (stage("화면 의미 분석", "gpu") if stage else nullcontext()) as report,
            server(assets, "meaning", folder) as client,
        ):
            for start in range(0, len(detailed), 4):
                check_cancelled()
                group = detailed[start : start + 4]
                try:
                    meanings(client, group)
                except ValueError:
                    # Small groups keep the same model and source, and each ID is checked.
                    for entry in group:
                        meanings(client, [entry])
                if report:
                    report(start + len(group), len(detailed))
    result = {
        "duration_seconds": duration,
        "cues": cues,
        "scenes": [row for _, _, row in scenes],
        "remote_visual_analysis": False,
    }
    write_json(receipt, {"sha256": digest(result)})
    write_json(source_file, result)
    return result
