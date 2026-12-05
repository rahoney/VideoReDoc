<div align="center">

![VideoReDoc Hero Banner](assets/hero-banner.jpg)

# VideoReDoc

**Turn long videos into self-contained, source-verified knowledge documents — combining local GPU visual extraction with text-only LLM synthesis.**

<p>
  <b>English</b> &nbsp;|&nbsp; <a href="README.ko.md">한국어 (Korean)</a>
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.14" />
  <img src="https://img.shields.io/badge/TypeScript-React%2019%20%2B%20Vite-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript React" />
  <img src="https://img.shields.io/badge/Local%20AI-Whisper%20%C2%B7%20RapidOCR%20%C2%B7%20llama.cpp-086d55?style=flat-square" alt="Local AI" />
  <img src="https://img.shields.io/badge/CUDA-12%2B%20(4%20GiB%2B%20VRAM)-76B900?style=flat-square&logo=nvidia&logoColor=white" alt="CUDA 12+" />
  <img src="https://img.shields.io/badge/Platform-Linux%20%2F%20WSL2%20x86__64-162e29?style=flat-square&logo=linux&logoColor=white" alt="Linux WSL2" />
  <img src="https://img.shields.io/badge/Privacy-Zero%20Remote%20Image%20Upload-0f766e?style=flat-square" alt="Zero Remote Image Upload" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL%20v3-1d5f9e?style=flat-square" alt="License: AGPL v3" /></a>
</p>

[About](#-about-videoredoc) ·
[Key Features](#-key-features) ·
[Why VideoReDoc?](#-why-videoredoc) ·
[Architecture & Tech Stack](#-architecture--tech-stack) ·
[Outputs & Web UI](#-outputs--local-web-ui) ·
[Installation](#-requirements--installation) ·
[Usage](#-usage)

</div>

---

## 📖 About VideoReDoc

Videos pack valuable information not only into spoken narration and dialogue, but also into **on-screen charts, tables, code, software UI settings, formulas, and diagrams**.

**VideoReDoc** extracts and filters speech and visual evidence **locally on your GPU**, then sends **only compact structured text** (zero raw frames) to a terminal AI CLI to produce a **standalone knowledge package** (`knowledge.md`, `data.json`, `evidence.jsonl`, cited `.webp` frames, and interactive `graphs.html`). It works across **virtually any kind of video**—lectures, interviews, storytelling, general talks, and screen-heavy technical sessions—opening up flexible ways to use your video library:

- **Understand without rewatching**: Capture the full flow, claims, numbers, and steps without omissions so you can read and grasp everything without opening the video again.
- **Ask & learn with conversational AI**: Drop the generated files (`knowledge.md`, `data.json`, `evidence.jsonl`) into ChatGPT, Claude, Gemini, or any LLM to have accurate conversations and Q&A grounded in the video—especially effective for screen-critical topics like **stock/financial chart analysis, coding, and software tutorials**.
- **Searchable, timestamped video archiving**: Archive videos as structured documents so you can instantly find *which video* and *exact timestamp* covered a specific topic, number, or explanation.
- **Lossless-intent comprehensive summaries**: Ideal whenever you want a thorough, verifiable summary that leaves nothing important behind.

---

## ✨ Key Features

| Area | Highlights |
|---|---|
| 🔒 **Zero Remote Image Upload** | Videos, audio tracks, and captured frames stay 100% on your machine. Only structured transcripts, OCR text, and local visual observations leave the device. |
| 🎯 **Smart 2-Stage Local Visual Gating** | Grayscale change blocks, corner PIP presenter-motion masking, and multi-angle camera/ad deduplication precede `MiniCPM-V` classification, so `LFM3-VL` analyzes **only distinct data slides** (charts, tables, UI, code). |
| 🧩 **4 GiB+ VRAM Isolated GPU Workers** | RapidOCR runs inside an isolated CUDA worker (2 GiB cap) and releases 100% of VRAM upon exit before `llama-server` loads local VLMs sequentially. |
| ⚡ **Lossless Packing & Prompt Caching** | Dictionary + bounded delta OCR compression trims token overhead, ≥30 min videos auto-split into ≤25 min overlapping windows, and shared window context is cached across 3-pass synthesis. |
| ✅ **Source Citations & Automated Fact Checks** | 3-pass grounded synthesis (`Ledger → Draft → Audit`) attaches `cue_ids`/`scene_ids` to every block, table, and chart, followed by automated number/unit/date cross-checking (`verify.py`). |
| 🎬 **Subtitle Generator & Translator (`.srt`)** | Switch between **Knowledge Document** and **Subtitle Generator** at the top of the Workspace to extract `.srt` files locally (with zero remote AI calls when keeping the original language) or translate into 12 languages with exact timestamp preservation, saved directly to your export folder root (`<video>.<lang>.srt`) with 1-click download. |
| 🖥️ **12-Language Web GUI & Startup CLI Check** | Built-in React workspace & reader in 12 languages (English, Korean, Japanese, Simplified/Traditional Chinese, Spanish, French, German, Portuguese, Indonesian, Turkish, and Arabic RTL), parallel startup AI CLI check & model setup modal, 22 topic / 4 format / 9 screen tags with batch apply-to-all, real-time progress, and automatic Windows export folder sync. |

---

## 🏆 Why VideoReDoc?

![VideoReDoc vs Existing Video Summarization Approaches](assets/comparison.svg)

| Dimension | Transcript-Only Summarizers | Cloud VLM (All Frames) | **VideoReDoc (Hybrid Local-First)** |
|---|---|---|---|
| **Charts, Tables, Code & UI** | ❌ Misses screen-only numbers and settings | △ Sparse sampling can skip key slides | ✅ Change detection + OCR coordinates + local VLM |
| **Presenter / Ad / Duplicate Filtering** | N/A | ❌ Sends redundant presenter cuts & banners | ✅ Corner PIP masking + multi-angle merge + VLM gate |
| **Media & Frame Privacy** | Text only | ❌ Uploads hundreds/thousands of raw frames | ✅ **0 images uploaded** (100% local visual extraction) |
| **Token & Cost Efficiency** | High | ❌ Heavy image-token cost on long videos | ✅ Lossless OCR compression + 3-pass prompt caching |
| **Long-Video Stability (1h+)** | △ Context dilution & late omissions | ❌ Frequent context / image-count limits | ✅ ≤25m auto-windowing + 3–5m overlap + re-split |
| **Fact & Citation Verification** | ❌ Manual hallucination check | ❌ Weak traceability back to frames | ✅ Per-block `cue_ids`/`scene_ids` + automated verifier |
| **Deliverables** | Plain summary text | Unstructured markdown | ✅ `knowledge.md` + `data.json` + `evidence.jsonl` + `.webp` + `graphs.html` |

---

## 🏗️ Architecture & Tech Stack

![VideoReDoc Hybrid Architecture](assets/architecture.svg)

### Tech Stack

| Layer | Languages, Frameworks & Models | Role & Design Notes |
|---|---|---|
| **Backend & Pipeline** | **Python 3.14**, SQLite, `ThreadingHTTPServer`, **FFmpeg 9** | Media probing, WebP frame extraction, persistent job queue, hash-verified resume |
| **Local Web GUI & Reader** | **TypeScript 6**, **React 19**, **Vite 8**, **Tailwind CSS 4**, TanStack Query, `react-markdown` (GFM) | Workspace mode switcher (**Knowledge Document** / **Subtitle Generator**), multi-video queue, live progress bars, TOC/citation reader, 12-language UI (incl. Arabic RTL), startup AI CLI onboarding & connection modal |
| **Local Speech-to-Text** | **faster-whisper (`large-v3`)**, CTranslate2, PyAV | Local STT by default (32s chunked VAD + gap re-ASR across 11 languages) with optional external `.srt` or embedded text subtitle fallback |
| **Visual Change Gating** | OpenCV, Pillow, `imagehash`, Shapely, `pyclipper` | 120s grayscale change blocks + 30s sweep, corner PIP motion masking, multi-angle camera & ad merging |
| **Local GPU OCR** | **RapidOCR** (`PP-OCRv6 det`, `mobile cls`, `korean_PP-OCRv5` / `PP-OCRv6_rec_small`), `onnxruntime-gpu` | Auto-switches between Korean and 50-language multilingual recognition models inside an isolated `spawn` CUDA worker (2 GiB VRAM cap, 100% VRAM release on exit, CPU fallback) |
| **2-Stage Local VLMs** | **llama.cpp (`llama-server`)**, **MiniCPM-V-4.7-1B** (`Q4_K_M`), **LFM3-VL-2B** (`Q4_K_M`) | Stage 1 classifies `camera` vs `material`; Stage 2 extracts structured JSON facts & speech links only for `material` |
| **Remote Text Synthesis** | **Codex CLI** (`gpt-6.2-sol`, `gpt-6.1-terra`), **Claude Code** (`sonnet-5.5`, `opus-5.5`), **Antigravity CLI** (`gemini-4-hydrogen`, `gemini-4-neon`) | Lossless OCR packing, auto-windowing, 3-pass (`Ledger → Draft → Audit`), Claude 1h cache / Codex `seed + fork` |
| **Verification & Export** | `verify.py`, Node.js 20+ (`micromark` GFM link rewriter) | Cross-checks document metrics vs raw OCR/STT, generates SHA-256 export manifests |

<details>
<summary><b>Compact Dataflow Diagram (Mermaid)</b></summary>

```mermaid
flowchart TD
    V[Video File / Optional SRT] --> A[FFmpeg 16 kHz Audio / Embedded Subtitle Check]
    V --> F[Change Detection + PIP Mask + Multi-Angle Merge]
    A --> STT[faster-whisper large-v3]
    F --> OCR[RapidOCR Isolated CUDA Worker]
    OCR --> CLS{MiniCPM-V 4.7 1B<br/>Scene Gate}
    CLS -->|camera: presenters / subtitles / ads| SKIP[Skip VLM]
    CLS -->|material: charts / tables / UI / code| LFM[LFM3-VL 2B Structured Analysis]
    STT --> PACK[Lossless OCR Packing & ≤25m Windowing]
    OCR --> PACK
    LFM --> PACK
    PACK --> P1[Pass 1 · Evidence Ledger]
    P1 --> P2[Pass 2 · Independent Draft]
    P2 --> P3[Pass 3 · Audit & Repair]
    P3 --> VER[verify.py Automated Fact Check]
    VER --> OUT[knowledge.md · data.json · evidence.jsonl · graphs.html]
```

</details>

---

## 📦 Outputs & Local Web UI

Completed **Knowledge Document** jobs output a clean, reader-facing package separated from temporary logs/intermediate caches, and automatically sync to Windows `%USERPROFILE%\Downloads\VideoReDoc_Result_Extract` by default. **Subtitle Generator** jobs export a single `<video>.<lang>.srt` file directly into the export folder root (with automatic `-2`, `-3` collision safety and 1-click download in the queue).

| File | Purpose |
|---|---|
| `knowledge.md` | Standalone document with TOC, tables, and cited frame links (distinguishing observations, speaker claims, and verified steps) |
| `data.json` | Structured sections (`sections[].blocks[]`), tables, chart definitions, citation IDs (`cue_ids`, `scene_ids`), and `evidence_checks` |
| `evidence.jsonl` | Timestamped raw speech cues (`cue`), OCR/VLM observations (`scene`), and first-pass ASR records (`asr_first_pass`) |
| `images/t*.webp` | Captured key visual slides referenced by the document |
| `graphs.html` | Self-contained local interactive charts & value tables (generated when quantitative series are verified) |
| `export_manifest.json` | File inventory, role mapping, and SHA-256 integrity hashes |
| `<video>.<lang>.srt` | *(Subtitle Generator mode)* Standalone UTF-8 SRT subtitle file exported directly to the export folder root |

### Local Web Workspace & Document Reader Preview

> Screenshots below were captured directly from the live VideoReDoc web app using **100% synthetic sample data**.

<table>
  <tr>
    <td width="50%" valign="top">
      <b>Workspace (12-language switcher &amp; model check in header)</b><br/>
      Drag-and-drop batch queue, verified synthesis model selector, live 8-stage progress bars, and disk capacity monitor.
      <br/><br/>
      <img src="assets/gui-workspace.png" alt="VideoReDoc Web Workspace Preview" />
    </td>
    <td width="50%" valign="top">
      <b>Document Reader</b><br/>
      Time-indexed TOC, structured prose &amp; tables, interactive source citation drawer, and Markdown/JSON/JSONL downloads.
      <br/><br/>
      <img src="assets/gui-reader.png" alt="VideoReDoc Document Reader Preview" />
    </td>
  </tr>
</table>

---

## ⚙️ Requirements & Installation

### System Requirements

| Component | Requirement | Notes |
|---|---|---|
| **OS** | Linux / WSL2 (`x86_64`) | On Windows, WSL2 Ubuntu is recommended |
| **Python** | **3.14** | Tested with pinned `requirements.txt` |
| **Node.js** | **20.19+ or 22.12+** | Builds the web UI and runs GFM export link rewriting |
| **Media Tools** | **FFmpeg 9 / ffprobe** | Must include WebP encoder and be on `PATH` |
| **GPU (Recommended)** | **NVIDIA GPU (4 GiB+ VRAM)** + **CUDA 12+ driver** | Minimum CUDA 12 (compatible with CUDA 13/14 drivers; `setup_assets.py` provides CUDA 12/13 `llama-server` binaries; CPU fallback supported) |
| **Disk Space** | **~8–10 GB free** | Includes ~6.2 GB of local models & runtimes in `data/o-assets/` |
| **Remote Synthesis CLI** | Signed-in **Codex CLI (`codex`)**, **Claude Code (`claude`)**, or **Antigravity CLI (`agy`)** | Required in your terminal `PATH` for the final text synthesis stage (no separate API key setup needed; `--prepare-only` runs completely offline without any remote CLI) |

> **💡 WSL Path Recommendation**: Clone and install inside the **Linux native filesystem** (e.g., `~/projects/VideoReDoc`), not `/mnt/c/...`. Frame extraction and model loading are drastically faster and avoid symlink/permission/file-lock issues. Only final exported packages are copied to your Windows folder.

### Quick Install (Recommended)

```bash
# Clone into a Linux native path and run the one-command installer
git clone https://github.com/rahoney/VideoReDoc.git ~/projects/VideoReDoc
cd ~/projects/VideoReDoc && ./scripts/install.sh
```

[install.sh](scripts/install.sh) checks prerequisites (Python 3.14, FFmpeg, Node.js, GPU, AI CLIs), creates `.venv`, registers `vrd` / `videoredoc`, downloads & SHA-256 verifies local AI assets (`data/o-assets/`, ~6.2 GB) via [setup_assets.py](scripts/setup_assets.py), auto-configures GPU OCR when an NVIDIA GPU is detected, and builds the web UI. Run `./scripts/install.sh --check` anytime to inspect prerequisites without modifying files.

<details>
<summary><b>Manual Step-by-Step Setup</b></summary>

```bash
# 1. Create a Python 3.14 virtual environment, install dependencies & register `vrd` / `videoredoc`
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
python -m pip check

# 2. Download & SHA-256 verify local models, RapidOCR, llama-server, and Whisper (~6.2 GB)
python3 scripts/setup_assets.py          # verify only: --check

# 3. Build the local web workspace & document reader
npm ci --prefix web && npm run build --prefix web
```

</details>

---

## 🚀 Usage

### 1. Local Web GUI (Recommended)

- **Windows (WSL)**: Double-click **`Start VideoReDoc.cmd`** in the repository folder — it starts the local server and opens `http://localhost:8766` automatically (no extra setup required; if cloned in WSL Linux, open `\\wsl$\<Distro>\home\<user>\projects\VideoReDoc` in Explorer or pin a desktop shortcut).
- **Linux / Terminal**:
  ```bash
  vrd gui
  ```
  Then open `http://localhost:8766` (the server checks Codex / Antigravity / Claude CLI connectivity in parallel at startup; defaults to **English**, with a 12-language selector in the top bar that syncs the default output language, and a top mode bar to switch between **Knowledge Document** and **Subtitle Generator**).

### 2. CLI Quick Start

Pass a video path directly to `vrd` — no subcommand required:

```bash
vrd "lecture.mp4" --out library/sample
```

<details>
<summary><b>Advanced CLI Examples &amp; Options</b></summary>

```bash
# Supply an existing subtitle file (.srt) to skip local STT
vrd "workshop.mp4" --srt "workshop.srt" --out library/workshop

# Choose a synthesis model and add topic/format/screen hints
vrd "seminar.mp4" \
  --out library/seminar \
  --synthesis-profile codex \
  --topic it_dev --format lecture --screen diagram --screen chart

# Local-only extraction & windowing plan (no remote CLI calls)
vrd "seminar.mp4" --out library/seminar --prepare-only

# Generate standalone .srt subtitles locally (no remote AI call) or translate to a target language
vrd subtitle "lecture.mp4" --out library/subs
vrd subtitle "lecture.mp4" --out library/subs --output-language ko
vrd subtitle "lecture.mp4" --srt "lecture.en.srt" --out library/subs --output-language zh-Hant

# Export finished deliverables or search saved records
vrd export library/seminar
vrd search library/seminar "timeout"
```

| Flag | Default | Description |
|---|---|---|
| `--out PATH` | *(required)* | Working directory for extracted intermediates and output documents (or `.srt` output folder for `vrd subtitle`) |
| `--srt PATH` | none | Use an external `.srt` file (skips local STT; translates directly in `vrd subtitle`) |
| `--language` | `auto` | Video speech language (`auto`, `en`, `ko`, `ja`, `zh`, `es`, `fr`, `de`, `pt`, `id`, `tr`, `ar`) |
| `--output-language` | `ko` (`original` for `vrd subtitle`; Web UI syncs with UI language) | Final document or subtitle language (`original` in subtitle mode, or `en`, `ko`, `ja`, `zh-Hans`, `zh-Hant`, `es`, `fr`, `de`, `pt`, `id`, `tr`, `ar`) |
| `--ocr-language` | `auto` | OCR model selection (`auto`, `ko`, `multi`) |
| `--synthesis-profile` | `codex` | Remote CLI model (`codex`, `codex-terra-medium`, `claude-sonnet`, `claude-opus-low`, `gemini-hydrogen-medium`, `gemini-neon-low`) |
| `--sample-seconds {60,120}` | none | Keep full transcript while sampling frames at fixed intervals + window boundaries |
| `--prepare-only` | `false` | Run local extraction & planning only (re-run without this flag to resume synthesis) |
| `--use-local-stt` | `false` | Force local `faster-whisper` even when embedded text subtitles exist |
| `--ko-correction` | `false` | Run an extra Codex pass on suspect Korean STT segments |

*(Aliases: `videoredoc`, `vrd document ...`, and `python -m videoknow ...` are all supported.)*

</details>

---

## 📄 License

VideoReDoc is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see [LICENSE](LICENSE) for full terms.

External models and runtime binaries downloaded at install time by [setup_assets.py](scripts/setup_assets.py) (`faster-whisper`, `RapidOCR`, `llama.cpp`, `MiniCPM-V`, `LFM3-VL`) are not bundled in this repository and remain subject to their respective upstream licenses.
