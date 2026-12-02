import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AudioLines, BookOpen, Layers3 } from 'lucide-react'
import { Workspace } from './workspace'
import { api, type Settings } from './api'
import { LangProvider, useLang } from './i18n'
import './style.css'

const Documents = lazy(() => import('./reader'))
const client = new QueryClient()

function App() {
  const { lang, setLang } = useLang()
  const ko = lang === 'ko'
  const [route, setRoute] = useState(() => location.hash)
  const [savingModel, setSavingModel] = useState(false)
  const [modelError, setModelError] = useState('')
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

  return <>
    <header className="bar">
      <div className="bar-inner">
        <a href="#" className="brand"><span className="brand-icon"><AudioLines size={23} /></span><span>VideoReDoc</span></a>
        <nav aria-label={ko ? '주 메뉴' : 'Main navigation'} className="nav-items">
          <a href="#" className={!reading ? 'current' : ''}><Layers3 size={17} /> {ko ? '작업 공간' : 'Workspace'}</a>
          <a href={job ? route : lastDocument.current} className={reading ? 'current' : ''}><BookOpen size={17} /> {ko ? '문서 보기' : 'Documents'}</a>
        </nav>
        <div className="header-controls">
          <label className="model-picker">
            <span>{ko ? '최종 정리 모델' : 'Synthesis Model'}</span>
            <select value={settings.data?.synthesis_profile ?? ''} disabled={!settings.data || savingModel}
              onChange={event => void changeModel(event.target.value)}>
              {!settings.data && <option value="">{ko ? '불러오는 중…' : 'Loading…'}</option>}
              {settings.data?.synthesis_models.map(model => <option key={model.id} value={model.id}>
                {model.label}{model.available ? '' : (ko ? ' (CLI 미설치)' : ' (CLI not installed)')}
              </option>)}
            </select>
          </label>
          <div className="lang-switch" role="group" aria-label={ko ? '인터페이스 언어' : 'Interface language'}>
            <button type="button" aria-pressed={lang === 'en'} onClick={() => setLang('en')}>EN</button>
            <button type="button" aria-pressed={lang === 'ko'} onClick={() => setLang('ko')}>KO</button>
          </div>
        </div>
      </div>
      {modelError && <p className="model-error" role="alert">{modelError}</p>}
    </header>
    {reading ? <Suspense fallback={<main className="page">{ko ? '문서를 불러오는 중입니다…' : 'Loading document…'}</main>}><Documents id={job} /></Suspense> :
      <Workspace settings={settings.data} changingModel={savingModel} />}
  </>
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={client}>
    <LangProvider>
      <App />
    </LangProvider>
  </QueryClientProvider>
)
