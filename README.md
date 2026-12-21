<div align="center">

![VideoReDoc Hero Banner](assets/hero-banner.jpg)

# VideoReDoc

**Turn long videos into documents you can read instead of rewatching.**

<p>
  <b>English</b> &nbsp;|&nbsp; <a href="README.ko.md">한국어 (Korean)</a>
</p>

<p>
  <a href="https://github.com/rahoney/VideoReDoc/releases"><img src="https://img.shields.io/github/v/release/rahoney/VideoReDoc?style=flat-square&label=Release&color=086d55" alt="Latest Release" /></a>
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.14" />
  <img src="https://img.shields.io/badge/TypeScript-React%2019%20%2B%20Vite-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript React" />
  <img src="https://img.shields.io/badge/Local%20AI-Whisper%20%C2%B7%20RapidOCR%20%C2%B7%20llama.cpp-086d55?style=flat-square" alt="Local AI" />
  <img src="https://img.shields.io/badge/CUDA-12%2B%20(4%20GiB%2B%20VRAM)-76B900?style=flat-square&logo=nvidia&logoColor=white" alt="CUDA 12+" />
  <img src="https://img.shields.io/badge/Platform-WSL2%20%2F%20Linux%20%2F%20Apple%20Silicon-162e29?style=flat-square" alt="WSL2, Linux, Apple Silicon" />
  <img src="https://img.shields.io/badge/Modes-Knowledge%20%C2%B7%20Visual%20%C2%B7%20Subtitle-0d9488?style=flat-square" alt="3 Modes" />
  <img src="https://img.shields.io/badge/Privacy-Videos%20Stay%20on%20Your%20PC-0f766e?style=flat-square" alt="Videos stay on your PC" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL%20v3-1d5f9e?style=flat-square" alt="License: AGPL v3" /></a>
</p>

[Outputs & Preview](#3-output-modes--built-in-ai-chat) ·
[Features & Comparison](#key-features) ·
[Architecture](#architecture--tech-stack) ·
[Installation](#requirements--installation) ·
[Usage](#usage)

</div>

---

## About VideoReDoc

VideoReDoc turns speech and on-screen content into **knowledge documents** you can read without rewatching the video. It works with lectures, interviews, stories, talks, and screen-heavy technical sessions.

It also captures what appears only on screen: charts, tables, graphs, code, software UI, formulas, and diagrams.

Study a range of topics systematically and ask AI questions about your documents. Connect ideas across videos, compare where they agree and disagree, check the evidence, and develop new insights.

> **What's New**: Paste a YouTube link to download and process videos directly, and update VideoReDoc and the YouTube download engine in one click from the web UI with automatic rollback ([Releases](https://github.com/rahoney/VideoReDoc/releases)).

> **Want to start right away?** See [Installation](#requirements--installation) and [Usage](#usage) at the bottom of this page. Use `bash scripts/install.sh` on Windows WSL2, Linux and Apple Silicon Macs.

### Knowledge document: a record that replaces the video

The document alone is enough to archive a video. Hand it to a conversational AI and you can find which video contains what information, ask questions, study, and more.

### Visual study document: key screens at a glance

Each document brings together key screens and takeaways in an easy-to-skim format.

### Subtitles: when you only need subtitles

Generate only the subtitles (`.srt`), in the original language or translated into 12 languages.

### Library search and AI chat: finding things as videos pile up

Passing documents to an AI one by one gets hard to manage as videos accumulate. The built-in AI chat lets you ask which video contains what, then talk about that video directly. It searches by meaning as well as by words, so a question phrased differently from the video can still find the right part. The search runs on your PC: questions on the CPU, and new documents are indexed on the GPU while no video is being processed.

### Make, listen, and share: turning documents into study material

From the chat's **Make** menu, one click turns the chosen videos into a summary, detailed notes, a briefing report, Q&A, slides, a mind map, an infographic, flashcards, a quiz, or a guided study session. Audio overviews, briefings, interviews, and debates are spoken by local voices or a speech API and saved as MP3. You can attach your own files and web pages to a conversation, save groups of videos as named sets, and send any answer to Slack, Discord, Telegram, or Notion.

### Processed on your PC, with the AI you choose

Source videos, audio tracks, and captured frames are processed only on your PC and are never uploaded to the cloud. AI models receive text such as transcripts, OCR, visual notes and, if you enable a speech API, scripts. Use signed-in AI CLIs (Codex, Claude, Antigravity), API models (OpenAI-compatible, Anthropic, Gemini), or local LLMs (Ollama, LM Studio).

---

## 3 Output Modes & Built-in AI Chat

![VideoReDoc 3-in-1 Local Video-to-Knowledge Workflow](assets/workflow-overview-en.png)

Switch modes at the top of the **Workspace**, then search and converse with your entire library inside **Documents**:

| Mode / Feature | Best For | Deliverables |
|---|---|---|
| 📘 **Knowledge Document** | Lossless-intent archiving, fact-checked study, and feeding grounded context to AI | `knowledge.md`, `data.json`, `evidence.jsonl`, `images/*.webp`, `graphs.html` |
| 🎨 **Visual Study Document** | Fast, magazine-style reading for **study, briefing, and team sharing** with inline slides & lightbox zoom | responsive `visual.html`, `visual.json`, `images/*.webp` |
| 🎬 **Subtitle Generator (`.srt`)** | Standalone `.srt` extraction or 12-language timestamp-preserving translation | `<video>.<lang>.srt` in export root |
| 💬 **Library Search & AI Chat** | Asking questions, comparing multiple videos, fact-checking, and turning documents into study material, audio, and shareable answers | Chat answers with interactive charts, KPI cards, and Mermaid diagrams; slides, flashcards, quizzes, infographics, and MP3 audio overviews from the **Make** menu; `artifact:*` files saved to the export folder |

How each mode is processed is described in [Pipeline by Mode](#pipeline-by-mode).

---

## Outputs & Local Web UI

### From Video to Document (Sample)

> A chart that appears only on screen becomes a cited, timestamped table in `knowledge.md`. All content in this image is synthetic sample data.

![Sample: on-screen chart converted into a cited knowledge document table](assets/sample-before-after.svg)

### Local Web Workspace & Document Reader Preview

> All four images are screenshots of the live VideoReDoc web app captured with **100% synthetic sample data** (switch among 12 UI languages from the header). The AI Chat answer text is a demo example.

**Workspace**<br/>Knowledge / Subtitle / Visual mode tabs, drag-and-drop batch queue, live per-stage progress bars, disk capacity monitor, and export folder.

![VideoReDoc Web Workspace Preview](assets/gui-workspace.png)

**Document Reader**<br/>Time-indexed TOC, structured prose & tables, interactive source citation drawer, and 1-click `.zip` document bundle download.

![VideoReDoc Document Reader Preview](assets/gui-reader.png)

**Visual Study Document (`visual.html`)**<br/>Opens right in the Documents view: magazine-style layout with sticky TOC, key charts, key-takeaway callouts, and structured comparison tables.

![VideoReDoc Visual Study Document Preview](assets/gui-visual-doc.png)

**Built-in AI Chat & Interactive Charts**<br/>Multi-thread Q&A over your documents with KPI cards, comparison tables, charts matched to the data (bar, waterfall, treemap, bubble, heatmap, and more), colored callouts, and `[1]`/`[W1]` source chips that open the cited section.

![VideoReDoc Built-in AI Chat Preview](assets/gui-chat.png)

### AI Chat Toolkit

> The chat reads your video documents plus anything you attach, makes study material from them in one click, and lets you keep or send the result.

![AI Chat toolkit: inputs, the Make menu, and where results go](assets/chat-toolkit.svg)

| Feature | What it does |
|---|---|
| 🧰 **Make menu** | Reads every section of the chosen videos, not just search hits (an outline of each video when the whole library is the target). **Write**: Summary · Detailed notes · Briefing report · Q&A. **Visual**: Slides (full screen, save as HTML) · Mind map (save PNG/SVG) · Infographic poster (save PNG/SVG). **Learn**: Flip-card flashcards · Scored multiple-choice quiz · *Study with me* (a tutor that asks one question at a time). |
| 🎧 **Audio overview** | **Listen**: a two-host overview, a one-voice news-style briefing, an interview, or a three-voice debate. The chat model writes a script. Local Qwen3-TTS waits for video processing to finish. A speech API can read the script during video processing. Both options produce MP3. |
| 📎 **Attachments** | Attach files or links to a conversation and cite them as `[F1]`, `[F2]`: PDF (scanned pages via OCR), Word, PowerPoint, Excel, HWPX, EPUB, HTML, any text file, images (local OCR), and web pages. Up to 20 per conversation and 30 MB per file; only the extracted text is kept, and deleting the conversation deletes it. |
| 🗂️ **Video sets & target** | Choose which videos a chat is about, or save a group as a named set (e.g. a lecture series) and pick it again later. Sets follow re-made documents and point out videos that were deleted. |
| 📤 **Send an answer** | Send any answer to **Slack**, **Discord** (webhook), **Telegram** (bot), or **Notion** (each answer becomes a page). Long answers are split into several messages, and an audio overview's MP3 goes along to Discord and Telegram within their size limits. Connection details stay in a file on your PC that only you can read. |
| ⚙️ **AI chat settings** | Write standing instructions once (tone, length, format, role, focus; up to 2,000 characters) and every chat follows them. Connect one speech API (OpenAI-compatible, Gemini, or ElevenLabs). The app saves the key in `.env` and tests three voices. After the check, select **Speech API** to send script text to that service. |
| 🔎 **Citation preview** | Hover a `[1]`, `[W1]`, or `[F1]` mark to preview the cited video section, web page, or attachment. |

### Output Files

Completed **Knowledge Document** jobs output a clean, reader-facing package separated from temporary logs/intermediate caches, and automatically sync to `VideoReDoc_Result_Extract` by default. Each document gets its own folder whose name starts with a mode prefix localized to its output language across all 12 languages — for example `[Knowledge Doc] <video>` / `[Visual Doc] <video>` in English or `[지식화 문서] <video>` / `[시각화 문서] <video>` in Korean — so the two kinds are easy to tell apart. In **Documents**, **Open Output Folder** opens it in your file manager and **Download Docs (.zip)** downloads `knowledge.md`, `data.json`, and `evidence.jsonl` in one file. **Subtitle Generator** jobs export a single `<video>.<lang>.srt` file directly into the export folder root (with automatic `-2`, `-3` collision safety and 1-click download in the queue).

```text
<export folder>/
├── knowledge.md          # Knowledge Document
├── data.json
├── evidence.jsonl
├── graphs.html
├── export_manifest.json
├── images/
│   └── t*.webp           # cited key slides
├── visual.html           # Visual Study mode (with visual.json)
├── <video>.<lang>.srt    # Subtitle Generator mode
└── <artifact>.html       # AI Chat artifacts (.svg, code files, ...)
```

| File | Purpose |
|---|---|
| `knowledge.md` | Standalone document with TOC, tables, and cited frame links (distinguishing observations, speaker claims, and verified steps) |
| `data.json` | Structured sections (`sections[].blocks[]`), tables, chart definitions, citation IDs (`cue_ids`, `scene_ids`), and `evidence_checks` |
| `evidence.jsonl` | Timestamped raw speech cues (`cue`), OCR/VLM observations (`scene`), and first-pass ASR records (`asr_first_pass`) |
| `images/t*.webp` | Captured key visual slides referenced by the document |
| `graphs.html` | Self-contained local interactive charts & value tables (generated when quantitative series are verified) |
| `export_manifest.json` | File inventory, role mapping, and SHA-256 integrity hashes |
| `visual.html` / `visual.json` | *(Visual Study mode)* Self-contained responsive editorial study page with sticky TOC, lightbox slides, tables, glossary, and collapsible transcript |
| `<video>.<lang>.srt` | *(Subtitle Generator mode)* Standalone UTF-8 SRT subtitle file exported directly to the export folder root |
| `<artifact>.html / .svg / ...` | *(AI Chat artifacts)* Standalone charts, web pages, SVG illustrations, or code files generated in AI Chat and saved to the export folder root |

---

## Key Features

<table>
<thead><tr><th width="28%" align="left">Area</th><th width="72%" align="left">Highlights</th></tr></thead>
<tbody>
<tr><td>🔒 <b>Zero Remote Image Upload</b></td><td>Videos, audio tracks, and captured frames stay 100% on your machine. Remote models receive text, including scripts if you enable a speech API.</td></tr>
<tr><td>🎯 <b>Smart 2-Stage Local Visual Gating</b></td><td>Grayscale change blocks, corner PIP presenter-motion masking, perceptual dedup, and <code>MiniCPM-V</code> classification filter out presenter faces, ads, subtitles, and intros. Knowledge mode runs <code>LFM3-VL</code> on distinct data slides; Visual mode skips <code>LFM3-VL</code> for rapid ~1-minute visual prep.</td></tr>
<tr><td>🧩 <b>Isolated OCR on NVIDIA GPUs</b></td><td>RapidOCR runs inside an isolated CUDA worker (2 GiB cap) and releases 100% of VRAM upon exit before <code>llama-server</code> loads local VLMs sequentially.</td></tr>
<tr><td>⚡ <b>Prompt Caching &amp; Token Efficiency</b></td><td>Lossless OCR packing, auto-windowing (≤25m), <code>CACHE_BREAK</code> bit-identical static prefix KV caching (Claude 1h / Anthropic / OpenAI / Gemini), chat history observation masking, rolling episodic thread memory, and fast-path intent routing.</td></tr>
<tr><td>✅ <b>Source Citations, Auto-Repair &amp; Fact Checks</b></td><td>3-pass grounded synthesis + <code>verify.py</code> for Knowledge docs; automatic <code>InputLimit</code> window splitting and JSON/schema repair across Knowledge, Visual, Subtitle, and Custom API jobs.</td></tr>
<tr><td>🔌 <b>Built-in CLIs + UI Custom API / Local LLM Setup</b></td><td>Use signed-in <b>Codex</b> (<code>Sol / Terra / Luna</code>), <b>Antigravity</b> (<code>Carbon / Neon / Hydrogen / Helium</code>), and <b>Claude</b> (<code>Opus / Sonnet / Haiku</code>), or add up to <b>3 Custom API / Local LLM slots</b> (OpenAI-compatible, Anthropic, Gemini, <b>Ollama / LM Studio</b>) in <b>Model Setup</b> (auto-saved to <code>.env</code>). For quality, document synthesis limits selection to recommended (<code>Sol · Neon · Opus</code>) and minimum-tier (<code>Terra · Hydrogen · Sonnet</code>) models.</td></tr>
<tr><td>🌐 <b>Native Web Search &amp; Rich Visual Chat</b></td><td>Built-in CLIs use native web search (<code>codex --search</code>, Claude <code>WebSearch/WebFetch</code>, Antigravity <code>search_web</code>); Custom/Local LLMs use server-side keyless search (Exa → Parallel → Tavily → Wikipedia). Chat renders interactive charts, formulas, highlighted code, KPI cards, step cards, Mermaid 12 diagrams, colored callouts, and saves generated HTML/SVG/code files directly to your export folder.</td></tr>
<tr><td>🧰 <b>Make Menu &amp; Audio Overview</b></td><td>One click turns the chosen videos into summaries, notes, briefing reports, Q&amp;A, slides, mind maps, infographics, flashcards, quizzes, or a guided study session. Audio overviews, briefings, interviews, and debates are spoken by local Qwen3-TTS or a speech API and saved as MP3.</td></tr>
<tr><td>📎 <b>Attachments, Video Sets &amp; Sharing</b></td><td>Attach PDFs, Office/HWPX/EPUB files, images (local OCR), and web pages to a chat; save groups of videos as named sets; send any answer to Slack, Discord, Telegram, or Notion; and set standing chat instructions once for every conversation.</td></tr>
<tr><td>🖥️ <b>12-Language Web GUI &amp; Completion Chime</b></td><td>Full 12-language UI (incl. Arabic RTL), hash-free export folder names prefixed by document type, mode filter pills, real-time CLI progress stages &amp; elapsed timer, and a pleasant Web Audio completion chime with a header mute/unmute toggle.</td></tr>
<tr><td>▶️ <b>YouTube URL Intake &amp; One-Click Updates</b></td><td>Paste a YouTube link to download up to 1080p and run Knowledge, Visual, or Subtitle jobs directly. Check and apply verified safe updates for both VideoReDoc and the YouTube download engine in one click from the top bar, with automatic rollback on failure.</td></tr>
</tbody>
</table>

---

## Why VideoReDoc?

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

### Comparison with Commercial Services

| Dimension | Subtitle / Transcription SaaS<br/>*(Vrew, Clova Note, Notta, etc.)* | YouTube Summarizers<br/>*(Lilys AI, Eightify, Glasp)* | Cloud Research Tools<br/>*(NotebookLM, etc.)* | **VideoReDoc (Open-Source Local-First)** |
|---|---|---|---|---|
| **Local / Private Videos** | ✅ Uploads audio/video to cloud | △ Mostly YouTube URLs or cloud upload | △ Cloud upload required; no local frame OCR | ✅ **Any local video** (`.mp4/.mkv/.mov`) processed 100% locally |
| **On-Screen Charts, Code & UI** | ❌ Audio transcript only | ❌ Primarily transcript-based | ❌ Transcript/text-based | ✅ **Local OCR + VLM** preserves screen-only numbers, tables & slides |
| **Privacy & File Ownership** | Cloud servers · usage limits | Cloud servers | Cloud servers | ✅ **Zero video/image uploads**; all files stay permanently on your PC |
| **All-in-One Deliverables** | `.srt` / plain transcript | Web summary notes | Web Q&A / Audio overview | ✅ **3 modes + DB**: Knowledge Doc + Visual Briefing HTML + `.srt` + AI Chat with slides, quizzes, flashcards, infographics & local audio overviews |
| **AI Model Freedom** | Fixed vendor engine | Fixed vendor models | Fixed vendor model | ✅ **Codex · Claude · Antigravity · Custom API · Local GPU LLM (Ollama)** |
| **Cost & Limits** | Monthly subscription · minute caps | Monthly subscription · credit caps | Usage tiers · platform lock-in | Local GPU setup · **free open-source (AGPL v3)**, no minute/file limits |

---

## Architecture & Tech Stack

![VideoReDoc Hybrid Architecture](assets/architecture.svg)

### Tech Stack

| Layer | Languages, Frameworks & Models | Role & Design Notes |
|---|---|---|
| **Backend & Pipeline** | **Python 3.14**, SQLite, `ThreadingHTTPServer`, **FFmpeg 9** | Media probing, WebP frame extraction, persistent job queue, hash-verified resume |
| **Local Web GUI & Reader** | **TypeScript 6**, **React 19**, **Vite 8**, **Tailwind CSS 4**, TanStack Query, `react-markdown`, `mermaid` 12, ECharts, KaTeX, highlight.js | 3-mode Workspace (**Knowledge / Subtitle / Visual**), document & visual viewer, word + meaning search, multi-thread AI Chat with interactive SVG charts/KPI/steps/Mermaid, Make menu (slides, flashcards, quiz, infographic) with PNG/SVG export (`html-to-image`), Custom API/Local LLM `.env` setup modal, 12-language UI (incl. Arabic RTL), Web Audio completion chime |
| **Local Speech-to-Text** | **faster-whisper (`large-v3`)**, CTranslate2, PyAV | Local STT by default (32s chunked VAD + gap re-ASR across 11 languages) with optional external `.srt` or embedded text subtitle fallback |
| **Visual Change Gating** | OpenCV, Pillow, `imagehash`, Shapely, `pyclipper` | 120s grayscale change blocks + 30s sweep, corner PIP motion masking, multi-angle camera & ad merging |
| **Local OCR** | **RapidOCR** (`PP-OCRv6 det`, `mobile cls`, `korean_PP-OCRv5` / `PP-OCRv6_rec_small`), `onnxruntime` or `onnxruntime-gpu` | Auto-switches between Korean and 50-language multilingual recognition models on CPU or an isolated CUDA worker (2 GiB VRAM cap) |
| **2-Stage Local VLMs** | **llama.cpp (`llama-server`)**, **MiniCPM-V-4.7-1B** (`Q4_K_M`), **LFM3-VL-2B** (`Q4_K_M`) | Stage 1 classifies `camera` vs `material`; Stage 2 extracts structured JSON facts & speech links only for `material` |
| **Document Search** | **SQLite FTS5**, **EmbeddingGemma 2** (`q4` ONNX), `onnxruntime` | Splits finished documents into passages and ranks them by words and by meaning together; indexes new documents once in the background (idle CUDA GPU or CPU) and keeps the index between runs |
| **Local Text-to-Speech** | **Qwen3-TTS** (`Qwen3-TTS-12Hz-0.6B-Base`), shared Python 3.14 environment, PyTorch on WSL2/Linux or MLX on Apple Silicon, FFmpeg `libmp3lame` | Speaks audio overview scripts by cloning the bundled reference voices (`videoknow/voices/`), one script at a time, and waits while videos are processed |
| **Chat Attachments & Sharing** | `pypdf`, built-in DOCX/PPTX/XLSX/HWPX/EPUB readers, RapidOCR (CPU); Slack/Discord webhooks, Telegram Bot API, Notion API | Extracts text from attached files and pages (OCR for images and scanned PDF pages, kept off the GPU); formats answers for each service and splits long ones into messages |
| **Remote & Custom LLMs** | **Codex CLI** (`Sol / Terra / Luna`), **Antigravity CLI** (`Carbon / Neon / Hydrogen / Helium`), **Claude Code** (`Opus / Sonnet / Haiku`), **Custom API / Ollama** (`.env`, up to 3 slots) | Lossless OCR packing, auto-windowing, 3-pass synthesis, Claude 1h / Anthropic / Codex `seed + fork` prompt caching, native CLI web search + universal web fallback |
| **Verification & Export** | `verify.py`, Node.js 20+ (`micromark` GFM link rewriter) | Cross-checks document metrics vs raw OCR/STT, generates SHA-256 export manifests |

### Pipeline by Mode

| Mode / Feature | Pipeline |
|---|---|
| 📘 **Knowledge Document** | Full local STT + dense change detection + OCR + 2-stage local VLMs (`MiniCPM-V` → `LFM3-VL`) + 3-pass grounded synthesis (`Ledger → Draft → Audit`) + `verify.py` |
| 🎨 **Visual Study Document** | Lightweight 6-stage pipeline: STT + ≤40 keyframes + pixel similarity dedup + OCR + strict `MiniCPM-V` slide gate (drops presenter faces/ads/outros, **skips heavy `LFM3-VL`** for ~20–30× faster visual prep) |
| 🎬 **Subtitle Generator (`.srt`)** | Local STT only (zero remote AI calls for original language) or chunked JSON translation with automatic retry/binary-split |
| 💬 **Library Search & AI Chat** | Word (SQLite FTS5, Korean/CJK) + meaning (local embedding model) search across latest Knowledge & Visual docs; persistent multi-thread chat sidebar; native CLI web search + keyless web search for custom/local models; interactive charts, formulas, KPI cards, step flows, sanitized Mermaid 12 diagrams, colored callouts, and `artifact:*` file export; **Make** menu tasks read every section of the chosen documents (an outline of each video for the whole library), audio scripts are spoken locally or by a speech API, and attached files are excerpted to fit each question |

<details>
<summary><b>Compact Dataflow Diagram (Mermaid)</b></summary>

```mermaid
flowchart TD
    V[Video File / Optional SRT] --> A[FFmpeg 16 kHz Audio / Embedded Subtitle Check]
    V --> F[Change Detection + PIP Mask + Multi-Angle Merge]
    A --> STT[faster-whisper large-v3]
    F --> OCR[RapidOCR · CUDA or CPU]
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

## Requirements & Installation

### One installer for Windows WSL2, Linux and Mac

Run the same commands in **Ubuntu under WSL2** on Windows, a Linux shell or **Terminal** on an Apple Silicon Mac. The [installer](scripts/install.sh) detects the platform.

| Requirement | Windows WSL2 / Linux (x86_64) | Mac (Apple Silicon, arm64) |
|---|---|---|
| Tools | Git, Python 3.14 with venv, Node.js 20.19+ (20.x) or 22.12+ with npm, FFmpeg 9 and ffprobe | Xcode Command Line Tools (`xcode-select --install`) and Homebrew. The installer adds missing uv, Node.js and FFmpeg and provisions Python 3.14. |
| Video | NVIDIA GPU with 4 GiB+ VRAM and CUDA 12+ driver recommended. GPU OCR available | Metal for vision, experimental MPS FP16 for Whisper with CPU fallback, CPU for OCR and search |
| Local speech | PyTorch and Qwen3-TTS on CUDA or CPU | MLX and Qwen3-TTS on Metal |
| Storage | Allow ~17–19 GB including ~9 GB for speech | Model assets and runtimes used ~8.5 GiB on an M4 Pro (24 GB), including ~2.5 GB of speech weights. Allow extra space for dependencies and jobs |

FFmpeg needs both `libwebp` and `libmp3lame`. First install requires Internet access for models. Use your Linux home on WSL2 to avoid slow I/O under `/mnt/c`. Intel Macs and Rosetta are unsupported.

**One-click installer download ([All Releases](https://github.com/rahoney/VideoReDoc/releases)):**
- **Windows (WSL2)**: [**Download `Install-VideoReDoc-Windows.cmd`**](https://github.com/rahoney/VideoReDoc/releases/latest/download/Install-VideoReDoc-Windows.cmd) and double-click (on first-run SmartScreen prompt, click **More info → Run anyway**)
- **macOS (Apple Silicon)**: [**Download `VideoReDoc-macOS-arm64.dmg`**](https://github.com/rahoney/VideoReDoc/releases/latest/download/VideoReDoc-macOS-arm64.dmg), open it, and double-click **`Install VideoReDoc.command`** (on first-run security prompt, open **System Settings → Privacy & Security → Open Anyway**)

Or clone and install from Terminal:

```bash
git clone https://github.com/rahoney/VideoReDoc.git ~/projects/VideoReDoc
cd ~/projects/VideoReDoc
bash scripts/install.sh
```

For an existing checkout, run the last command from its root. On Mac you can also double-click [Install VideoReDoc.command](Install%20VideoReDoc.command), then open **VideoReDoc.app** from your desktop. The default install includes the web UI and **local speech** without extra flags or a speech API key.

For final documents and chat scripts, sign in to Codex CLI, Claude Code or Antigravity CLI, or connect an API or local model in **Model Setup**. Original-language subtitles and `--prepare-only` run locally once models are installed.

**Windows (WSL2) and macOS updates.** Click the update button in the web UI top bar to update VideoReDoc and the YouTube download engine in one click. For manual updates in a git checkout, quit VideoReDoc (Mac: **VRD → Quit**) and run `git pull --ff-only && bash scripts/install.sh --skip-assets`.

On Mac, a failed update restores the saved runtime and models. If restoring the launcher also fails, look for `previous.app` in the **VideoReDoc Recovery …** folder on your desktop.

VideoReDoc and local speech share a Python 3.14 `.venv`. The default install uses the versions pinned in [requirements.txt](requirements.txt), including Transformers 5.20.2, Hugging Face Hub 2.4.0, and Tokenizers 0.23.3 on both platforms. The speech process uses PyTorch 2.15.0 and the unofficial [qwen-tts-compat](https://pypi.org/project/qwen-tts-compat/) 0.1.1.post1 on WSL2/Linux, or MLX 0.32.5 and MLX Audio 0.6.10 on Apple Silicon. Allow space for a temporary backup of the environment and web build during updates. Old speech environments are left untouched.

| Option | Effect |
|---|---|
| `--check` | Run `bash scripts/install.sh --check` to check tools without installing |
| `--skip-assets` | Skip model downloads and voice setup |
| `--no-shortcut` | Skip the WSL2 shortcut. On Mac install into the checkout without creating an app |
| `--python PATH` | Select a Python 3.14 executable on WSL2 or Linux |

<details>
<summary><b>Manual setup for WSL2 and Linux</b></summary>

Models live in `data/assets/`. After GPU OCR setup, `pip check` may report that faster-whisper and qwen-tts-compat require the CPU package `onnxruntime`. The GPU package supplies that module. Run `python scripts/setup_assets.py --check` to verify GPU OCR. Installing both packages overwrites shared files.

```bash
# 1. Create a Python 3.14 virtual environment, install dependencies & register `vrd` / `videoredoc`
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
python -m pip check

# 2. Download & SHA-256 verify local models (vision, document search), RapidOCR, llama-server, and Whisper (~6.4 GB)
python3 scripts/setup_assets.py          # verify only: --check; after an update, run again to get newly added models

# 3. Build the local web workspace & document reader
npm ci --prefix web && npm run build --prefix web

# 4. Download the local voice model and verify it loads
python videoknow/tts_worker.py --install-torch
```

</details>

Next: see [Usage](#usage) to run your first video.

---

## Usage

### 1. Local Web GUI (Recommended)

On Windows and Mac, double-click the desktop icon to start the local server and open your default browser.

- **Windows WSL2** — Open **VideoReDoc** or **Start VideoReDoc.cmd**. To recreate the shortcut, run `bash scripts/create-shortcut.sh` in WSL2. Results default to `%USERPROFILE%\Downloads\VideoReDoc_Result_Extract`.
- **Mac** — Open **VideoReDoc.app**. Use the **VRD** menu to reopen the page, view logs, restart or quit. Results default to `~/VideoReDoc_Result_Extract`. The app keeps code, models, settings and jobs in `~/Library/Application Support/VideoReDoc`. It does not import checkout API keys or jobs.
- **Linux or an in-place install** — Run `source .venv/bin/activate` in the checkout, then `vrd gui`. Use this environment for CLI commands too.

If the browser stays closed, open `http://127.0.0.1:8766` once the server is ready. Choose a mode in **Workspace**. For audio, open **Documents → AI chat → Make → Listen**.

### 2. Custom API & Local LLM Setup (Optional)

Click **Model Setup** in the top bar (or edit `.env` using [.env.example](.env.example)) to add up to 3 custom endpoints — OpenAI-compatible APIs (DeepSeek, Qwen, OpenRouter, Groq, etc.), Anthropic, Gemini, or **Local LLMs (Ollama / LM Studio)** with no API key required. Custom/Local models can search the web with no key: the search text is sent to free public services (Exa, Parallel, Tavily, Wikipedia), which have usage limits. If you set `TAVILY_API_KEY` or `BRAVE_SEARCH_API_KEY` in `.env`, that service is tried first.

### 3. AI Chat: Make, Attach, Listen & Share

1. Open **Documents** → AI chat and choose the target: all videos, a few videos, or a saved set.
2. Pick an item from **Make** (Write · Listen · Visual · Learn), or type a question. Use the paperclip to attach files or a link first if you want them included.
3. Save what it made (PNG/SVG, slides as HTML, MP3), copy the answer, or press **Send** to post it to Slack, Discord, Telegram, or Notion. The first time, paste that service's webhook or token in the dialog; **Send a test message** checks the connection.
4. To make every chat follow your preferences, open **AI chat settings** (⚙️) and write them once.

Local speech requires no speech API. Click the update button in the top bar to check and apply verified updates for VideoReDoc and the YouTube download engine (the server restarts automatically when VideoReDoc updates).

### 4. CLI Quick Start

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

## Support

If VideoReDoc helps your workflow, you can support development via [GitHub Sponsors](https://github.com/sponsors/rahoney), [Ko-fi](https://ko-fi.com/wikihoney) (international), or [Ctee](https://ctee.kr/place/wikihoney) (Korea).

## License

© 2026 rahoney. VideoReDoc is licensed under the **GNU Affero General Public License v3.0 (AGPL-3.0)** — see [LICENSE](LICENSE) for full terms.

External models and runtime binaries downloaded at install time by [setup_assets.py](scripts/setup_assets.py) (`faster-whisper`, `RapidOCR`, `llama.cpp`, `MiniCPM-V`, `LFM3-VL`, `EmbeddingGemma 2`) are not bundled in this repository and remain subject to their respective upstream licenses. The same applies to the Qwen3-TTS, MLX and PyTorch. The reference voices in `videoknow/voices/` are synthetic voices designed with Qwen3-TTS VoiceDesign, not recordings of real people.
