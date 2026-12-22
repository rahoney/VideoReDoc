import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AlertCircle, ArrowUpCircle, BookOpen, CheckCircle2, ChevronDown, ExternalLink, Globe, Heart, Info, Layers3, Loader2, Plug, Plus, Power, RefreshCw, Sparkles, Trash2, Volume2, VolumeX } from 'lucide-react'
import { Workspace } from './workspace'
import { api, type CliProvider, type CliTestResponse, type CustomProviderConfig, type Settings, type UpdateApplyResponse, type UpdateStatus } from './api'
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

function UpdateModal({
  status,
  checking,
  applying,
  applyError,
  applyNotice,
  onRecheck,
  onApply,
  onRollbackYt,
  onDismissRollback,
  onClose,
}: {
  status: UpdateStatus | undefined
  checking: boolean
  applying: boolean
  applyError: string
  applyNotice: string
  onRecheck: () => void
  onApply: (opts: { targetVersion?: string; updateYtdlp?: boolean; ytdlpTargetVersion?: string }) => void
  onRollbackYt: () => void
  onDismissRollback: () => void
  onClose: () => void
}) {
  const { t } = useLang()
  const currentVersion = status?.current_version ?? ''
  const latestVersion = status?.latest_version ?? ''
  const hasAppUpdate = Boolean(status?.update_available && latestVersion)
  const yt = status?.ytdlp
  const ytLatest = yt?.latest_version ?? ''
  const hasYtUpdate = Boolean((status?.ytdlp_update_available ?? yt?.update_available) && ytLatest)
  const canApplyApp = hasAppUpdate && Boolean(status?.can_apply)
  const canApplyYt = hasYtUpdate
  const hasAnyUpdate = hasAppUpdate || hasYtUpdate
  const blockMessage = !status
    ? ''
    : status.busy
      ? t('updateBusyWarn')
      : hasAppUpdate && status.block_reason === 'dev_branch'
        ? t('updateBlockedDevBranch', { branch: status.branch ?? 'develop' })
        : hasAppUpdate && status.block_reason === 'dirty_worktree'
          ? t('updateBlockedDirty')
          : hasAppUpdate && status.block_reason === 'no_bundle_asset'
            ? t('updateBlockedNoAsset')
            : ''
  const canClickApply = (canApplyApp || canApplyYt) && !status?.busy && !checking && !applying

  return <Modal title={t('updateModalTitle')} onClose={onClose} closable={!applying}>
    {checking && !status?.checked && <p className="update-checking-row">
      <Loader2 size={16} className="spin" aria-hidden="true" />
      <span>{t('updateChecking')}</span>
    </p>}

    {status && <div className="update-components">
      <div className="update-component-card">
        <div className="update-component-head">
          <strong>VideoReDoc</strong>
          {hasAppUpdate
            ? <span className="yt-engine-badge is-missing">v{latestVersion}</span>
            : (status.checked && !status.error && <span className="yt-engine-badge is-ok">{t('ytEngineUpToDate')}</span>)}
        </div>
        <div className="update-modal-versions">
          <div>
            <small>{t('updateCurrentVersion')}</small>
            <strong>v{currentVersion || '—'}</strong>
          </div>
          {latestVersion && <div>
            <small>{t('updateLatestVersion')}</small>
            <strong>v{latestVersion}</strong>
          </div>}
        </div>
      </div>

      <div className="update-component-card">
        <div className="update-component-head">
          <strong>{t('updateYtEngineTitle')}</strong>
          {hasYtUpdate
            ? <span className="yt-engine-badge is-missing">v{ytLatest}</span>
            : (yt?.checked && !yt.error && yt.installed && <span className="yt-engine-badge is-ok">{t('ytEngineUpToDate')}</span>)}
        </div>
        <div className="update-modal-versions">
          <div>
            <small>{t('updateCurrentVersion')}</small>
            <strong>{yt?.installed ? `v${yt.current_version ?? '—'}` : t('ytEngineNotInstalled')}</strong>
          </div>
          {ytLatest && <div>
            <small>{t('updateSafeLatestVersion')}</small>
            <strong>v{ytLatest}</strong>
          </div>}
        </div>
        {yt?.can_rollback && yt.previous_version && <div className="update-component-foot">
          <button type="button" className="link-button" disabled={checking || applying || Boolean(status.busy)} onClick={onRollbackYt}>
            {t('ytEngineRollbackBtn', { version: yt.previous_version })}
          </button>
        </div>}
        {yt?.error && <p className="error" role="alert">{t('updateCheckFailed', { error: yt.error })}</p>}
      </div>
    </div>}

    {status?.last_result?.state === 'failed' && <div className="update-warn-box is-error" role="alert">
      <p>{t('updateRollbackWarn', {
        version: status.last_result.target_version,
        error: status.last_result.error ?? '',
        log: status.last_result.log_path,
      })}</p>
      <button type="button" className="link-button" onClick={onDismissRollback}>{t('close')}</button>
    </div>}

    {status?.error && <p className="error" role="alert">{t('updateCheckFailed', { error: status.error })}</p>}
    {applyNotice && <p className="update-ok-box" role="status">
      <CheckCircle2 size={16} aria-hidden="true" />
      <span>{applyNotice}</span>
    </p>}

    {hasAnyUpdate ? <>
      <p className="update-prompt">
        {canApplyApp && canApplyYt
          ? t('updateBothFoundPrompt', { version: latestVersion, ytVersion: ytLatest })
          : canApplyApp
            ? t('updateFoundPrompt', { version: latestVersion })
            : canApplyYt
              ? t('updateYtFoundPrompt', { version: ytLatest })
              : t('updateFoundPrompt', { version: latestVersion })}
      </p>
      {hasAppUpdate && status?.release_notes && <div className="update-notes-box">
        <small>{t('updateReleaseNotes')}</small>
        <pre>{status.release_notes}</pre>
      </div>}
    </> : (status?.checked && !status.error && !yt?.error && <p className="update-uptodate">
      <CheckCircle2 size={16} aria-hidden="true" />
      <span>{t('updateUpToDate')}</span>
    </p>)}

    {blockMessage && <p className="update-warn-box" role="status">{blockMessage}</p>}
    {applyError && <p className="error" role="alert">{applyError}</p>}

    <div className="dialog-actions">
      <button type="button" className="button secondary" disabled={checking || applying} onClick={onRecheck}>
        {checking ? <Loader2 size={14} className="spin" aria-hidden="true" /> : <RefreshCw size={14} aria-hidden="true" />}
        <span>{t('updateRecheckBtn')}</span>
      </button>
      <button type="button" className="button secondary ms-auto" disabled={applying} onClick={onClose}>
        {hasAnyUpdate ? t('cancel') : t('close')}
      </button>
      {hasAnyUpdate && <button type="button" className="button primary" disabled={!canClickApply}
        onClick={() => onApply({
          targetVersion: canApplyApp ? latestVersion : undefined,
          updateYtdlp: canApplyYt,
          ytdlpTargetVersion: canApplyYt ? ytLatest : undefined,
        })}>
        {applying && <Loader2 size={14} className="spin" aria-hidden="true" />}
        <span>{canApplyApp ? t('updateApplyBtn') : t('updateApplyYtOnlyBtn')}</span>
      </button>}
    </div>
  </Modal>
}

const REPO_URL = 'https://github.com/rahoney/VideoReDoc'
const LICENSE_URL = `${REPO_URL}/blob/main/LICENSE`
const SUPPORT_LINKS = {
  github: 'https://github.com/sponsors/rahoney',
  kofi: 'https://ko-fi.com/wikihoney',
  ctee: 'https://ctee.kr/place/wikihoney',
} as const

function AboutModal({ version, onClose }: { version?: string; onClose: () => void }) {
  const { lang, t } = useLang()
  const supportItems = lang === 'ko'
    ? [
      { name: 'GitHub Sponsors', href: SUPPORT_LINKS.github, tag: 'GitHub' },
      { name: 'Ctee', href: SUPPORT_LINKS.ctee, tag: t('supportKorea') },
      { name: 'Ko-fi', href: SUPPORT_LINKS.kofi, tag: t('supportGlobal') },
    ]
    : [
      { name: 'GitHub Sponsors', href: SUPPORT_LINKS.github, tag: 'GitHub' },
      { name: 'Ko-fi', href: SUPPORT_LINKS.kofi, tag: t('supportGlobal') },
      { name: 'Ctee', href: SUPPORT_LINKS.ctee, tag: t('supportKorea') },
    ]

  return <Modal title={t('aboutTitle')} onClose={onClose}>
    <div className="about-head">
      <strong dir="ltr">VideoReDoc</strong>
      {version && <span className="yt-engine-badge is-ok" dir="ltr">v{version}</span>}
    </div>
    <p className="about-desc">{t('aboutDesc')}</p>

    <div className="about-card">
      <small>{t('aboutLicenseTitle')}</small>
      <p className="about-copyright" dir="ltr">© 2026 rahoney · GNU AGPL-3.0</p>
      <p className="about-note">{t('aboutNoWarranty')}</p>
      <div className="about-links">
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer" className="about-link-pill">
          <span>{t('aboutSourceLink')}</span>
          <ExternalLink size={13} aria-hidden="true" />
        </a>
        <a href={LICENSE_URL} target="_blank" rel="noopener noreferrer" className="about-link-pill">
          <span>{t('aboutLicenseLink')}</span>
          <ExternalLink size={13} aria-hidden="true" />
        </a>
      </div>
    </div>

    <div className="about-card">
      <div className="about-support-head">
        <Heart size={14} aria-hidden="true" />
        <small>{t('aboutSupportTitle')}</small>
      </div>
      <p className="about-note">{t('aboutSupportDesc')}</p>
      <div className="about-support-grid">
        {supportItems.map(item => (
          <a key={item.href} href={item.href} target="_blank" rel="noopener noreferrer" className="about-support-btn">
            <span className="about-support-name" dir="ltr">{item.name}</span>
            <span className="about-support-tag">{item.tag}</span>
            <ExternalLink size={13} aria-hidden="true" />
          </a>
        ))}
      </div>
    </div>

    <div className="dialog-actions">
      <button type="button" className="button secondary ms-auto" onClick={onClose}>
        {t('close')}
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
  const [testingCli, setTestingCli] = useState<string | null>(null)
  const [cliTestError, setCliTestError] = useState('')
  const [soundOn, setSoundOn] = useState(() => loadSoundEnabled())
  const [stopping, setStopping] = useState(false)
  const [stopped, setStopped] = useState(false)
  const [shutdownError, setShutdownError] = useState('')
  const [updateModalOpen, setUpdateModalOpen] = useState(false)
  const [aboutModalOpen, setAboutModalOpen] = useState(false)
  const [checkingUpdate, setCheckingUpdate] = useState(false)
  const [applyingUpdate, setApplyingUpdate] = useState(false)
  const [updateApplyError, setUpdateApplyError] = useState('')
  const [updateApplyNotice, setUpdateApplyNotice] = useState('')
  const [updatingTo, setUpdatingTo] = useState<string | null>(null)
  const [updateRestartTimeout, setUpdateRestartTimeout] = useState(false)
  const prevJobStates = useRef<Map<string, string> | null>(null)
  const settings = useQuery({
    queryKey: ['settings'], queryFn: () => api<Settings>('/settings'), refetchInterval: 15000, enabled: !stopped && !updatingTo,
  })
  const jobsWatch = useQuery({
    queryKey: ['jobs'],
    queryFn: () => api<{ id: string; state: string }[]>('/jobs'),
    refetchInterval: 3000,
    enabled: !stopped && !updatingTo,
  })
  const updateStatus = useQuery({
    queryKey: ['update-status'],
    queryFn: () => api<UpdateStatus>('/update/status'),
    refetchInterval: query => (query.state.data?.checked ? false : 1500),
    enabled: !stopped && !updatingTo,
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
  const chatting = route === '#chat'
  const reading = route === '#documents' || !!job
  const showLibrary = reading || chatting
  const [libraryMounted, setLibraryMounted] = useState(showLibrary)
  useEffect(() => {
    if (showLibrary) setLibraryMounted(true)
  }, [showLibrary])
  useEffect(() => {
    const change = () => setRoute(location.hash)
    change()
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])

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

  async function recheckUpdate() {
    setCheckingUpdate(true)
    setUpdateApplyError('')
    setUpdateApplyNotice('')
    try {
      const next = await api<UpdateStatus>('/update/check', {})
      client.setQueryData(['update-status'], next)
      void client.invalidateQueries({ queryKey: ['youtube-status'] })
      void client.invalidateQueries({ queryKey: ['settings'] })
    } catch (error) {
      setUpdateApplyError(String(error))
    } finally {
      setCheckingUpdate(false)
    }
  }

  function openUpdateModal() {
    setUpdateApplyError('')
    setUpdateApplyNotice('')
    setUpdateModalOpen(true)
    if (!updateStatus.data?.checked) {
      void recheckUpdate()
    } else {
      void client.invalidateQueries({ queryKey: ['update-status'] })
    }
  }

  async function applyUpdate(opts: { targetVersion?: string; updateYtdlp?: boolean; ytdlpTargetVersion?: string }) {
    setApplyingUpdate(true)
    setUpdateApplyError('')
    setUpdateApplyNotice('')
    try {
      const payload: { target_version?: string; update_ytdlp?: boolean; ytdlp_target_version?: string } = {}
      if (opts.targetVersion) payload.target_version = opts.targetVersion
      if (opts.updateYtdlp !== undefined) payload.update_ytdlp = opts.updateYtdlp
      if (opts.ytdlpTargetVersion) payload.ytdlp_target_version = opts.ytdlpTargetVersion
      const response = await api<UpdateApplyResponse>('/update/apply', payload)
      if (response.restarting && opts.targetVersion) {
        setUpdateModalOpen(false)
        setUpdateRestartTimeout(false)
        setUpdatingTo(opts.targetVersion)
      } else {
        if (response.status) {
          client.setQueryData(['update-status'], response.status)
        } else {
          void client.invalidateQueries({ queryKey: ['update-status'] })
        }
        void client.invalidateQueries({ queryKey: ['youtube-status'] })
        void client.invalidateQueries({ queryKey: ['settings'] })
        if (response.ytdlp_updated && response.ytdlp_version) {
          setUpdateApplyNotice(t('updateYtAppliedOk', { version: response.ytdlp_version }))
        }
      }
    } catch (error) {
      if (error instanceof Error && error.message === 'update_busy') {
        setUpdateApplyError(t('updateBusyWarn'))
      } else {
        setUpdateApplyError(String(error))
      }
    } finally {
      setApplyingUpdate(false)
    }
  }

  async function rollbackYtEngine() {
    setApplyingUpdate(true)
    setUpdateApplyError('')
    setUpdateApplyNotice('')
    try {
      await api('/youtube/rollback', {})
      await client.invalidateQueries({ queryKey: ['update-status'] })
      await client.invalidateQueries({ queryKey: ['youtube-status'] })
      await client.invalidateQueries({ queryKey: ['settings'] })
    } catch (error) {
      setUpdateApplyError(String(error))
    } finally {
      setApplyingUpdate(false)
    }
  }

  async function dismissRollbackNotice() {
    try {
      await api('/update/dismiss', {})
      await client.invalidateQueries({ queryKey: ['update-status'] })
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    if (!updatingTo) return
    let cancelled = false
    const deadline = Date.now() + 120_000
    let timer = 0

    async function pollRestart() {
      if (cancelled) return
      try {
        const health = await fetch('/api/health', { cache: 'no-store' })
        if (health.ok) {
          const st = await api<UpdateStatus>('/update/status')
          if (cancelled) return
          if (st.current_version === updatingTo || st.last_result?.state === 'succeeded') {
            window.location.reload()
            return
          }
          if (st.last_result?.state === 'failed') {
            client.setQueryData(['update-status'], st)
            setUpdatingTo(null)
            setUpdateModalOpen(true)
            void client.invalidateQueries({ queryKey: ['settings'] })
            return
          }
        }
      } catch {
        /* Server is restarting; keep polling. */
      }
      if (cancelled) return
      if (Date.now() >= deadline) {
        setUpdateRestartTimeout(true)
        return
      }
      timer = window.setTimeout(() => { void pollRestart() }, 1000)
    }

    timer = window.setTimeout(() => { void pollRestart() }, 1200)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [updatingTo])

  const providers = settings.data?.cli_providers ?? []
  const customConfigs = settings.data?.custom_providers ?? []
  const availableModels = settings.data?.synthesis_models.filter(model => model.available) ?? []
  const connectedCount = providers.filter(p => p.ok).length
  const latestUpdateVersion = updateStatus.data?.latest_version ?? settings.data?.latest_version ?? null
  const hasAppUpdate = Boolean(
    (updateStatus.data?.update_available ?? settings.data?.update_available) && latestUpdateVersion
  )
  const hasYtUpdate = Boolean(
    updateStatus.data?.ytdlp_update_available
    ?? updateStatus.data?.ytdlp?.update_available
    ?? settings.data?.ytdlp_update_available
  )
  const hasAvailableUpdate = hasAppUpdate || hasYtUpdate
  const updateButtonTitle = hasAppUpdate && latestUpdateVersion
    ? t('updateAvailableBtn', { version: latestUpdateVersion })
    : hasYtUpdate
      ? t('updateYtAvailableBtn')
      : t('updateCheckBtn')
  const hasRollbackWarning = updateStatus.data?.last_result?.state === 'failed'
  function openCliSetup(mode: 'required' | 'optional') {
    setCliTestError('')
    setCliModal(mode)
  }

  if (updatingTo) {
    return <main className="page">
      <div className="updating-screen" role="status">
        {!updateRestartTimeout ? <>
          <Loader2 size={28} className="spin" aria-hidden="true" />
          <h1>{t('updateApplyingTitle', { version: updatingTo })}</h1>
          <p>{t('updateApplyingDesc')}</p>
        </> : <p className="error" role="alert">{t('updateTimeoutErr')}</p>}
      </div>
    </main>
  }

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
          <a href="#" className={!reading && !chatting ? 'current' : ''}><Layers3 size={17} /> {t('navWorkspace')}</a>
          <a href="#documents" className={reading ? 'current' : ''}
            onClick={() => window.scrollTo({ top: 0 })}><BookOpen size={17} /> {t('navDocuments')}</a>
          <a href="#chat" className={chatting ? 'current' : ''}
            onClick={() => window.scrollTo({ top: 0 })}><Sparkles size={17} /> {t('navAiChat')}</a>
        </nav>
        <div className="header-controls">
          <button type="button" className="button cli-check-btn" disabled={!settings.data}
            onClick={() => openCliSetup('optional')}>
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
          <button type="button"
            className={'button update-check-btn' + (hasAvailableUpdate ? ' has-update' : hasRollbackWarning ? ' has-warning' : '')}
            disabled={!settings.data || stopping}
            title={updateButtonTitle}
            aria-label={updateButtonTitle}
            onClick={openUpdateModal}>
            {hasAvailableUpdate
              ? <ArrowUpCircle size={15} aria-hidden="true" />
              : <RefreshCw size={15} className={checkingUpdate ? 'spin' : ''} aria-hidden="true" />}
            {hasAppUpdate && latestUpdateVersion
              ? <span className="update-pill">v{latestUpdateVersion}</span>
              : (hasYtUpdate && <span className="update-pill">{t('ytBadge')}</span>)}
          </button>
          <button type="button" className="button about-btn"
            title={t('aboutBtn')} aria-label={t('aboutBtn')} onClick={() => setAboutModalOpen(true)}>
            <Info size={15} aria-hidden="true" />
          </button>
          <button type="button" className="button shutdown-btn" disabled={!settings.data || stopping}
            title={t('shutdownServer')} aria-label={t('shutdownServer')} onClick={() => void stopServer()}>
            <Power size={15} aria-hidden="true" />
          </button>
        </div>
      </div>
      {modelError && <p className="model-error" role="alert">{modelError}</p>}
      {shutdownError && <p className="model-error" role="alert">{shutdownError}</p>}
    </header>
    {settings.data?.server_outdated && <p className="server-outdated" role="alert">{t('serverOutdated')}</p>}
    {libraryMounted && <div hidden={!showLibrary}>
      <Suspense fallback={<main className="page">{t('loadingDocument')}</main>}>
        <Documents id={job} mode={chatting ? 'chat' : 'browse'} settings={settings.data} onConnectAi={() => openCliSetup('required')} />
      </Suspense>
    </div>}
    {!showLibrary && <Workspace settings={settings.data} changingModel={savingModel} onConnectAi={() => openCliSetup('required')} />}
    {!chatting && <footer className="app-footer">
      <div className="app-footer-group">
        <span dir="ltr">© 2026 rahoney · AGPL-3.0</span>
        <span className="app-footer-sep" aria-hidden="true">·</span>
        <a href={REPO_URL} target="_blank" rel="noopener noreferrer" dir="ltr">GitHub</a>
        <span className="app-footer-sep" aria-hidden="true">·</span>
        <button type="button" className="app-footer-btn" onClick={() => setAboutModalOpen(true)}>
          {t('aboutBtn')}
        </button>
      </div>
      <div className="app-footer-group">
        <span className="app-footer-label">
          <Heart size={12} aria-hidden="true" />
          <span>{t('footerSupport')}</span>
        </span>
        <a href={SUPPORT_LINKS.github} target="_blank" rel="noopener noreferrer" dir="ltr">GitHub Sponsors</a>
        <span className="app-footer-sep" aria-hidden="true">·</span>
        {lang === 'ko' ? <>
          <a href={SUPPORT_LINKS.ctee} target="_blank" rel="noopener noreferrer">Ctee ({t('supportKorea')})</a>
          <span className="app-footer-sep" aria-hidden="true">·</span>
          <a href={SUPPORT_LINKS.kofi} target="_blank" rel="noopener noreferrer">Ko-fi ({t('supportGlobal')})</a>
        </> : <>
          <a href={SUPPORT_LINKS.kofi} target="_blank" rel="noopener noreferrer">Ko-fi</a>
          <span className="app-footer-sep" aria-hidden="true">·</span>
          <a href={SUPPORT_LINKS.ctee} target="_blank" rel="noopener noreferrer">Ctee ({t('supportKorea')})</a>
        </>}
      </div>
    </footer>}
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
    {updateModalOpen && <UpdateModal
      status={updateStatus.data}
      checking={checkingUpdate}
      applying={applyingUpdate}
      applyError={updateApplyError}
      applyNotice={updateApplyNotice}
      onRecheck={() => void recheckUpdate()}
      onApply={opts => void applyUpdate(opts)}
      onRollbackYt={() => void rollbackYtEngine()}
      onDismissRollback={() => void dismissRollbackNotice()}
      onClose={() => setUpdateModalOpen(false)}
    />}
    {aboutModalOpen && <AboutModal version={settings.data?.version} onClose={() => setAboutModalOpen(false)} />}
  </>
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={client}>
    <LangProvider>
      <App />
    </LangProvider>
  </QueryClientProvider>
)
