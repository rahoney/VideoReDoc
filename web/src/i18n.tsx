import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react'
import { ar } from './locales/ar'
import { de } from './locales/de'
import { en, type MessageKey, type Messages } from './locales/en'
import { es } from './locales/es'
import { fr } from './locales/fr'
import { id } from './locales/id'
import { ja } from './locales/ja'
import { ko } from './locales/ko'
import { pt } from './locales/pt'
import { tr } from './locales/tr'
import { zhHans } from './locales/zhHans'
import { zhHant } from './locales/zhHant'

export type { MessageKey, Messages }

export type Lang =
  | 'en'
  | 'ko'
  | 'ja'
  | 'zh-Hans'
  | 'zh-Hant'
  | 'es'
  | 'fr'
  | 'de'
  | 'pt'
  | 'id'
  | 'tr'
  | 'ar'

export const UI_LANGUAGES: readonly { code: Lang; nativeLabel: string }[] = [
  { code: 'en', nativeLabel: 'English' },
  { code: 'ko', nativeLabel: '한국어' },
  { code: 'ja', nativeLabel: '日本語' },
  { code: 'zh-Hans', nativeLabel: '简体中文' },
  { code: 'zh-Hant', nativeLabel: '繁體中文' },
  { code: 'es', nativeLabel: 'Español' },
  { code: 'fr', nativeLabel: 'Français' },
  { code: 'de', nativeLabel: 'Deutsch' },
  { code: 'pt', nativeLabel: 'Português' },
  { code: 'id', nativeLabel: 'Bahasa Indonesia' },
  { code: 'tr', nativeLabel: 'Türkçe' },
  { code: 'ar', nativeLabel: 'العربية' },
] as const

export const SPEECH_LANGUAGE_CODES = [
  'en',
  'ko',
  'ja',
  'zh',
  'es',
  'fr',
  'de',
  'pt',
  'id',
  'tr',
  'ar',
] as const

export const OUTPUT_LANGUAGE_CODES: readonly Lang[] = [
  'en',
  'ko',
  'ja',
  'zh-Hans',
  'zh-Hant',
  'es',
  'fr',
  'de',
  'pt',
  'id',
  'tr',
  'ar',
] as const

const MESSAGES: Record<Lang, Messages> = {
  en,
  ko,
  ja,
  'zh-Hans': zhHans,
  'zh-Hant': zhHant,
  es,
  fr,
  de,
  pt,
  id,
  tr,
  ar,
}

const NATIVE_FALLBACKS: Record<string, string> = {
  en: 'English',
  ko: '한국어',
  ja: '日本語',
  zh: '中文',
  'zh-Hans': '简体中文',
  'zh-Hant': '繁體中文',
  es: 'Español',
  fr: 'Français',
  de: 'Deutsch',
  pt: 'Português',
  id: 'Bahasa Indonesia',
  tr: 'Türkçe',
  ar: 'العربية',
}

const VALID_LANGS = new Set<string>(UI_LANGUAGES.map(item => item.code))

function parseLang(value: string | null): Lang | null {
  if (!value) return null
  if (VALID_LANGS.has(value)) return value as Lang
  if (value === 'zh') return 'zh-Hans'
  return null
}

export function normalizeOutputLangCode(code: string | undefined): Lang | null {
  if (!code) return null
  return parseLang(code)
}

const displayNameCache = new Map<Lang, Intl.DisplayNames | null>()

function getDisplayNames(uiLang: Lang): Intl.DisplayNames | null {
  if (displayNameCache.has(uiLang)) return displayNameCache.get(uiLang) ?? null
  let instance: Intl.DisplayNames | null = null
  try {
    instance = new Intl.DisplayNames([uiLang], { type: 'language' })
  } catch {
    instance = null
  }
  displayNameCache.set(uiLang, instance)
  return instance
}

export function formatLanguageName(code: string, uiLang: Lang): string {
  if (code === 'original') return translate(uiLang, 'subtitleOriginal')
  const dn = getDisplayNames(uiLang)
  if (dn) {
    try {
      const label = dn.of(code)
      if (label && label !== code) {
        return label.charAt(0).toLocaleUpperCase(uiLang) + label.slice(1)
      }
    } catch {
      /* fallback below */
    }
  }
  return NATIVE_FALLBACKS[code] ?? code.toUpperCase()
}

export function translate(lang: Lang, key: MessageKey, vars?: Record<string, string | number>): string {
  const table = MESSAGES[lang] ?? en
  let text = table[key] ?? en[key]
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      text = text.replaceAll(`{${k}}`, String(v))
    }
  }
  return text
}

const LANG_KEY = 'videoredoc-lang'

function detectInitialLang(): Lang {
  try {
    const param = parseLang(new URLSearchParams(location.search).get('lang'))
    if (param) return param
    const saved = parseLang(localStorage.getItem(LANG_KEY))
    if (saved) return saved
  } catch {
    /* ignore storage errors */
  }
  return 'en'
}

type LangContextValue = {
  lang: Lang
  setLang: (next: Lang) => void
  t: (key: MessageKey, vars?: Record<string, string | number>) => string
}

const LangContext = createContext<LangContextValue>({
  lang: 'en',
  setLang: () => undefined,
  t: (key, vars) => translate('en', key, vars),
})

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

  const t = useCallback(
    (key: MessageKey, vars?: Record<string, string | number>) => translate(lang, key, vars),
    [lang],
  )

  useEffect(() => {
    document.documentElement.lang = lang
    document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr'
    document.title = translate(lang, 'pageTitle')
  }, [lang])

  return <LangContext.Provider value={{ lang, setLang, t }}>{children}</LangContext.Provider>
}

export function useLang() {
  return useContext(LangContext)
}

const STAGE_KEY: Record<string, MessageKey> = {
  '음성 전사': 'stageSpeech',
  '화면 캡처': 'stageCapture',
  'OCR': 'stageOcr',
  '화면 분류': 'stageClassify',
  '화면 의미 분석': 'stageMeaning',
  '최종 문서 정리': 'stageSynthesis',
  '시각화 문서 정리': 'stageVisual',
  '자막 번역': 'stageTranslate',
  '근거 확인': 'stageVerify',
  '최종 저장': 'stageExport',
  '최종 문서 정리 대기': 'stageWaitingSynthesis',
  '시각화 문서 정리 대기': 'stageWaitingVisual',
  '자막 번역 대기': 'stageWaitingTranslate',
  '최종 저장 대기': 'stageWaitingExport',
  '단계 준비': 'stagePreparing',
}

export function translateStage(label: string, lang: Lang): string {
  const key = STAGE_KEY[label]
  if (key) return translate(lang, key)
  if (label.endsWith(' 대기')) {
    const base = label.slice(0, -3)
    const baseKey = STAGE_KEY[base]
    const stage = baseKey ? translate(lang, baseKey) : base
    return translate(lang, 'stageWaitingPrefix', { stage })
  }
  return label
}

const TAG_KEY: Record<string, MessageKey> = {
  general: 'tagGeneral',
  stock: 'tagStock',
  economy: 'tagEconomy',
  business: 'tagBusiness',
  real_estate: 'tagRealEstate',
  tax: 'tagTax',
  blockchain: 'tagBlockchain',
  crypto: 'tagCrypto',
  it_dev: 'tagItDev',
  ai_tech: 'tagAiTech',
  automation: 'tagAutomation',
  engineering: 'tagEngineering',
  physics_astro: 'tagPhysicsAstro',
  chemistry_materials: 'tagChemistryMaterials',
  bio_medicine: 'tagBioMedicine',
  humanities: 'tagHumanities',
  politics_news: 'tagPoliticsNews',
  law: 'tagLaw',
  religion: 'tagReligion',
  gaming: 'tagGaming',
  entertainment: 'tagEntertainment',
  cooking_life: 'tagCookingLife',
  lecture: 'tagLecture',
  hands_on: 'tagHandsOn',
  interview: 'tagInterview',
  dev_screen: 'tagDevScreen',
  software_ui: 'tagSoftwareUi',
  whiteboard: 'tagWhiteboard',
  dynamic_screen: 'tagDynamicScreen',
  chart: 'tagChart',
  diagram: 'tagDiagram',
  image: 'tagImage',
  screen_3d: 'tagScreen3d',
}

export function translateTag(id: string, fallback: string, lang: Lang): string {
  const key = TAG_KEY[id]
  return key ? translate(lang, key) : fallback
}

const CHECK_STATUS_KEY: Record<string, MessageKey> = {
  verified: 'checkVerified',
  mismatch: 'checkMismatch',
  needs_check: 'checkNeedsCheck',
}

export function translateCheckStatus(status: string, fallback: string, lang: Lang): string {
  const key = CHECK_STATUS_KEY[status]
  return key ? translate(lang, key) : fallback
}

const JOB_STATE_KEY: Record<string, MessageKey> = {
  queued: 'stateQueued',
  cloud_queued: 'stateCloudQueued',
  running: 'stateRunning',
  cancelling: 'stateCancelling',
  cancelled: 'stateCancelled',
  prepared: 'statePrepared',
  document: 'stateDocument',
  export_queued: 'stateExportQueued',
  export_failed: 'stateExportFailed',
  saved: 'stateSaved',
  existing: 'stateSaved',
  interrupted: 'stateInterrupted',
  failed: 'stateFailed',
  quota: 'stateQuota',
  cloud_wait: 'stateCloudWait',
  cleaning: 'stateCleaning',
  cleanup_failed: 'stateCleanupFailed',
}

export function translateJobState(state: string, lang: Lang): string {
  const key = JOB_STATE_KEY[state]
  return key ? translate(lang, key) : state
}

const MEANING_KEY: Record<string, MessageKey> = {
  observed_facts: 'meaningObserved',
  speech_relationship: 'meaningSpeech',
  conditions_and_results: 'meaningConditions',
  uncertainties: 'meaningUncertainties',
  ocr_requests: 'meaningOcr',
}

export function translateMeaningLabel(label: string, lang: Lang): string {
  const key = MEANING_KEY[label]
  return key ? translate(lang, key) : label
}

const AUDIO_DESC_KEY: Record<string, MessageKey> = {
  clean: 'audioDescClean',
  boost: 'audioDescBoost',
  voice: 'audioDescVoice',
  strong: 'audioDescStrong',
}

export function translateAudioDesc(preset: string, lang: Lang): string {
  const key = AUDIO_DESC_KEY[preset]
  return key ? translate(lang, key) : ''
}

const CLI_ERROR_KEY: Record<string, MessageKey> = {
  'CLI가 설치되지 않았습니다.': 'cliErrNotInstalled',
  '로그인이 필요합니다.': 'cliErrLoginRequired',
  '사용량 한도를 초과했습니다.': 'cliErrQuota',
  '응답 시간이 초과되었습니다.': 'cliErrTimeout',
}

export function translateCliError(error: string, lang: Lang): string {
  const key = CLI_ERROR_KEY[error.trim()]
  return key ? translate(lang, key) : error
}
