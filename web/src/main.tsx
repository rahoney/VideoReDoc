import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AlertCircle, AudioLines, BookOpen, CheckCircle2, Globe, Layers3, Loader2, Plug } from 'lucide-react'
import { Workspace } from './workspace'
import { api, type CliProvider, type CliTestResponse, type Settings } from './api'
import { type Lang, LangProvider, UI_LANGUAGES, translateCliError, useLang } from './i18n'
import { Modal } from './ui'
import './style.css'

const Documents = lazy(() => import('./reader'))
const client = new QueryClient()

function CliSetupModal({ required, providers, testing, testError, onTest, onConfirm }: {
  required: boolean
  providers: CliProvider[]
  testing: string | null
  testError: string
  onTest: (backend: CliProvider['backend']) => void
  onConfirm: () => void
}) {
  const { lang, t } = useLang()
  const hasConnected = providers.some(p => p.ok)
  return <Modal
    title={required ? t('cliModalTitleRequired') : t('cliModalTitleOptional')}
    closable={!required}
    onClose={onConfirm}>
    <p>{required ? t('cliModalDescRequired') : t('cliModalDescOptional')}</p>
    <div className="cli-provider-list">
      {providers.map(provider => {
        const busy = testing === provider.backend
        const disabled = testing !== null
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
          disabled={disabled}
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
    <div className="dialog-actions">
      <button type="button" className="button primary"
        disabled={testing !== null || (required && !hasConnected)}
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
  const settings = useQuery({
    queryKey: ['settings'], queryFn: () => api<Settings>('/settings'), refetchInterval: 15000,
  })
  const lastDocument = useRef('#documents')
  const job = new URLSearchParams(route.slice(1)).get('document')
  const reading = route === '#documents' || !!job
  useEffect(() => {
    const change = () => {
      const hash = location.hash
      if (new URLSearchParams(hash.slice(1)).has('document')) lastDocument.current = hash
      setRoute(hash)
    }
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

  const providers = settings.data?.cli_providers ?? []
  const availableModels = settings.data?.synthesis_models.filter(model => model.available) ?? []
  const connectedCount = providers.filter(p => p.ok).length

  return <>
    <header className="bar">
      <div className="bar-inner">
        <a href="#" className="brand"><span className="brand-icon"><AudioLines size={23} /></span><span>VideoReDoc</span></a>
        <nav aria-label={t('navMain')} className="nav-items">
          <a href="#" className={!reading ? 'current' : ''}><Layers3 size={17} /> {t('navWorkspace')}</a>
          <a href={job ? route : lastDocument.current} className={reading ? 'current' : ''}><BookOpen size={17} /> {t('navDocuments')}</a>
        </nav>
        <div className="header-controls">
          <button type="button" className="button cli-check-btn" disabled={!settings.data}
            onClick={() => { setCliTestError(''); setCliModal('optional') }}>
            <Plug size={15} />
            <span>{t('modelsBtn')}</span>
            {settings.data?.cli_checked && <span className={'cli-count-dot' + (connectedCount > 0 ? ' is-ok' : ' is-err')}>{connectedCount}</span>}
          </button>
          <label className="model-picker">
            <span>{t('synthesisModel')}</span>
            <select value={availableModels.some(m => m.id === settings.data?.synthesis_profile) ? (settings.data?.synthesis_profile ?? '') : ''}
              disabled={!settings.data || savingModel || !availableModels.length}
              onChange={event => void changeModel(event.target.value)}>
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
          </label>
          <label className="lang-picker" title={t('interfaceLanguage')}>
            <Globe size={15} aria-hidden="true" />
            <select aria-label={t('interfaceLanguage')} value={lang}
              onChange={event => setLang(event.target.value as Lang)}>
              {UI_LANGUAGES.map(item => <option key={item.code} value={item.code}>{item.nativeLabel}</option>)}
            </select>
          </label>
        </div>
      </div>
      {modelError && <p className="model-error" role="alert">{modelError}</p>}
    </header>
    {reading ? <Suspense fallback={<main className="page">{t('loadingDocument')}</main>}><Documents id={job} /></Suspense> :
      <Workspace settings={settings.data} changingModel={savingModel} />}
    {cliModal && settings.data && <CliSetupModal
      required={cliModal === 'required'}
      providers={providers}
      testing={testingCli}
      testError={cliTestError}
      onTest={backend => void testCli(backend)}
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
