import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'

export type Lang = 'en' | 'ko'

const LANG_KEY = 'videoredoc-lang'

function detectInitialLang(): Lang {
  try {
    const param = new URLSearchParams(location.search).get('lang')
    if (param === 'ko' || param === 'en') return param
    const saved = localStorage.getItem(LANG_KEY)
    if (saved === 'ko' || saved === 'en') return saved
  } catch {
    /* ignore storage errors */
  }
  return 'en'
}

type LangContextValue = {
  lang: Lang
  setLang: (next: Lang) => void
}

const LangContext = createContext<LangContextValue>({ lang: 'en', setLang: () => undefined })

export function LangProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(detectInitialLang)

  function setLang(next: Lang) {
    setLangState(next)
    try {
      localStorage.setItem(LANG_KEY, next)
    } catch {
      /* ignore storage errors */
    }
  }

  useEffect(() => {
    document.documentElement.lang = lang
    document.title = lang === 'ko' ? 'VideoReDoc · 영상 문서화' : 'VideoReDoc · Video Knowledge Workspace'
  }, [lang])

  return <LangContext.Provider value={{ lang, setLang }}>{children}</LangContext.Provider>
}

export function useLang() {
  return useContext(LangContext)
}

const STAGE_EN: Record<string, string> = {
  '음성 전사': 'Speech Transcription',
  '화면 캡처': 'Frame Capture',
  'OCR': 'OCR',
  '화면 분류': 'Scene Classification',
  '화면 의미 분석': 'Visual Analysis',
  '최종 문서 정리': 'Document Synthesis',
  '근거 확인': 'Fact Verification',
  '최종 저장': 'Final Export',
  '최종 문서 정리 대기': 'Waiting for Synthesis',
  '최종 저장 대기': 'Waiting for Export',
  '단계 준비': 'Preparing Stage',
}

export function translateStage(label: string, lang: Lang): string {
  if (lang === 'ko') return label
  if (STAGE_EN[label]) return STAGE_EN[label]
  if (label.endsWith(' 대기')) {
    const base = label.slice(0, -3)
    return `Waiting · ${STAGE_EN[base] ?? base}`
  }
  return label
}

const TAG_EN: Record<string, string> = {
  stock: 'Stocks',
  it_dev: 'Software Dev',
  ai_tech: 'AI / Tech',
  humanities: 'Humanities',
  economy: 'Economy',
  business: 'Business',
  real_estate: 'Real Estate',
  automation: 'Automation',
  blockchain: 'Blockchain',
  crypto: 'Crypto',
  tax: 'Tax',
  lecture: 'Lecture',
  hands_on: 'Hands-on',
  interview: 'Interview',
  dev_screen: 'Code / Dev',
  software_ui: 'Software UI',
  whiteboard: 'Whiteboard',
  dynamic_screen: 'Dynamic UI',
  chart: 'Charts',
  diagram: 'Diagrams',
  image: 'Images',
  screen_3d: '3D View',
}

export function translateTag(id: string, fallback: string, lang: Lang): string {
  if (lang === 'ko') return fallback
  return TAG_EN[id] ?? fallback
}

const CHECK_STATUS_EN: Record<string, string> = {
  verified: 'Verified',
  mismatch: 'Mismatch',
  needs_check: 'Needs Check',
}

export function translateCheckStatus(status: string, fallback: string, lang: Lang): string {
  if (lang === 'ko') return fallback
  return CHECK_STATUS_EN[status] ?? fallback
}

export const JOB_STATE_LABELS: Record<Lang, Record<string, string>> = {
  en: {
    queued: 'Queued',
    cloud_queued: 'Synthesis Queued',
    running: 'Running',
    prepared: 'Prepared',
    document: 'Document Ready',
    export_queued: 'Export Queued',
    export_failed: 'Export Failed',
    saved: 'Saved',
    existing: 'Saved',
    interrupted: 'Interrupted',
    failed: 'Failed',
    quota: 'Quota Limit',
    cloud_wait: 'Waiting Synthesis',
    cleaning: 'Cleaning',
    cleanup_failed: 'Cleanup Retry',
  },
  ko: {
    queued: '대기 중',
    cloud_queued: '합성 대기',
    running: '처리 중',
    prepared: '준비 완료',
    document: '문서 완료',
    export_queued: '저장 대기',
    export_failed: '저장 실패',
    saved: '저장 완료',
    existing: '저장 완료',
    interrupted: '중단됨',
    failed: '처리 실패',
    quota: '사용량 한도',
    cloud_wait: '합성 대기',
    cleaning: '정리 중',
    cleanup_failed: '정리 재시도',
  },
}

export const MEANING_LABELS: Record<Lang, Record<string, string>> = {
  en: {
    observed_facts: 'Observed on Screen',
    speech_relationship: 'Link to Speech',
    conditions_and_results: 'Conditions & Results',
    uncertainties: 'Needs Verification',
    ocr_requests: 'Additional Checks',
  },
  ko: {
    observed_facts: '화면 관찰',
    speech_relationship: '대사와의 관계',
    conditions_and_results: '조건과 결과',
    uncertainties: '확인 필요',
    ocr_requests: '추가 확인 항목',
  },
}

export const AUDIO_DESCRIPTIONS: Record<Lang, Record<string, string>> = {
  en: {
    clean: 'Normalizes audio loudness to standard levels.',
    boost: 'Boosts overall volume for quiet recordings.',
    voice: 'Reduces low/high noise and emphasizes speech.',
    strong: 'Applies tighter speech bandpass and stronger leveling.',
  },
  ko: {
    clean: '녹음 음량을 표준 수준으로 맞춥니다.',
    boost: '소리가 작은 녹음의 전체 음량을 올립니다.',
    voice: '저음·고음과 배경 잡음을 줄이고 말소리를 강조합니다.',
    strong: '음성 대역을 더 좁히고 음량 차이를 더 강하게 줄입니다.',
  },
}
