<div align="center">

![VideoReDoc Hero Banner](assets/hero-banner.jpg)

# VideoReDoc

**영상의 대사와 핵심 화면 근거를 결합해, 영상 없이도 완전히 이해하고 검증할 수 있는 지식 문서로 변환하는 하이브리드 AI 파이프라인**

<p>
  <a href="README.md">English</a> &nbsp;|&nbsp; <b>한국어 (Korean)</b>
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

[소개](#-videoredoc-소개) ·
[핵심 특징](#-핵심-특징) ·
[기존 방식 대비 우위](#-기존-방식-대비-우위) ·
[아키텍처 & 기술 스택](#-파이프라인-아키텍처-및-적용-기술) ·
[결과물 & 웹 UI](#-생성되는-결과물-및-로컬-웹-ui) ·
[설치 방법](#-개발-환경-및-설치-방법) ·
[사용 방법](#-사용-방법)

</div>

---

## 📖 VideoReDoc 소개

영상에는 말로 전달되는 맥락과 이야기뿐만 아니라 **화면 속 차트, 표, 코드, 소프트웨어 설정, 수식, 다이어그램**처럼 눈으로 봐야 알 수 있는 핵심 정보가 함께 담겨 있습니다.

**VideoReDoc**은 영상의 음성과 화면을 **로컬 GPU에서 먼저 선별·구조화**하고, 정제된 텍스트 근거만으로 원격 터미널 AI CLI와 협업해 **독립적인 지식 문서 패키지(`knowledge.md`, `data.json`, `evidence.jsonl`, 인용 이미지, `graphs.html`)**를 생성합니다. 강의·실습은 물론 **인터뷰, 이야기가 있는 영상, 일반 영상까지 모든 유형의 영상**에 폭넓게 사용할 수 있으며, 목적에 따라 다양하게 활용할 수 있습니다.

- **영상 없이도 전체 내용 파악**: 원본 영상을 다시 열어보지 않아도 설명의 흐름·조건·수치·결과를 문서만으로 온전히 이해하고, 모든 문장을 타임스탬프와 화면 근거로 즉시 검증할 수 있습니다.
- **누락 없는 정밀 요약**: 핵심을 대충 줄이는 단발 요약이 아니라, 영상 속 중요한 논점과 세부 수치를 빠짐없이 구조화해 정리할 때 탁월합니다.
- **대화형 AI와 함께하는 정확한 질문·학습**: 생성된 문서 파일(`knowledge.md`, `data.json`, `evidence.jsonl`)을 ChatGPT·Claude·Gemini 같은 대화형 AI에 전달하면, 원본 영상 없이도 정확한 내용에 대해 대화하고 질문·답변을 주고받을 수 있습니다. 특히 **주식·금융 차트, 코딩, 소프트웨어 실습**처럼 화면 내용이 중요한 영상을 공부하고 복습하는 데 매우 효과적입니다.
- **시점 검색이 가능한 지식 아카이빙**: 여러 영상을 문서화해 아카이빙해 두면, *"어떤 내용이 어떤 영상의 어느 시점에 나왔는지"* 를 키워드와 출처 타임스탬프로 손쉽게 찾아볼 수 있습니다.

---

## ✨ 핵심 특징

| 영역 | 주요 기능 |
|---|---|
| 🔒 **원본 이미지 0장 외부 전송** | 원본 영상·오디오·캡처 프레임은 100% 로컬에서 처리하며, 원격 LLM에는 구조화된 텍스트·OCR·화면 의미 JSON만 전달합니다. |
| 🎯 **2단계 지능형 화면 선별** | 변화 탐지·코너 PIP 마스킹·다중 앵글 카메라/광고 중복 병합 후 `MiniCPM-V`가 발표자·자막·광고판을 걸러내고, **차트·표·UI·코드 등 자료 화면만** `LFM3-VL`로 정밀 해석합니다. |
| 🧩 **4 GiB+ VRAM 격리 GPU 실행** | RapidOCR CUDA 워커를 별도 프로세스로 격리(2 GiB 상한)해 OCR 완료 즉시 VRAM을 100% 해제한 뒤 로컬 VLM을 순차 로드합니다. |
| ⚡ **무손실 압축 & 프롬프트 캐싱** | OCR 사전·델타 압축 인코딩으로 토큰을 줄이고, 30분 이상 영상은 ≤25분 단위로 자동 분할(3~5분 겹침)하며 구간별 공유 근거를 프롬프트 캐싱으로 재사용합니다. |
| ✅ **출처 ID 연결 & 자동 수치 검증** | 3-Pass(`Ledger → Draft → Audit`) 합성 후 `verify.py`가 문서 본문·표·그래프의 수치·단위·기간을 원본 발화·OCR과 자동 교차 대조합니다. |
| 🎬 **자막 생성 및 다국어 번역 (`.srt`)** | 작업 공간 최상단에서 **지식화 문서 / 자막 생성** 모드를 즉시 전환할 수 있습니다. 원문 유지 또는 동일 언어일 때는 외부 AI 호출 없이 로컬 STT로 `.srt`만 생성하고, 다른 언어를 지정하면 타임코드를 100% 보존하며 12개 언어(중국어 간체·번체 포함)로 번역해 기본 추출 폴더 루트(`<영상이름>.<언어>.srt`)에 바로 저장합니다. |
| 🖥️ **12개 언어 웹 GUI & 시작 CLI 점검** | React 기반 로컬 웹 GUI에서 12개 언어(한국어·영어·일본어·중국어 간체/번체·스페인어·프랑스어·독일어·포르투갈어·인도네시아어·튀르키예어·아랍어 RTL), 시작 시 병렬 AI CLI 연결 점검·모델 설정 모달, 22개 주제·4개 형식·9개 화면 태그(일괄 적용 포함), 실시간 진행률, Windows 폴더 자동 내보내기를 지원합니다. |

---

## 🏆 기존 방식 대비 우위

![기존 영상 요약 방식 대비 VideoReDoc의 구조적 강점](assets/comparison.ko.svg)

| 비교 항목 | 자막 단독 요약 | 클라우드 VLM 전량 프레임 전송 | **VideoReDoc (하이브리드 로컬 선별 + 텍스트 합성)** |
|---|---|---|---|
| **화면 차트·표·코드·UI 보존** | ❌ 화면 전용 수치·설정 완전 누락 | △ 샘플링 간격에 따라 누락 가능 | ✅ 변화 탐지 + OCR 좌표 + 로컬 VLM 정밀 구조화 |
| **발표자·광고·중복 화면 제거** | 해당 없음 | ❌ 무의미한 발표자·전환 컷까지 과잉 전송 | ✅ 코너 PIP 마스킹 + 다중 앵글 병합 + 1차 분류 게이트 |
| **원격 이미지 업로드 & 보안** | 텍스트만 전송 | ❌ 수백~수천 장 원본 이미지 외부 전송 | ✅ **원격 이미지 0장** (로컬 완전 처리 후 텍스트만 전송) |
| **비용 및 토큰 효율** | 높음 | ❌ 이미지 토큰 과다 소비 · 긴 영상에서 급증 | ✅ 무손실 OCR 압축 + 3-Pass 공유 근거 프롬프트 캐싱 |
| **장시간(1시간+) 영상 안정성** | △ 컨텍스트 희석·후반 누락 | ❌ 토큰·이미지 개수 상한 초과 빈번 | ✅ ≤25분 자동 분할 + 3~5분 경계 겹침 + 누락 재분할 |
| **수치·근거 사후 검증** | ❌ 환각 여부 수동 확인 필요 | ❌ 출처 역추적 어려움 | ✅ 문단·표·그래프별 `cue_ids`/`scene_ids` + 자동 수치 대조 |
| **최종 산출물** | 단발성 요약 텍스트 | 비구조화 마크다운 | ✅ `knowledge.md` + `data.json` + `evidence.jsonl` + `.webp` + `graphs.html` |

---

## 🏗️ 파이프라인 아키텍처 및 적용 기술

![VideoReDoc 하이브리드 아키텍처](assets/architecture.ko.svg)

### 적용 기술 스택

| 계층 | 언어 · 프레임워크 · 모델 | 역할 및 설계 특징 |
|---|---|---|
| **백엔드 & 파이프라인** | **Python 3.14**, SQLite, `ThreadingHTTPServer`, **FFmpeg 9** | 미디어 분석·WebP 프레임 추출·작업 큐·상태 영속화·해시 검증 재개 |
| **로컬 웹 GUI & 리더** | **TypeScript 6**, **React 19**, **Vite 8**, **Tailwind CSS 4**, TanStack Query, `react-markdown` (GFM) | 상단 모드 전환(**지식화 문서 / 자막 생성**), 다중 영상 업로드, 실시간 진행률, 목차·출처 통합 리더, 12개 언어 UI(아랍어 RTL 포함), 시작 AI CLI 점검·설정 모달 |
| **로컬 음성 전사 (STT)** | **faster-whisper (`large-v3`)**, CTranslate2, PyAV | 로컬 STT 기본(11개 언어 지원 · 32초 청크 + VAD + 발화 누락 재인식), 선택 외부 `.srt` 첨부 및 영상 내장 자막 허용 모드 지원 |
| **영상 변화 탐지 & 게이팅** | OpenCV, Pillow, `imagehash`, Shapely, `pyclipper` | 120초 블록 회색조 변화 탐지 + 30초 보강, 코너 PIP 움직임 마스킹, 다중 앵글 카메라 컷·광고판 병합 |
| **로컬 GPU OCR** | **RapidOCR** (`PP-OCRv6 det`, `mobile cls`, `korean_PP-OCRv5` / `PP-OCRv6_rec_small`), `onnxruntime-gpu` | 영상 언어에 따라 한국어 전용 모델과 50개 언어 통합 모델을 자동 전환하며, 격리 `spawn` CUDA 워커(2 GiB VRAM 제한)로 실행 후 VRAM 100% 해제 (CPU 자동 폴백) |
| **로컬 2단계 VLM** | **llama.cpp (`llama-server`)**, **MiniCPM-V-4.7-1B** (`Q4_K_M`), **LFM3-VL-2B** (`Q4_K_M`) | 1단계 `MiniCPM-V`가 `camera` vs `material` 분류 → 2단계 `LFM3-VL`이 선별 자료 화면만 JSON(`관찰·조건·결과·대사 관계`)으로 해석 |
| **원격 텍스트 합성** | **Codex CLI** (`gpt-6.2-sol`, `gpt-6.1-terra`), **Claude Code** (`sonnet-5.5`, `opus-5.5`), **Antigravity CLI** (`gemini-4-hydrogen`, `gemini-4-neon`) | 무손실 OCR 압축 인코딩, 자동 윈도우 분할, 3-Pass(`Ledger → Draft → Audit`), Claude 1h 캐시 / Codex `seed + fork` 프롬프트 캐싱 |
| **자동 검증 & 내보내기** | `verify.py`, Node.js 20+ (`micromark` GFM 링크 변환기) | 본문·표·그래프 수치와 원본 발화·OCR 교차 대조, SHA-256 무결성 매니페스트 및 자동 내보내기 |

<details>
<summary><b>세부 데이터 흐름 보기 (Mermaid 다이어그램)</b></summary>

```mermaid
flowchart TD
    V[영상 파일 / 선택 SRT] --> A[FFmpeg 16 kHz 오디오 / 내장 자막 검증]
    V --> F[변화 탐지 + PIP 마스크 + 다중 앵글 병합]
    A --> STT[faster-whisper large-v3]
    F --> OCR[RapidOCR 격리 CUDA 워커]
    OCR --> CLS{MiniCPM-V 4.7 1B<br/>화면 분류}
    CLS -->|camera: 발표자·자막·광고| SKIP[VLM 생략]
    CLS -->|material: 차트·표·UI·코드| LFM[LFM3-VL 2B 정밀 해석]
    STT --> PACK[무손실 OCR 압축 & ≤25m 분할]
    OCR --> PACK
    LFM --> PACK
    PACK --> P1[Pass 1 · 근거 목록화]
    P1 --> P2[Pass 2 · 독립 초안]
    P2 --> P3[Pass 3 · 감사·보정]
    P3 --> VER[verify.py 자동 수치 대조]
    VER --> OUT[knowledge.md · data.json · evidence.jsonl · graphs.html]
```

</details>

---

## 📦 생성되는 결과물 및 로컬 웹 UI

**지식화 문서** 작업이 완료되면 실행 중간물·로그와 분리된 **독자용 지식 패키지**가 생성되며, 기본 설정 시 Windows의 `%USERPROFILE%\Downloads\VideoReDoc_Result_Extract` 폴더로 자동 내보내기됩니다. **자막 생성** 작업은 기본 추출 폴더 루트에 `<영상이름>.<언어>.srt` 단일 파일로 바로 저장되며(동일 파일명 충돌 시 `-2`, `-3` 자동 부여) 작업 목록에서 원클릭 다운로드할 수 있습니다.

| 파일 | 설명 |
|---|---|
| `knowledge.md` | 목차·문단·표·인용 이미지 링크가 포함된 완결형 지식 문서 (단발 관측·화자 주장·확인된 조작 구분) |
| `data.json` | 구간별 블록(`sections[].blocks[]`), 표, 그래프 정의, 출처 ID(`cue_ids`, `scene_ids`), 자동 검증 결과(`evidence_checks`) |
| `evidence.jsonl` | 타임스탬프가 포함된 발화(`cue`), 화면 OCR·로컬 의미(`scene`), 첫 전사(`asr_first_pass`) 원본 근거 라인 |
| `images/t*.webp` | 문서에서 실제로 인용된 핵심 자료 화면 캡처 이미지 |
| `graphs.html` | 수치 관계가 확인된 경우 생성되는 로컬 인터랙티브 차트 및 값 표 |
| `export_manifest.json` | 산출물 목록, 역할 매핑, SHA-256 파일 무결성 해시 |
| `<영상이름>.<언어>.srt` | *(자막 생성 모드)* 기본 추출 폴더 루트에 바로 저장되는 UTF-8 SRT 자막 파일 |

### 로컬 웹 워크스페이스 & 문서 리더 미리보기

> 아래 화면은 실제 VideoReDoc 웹 애플리케이션을 **100% 합성 샘플 데이터**로 실행해 캡처한 미리보기입니다. (상단 언어 선택기에서 12개 언어로 즉시 전환 가능)

<table>
  <tr>
    <td width="50%" valign="top">
      <b>작업 공간 (Workspace)</b><br/>
      드래그 앤 드롭 다중 영상 추가, 정리 모델 선택, 8단계 실시간 진행률 및 디스크 여유 공간 확인
      <br/><br/>
      <img src="assets/gui-workspace.ko.png" alt="VideoReDoc 한국어 작업 공간 미리보기" />
    </td>
    <td width="50%" valign="top">
      <b>문서 리더 (Document Reader)</b><br/>
      시간 구간별 목차 탐색, 구조화 본문·표 렌더링, 발화·화면 출처 패널 조회 및 Markdown/JSON/JSONL 다운로드
      <br/><br/>
      <img src="assets/gui-reader.ko.png" alt="VideoReDoc 한국어 문서 리더 미리보기" />
    </td>
  </tr>
</table>

---

## ⚙️ 개발 환경 및 설치 방법

### 시스템 요구 사항

| 항목 | 최소 / 권장 사양 | 비고 |
|---|---|---|
| **OS** | Linux / WSL2 (`x86_64`) | Windows 사용자는 WSL2 Ubuntu 권장 |
| **Python** | **3.14** | `requirements.txt` 고정 의존성 기준 |
| **Node.js** | **20.19+ 또는 22.12+** | 웹 워크스페이스 빌드 및 제목 기반 Markdown 내보내기 |
| **미디어 도구** | **FFmpeg 9 / ffprobe** | WebP 인코더 포함, `PATH` 등록 필요 |
| **GPU (권장)** | **NVIDIA GPU (VRAM 4 GiB+)** + **CUDA 12+ 드라이버** | 최소 CUDA 12 이상 (CUDA 13/14 호환 드라이버 지원 · `setup_assets.py`는 CUDA 12/13 `llama-server` 바이너리 제공, GPU 미보유 시 CPU 폴백 가능) |
| **디스크 공간** | 약 **8~10 GB 이상** 여유 | 로컬 모델·런타임 자산 `data/o-assets/` 약 6.2 GB 포함 |
| **원격 정리 CLI** | 터미널에서 사용 가능한 **Codex CLI (`codex`)**, **Claude Code (`claude`)**, 또는 **Antigravity CLI (`agy`)** 중 1개 | 별도 API 키 설정 없이 로그인된 터미널 CLI를 활용합니다. 로컬 추출까지만 실행하는 `--prepare-only`는 원격 CLI 없이 완전 오프라인으로 동작합니다. |

> **💡 WSL 설치 경로 권장**: WSL 환경에서는 Windows 드라이브(`/mnt/c/...`)보다 **Linux 네이티브 경로**(예: `~/projects/VideoReDoc`)에 클론·설치하세요. 프레임 추출·모델 로딩 I/O 속도가 훨씬 빠르고 심볼릭 링크·실행 권한·파일 잠금 문제를 피할 수 있습니다. 최종 결과물만 Windows 폴더로 자동 내보내기됩니다.

### 원클릭 설치 (권장)

```bash
# Linux 네이티브 경로에 클론 후 설치 스크립트 한 줄 실행
git clone https://github.com/rahoney/VideoReDoc.git ~/projects/VideoReDoc
cd ~/projects/VideoReDoc && ./scripts/install.sh
```

[install.sh](scripts/install.sh)가 필수 환경(Python 3.14, FFmpeg, Node.js, GPU, AI CLI)을 점검한 뒤 `.venv` 생성, `vrd` / `videoredoc` 명령 등록, [setup_assets.py](scripts/setup_assets.py)를 통한 로컬 모델·런타임 자산(`data/o-assets/`, 약 6.2 GB) 다운로드·SHA-256 검증·GPU OCR 자동 설정, 웹 UI 빌드까지 한 번에 완료합니다. 변경 없이 환경만 점검하려면 `./scripts/install.sh --check`를 실행하세요.

<details>
<summary><b>수동 단계별 설치 방법 보기</b></summary>

```bash
# 1. Python 3.14 가상 환경 생성, 의존성 설치 및 `vrd` / `videoredoc` 명령 등록
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
python -m pip check

# 2. 로컬 모델·RapidOCR·llama-server·Whisper 자산 다운로드 및 SHA-256 검증 (약 6.2 GB)
python3 scripts/setup_assets.py          # 상태 점검만 실행: --check

# 3. 웹 워크스페이스 & 문서 리더 빌드
npm ci --prefix web && npm run build --prefix web
```

</details>

---

## 🚀 사용 방법

### 1. 로컬 웹 GUI 실행 (권장)

- **Windows (WSL)**: 저장소 루트의 **`Start VideoReDoc.cmd`** 를 더블클릭하면 별도 설정 없이 로컬 서버가 켜지고 `http://localhost:8766` 브라우저가 자동으로 열립니다. (WSL Linux 경로에 설치했다면 탐색기에서 `\\wsl$\<배포판>\home\<사용자>\projects\VideoReDoc`을 열거나 바탕화면 바로가기를 만들어 두면 편합니다.)
- **Linux / 터미널**:
  ```bash
  vrd gui
  ```
  브라우저에서 `http://localhost:8766` 접속 (서버 시작 시 Codex / Antigravity / Claude CLI 연결을 병렬로 점검하며, 상단 언어 드롭다운에서 12개 언어 전환·기본 출력 언어 자동 연동 및 작업 공간 최상단의 **지식화 문서 / 자막 생성** 모드 전환 지원)

### 2. CLI 빠른 실행

서브커맨드 없이 `vrd` 뒤에 바로 영상 경로를 넘겨 실행할 수 있습니다.

```bash
vrd "lecture.mp4" --out library/sample
```

<details>
<summary><b>세부 CLI 사용 예시 및 옵션 보기</b></summary>

```bash
# 기존 자막(.srt)을 함께 제공해 전사 단계 생략
vrd "workshop.mp4" --srt "workshop.ko.srt" --out library/workshop

# 최종 정리 모델 선택 및 주제/형식/화면 태그 지정
vrd "seminar.mp4" \
  --out library/seminar \
  --synthesis-profile codex \
  --topic it_dev --format lecture --screen diagram --screen chart

# 원격 CLI 호출 없이 로컬 추출과 분할 계획까지만 실행
vrd "seminar.mp4" --out library/seminar --prepare-only

# 자막(.srt)만 단독 추출(외부 AI 호출 없음) 또는 원하는 언어로 번역
vrd subtitle "lecture.mp4" --out library/subs
vrd subtitle "lecture.mp4" --out library/subs --output-language ko
vrd subtitle "lecture.mp4" --srt "lecture.en.srt" --out library/subs --output-language zh-Hant

# 완료된 결과 내보내기 및 저장된 기록 검색
vrd export library/seminar
vrd search library/seminar "타임아웃"
```

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--out PATH` | *(필수)* | 작업 중간물 및 문서 산출물을 저장할 폴더 경로 (`vrd subtitle`에서는 `.srt` 출력 폴더) |
| `--srt PATH` | 없음 | 외부 자막 파일 지정 (로컬 STT 생략; `vrd subtitle`에서는 기존 자막을 바로 번역) |
| `--language` | `auto` | 영상 음성 인식 언어 지정 (`auto`, `en`, `ko`, `ja`, `zh`, `es`, `fr`, `de`, `pt`, `id`, `tr`, `ar`) |
| `--output-language` | `ko` (`vrd subtitle`은 `original`; 웹 GUI는 UI 언어 연동) | 최종 문서 또는 자막 언어 (자막 모드 `original` 및 `en`, `ko`, `ja`, `zh-Hans`, `zh-Hant`, `es`, `fr`, `de`, `pt`, `id`, `tr`, `ar`) |
| `--ocr-language` | `auto` | OCR 모델 선택 (`auto`, `ko`, `multi`) |
| `--synthesis-profile` | `codex` | 원격 정리 모델 선택 (`codex`, `codex-terra-medium`, `claude-sonnet`, `claude-opus-low`, `gemini-hydrogen-medium`, `gemini-neon-low`) |
| `--sample-seconds {60,120}` | 없음 | 장시간 영상에서 전편 대사는 유지하고 화면만 지정 간격·분할 경계로 표본 추출 |
| `--prepare-only` | `false` | 로컬 추출(STT·OCR·VLM)과 문서 구성 계획까지만 실행 (이후 옵션 제거 시 이어서 재개) |
| `--use-local-stt` | `false` | 내장 텍스트 자막이 있어도 로컬 `faster-whisper` 전사를 강제 실행 |
| `--ko-correction` | `false` | 한국어 STT 의심 구간에 대한 추가 텍스트 교정 활성화 |

*(별칭: `videoredoc`, `vrd document ...`, `python -m videoknow ...` 모두 동일하게 지원됩니다.)*

</details>

---

## 📄 라이선스

VideoReDoc은 **GNU Affero General Public License v3.0 (AGPL-3.0)** 을 따릅니다. 전문은 [LICENSE](LICENSE)를 참고하세요.

설치 시 [setup_assets.py](scripts/setup_assets.py)로 내려받는 외부 모델·런타임(`faster-whisper`, `RapidOCR`, `llama.cpp`, `MiniCPM-V`, `LFM3-VL`)은 본 저장소에 포함되지 않으며, 각 배포처의 원래 라이선스를 따릅니다.
