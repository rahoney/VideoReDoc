import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AlertCircle, BookOpen, CheckCircle2, ChevronDown, Globe, Info, Layers3, Loader2, Plug, Plus, Power, Trash2, Volume2, VolumeX } from 'lucide-react'
import { Workspace } from './workspace'
import { api, type CliProvider, type CliTestResponse, type CustomProviderConfig, type Settings } from './api'
import { type Lang, LangProvider, UI_LANGUAGES, translateCliError, useLang } from './i18n'
import { loadSoundEnabled, playCompletionChime, saveSoundEnabled, unlockAudioOnGesture } from './sound'
import { Modal } from './ui'
import './style.css'

const Documents = lazy(() => import('./reader'))
const client = new QueryClient()

type CustomMode = 'openai' | 'anthropic' | 'gemini' | 'local'

const DEFAULT_URLS: Record<CustomMode, string> = {
  openai: 'https://api.deepseek.com/v1',
  anthropic: 'https://api.anthropic.com',
  gemini: 'https://generativelanguage.googleapis.com/v1beta',
  local: 'http://localhost:11434/v1',
}

function CliSetupModal({ required, providers, customConfigs, testing, testError, onTest, onSaveCustom, onDeleteCustom, onConfirm }: {
  required: boolean
  providers: CliProvider[]
  customConfigs: CustomProviderConfig[]
  testing: string | null
  testError: string
  onTest: (backend: CliProvider['backend']) => void
  onSaveCustom: (payload: {
    slot: number; name: string; base_url: string; model: string; api_key: string
    api_format: 'openai' | 'anthropic' | 'gemini'; is_local: boolean; keep_existing_key: boolean
  }) => Promise<CliProvider>
  onDeleteCustom: (slot: number) => Promise<void>
  onConfirm: () => void
}) {
  const { lang, t } = useLang()
  const hasConnected = providers.some(p => p.ok)
  const [editorOpen, setEditorOpen] = useState(false)
  const [slot, setSlot] = useState<number>(1)
  const [mode, setMode] = useState<CustomMode>('openai')
  const [name, setName] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [savingCustom, setSavingCustom] = useState(false)
  const [customMsg, setCustomMsg] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null)

  const currentSlotConfig = customConfigs.find(c => c.slot === slot) ?? null

  function loadSlot(nextSlot: number) {
    setSlot(nextSlot)
    setCustomMsg(null)
    const existing = customConfigs.find(c => c.slot === nextSlot)
    if (existing) {
      setMode(existing.is_local ? 'local' : existing.api_format)
      setName(existing.name)
      setBaseUrl(existing.base_url)
      setModel(existing.model)
      setApiKey('')
    } else {
      setMode('openai')
      setName('')
      setBaseUrl('')
      setModel('')
      setApiKey('')
    }
  }

  function changeMode(nextMode: CustomMode) {
    const prevDefault = DEFAULT_URLS[mode]
    setMode(nextMode)
    if (!baseUrl.trim() || baseUrl.trim() === prevDefault || Object.values(DEFAULT_URLS).includes(baseUrl.trim())) {
      setBaseUrl(DEFAULT_URLS[nextMode])
    }
    if (nextMode === 'local') {
      setApiKey('')
    }
  }

  async function handleSaveCustom() {
    setSavingCustom(true)
    setCustomMsg(null)
    try {
      const isLocal = mode === 'local'
      const res = await onSaveCustom({
        slot,
        name: name.trim(),
        base_url: baseUrl.trim(),
        model: model.trim(),
        api_key: isLocal ? '' : apiKey.trim(),
        api_format: isLocal ? 'openai' : mode,
        is_local: isLocal,
        keep_existing_key: !isLocal && !apiKey.trim() && !!currentSlotConfig?.has_api_key,
      })
      setApiKey('')
      if (res.ok) {
        setCustomMsg({ kind: 'ok', text: t('customAiSavedOk') })
      } else {
        setCustomMsg({ kind: 'err', text: t('customAiSavedWarn', { error: res.error ? translateCliError(res.error, lang) : '' }) })
      }
    } catch (err) {
      setCustomMsg({ kind: 'err', text: String(err) })
    } finally {
      setSavingCustom(false)
    }
  }

  async function handleDeleteCustom() {
    setSavingCustom(true)
    setCustomMsg(null)
    try {
      await onDeleteCustom(slot)
      setName('')
      setBaseUrl('')
      setModel('')
      setApiKey('')
      setCustomMsg({ kind: 'ok', text: t('customAiDeleted') })
    } catch (err) {
      setCustomMsg({ kind: 'err', text: String(err) })
    } finally {
      setSavingCustom(false)
    }
  }

  const busyAny = testing !== null || savingCustom

  return <Modal
    title={required ? t('cliModalTitleRequired') : t('cliModalTitleOptional')}
    closable={!required}
    onClose={onConfirm}>
    <p>{required ? t('cliModalDescRequired') : t('cliModalDescOptional')}</p>
    <div className="cli-provider-list">
      {providers.map(provider => {
        const busy = testing === provider.backend
        const statusText = busy
          ? t('cliChecking')
          : provider.ok
            ? (provider.elapsed_ms != null
              ? t('cliConnectedWithTime', { sec: (provider.elapsed_ms / 1000).toFixed(1) })
              : t('cliConnected'))
            : provider.error
              ? translateCliError(provider.error, lang)
              : t('cliClickToCheck')
        return <button key={provider.backend} type="button"
          className={'cli-provider-card' + (provider.ok ? ' is-ok' : provider.status === 'error' || provider.status === 'not_installed' ? ' is-error' : '')}
          disabled={busyAny}
          onClick={() => onTest(provider.backend)}>
          <div className="cli-provider-main">
            <strong>{provider.label} <span>({provider.backend})</span></strong>
            <small>{statusText}</small>
          </div>
          <span className="cli-provider-icon" aria-hidden="true">
            {busy ? <Loader2 size={20} className="spin" />
              : provider.ok ? <CheckCircle2 size={22} className="cli-ok-icon" />
                : <AlertCircle size={20} className="cli-muted-icon" />}
          </span>
        </button>
      })}
    </div>
    {testError && <p className="error" role="alert">{testError}</p>}

    <div className="custom-ai-section">
      <button type="button" className="custom-ai-toggle" aria-expanded={editorOpen}
        onClick={() => {
          const next = !editorOpen
          setEditorOpen(next)
          if (next) loadSlot(slot)
        }}>
        <Plus size={15} />
        <span>{t('customAiSectionTitle')}</span>
        <ChevronDown size={15} className={'ms-auto' + (editorOpen ? ' rot180' : '')} />
      </button>

      {editorOpen && <div className="custom-ai-form">
        <div className="custom-slot-tabs" role="tablist">
          {[1, 2, 3].map(n => {
            const cfg = customConfigs.find(c => c.slot === n)
            return <button key={n} type="button" role="tab" aria-selected={slot === n}
              className={'custom-slot-tab' + (slot === n ? ' active' : '') + (cfg ? ' has-cfg' : '')}
              disabled={busyAny}
              onClick={() => loadSlot(n)}>
              {t('customAiSlot', { n })}{cfg ? ` · ${cfg.name}` : ''}
            </button>
          })}
        </div>

        <label className="custom-field">
          <span>{t('customAiTypeLabel')}</span>
          <select value={mode} disabled={busyAny} onChange={e => changeMode(e.target.value as CustomMode)}>
            <option value="openai">{t('customAiTypeOpenAI')}</option>
            <option value="anthropic">{t('customAiTypeAnthropic')}</option>
            <option value="gemini">{t('customAiTypeGemini')}</option>
            <option value="local">{t('customAiTypeLocal')}</option>
          </select>
        </label>

        {mode === 'local' && <div className="custom-local-notice">
          <Info size={15} />
          <span>{t('customAiLocalNotice')}</span>
        </div>}

        <div className="custom-field-grid">
          <label className="custom-field">
            <span>{t('customAiNameLabel')}</span>
            <input type="text" value={name} disabled={busyAny}
              placeholder={mode === 'local' ? 'Qwen3 8B (Local)' : 'DeepSeek V3'}
              onChange={e => setName(e.target.value)} />
            <small className="custom-field-hint">{t('customAiNameHint')}</small>
          </label>
          <label className="custom-field">
            <span>{t('customAiModelLabel')}</span>
            <input type="text" value={model} disabled={busyAny}
              placeholder={mode === 'local' ? 'qwen3:8b' : mode === 'anthropic' ? 'claude-sonnet-4-5' : mode === 'gemini' ? 'gemini-2.5-pro' : 'deepseek-chat'}
              onChange={e => setModel(e.target.value)} />
            <small className="custom-field-hint">{t('customAiModelHint')}</small>
          </label>
        </div>

        <label className="custom-field">
          <span>{t('customAiUrlLabel')}</span>
          <input type="url" value={baseUrl} disabled={busyAny}
            placeholder={DEFAULT_URLS[mode]}
            onChange={e => setBaseUrl(e.target.value)} />
        </label>

        <label className="custom-field">
          <span>{t('customAiKeyLabel')}</span>
          <input type="password" value={apiKey}
            disabled={busyAny || mode === 'local'}
            placeholder={mode === 'local'
              ? t('customAiKeyDisabledLocal')
              : currentSlotConfig?.has_api_key
                ? t('customAiKeyKeepHint', { masked: currentSlotConfig.api_key_masked })
                : 'sk-...'}
            onChange={e => setApiKey(e.target.value)} />
        </label>

        <small className="custom-env-auto-note">{t('customAiEnvAutoNote')}</small>
        {customMsg && <p className={customMsg.kind === 'err' ? 'error' : 'custom-ok-msg'} role="status">{customMsg.text}</p>}

        <div className="custom-ai-actions">
          {currentSlotConfig && <button type="button" className="button secondary danger"
            disabled={busyAny} onClick={() => void handleDeleteCustom()}>
            <Trash2 size={14} /> {t('remove')}
          </button>}
          <button type="button" className="button primary ms-auto"
            disabled={busyAny || !baseUrl.trim() || !model.trim()}
            onClick={() => void handleSaveCustom()}>
            {savingCustom && <Loader2 size={14} className="spin" />}
            {t('customAiSaveAndTest')}
          </button>
        </div>
      </div>}
    </div>

    <div className="dialog-actions">
      <button type="button" className="button primary"
        disabled={busyAny || (required && !hasConnected)}
        onClick={onConfirm}>
        {t('confirm')}
      </button>
    </div>
  </Modal>
}

function App() {
  const { lang, setLang, t } = useLang()
  const [route, setRoute] = useState(() => location.hash)
  const [savingModel, setSavingModel] = useState(false)
  const [modelError, setModelError] = useState('')
  const [cliModal, setCliModal] = useState<'required' | 'optional' | null>(null)
  const [onboardingChecked, setOnboardingChecked] = useState(false)
  const [testingCli, setTestingCli] = useState<string | null>(null)
  const [cliTestError, setCliTestError] = useState('')
  const [soundOn, setSoundOn] = useState(() => loadSoundEnabled())
  const [stopping, setStopping] = useState(false)
  const [stopped, setStopped] = useState(false)
  const [shutdownError, setShutdownError] = useState('')
  const prevJobStates = useRef<Map<string, string> | null>(null)
  const settings = useQuery({
    queryKey: ['settings'], queryFn: () => api<Settings>('/settings'), refetchInterval: 15000, enabled: !stopped,
  })
  const jobsWatch = useQuery({
    queryKey: ['jobs'],
    queryFn: () => api<{ id: string; state: string }[]>('/jobs'),
    refetchInterval: 3000,
    enabled: !stopped,
  })
  useEffect(() => {
    const unlock = () => unlockAudioOnGesture()
    window.addEventListener('pointerdown', unlock, { once: true })
    window.addEventListener('keydown', unlock, { once: true })
    return () => {
      window.removeEventListener('pointerdown', unlock)
      window.removeEventListener('keydown', unlock)
    }
  }, [])
  useEffect(() => {
    const list = jobsWatch.data
    if (!list) return
    const nextMap = new Map<string, string>()
    for (const item of list) nextMap.set(item.id, item.state)
    const prev = prevJobStates.current
    prevJobStates.current = nextMap
    if (!prev || !soundOn) return
    const active = new Set(['queued', 'running', 'cloud_queued', 'export_queued'])
    const done = new Set(['saved', 'prepared'])
    const justCompleted = list.some(item => done.has(item.state) && active.has(prev.get(item.id) ?? ''))
    if (justCompleted) {
      playCompletionChime()
    }
  }, [jobsWatch.data, soundOn])

  function toggleSound() {
    const next = !soundOn
    setSoundOn(next)
    saveSoundEnabled(next)
    if (next) playCompletionChime()
  }
  const job = new URLSearchParams(route.slice(1)).get('document')
  const reading = route === '#documents' || !!job
  useEffect(() => {
    const change = () => setRoute(location.hash)
    change()
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])
  useEffect(() => {
    if (!settings.data || onboardingChecked) return
    setOnboardingChecked(true)
    if (settings.data.cli_checked && !settings.data.cli_ready) {
      setCliModal('required')
    }
  }, [settings.data, onboardingChecked])

  async function changeModel(profile: string) {
    setSavingModel(true)
    setModelError('')
    try {
      await client.cancelQueries({ queryKey: ['settings'] })
      const next = await api<Settings>('/settings', { synthesis_profile: profile })
      client.setQueryData(['settings'], next)
    } catch (error) {
      setModelError(String(error))
    } finally {
      setSavingModel(false)
    }
  }

  async function testCli(backend: CliProvider['backend']) {
    setTestingCli(backend)
    setCliTestError('')
    try {
      await client.cancelQueries({ queryKey: ['settings'] })
      const response = await api<CliTestResponse>('/cli/test', { backend })
      client.setQueryData(['settings'], response.settings)
    } catch (error) {
      setCliTestError(String(error))
    } finally {
      setTestingCli(null)
    }
  }

  async function saveCustomAi(payload: {
    slot: number; name: string; base_url: string; model: string; api_key: string
    api_format: 'openai' | 'anthropic' | 'gemini'; is_local: boolean; keep_existing_key: boolean
  }) {
    await client.cancelQueries({ queryKey: ['settings'] })
    const response = await api<CliTestResponse>('/custom-ai/save', payload)
    client.setQueryData(['settings'], response.settings)
    return response.result
  }

  async function deleteCustomAi(slot: number) {
    await client.cancelQueries({ queryKey: ['settings'] })
    const response = await api<{ settings: Settings }>('/custom-ai/delete', { slot })
    client.setQueryData(['settings'], response.settings)
  }

  async function stopServer() {
    if (!window.confirm(t('shutdownConfirm'))) return
    setStopping(true)
    setShutdownError('')
    try {
      await api('/shutdown', {})
      setStopped(true)
    } catch (error) {
      setShutdownError(error instanceof Error && error.message === 'shutdown_busy' ? t('shutdownBusy') : String(error))
    } finally {
      setStopping(false)
    }
  }

  const providers = settings.data?.cli_providers ?? []
  const customConfigs = settings.data?.custom_providers ?? []
  const availableModels = settings.data?.synthesis_models.filter(model => model.available) ?? []
  const connectedCount = providers.filter(p => p.ok).length

  if (stopped) return <main className="page"><p role="status">{t('shutdownDone')}</p></main>

  return <>
    <header className="bar">
      <div className="bar-inner">
        <a href="#" className="brand" dir="ltr">
          <svg className="brand-icon" viewBox="0 0 40 40" fill="none" aria-hidden="true">
            <path d="M8 13v3m4-6v9m4-13v15m4-11v7m4-9v11m4-8v6m4-4v2"
              stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
            <path d="M8 25l3 7 3-7m3 7v-7h3a2 2 0 0 1 0 4h-3m3 0 2.5 3m3-7v7H28a3.5 3.5 0 0 0 0-7Z"
              stroke="#f5fffb" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round" />
          </svg>
          <span>VideoReDoc{settings.data?.version && <small className="brand-version">v{settings.data.version}</small>}</span>
        </a>
        <nav aria-label={t('navMain')} className="nav-items">
          <a href="#" className={!reading ? 'current' : ''}><Layers3 size={17} /> {t('navWorkspace')}</a>
          <a href="#documents" className={reading ? 'current' : ''}
            onClick={() => window.scrollTo({ top: 0 })}><BookOpen size={17} /> {t('navDocuments')}</a>
        </nav>
        <div className="header-controls">
          <button type="button" className="button cli-check-btn" disabled={!settings.data}
            onClick={() => { setCliTestError(''); setCliModal('optional') }}>
            <Plug size={15} />
            <span>{t('modelsBtn')}</span>
            {settings.data?.cli_checked && <span className={'cli-count-dot' + (connectedCount > 0 ? ' is-ok' : ' is-err')}>{connectedCount}</span>}
          </button>
          <div className="model-picker">
            <select aria-label={t('synthesisModel')} title={t('synthesisModel')} value={availableModels.some(m => m.id === settings.data?.synthesis_profile) ? (settings.data?.synthesis_profile ?? '') : ''}
              disabled={!settings.data || savingModel || !availableModels.length}
              onChange={event => void changeModel(event.target.value)}>
              {/* A group without options is a heading: it names the list and cannot be chosen. */}
              <optgroup label={t('synthesisModel')} />
              {!settings.data && <option value="">{t('loading')}</option>}
              {settings.data && !availableModels.length && <option value="">{t('noConnectedModels')}</option>}
              {(() => {
                const groups = new Map<string, typeof availableModels>()
                for (const model of availableModels) {
                  const key = model.provider_label ?? model.backend ?? ''
                  const list = groups.get(key) ?? []
                  list.push(model)
                  groups.set(key, list)
                }
                return [...groups.entries()].map(([group, models]) =>
                  group
                    ? <optgroup key={group} label={group}>{models.map(model => <option key={model.id} value={model.id}>{model.label}</option>)}</optgroup>
                    : models.map(model => <option key={model.id} value={model.id}>{model.label}</option>)
                )
              })()}
            </select>
          </div>
          <button type="button" className={'button sound-toggle-btn' + (soundOn ? ' is-on' : '')}
            title={soundOn ? t('soundNotifyOn') : t('soundNotifyOff')}
            aria-label={soundOn ? t('soundNotifyOn') : t('soundNotifyOff')}
            aria-pressed={soundOn}
            onClick={toggleSound}>
            {soundOn ? <Volume2 size={15} /> : <VolumeX size={15} />}
          </button>
          <label className="lang-picker" title={t('interfaceLanguage')}>
            <Globe size={15} aria-hidden="true" />
            <select aria-label={t('interfaceLanguage')} value={lang}
              onChange={event => setLang(event.target.value as Lang)}>
              {UI_LANGUAGES.map(item => <option key={item.code} value={item.code}>{item.nativeLabel}</option>)}
            </select>
          </label>
          <button type="button" className="button" disabled={!settings.data || stopping}
            title={t('shutdownServer')} aria-label={t('shutdownServer')} onClick={() => void stopServer()}>
            <Power size={15} aria-hidden="true" />
          </button>
        </div>
      </div>
      {modelError && <p className="model-error" role="alert">{modelError}</p>}
      {shutdownError && <p className="model-error" role="alert">{shutdownError}</p>}
    </header>
    {settings.data?.server_outdated && <p className="server-outdated" role="alert">{t('serverOutdated')}</p>}
    {reading ? <Suspense fallback={<main className="page">{t('loadingDocument')}</main>}><Documents id={job} settings={settings.data} /></Suspense> :
      <Workspace settings={settings.data} changingModel={savingModel} />}
    {cliModal && settings.data && <CliSetupModal
      required={cliModal === 'required'}
      providers={providers}
      customConfigs={customConfigs}
      testing={testingCli}
      testError={cliTestError}
      onTest={backend => void testCli(backend)}
      onSaveCustom={saveCustomAi}
      onDeleteCustom={deleteCustomAi}
      onConfirm={() => setCliModal(null)}
    />}
  </>
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={client}>
    <LangProvider>
      <App />
    </LangProvider>
  </QueryClientProvider>
)
