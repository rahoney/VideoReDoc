<div align="center">

![VideoReDoc Hero Banner](assets/hero-banner.jpg)

# VideoReDoc

**긴 영상을 다시 보지 않아도 읽을 수 있는 문서로 바꿔 줍니다.**

<p>
  <a href="README.md">English</a> &nbsp;|&nbsp; <b>한국어 (Korean)</b>
</p>

<p>
  <a href="https://github.com/rahoney/VideoReDoc/releases"><img src="https://img.shields.io/github/v/release/rahoney/VideoReDoc?style=flat-square&label=Release&color=086d55" alt="Latest Release" /></a>
  <img src="https://img.shields.io/badge/Python-3.14-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.14" />
  <img src="https://img.shields.io/badge/TypeScript-React%2019%20%2B%20Vite-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript React" />
  <img src="https://img.shields.io/badge/Local%20AI-Whisper%20%C2%B7%20RapidOCR%20%C2%B7%20llama.cpp-086d55?style=flat-square" alt="Local AI" />
  <img src="https://img.shields.io/badge/CUDA-12%2B%20(4%20GiB%2B%20VRAM)-76B900?style=flat-square&logo=nvidia&logoColor=white" alt="CUDA 12+" />
  <img src="https://img.shields.io/badge/Platform-WSL2%20%2F%20Linux%20%2F%20Apple%20Silicon-162e29?style=flat-square" alt="WSL2, Linux, Apple Silicon" />
  <img src="https://img.shields.io/badge/Modes-%EC%A7%80%EC%8B%9D%ED%99%94%20%C2%B7%20%EC%8B%9C%EA%B0%81%ED%99%94%20%C2%B7%20%EC%9E%90%EB%A7%89-0d9488?style=flat-square" alt="3가지 모드" />
  <img src="https://img.shields.io/badge/Privacy-%EC%98%81%EC%83%81%EC%9D%80%20%EB%82%B4%20PC%EC%97%90%EB%A7%8C-0f766e?style=flat-square" alt="영상은 내 PC에만 보관" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-AGPL%20v3-1d5f9e?style=flat-square" alt="License: AGPL v3" /></a>
</p>

[출력 모드 및 미리보기](#3가지-출력-모드-및-내장-ai-대화) ·
[핵심 특징 및 비교](#핵심-특징) ·
[아키텍처 및 기술](#파이프라인-아키텍처-및-적용-기술) ·
[설치 방법](#개발-환경-및-설치-방법) ·
[사용 방법](#사용-방법)

</div>

---

## VideoReDoc 소개

VideoReDoc은 영상의 음성과 화면 정보를 함께 해석해, 영상을 다시 보지 않아도 되는 **지식화 문서**로 만들어 줍니다. 강의, 인터뷰, 이야기형 영상, 일반 대담, 화면 중심의 기술 영상까지 **영상의 유형과 주제를 가리지 않고** 폭넓게 문서화할 수 있습니다.

화면에만 나오는 차트, 표, 그래프, 코드, 소프트웨어 UI, 수식, 다이어그램도 빠뜨리지 않고 담습니다.

정리된 문서로 다양한 주제를 체계적으로 학습하고 AI에게 질문할 수 있으며, 여러 영상의 내용을 연결해 공통점과 차이점, 상반된 주장을 비교하고 근거를 확인하며 새로운 인사이트를 얻을 수 있습니다.

> **최근 업데이트**: 유튜브 영상 링크를 붙여넣어 바로 다운로드·문서화할 수 있고, 웹 화면 상단 버튼에서 VideoReDoc과 유튜브 다운로드 엔진을 원클릭으로 안전 업데이트(실패 시 자동 복구)할 수 있습니다 ([릴리스 보기](https://github.com/rahoney/VideoReDoc/releases)).

> **바로 시작하려면?** 문서 맨 아래의 [설치 방법](#개발-환경-및-설치-방법)과 [사용 방법](#사용-방법)을 보세요. Windows WSL2, Linux, Apple Silicon Mac 모두 `bash scripts/install.sh`로 설치합니다.

### 지식화 문서: 영상 대신 남기는 기록

영상이 없어도 문서만으로 내용을 보관할 수 있습니다. 이 문서를 대화형 AI에 전달하면 어떤 영상에 어떤 정보가 있는지 찾고, 질문하고, 학습하는 등 다양하게 활용할 수 있습니다.

### 시각화 문서: 주요 화면 중심의 읽기 자료

영상의 주요 화면과 핵심 내용을 **사람이 직접 읽고 훑어보기 좋게** 정리한 문서입니다.

### 자막: 자막만 필요할 때

문서 없이 자막(`.srt`)만 따로 생성할 수 있고, 12개 언어로 번역도 가능합니다.

### 라이브러리 검색 및 AI 대화: 영상이 많아져도 쉽게 찾기

문서를 하나씩 AI에 전달하는 방식은 영상이 늘수록 관리하기 어려워집니다. 내장 AI 대화 메뉴에서는 "어떤 영상에 무엇이 있는지" 검색을 요청하고, 찾은 영상을 두고 바로 대화할 수 있습니다. 낱말뿐 아니라 의미로도 찾기 때문에 영상과 다른 표현으로 물어도 해당 부분을 찾을 수 있습니다. 검색은 내 PC에서 실행됩니다. 질문은 CPU로 처리하고, 새 문서는 영상 처리가 없을 때 GPU로 색인합니다.

### 만들기·듣기·보내기: 문서를 학습 자료로

대화창의 **만들기** 메뉴에서 고른 영상을 클릭 한 번으로 내용 요약, 상세 정리, 브리핑 보고서, Q&A, 슬라이드, 마인드맵, 인포그래픽, 플래시카드, 퀴즈, 학습하기(대화형 학습)로 만들 수 있습니다. 오디오 개요·브리핑·인터뷰·토론은 로컬 음성 모델이나 음성 API로 읽어 MP3로 저장합니다. 대화에 내 파일과 웹 페이지를 첨부하고, 자주 함께 보는 영상을 묶음으로 저장하고, 답변을 Slack·Discord·Telegram·Notion으로 보낼 수도 있습니다.

### 내 PC에서 처리, 내가 고르는 AI

원본 영상, 오디오, 화면 이미지는 모두 PC에서만 처리되며 클라우드로 올라가지 않습니다. AI에는 대사, 화면 글자, 짧은 시각 메모 등 텍스트만 전달됩니다. 음성 API를 켜면 대본 글도 해당 서비스로 보냅니다. AI는 로그인된 AI CLI(Codex·Claude·Antigravity)뿐 아니라 API 모델(OpenAI 호환·Anthropic·Gemini)과 로컬 LLM(Ollama·LM Studio)도 쓸 수 있습니다.

---

## 3가지 출력 모드 및 내장 AI 대화

![VideoReDoc 3-in-1 로컬 영상 지식화 워크플로우](assets/workflow-overview-ko.png)

**작업 공간** 최상단에서 목적에 맞는 모드를 선택하고, 완료된 문서는 **문서 보기**에서 바로 열람·검색·AI 대화로 활용할 수 있습니다.

| 모드 / 기능 | 추천 용도 | 산출물 |
|---|---|---|
| 📘 **지식화 문서** | 누락 없는 정밀 아카이빙, 수치 검증, 대화형 AI에 근거 자료로 전달 | `knowledge.md`, `data.json`, `evidence.jsonl`, `images/*.webp`, `graphs.html` |
| 🎨 **시각화 문서** | **학습·브리핑·팀 공유** 목적의 매거진형 시각화 문서 (핵심 슬라이드 확대 지원) | 반응형 `visual.html`, `visual.json`, `images/*.webp` |
| 🎬 **자막 생성 (`.srt`)** | 원문 `.srt` 단독 추출 또는 타임코드 100% 보존 12개 언어 번역 | 추출 폴더 루트에 `<영상이름>.<언어>.srt` 저장 |
| 💬 **자연어 검색 & AI 대화** | 완료된 여러 영상 문서를 넘나들며 질문·비교·팩트체크, 학습 자료·오디오 만들기, 답변 공유 | 인터랙티브 차트·KPI 카드·Mermaid 다이어그램이 포함된 대화 답변, **만들기** 메뉴의 슬라이드·플래시카드·퀴즈·인포그래픽·MP3 오디오, 추출 폴더에 자동 저장되는 `artifact:*` 파일 |

각 모드의 처리 방식은 [모드별 처리 파이프라인](#모드별-처리-파이프라인)에 정리되어 있습니다.

---

## 생성되는 결과물 및 로컬 웹 UI

### 영상에서 문서로 (샘플)

> 화면에만 나오는 차트가 `knowledge.md`에서는 출처가 달린 시점별 표가 됩니다. 이 이미지의 모든 내용은 합성 샘플 데이터입니다.

![샘플: 화면 속 차트가 출처가 달린 지식화 문서 표로 변환되는 예](assets/sample-before-after.ko.svg)

### 로컬 웹 워크스페이스 & 문서 리더 미리보기

> 네 이미지 모두 실제 VideoReDoc 웹 애플리케이션을 **100% 합성 샘플 데이터**로 실행해 캡처한 화면입니다. (상단 언어 선택기에서 12개 언어로 즉시 전환 가능) AI 대화의 답변 내용은 화면 시연용 예시입니다.

**작업 공간 (Workspace)**<br/>지식화·자막·시각화 모드 선택, 드래그 앤 드롭 다중 영상 추가, 단계별 실시간 진행률, 디스크 여유 공간과 저장 위치 확인

![VideoReDoc 한국어 작업 공간 미리보기](assets/gui-workspace.ko.png)

**문서 리더 (Document Reader)**<br/>시간 구간별 목차 탐색, 구조화 본문·표 렌더링, 발화·화면 출처 패널 조회 및 원클릭 `.zip` 문서 묶음 다운로드

![VideoReDoc 한국어 문서 리더 미리보기](assets/gui-reader.ko.png)

**시각화 학습 문서 (`visual.html`)**<br/>문서 보기에서 바로 열리는 매거진형 학습·브리핑 문서. 고정 목차(TOC), 핵심 차트, 요약 콜아웃, 구조화 비교표

![VideoReDoc 시각화 문서 미리보기](assets/gui-visual-doc.ko.png)

**내장 AI 대화 & 인터랙티브 시각화**<br/>대화 목록 사이드바, 핵심 수치 카드, 비교표, 데이터에 맞춘 차트(막대·폭포·트리맵·버블·히트맵 등), 컬러 콜아웃, 클릭하면 해당 문서 구간이 열리는 `[1]`/`[W1]` 출처 칩

![VideoReDoc 내장 AI 대화 미리보기](assets/gui-chat.ko.png)

### AI 대화 도구

> 대화창은 영상 문서와 첨부한 자료를 함께 읽고, 클릭 한 번으로 학습 자료를 만들며, 결과를 저장하거나 다른 서비스로 보낼 수 있습니다.

![AI 대화 도구: 읽는 자료, 만들기 메뉴, 결과 저장과 보내기](assets/chat-toolkit.ko.svg)

| 기능 | 설명 |
|---|---|
| 🧰 **만들기 메뉴** | 검색으로 찾은 일부가 아니라 고른 영상의 모든 구간을 읽습니다(전체 영상이 대상이면 영상마다 개요). **정리**: 내용 요약 · 상세 정리 · 브리핑 보고서 · Q&A. **시각**: 슬라이드(전체 화면, HTML로 저장) · 마인드맵(PNG/SVG 저장) · 인포그래픽 포스터(PNG/SVG 저장). **학습**: 뒤집는 플래시카드 · 채점되는 객관식 퀴즈 · *학습하기*(한 번에 한 문제씩 묻는 튜터). |
| 🎧 **오디오 개요** | **듣기**: 두 진행자의 오디오 개요, 앵커 한 명의 뉴스형 브리핑, 인터뷰, 세 사람의 토론. 대화 모델이 쓴 대본을 읽어 MP3로 저장합니다. 로컬 음성 모델(Qwen3-TTS)은 기본 설치되며 영상 처리가 끝나면 대본을 읽습니다. 음성 API는 영상 처리 중에도 쓸 수 있습니다. |
| 📎 **첨부** | 대화에 파일이나 링크를 첨부하고 `[F1]`, `[F2]`로 인용합니다. PDF(스캔 페이지는 OCR), Word, PowerPoint, Excel, HWPX, EPUB, HTML, 모든 텍스트 파일, 그림(로컬 OCR), 웹 페이지를 읽습니다. 대화당 20개, 파일당 30 MB까지이며 추출한 글자만 저장하고 대화를 지우면 함께 지워집니다. |
| 🗂️ **영상 묶음 & 대상** | 대화할 영상을 고르거나, 함께 보는 영상들을 이름 붙인 묶음(예: 투자 강의 시리즈)으로 저장해 다시 고를 수 있습니다. 영상을 다시 처리해도 묶음이 새 문서를 따라가고, 삭제된 영상은 알려 줍니다. |
| 📤 **답변 보내기** | 답변을 **Slack**, **Discord**(웹훅), **Telegram**(봇), **Notion**(답변마다 새 페이지)으로 보냅니다. 긴 답변은 여러 메시지로 나누고, 오디오 MP3는 서비스 용량 한도 안에서 Discord·Telegram에 함께 보냅니다. 연결 정보는 내 PC에서 나만 읽을 수 있는 파일에만 저장됩니다. |
| ⚙️ **AI 대화 설정** | 말투·길이·형식·역할·관심사를 한 번 적어 두면(최대 2,000자) 모든 대화가 따릅니다. 음성 API 하나(OpenAI 호환·Gemini·ElevenLabs)를 연결하면 키를 `.env`에 저장하고 세 목소리를 시험합니다. 확인 후 **음성 API**를 선택하면 해당 서비스로 대본 글을 보냅니다. |
| 🔎 **출처 미리보기** | `[1]`, `[W1]`, `[F1]` 표시에 마우스를 올리면 인용한 영상 구간·웹 페이지·첨부 내용을 미리 볼 수 있습니다. |

### 산출 파일

**지식화 문서** 작업이 완료되면 실행 중간물·로그와 분리된 **독자용 지식 패키지**가 생성되며, 기본 설정 시 각 운영체제의 `VideoReDoc_Result_Extract` 폴더로 자동 내보내기됩니다. 문서마다 출력 언어에 맞춘 12개 언어 접두어(한국어 `[지식화 문서] <영상이름>` · `[시각화 문서] <영상이름>`, 영어 `[Knowledge Doc] <영상이름>` · `[Visual Doc] <영상이름>` 등)가 붙은 폴더가 만들어져 문서 종류를 바로 구분할 수 있습니다. **문서 보기**의 **결과물 폴더 열기**로 바로 열고, **문서 다운로드 (.zip)**로 `knowledge.md`·`data.json`·`evidence.jsonl`을 한 파일로 받을 수 있습니다. **자막 생성** 작업은 기본 추출 폴더 루트에 `<영상이름>.<언어>.srt` 단일 파일로 바로 저장되며(동일 파일명 충돌 시 `-2`, `-3` 자동 부여) 작업 목록에서 원클릭 다운로드할 수 있습니다.

```text
<추출 폴더>/
├── knowledge.md          # 지식화 문서
├── data.json
├── evidence.jsonl
├── graphs.html
├── export_manifest.json
├── images/
│   └── t*.webp           # 인용된 핵심 화면
├── visual.html           # 시각화 문서 모드 (visual.json 포함)
├── <영상이름>.<언어>.srt  # 자막 생성 모드
└── <산출물>.html          # AI 대화 산출물 (.svg, 코드 파일 등)
```

| 파일 | 설명 |
|---|---|
| `knowledge.md` | 목차·문단·표·인용 이미지 링크가 포함된 완결형 지식 문서 (단발 관측·화자 주장·확인된 조작 구분) |
| `data.json` | 구간별 블록(`sections[].blocks[]`), 표, 그래프 정의, 출처 ID(`cue_ids`, `scene_ids`), 자동 검증 결과(`evidence_checks`) |
| `evidence.jsonl` | 타임스탬프가 포함된 발화(`cue`), 화면 OCR·로컬 의미(`scene`), 첫 전사(`asr_first_pass`) 원본 근거 라인 |
| `images/t*.webp` | 문서에서 실제로 인용된 핵심 자료 화면 캡처 이미지 |
| `graphs.html` | 수치 관계가 확인된 경우 생성되는 로컬 인터랙티브 차트 및 값 표 |
| `export_manifest.json` | 산출물 목록, 역할 매핑, SHA-256 파일 무결성 해시 |
| `visual.html` / `visual.json` | *(시각화 문서 모드)* 좌측 목차·라이트박스 이미지 확대·표·용어집·전체 대사 전문을 담은 자체 완결형 반응형 HTML 학습 문서 |
| `<영상이름>.<언어>.srt` | *(자막 생성 모드)* 기본 추출 폴더 루트에 바로 저장되는 UTF-8 SRT 자막 파일 |
| `<산출물>.html / .svg / ...` | *(AI 대화 산출물)* AI 대화에서 생성을 요청한 웹페이지·SVG·코드 파일이 추출 폴더 루트에 자동 저장 |

---

## 핵심 특징

<table>
  <thead>
    <tr>
      <th width="28%" align="left">영역</th>
      <th width="72%" align="left">주요 기능</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>🔒 <b>원본 이미지 0장 외부 전송</b></td>
      <td>원본 영상·오디오·캡처 프레임은 100% 로컬에서 처리하며, 원격 LLM에는 구조화된 텍스트·OCR·화면 관찰 JSON만 전달합니다.</td>
    </tr>
    <tr>
      <td>🎯 <b>2단계 지능형 화면 선별</b></td>
      <td>변화 탐지·코너 PIP 마스킹·픽셀 유사도 중복 제거 후 <code>MiniCPM-V</code>가 발표자·인터뷰 얼굴·자막·광고·엔딩을 걸러냅니다. 지식화 문서는 <code>LFM3-VL</code>로 자료 화면을 정밀 해석하고, 시각화 문서는 <code>LFM3-VL</code>을 생략해 빠르고 깔끔하게 핵심 슬라이드만 담습니다.</td>
    </tr>
    <tr>
      <td>🧩 <b>NVIDIA GPU에서 OCR 분리</b></td>
      <td>RapidOCR CUDA 워커를 별도 프로세스로 격리(2 GiB 상한)해 OCR 완료 즉시 VRAM을 100% 해제한 뒤 로컬 VLM을 순차 로드합니다.</td>
    </tr>
    <tr>
      <td>⚡ <b>프롬프트 캐싱 &amp; 최신 토큰 최적화</b></td>
      <td>무손실 OCR 압축, ≤25분 자동 분할, <code>CACHE_BREAK</code> 정적 접두사 KV 캐싱(Claude 1시간·Anthropic·OpenAI·Gemini), 대화 기록 관측 마스킹, 롤링 에피소드 메모리 요약, 빠른 의도 라우팅을 적용했습니다.</td>
    </tr>
    <tr>
      <td>✅ <b>출처 검증 &amp; 자동 복구</b></td>
      <td>3-Pass 합성 + <code>verify.py</code> 자동 수치 대조(지식화 문서)는 물론, 지식화·시각화·자막·커스텀 API 전반에 <code>InputLimit</code> 자동 분할과 JSON/스키마 오류 자동 보정 재시도를 지원합니다.</td>
    </tr>
    <tr>
      <td>🔌 <b>기본 CLI + UI 커스텀 API / 로컬 LLM 관리</b></td>
      <td>로그인된 <b>Codex</b>(<code>Sol / Terra / Luna</code>), <b>Antigravity</b>(<code>Carbon / Neon / Hydrogen / Helium</code>), <b>Claude</b>(<code>Opus / Sonnet / Haiku</code>)를 바로 쓰고, 상단 <b>모델 설정</b>에서 <b>OpenAI 호환 API · Anthropic · Gemini · 로컬 LLM(Ollama / LM Studio)</b> 최대 3개를 <code>.env</code>에 자동 저장·연결 테스트할 수 있습니다. 문서 정리 품질을 보장하기 위해 기본 문서 작성에서는 권장(<code>Sol · Neon · Opus</code>) 및 최소 기준(<code>Terra · Hydrogen · Sonnet</code>) 모델만 선택할 수 있도록 제한해 두었습니다.</td>
    </tr>
    <tr>
      <td>🌐 <b>네이티브 웹 검색 &amp; 리치 시각화 대화</b></td>
      <td>Codex(<code>--search</code>)·Claude(<code>WebSearch/WebFetch</code>)·Antigravity(<code>search_web</code>)는 자체 웹 검색을, 커스텀/로컬 모델은 서버 측 키 없는 검색(Exa → Parallel → Tavily → Wikipedia)을 자동 사용합니다. 대화창에서 차트·수식·코드 색상·KPI 카드·단계 카드·Mermaid 12·컬러 콜아웃을 렌더링하고 HTML/SVG/코드 산출물을 추출 폴더에 자동 저장합니다.</td>
    </tr>
    <tr>
      <td>🧰 <b>만들기 메뉴 &amp; 오디오 개요</b></td>
      <td>고른 영상을 클릭 한 번으로 요약·상세 정리·브리핑 보고서·Q&amp;A·슬라이드·마인드맵·인포그래픽·플래시카드·퀴즈·학습하기로 만듭니다. 오디오 개요·브리핑·인터뷰·토론은 로컬 Qwen3-TTS나 음성 API로 읽어 MP3로 저장합니다.</td>
    </tr>
    <tr>
      <td>📎 <b>첨부·영상 묶음·공유</b></td>
      <td>PDF·Office·HWPX·EPUB 파일, 그림(로컬 OCR), 웹 페이지를 대화에 첨부하고, 영상들을 이름 붙인 묶음으로 저장하고, 답변을 Slack·Discord·Telegram·Notion으로 보내며, 모든 대화에 적용할 대화 지침을 한 번에 정할 수 있습니다.</td>
    </tr>
    <tr>
      <td>🖥️ <b>12개 언어 웹 GUI &amp; 완료 알림음</b></td>
      <td>12개 언어 UI(아랍어 RTL 포함), 문서 종류 접두어가 붙는 해시 없는 폴더명, 모드별 태그·필터, 실시간 CLI 단계 진행바·경과 타이머, 그리고 어느 탭에 있든 작업 완료 시 울리는 부드러운 4음 벨 알림음(상단 켜기/끄기 버튼)을 제공합니다.</td>
    </tr>
    <tr>
      <td>▶️ <b>유튜브 URL 다운로드 &amp; 원클릭 업데이트</b></td>
      <td>로컬 영상 파일뿐 아니라 유튜브 영상 주소를 붙여넣으면 최대 1080p로 자동 다운로드해 지식화·시각화·자막 작업을 바로 시작합니다. 상단 업데이트 버튼 하나로 VideoReDoc과 유튜브 다운로드 엔진의 최신 안전 버전을 확인·업데이트하고, 문제 발생 시 이전 버전으로 안전하게 복구합니다.</td>
    </tr>
  </tbody>
</table>

---

## 기존 방식 대비 우위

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

### 유사 상업 서비스와의 비교

| 비교 항목 | 자막·음성 전사 서비스<br/>*(Vrew, Clova Note, Notta 등)* | 유튜브 요약 서비스<br/>*(릴리스 AI, Eightify, Glasp 등)* | 클라우드 리서치 도구<br/>*(NotebookLM 등)* | **VideoReDoc (오픈소스 로컬 우선)** |
|---|---|---|---|---|
| **로컬·비공개 영상 지원** | ✅ 가능하나 클라우드 업로드 필수 | △ 주로 유튜브 링크 중심 또는 클라우드 업로드 | △ 클라우드 업로드 필요 · 화면 OCR 미지원 | ✅ **모든 로컬 영상**(`.mp4/.mkv/.mov`) 100% 로컬 처리 |
| **화면 차트·표·코드·UI** | ❌ 음성 대사만 추출 | ❌ 대부분 자막/대사 기반 요약 | ❌ 텍스트/자막 기반 질의응답 | ✅ **로컬 OCR + VLM**으로 화면 속 수치·슬라이드·UI까지 보존 |
| **보안 및 데이터 소유권** | 외부 서버 저장 · 시간 제한 | 외부 클라우드 서버 저장 | 외부 클라우드 서버 저장 | ✅ **영상·이미지 외부 전송 0장**, 내 PC에 문서 DB 영구 보관 |
| **올인원 결과물** | `.srt` / 단순 텍스트 | 웹 요약 노트 | 웹 Q&A · 오디오 오버뷰 | ✅ **3모드+DB**: 지식화 문서 + 시각화 브리핑 HTML + `.srt` + 슬라이드·퀴즈·플래시카드·인포그래픽·로컬 오디오 개요를 만드는 AI 대화 |
| **AI 모델 선택권** | 서비스 고정 엔진 | 서비스 고정 모델 | 단일 공급자 고정 모델 | ✅ **Codex · Claude · Antigravity · 커스텀 API · 로컬 GPU(Ollama)** |
| **비용 및 사용 한도** | 월 구독 · 분/시간 단위 과금 | 월 구독 · 크레딧 제한 | 사용량 등급 · 플랫폼 종속 | 로컬 GPU 설치 · **무료 오픈소스(AGPL v3)**, 시간·파일 수 제한 없음 |

---

## 파이프라인 아키텍처 및 적용 기술

![VideoReDoc 하이브리드 아키텍처](assets/architecture.ko.svg)

### 적용 기술 스택

| 계층 | 언어 · 프레임워크 · 모델 | 역할 및 설계 특징 |
|---|---|---|
| **백엔드 & 파이프라인** | **Python 3.14**, SQLite, `ThreadingHTTPServer`, **FFmpeg 9** | 미디어 분석·WebP 프레임 추출·작업 큐·상태 영속화·해시 검증 재개 |
| **로컬 웹 GUI & 리더** | **TypeScript 6**, **React 19**, **Vite 8**, **Tailwind CSS 4**, TanStack Query, `react-markdown`, `mermaid` 12, ECharts, KaTeX, highlight.js | 3모드 작업 공간(**지식화 / 자막 / 시각화**), 문서·시각화 뷰어, 낱말·의미 검색, SVG 차트·KPI·단계 카드·Mermaid 지원 AI 대화, 만들기 메뉴(슬라이드·플래시카드·퀴즈·인포그래픽)와 PNG/SVG 저장(`html-to-image`), 커스텀 API/로컬 LLM `.env` 설정 모달, 12개 언어 UI(아랍어 RTL), Web Audio 완료 알림음 |
| **로컬 음성 전사 (STT)** | **faster-whisper (`large-v3`)**, CTranslate2, PyAV | 로컬 STT 기본(11개 언어 지원 · 32초 청크 + VAD + 발화 누락 재인식), 선택 외부 `.srt` 첨부 및 영상 내장 자막 허용 모드 지원 |
| **영상 변화 탐지 & 게이팅** | OpenCV, Pillow, `imagehash`, Shapely, `pyclipper` | 120초 블록 회색조 변화 탐지 + 30초 보강, 코너 PIP 움직임 마스킹, 다중 앵글 카메라 컷·광고판 병합 |
| **로컬 OCR** | **RapidOCR** (`PP-OCRv6 det`, `mobile cls`, `korean_PP-OCRv5` / `PP-OCRv6_rec_small`), `onnxruntime` 또는 `onnxruntime-gpu` | 영상 언어에 따라 한국어 전용 모델과 50개 언어 통합 모델을 자동 전환하며, Mac은 CPU, NVIDIA GPU 사용 시 별도 CUDA 워커(2 GiB VRAM 제한)로 실행 |
| **로컬 2단계 VLM** | **llama.cpp (`llama-server`)**, **MiniCPM-V-4.7-1B** (`Q4_K_M`), **LFM3-VL-2B** (`Q4_K_M`) | 1단계 `MiniCPM-V`가 `camera` vs `material` 분류 → 2단계 `LFM3-VL`이 선별 자료 화면만 JSON(`관찰·조건·결과·대사 관계`)으로 해석 |
| **문서 검색** | **SQLite FTS5**, **EmbeddingGemma 2** (`q4` ONNX), `onnxruntime` | 완성된 문서를 단락으로 나눠 낱말과 의미를 함께 비교해 순위를 매김. 새 문서는 백그라운드에서 한 번만 색인(CUDA 지원 시 유휴 GPU, 그 외 CPU)하고 다음 실행에도 유지 |
| **로컬 음성 합성** | **Qwen3-TTS** (`Qwen3-TTS-12Hz-0.6B-Base`), 본체와 공유하는 Python 3.14 환경, WSL2·Linux의 PyTorch 또는 Apple Silicon의 MLX, FFmpeg `libmp3lame` | 함께 배포하는 기준 목소리(`videoknow/voices/`)를 복제해 오디오 대본을 한 번에 하나씩 읽고, 영상 처리 중에는 기다림 |
| **대화 첨부 & 공유** | `pypdf`, 자체 DOCX/PPTX/XLSX/HWPX/EPUB 판독기, RapidOCR(CPU), Slack/Discord 웹훅, Telegram Bot API, Notion API | 첨부 파일·페이지에서 글자 추출(그림과 스캔 PDF 페이지는 GPU를 쓰지 않는 OCR), 서비스별 형식으로 답변을 바꾸고 긴 답변은 여러 메시지로 분할 |
| **원격 & 커스텀 LLM** | **Codex CLI** (`Sol / Terra / Luna`), **Antigravity CLI** (`Carbon / Neon / Hydrogen / Helium`), **Claude Code** (`Opus / Sonnet / Haiku`), **커스텀 API / Ollama** (`.env`, 최대 3슬롯) | 무손실 OCR 압축, 자동 분할, 3-Pass 합성, Claude 1h·Anthropic·Codex `seed + fork` 프롬프트 캐싱, CLI 네이티브 웹 검색 + 범용 웹 검색 폴백 |
| **자동 검증 & 내보내기** | `verify.py`, Node.js 20+ (`micromark` GFM 링크 변환기) | 본문·표·그래프 수치와 원본 발화·OCR 교차 대조, SHA-256 무결성 매니페스트 및 자동 내보내기 |

### 모드별 처리 파이프라인

| 모드 / 기능 | 처리 파이프라인 |
|---|---|
| 📘 **지식화 문서** | 로컬 STT + 밀집 변화 탐지 + OCR + 2단계 로컬 VLM(`MiniCPM-V` → `LFM3-VL`) + 3-Pass(`Ledger → Draft → Audit`) + `verify.py` 자동 검증 |
| 🎨 **시각화 문서** | 전용 경량 6단계 파이프라인: STT + ≤40장 키프레임 + 픽셀 유사도 중복 제거 + OCR + 엄격한 `MiniCPM-V` 자료 선별(인물·광고·오프닝/엔딩 제거, **무거운 `LFM3-VL` 생략**으로 약 20~30배 빠른 화면 분석) |
| 🎬 **자막 생성 (`.srt`)** | 원문/동일 언어는 외부 AI 호출 없이 로컬 STT만 실행, 번역 시 청크 단위 JSON 번역 + 자동 재시도/이분 분할 |
| 💬 **자연어 검색 & AI 대화** | 지식화·시각화 문서 최신본 낱말(SQLite FTS5, 한국어/CJK) + 의미(로컬 임베딩 모델) 검색, 대화 목록 사이드바(이어하기·삭제), CLI 네이티브 웹 검색 + 커스텀·로컬 모델용 키 없는 웹 검색, 인터랙티브 차트·수식·KPI 카드·단계 카드·Mermaid 12·컬러 콜아웃·`artifact:*` 파일 자동 저장, **만들기** 메뉴는 고른 문서의 모든 구간(전체 영상이면 영상별 개요)을 읽고, 오디오 대본은 로컬 TTS나 음성 API가 읽으며, 첨부 파일은 질문에 맞는 부분을 골라 전달 |

<details>
<summary><b>세부 데이터 흐름 보기 (Mermaid 다이어그램)</b></summary>

```mermaid
flowchart TD
    V[영상 파일 / 선택 SRT] --> A[FFmpeg 16 kHz 오디오 / 내장 자막 검증]
    V --> F[변화 탐지 + PIP 마스크 + 다중 앵글 병합]
    A --> STT[faster-whisper large-v3]
    F --> OCR[RapidOCR · CUDA 또는 CPU]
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

## 개발 환경 및 설치 방법

### Windows WSL2와 Mac 공통 설치

**Windows는 WSL2의 Ubuntu 터미널에서, Mac은 기본 터미널에서** 아래 명령을 실행하세요. [설치 스크립트](scripts/install.sh)가 운영체제를 감지합니다. Linux x86_64에서도 같은 명령을 사용합니다.

| 준비할 항목 | Windows WSL2 / Linux (x86_64) | Mac (Apple Silicon, arm64) |
|---|---|---|
| 필수 도구 | Git, Python 3.14와 venv, Node.js 20.19+ (20.x) 또는 22.12+과 npm, FFmpeg 9와 ffprobe | Xcode 명령줄 도구(`xcode-select --install`)와 Homebrew. 설치 스크립트가 누락된 uv·Node.js·FFmpeg를 설치하고 Python 3.14를 준비합니다. |
| 영상 처리 | NVIDIA GPU(VRAM 4 GiB 이상)와 CUDA 12 이상 드라이버 권장. GPU OCR 사용 가능 | 화면 분석은 Metal, Whisper 전사는 실험적 MPS FP16(미지원 시 CPU), OCR과 검색은 CPU |
| 로컬 음성 | PyTorch와 Qwen3-TTS, CUDA 또는 CPU | MLX와 Qwen3-TTS, Metal GPU |
| 디스크 | 약 17~19 GB 여유 권장. 음성 환경 약 9 GB 포함 | M4 Pro(24 GB)에서 모델·런타임 자산 약 8.5 GiB 실측(음성 가중치 약 2.5 GB 포함). 설치 환경·작업 공간 별도 |

두 환경 모두 FFmpeg에 `libwebp`와 `libmp3lame` 인코더가 필요합니다. 처음 설치할 때 인터넷으로 모델을 받습니다. WSL2에서는 `/mnt/c` 대신 아래와 같이 Linux 홈에 설치하세요. Mac은 Apple Silicon 기본 환경에서 실행하세요. Intel Mac과 Rosetta는 지원하지 않습니다.

**원클릭 설치 파일 내려받기 ([전체 릴리스](https://github.com/rahoney/VideoReDoc/releases)):**
- **Windows (WSL2)**: [**`Install-VideoReDoc-Windows.cmd` 다운로드**](https://github.com/rahoney/VideoReDoc/releases/latest/download/Install-VideoReDoc-Windows.cmd) 후 더블클릭 (최초 1회 SmartScreen 경고 시 **추가 정보 → 실행**)
- **macOS (Apple Silicon)**: [**`VideoReDoc-macOS-arm64.dmg` 다운로드**](https://github.com/rahoney/VideoReDoc/releases/latest/download/VideoReDoc-macOS-arm64.dmg) 후 안의 **`Install VideoReDoc.command`** 더블클릭 (최초 1회 보안 경고 시 **시스템 설정 → 개인정보 보호 및 보안 → 확인 없이 열기**)

터미널에서 저장소를 직접 클론해 설치하려면 아래 명령을 실행하세요:

```bash
git clone https://github.com/rahoney/VideoReDoc.git ~/projects/VideoReDoc
cd ~/projects/VideoReDoc
bash scripts/install.sh
```

이미 저장소가 있으면 해당 폴더에서 마지막 명령만 실행하세요. Mac에서는 [Install VideoReDoc.command](Install%20VideoReDoc.command)를 더블클릭해 설치한 뒤 바탕화면의 **VideoReDoc.app**을 열어도 됩니다. 기본 설치에 웹 화면과 **로컬 음성 합성**이 포함되므로 추가 옵션이나 음성 API 키가 필요 없습니다.

최종 문서 정리와 AI 대화의 대본 작성에는 로그인한 Codex CLI·Claude Code·Antigravity CLI 중 하나를 사용하거나 **모델 설정**에서 API 또는 로컬 모델을 연결하세요. 모델 설치 후 원문 자막과 `--prepare-only`는 로컬에서 처리합니다.

**Windows(WSL2)·macOS 공통 업데이트.** 웹 화면 오른쪽 상단의 업데이트 버튼으로 VideoReDoc과 유튜브 다운로드 엔진을 원클릭 자동 업데이트할 수 있습니다. Git 저장소에서 수동 업데이트할 때는 서버를 종료한 뒤(Mac: **VRD → VideoReDoc 종료**) `git pull --ff-only && bash scripts/install.sh --skip-assets`를 실행하세요.

서버가 열려 있거나 실행·대기 중인 영상 처리 및 저장 작업이 있으면 설치를 중단합니다. 설치가 끝난 뒤 GUI를 실행하세요. Mac은 설치 실패 시 백업한 실행 환경과 모델을 복원합니다. 실행 아이콘 자동 복원까지 실패하면 바탕화면의 **VideoReDoc Recovery …** 폴더에 `previous.app`이 남습니다.

본체와 로컬 음성은 Python 3.14의 `.venv`를 공유합니다. 기본 설치는 [의존성 목록](requirements.txt)의 고정 버전을 따르며 두 환경 모두 Transformers 5.20.2, Hugging Face Hub 2.4.0, Tokenizers 0.23.3을 사용합니다. 음성은 별도 프로세스에서 실행하며 WSL2·Linux는 PyTorch 2.15.0과 비공식 호환판 [qwen-tts-compat](https://pypi.org/project/qwen-tts-compat/) 0.1.1.post1을, Apple Silicon은 MLX 0.32.5와 MLX Audio 0.6.10을 사용합니다. 업데이트할 때는 기존 환경과 웹 빌드의 임시 백업 공간이 필요합니다. 이전 음성 전용 환경은 그대로 보존합니다.

| 설치 옵션 | 동작 |
|---|---|
| `--check` | `bash scripts/install.sh --check`로 현재 도구만 점검 |
| `--skip-assets` | 모델 다운로드와 음성 설치 생략. 처음 설치할 때는 기본값 권장 |
| `--no-shortcut` | WSL2는 바로가기 생략, Mac은 앱을 만들지 않고 저장소 안에 설치 |
| `--python PATH` | WSL2·Linux에서 Python 3.14 실행 파일 지정 |

<details>
<summary><b>WSL2 및 Linux 수동 설치</b></summary>

기본 모델 경로는 `data/assets/`입니다. GPU OCR 설치 뒤 `pip check`에 faster-whisper와 qwen-tts-compat가 CPU 패키지 `onnxruntime`을 요구한다는 경고가 나올 수 있습니다. GPU 패키지가 같은 모듈을 제공하므로 두 패키지를 함께 설치하면 파일이 덮어써집니다. GPU OCR은 `python scripts/setup_assets.py --check`로 확인하세요.

```bash
# 1. Python 3.14 가상 환경 생성, 의존성 설치 및 `vrd` / `videoredoc` 명령 등록
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install --no-deps -e .
python -m pip check

# 2. 로컬 모델(화면 해석·문서 검색)·RapidOCR·llama-server·Whisper 자산 다운로드 및 SHA-256 검증 (약 6.4 GB)
python3 scripts/setup_assets.py          # 상태 점검만 실행: --check, 업데이트 후 다시 실행하면 새로 추가된 모델만 받음

# 3. 웹 워크스페이스 & 문서 리더 빌드
npm ci --prefix web && npm run build --prefix web

# 4. 오디오 개요용 로컬 음성 모델 다운로드와 로드 확인
python videoknow/tts_worker.py --install-torch
```

</details>

다음 단계: [사용 방법](#사용-방법)에서 첫 영상을 실행해 보세요.

---

## 사용 방법

### 1. 로컬 웹 GUI 실행 (권장)

Windows와 Mac에서는 바탕화면 아이콘을 더블클릭하면 로컬 서버가 시작되고 기본 브라우저가 열립니다.

- **Windows WSL2**에서 **VideoReDoc** 바로가기 또는 저장소의 **Start VideoReDoc.cmd**를 실행하세요. 바로가기가 없으면 WSL2에서 `bash scripts/create-shortcut.sh`를 실행하세요. 기본 결과 폴더는 `%USERPROFILE%\Downloads\VideoReDoc_Result_Extract`입니다.
- **Mac**에서 **VideoReDoc.app**을 실행하세요. 메뉴 막대 **VRD**에서 화면 다시 열기, 로그 확인, 재시작, 종료를 할 수 있습니다. 기본 결과 폴더는 `~/VideoReDoc_Result_Extract`입니다. 앱은 `~/Library/Application Support/VideoReDoc`에 코드·모델·설정·대기열을 별도로 보관합니다. 저장소의 API 키와 대기열은 가져오지 않습니다.
- **Linux 또는 저장소에 직접 설치한 경우** 저장소에서 `source .venv/bin/activate` 후 `vrd gui`를 실행하세요. CLI 명령도 이 환경에서 사용합니다.

브라우저가 열리지 않으면 서버가 준비된 뒤 `http://127.0.0.1:8766`에 접속하세요. **작업 공간**에서 지식화 문서·자막 생성·시각화 문서를 선택하고 **문서 보기 → AI 검색 · 대화 → 만들기 → 듣기**에서 오디오를 생성하세요.

### 2. 커스텀 API 및 로컬 LLM 추가 (선택)

상단 **모델 설정** 버튼(또는 [.env.example](.env.example) 참고해 `.env` 편집)에서 OpenAI 호환 API(DeepSeek, Qwen, OpenRouter, Groq, K-EXAONE 등), Anthropic, Gemini, **로컬 LLM(Ollama / LM Studio, API 키 불필요)**을 최대 3개까지 등록할 수 있습니다. 커스텀·로컬 모델의 웹 검색은 키 없이 동작합니다. 검색어는 무료 공개 서비스(Exa, Parallel, Tavily, Wikipedia)로 전송되며 서비스마다 사용 한도가 있습니다. `.env`에 `TAVILY_API_KEY` 또는 `BRAVE_SEARCH_API_KEY`를 넣으면 그 서비스를 먼저 사용합니다.

### 3. AI 대화: 만들기·첨부·듣기·보내기

1. **문서 보기** → AI 대화에서 대상을 고릅니다: 전체 영상, 일부 영상, 또는 저장한 묶음.
2. **만들기**(정리·듣기·시각·학습)에서 항목을 고르거나 질문을 입력합니다. 함께 읽힐 자료가 있으면 먼저 클립 버튼으로 파일이나 링크를 첨부합니다.
3. 만든 결과를 저장(PNG/SVG, 슬라이드 HTML, MP3)하거나 답변을 복사하고, **보내기**로 Slack·Discord·Telegram·Notion에 올립니다. 처음에는 대화상자에 그 서비스의 웹훅이나 토큰을 붙여 넣고 **시험 메시지 보내기**로 연결을 확인합니다.
4. 모든 대화에 적용할 내용은 **AI 대화 설정**(⚙️)에 한 번 적어 둡니다.

대본은 대화 모델이 작성하며 로컬 음성 합성에는 음성 API가 필요 없습니다. 상단 업데이트 버튼에서 VideoReDoc과 유튜브 다운로드 엔진의 최신 안전 버전을 확인하고 원클릭으로 업데이트할 수 있습니다(VideoReDoc 업데이트 시 서버가 자동 재시작됩니다).

### 4. CLI 빠른 실행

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
## 후원

VideoReDoc이 도움이 되셨다면 [GitHub Sponsors](https://github.com/sponsors/rahoney), [Ctee](https://ctee.kr/place/wikihoney)(국내), [Ko-fi](https://ko-fi.com/wikihoney)(해외)로 개발을 후원하실 수 있습니다.

## 라이선스

© 2026 rahoney. VideoReDoc은 **GNU Affero General Public License v3.0 (AGPL-3.0)** 을 따릅니다. 전문은 [LICENSE](LICENSE)를 참고하세요.

설치 시 [setup_assets.py](scripts/setup_assets.py)로 내려받는 외부 모델·런타임(`faster-whisper`, `RapidOCR`, `llama.cpp`, `MiniCPM-V`, `LFM3-VL`, `EmbeddingGemma 2`)은 본 저장소에 포함되지 않으며, 각 배포처의 원래 라이선스를 따릅니다. 기본 설치하는 Qwen3-TTS 모델과 MLX, PyTorch도 마찬가지입니다. `videoknow/voices/`의 기준 목소리는 Qwen3-TTS VoiceDesign으로 설계한 합성 음성이며 실존 인물의 녹음이 아닙니다.
