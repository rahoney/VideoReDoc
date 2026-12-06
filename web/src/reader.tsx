import { useQuery } from '@tanstack/react-query'
import { BookOpen, ChevronDown, Clock3, Download, ExternalLink, FileText, Image as ImageIcon, LayoutTemplate, List, MessageSquare, Quote, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, clock } from './api'
import { translateCheckStatus, translateMeaningLabel, useLang } from './i18n'

type Cites = { cue_ids?: number[]; scene_ids?: string[] }
type Block = Cites & { id: string; text: string }
type Grid = Cites & { title: string; columns: string[]; rows: (string | number | null)[][] }
type Figures = Cites & { title: string; x_label?: string; y_label?: string }
type EvidenceCheck = Cites & {
  id: string; status: string; status_label: string; kind: string; section_id?: string
  target: string; document_value: string; evidence_value: string; reason: string
}
type Section = {
  id: string; start: number; stop: number; blocks: Block[]; tables: number[]; graphs: number[]
  uncertainties: number[]; evidence_checks?: number[]
}
type Document = {
  sections: Section[]; tables: Grid[]; graphs: Figures[]; uncertainties: string[]
  evidence_checks?: EvidenceCheck[]
}
type Source = { kind: 'cue' | 'scene'; cue_id?: number; scene_id?: string; t?: number; end?: number; time_seconds?: number; text?: string; image: boolean; ocr_tokens?: { text: string }[]; local_meaning?: Record<string, string[]> }

const sectionName = (section: Section) => section.blocks[0]?.text.split('\n').find(line => line.trim())?.replace(/^#+\s*/, '').slice(0, 90) || clock(section.start)

function Markdown({ text }: { text: string }) {
  return <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={{
    img: () => null,
    a: ({ children }) => <span>{children}</span>,
    table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
  }}>{text}</ReactMarkdown>
}

const PAGE_SIZE = 20

export default function Documents({ id }: { id: string | null }) {
  const { t } = useLang()
  const list = useQuery({ queryKey: ['jobs'], queryFn: () => api<{ id: string; name: string; state: string; output_mode?: string }[]>('/jobs'), refetchInterval: 3000 })
  const [expanded, setExpanded] = useState(true)
  const [filter, setFilter] = useState<'all' | 'document' | 'visual'>('all')
  const [page, setPage] = useState(0)
  const allComplete = (list.data ?? []).filter(job => job.output_mode !== 'subtitle' && ['saved', 'existing', 'cleaning', 'cleanup_failed'].includes(job.state))
  const complete = filter === 'all'
    ? allComplete
    : allComplete.filter(job => (job.output_mode === 'visual' ? 'visual' : 'document') === filter)
  const selectedJob = allComplete.find(job => job.id === id)
  const pageCount = Math.max(1, Math.ceil(complete.length / PAGE_SIZE))
  const visiblePage = Math.min(page, pageCount - 1)
  return <>
    <section className="page document-library" aria-labelledby="library-title">
      <div className="panel">
        <div className="panel-title jobs-title">
          <div className="section-icon"><BookOpen size={20} /></div>
          <h2 id="library-title">{t('completedDocs')}</h2>
          <span className="count">{t('docsCount', { count: complete.length })}</span>
          <div className="doc-filter" role="group" aria-label={t('outputModeLabel')}>
            <button type="button" aria-pressed={filter === 'all'} onClick={() => { setFilter('all'); setPage(0) }}>{t('filterAll')}</button>
            <button type="button" aria-pressed={filter === 'document'} onClick={() => { setFilter('document'); setPage(0) }}>{t('tagModeDocument')}</button>
            <button type="button" aria-pressed={filter === 'visual'} onClick={() => { setFilter('visual'); setPage(0) }}>{t('tagModeVisual')}</button>
          </div>
          <button className="button outline ms-auto" aria-expanded={expanded} aria-controls="document-list"
            onClick={() => setExpanded(!expanded)}><ChevronDown size={16} />{expanded ? t('collapse') : t('expand')}</button>
        </div>
        <div id="document-list" hidden={!expanded}>
          {list.isError && <p className="alert error" role="alert">{String(list.error)}</p>}
          {complete.length ? <ul className="document-choices">
            {complete.slice(visiblePage * PAGE_SIZE, (visiblePage + 1) * PAGE_SIZE).map(job => {
              const isVisual = job.output_mode === 'visual'
              return <li key={job.id}>
                <a href={'#document=' + job.id} aria-current={job.id === id ? 'page' : undefined}>
                  {isVisual ? <LayoutTemplate size={16} /> : <FileText size={16} />}
                  <span className={'mode-pill ' + (isVisual ? 'mode-visual' : 'mode-document')}>{isVisual ? t('tagModeVisual') : t('tagModeDocument')}</span>
                  <span>{job.name}</span>
                </a>
              </li>
            })}
          </ul> : <p className="empty">{list.isPending ? t('searchingDocs') : t('noCompletedDocs')}</p>}
          {pageCount > 1 && <nav className="document-pagination" aria-label={t('docListPages')}>
            <button type="button" className="button outline" disabled={visiblePage === 0} onClick={() => setPage(visiblePage - 1)}>{t('prev')}</button>
            <span>{visiblePage + 1} / {pageCount}</span>
            <button type="button" className="button outline" disabled={visiblePage + 1 === pageCount} onClick={() => setPage(visiblePage + 1)}>{t('next')}</button>
          </nav>}
        </div>
      </div>
    </section>
    {id && (selectedJob?.output_mode === 'visual'
      ? <VisualViewer key={id} id={id} name={selectedJob.name} />
      : <Reader key={id} id={id} />)}
  </>
}

function VisualViewer({ id, name }: { id: string; name: string }) {
  const { t } = useLang()
  const src = '/api/jobs/' + id + '/visual/visual.html'
  return <main className="page reader-page">
    <div className="reader-top">
      <div><a href="#" className="back-link">{t('jobQueue')}</a><h1>{name}</h1></div>
      <div className="reader-actions">
        <a className="button outline" href={src} target="_blank" rel="noreferrer"><ExternalLink size={17} /> {t('openInNewTab')}</a>
        <a className="button outline" href={src + '?download=1'}><Download size={17} /> {t('downloadHtml')}</a>
      </div>
    </div>
    <iframe className="visual-frame" title={name} src={src} />
  </main>
}

function Reader({ id }: { id: string }) {
  const { lang, t } = useLang()
  const base = '/jobs/' + id
  const response = useQuery({ queryKey: ['document', id], queryFn: () => api<{ data: Document; graphs: boolean; review: boolean; name: string }>(base + '/document'), retry: false })
  const [sectionId, setSectionId] = useState(() => new URLSearchParams(location.hash.slice(1)).get('section'))
  const [sources, setSources] = useState<Cites>()
  const [image, setImage] = useState<string>()
  const [graphs, setGraphs] = useState(false)
  const [nav, setNav] = useState(false)
  const sourceButton = useRef<HTMLButtonElement>(null)
  const sourceHeading = useRef<HTMLHeadingElement>(null)
  const article = useRef<HTMLElement>(null)
  useEffect(() => {
    function sync() {
      setSectionId(new URLSearchParams(location.hash.slice(1)).get('section'))
      setSources(undefined)
      setImage(undefined)
      setGraphs(false)
    }
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])
  useEffect(() => { if (sources) sourceHeading.current?.focus() }, [sources])

  const query = new URLSearchParams()
  for (const cue of sources?.cue_ids ?? []) query.append('cue', String(cue))
  for (const scene of sources?.scene_ids ?? []) query.append('scene', scene)
  const evidence = useQuery({
    queryKey: ['evidence', id, query.toString()],
    queryFn: () => api<Source[]>(base + '/evidence?' + query),
    enabled: !!sources,
  })
  if (response.isPending) return <main className="page">{t('loadingDocument')}</main>
  if (response.isError) return <main className="page"><p role="alert" className="error">{String(response.error)}</p><a href="#">{t('backToWorkspace')}</a></main>
  const data = response.data.data
  const section = data.sections.find(row => row.id === sectionId) ?? data.sections[0]
  const notes = [...new Set(section?.uncertainties.map(index => data.uncertainties[index]).filter(Boolean))]
  const checks = (section?.evidence_checks ?? []).map(index => data.evidence_checks?.[index]).filter((item): item is EvidenceCheck => Boolean(item))
  function closeEvidence() {
    setSources(undefined)
    setImage(undefined)
    sourceButton.current?.focus()
  }
  function citationButton(row: Cites) {
    const count = (row.cue_ids?.length ?? 0) + (row.scene_ids?.length ?? 0)
    return count > 0 && <button type="button" className="source-button" onClick={event => {
      sourceButton.current = event.currentTarget
      setSources(row)
      setImage(undefined)
    }}><Quote size={15} /> {t('sourcesBtn', { count })}</button>
  }
  return <main className="page reader-page">
    <div className="reader-top">
      <div><a href="#" className="back-link">{t('jobQueue')}</a><h1>{response.data.name}</h1></div>
      <div className="reader-actions">
        <button type="button" className="button outline toc-toggle" aria-expanded={nav} onClick={() => setNav(!nav)}><List size={17} /> {t('contents')}</button>
        <a className="button outline" href={'/api' + base + '/files/knowledge.md'}><Download size={17} /> Markdown</a>
        <a className="button outline" href={'/api' + base + '/files/data.json'}><Download size={17} /> JSON</a>
        <a className="button outline" href={'/api' + base + '/files/evidence.jsonl'}><Download size={17} /> {t('evidenceJsonl')}</a>
        {response.data.review && <a className="button outline" href={'/api' + base + '/files/review.md'}><FileText size={17} /> {t('reviewNotes')}</a>}
      </div>
    </div>
    <div className="reader-grid">
      <nav aria-label={t('tocAria')} className={'panel toc' + (nav ? ' toc-open' : '')}>
        <h2><BookOpen size={18} /> {t('contents')} <span>{t('sectionsCount', { count: data.sections.length })}</span></h2>
        {data.sections.map(row => <a key={row.id} className={row.id === section?.id ? 'active' : ''}
          aria-current={row.id === section?.id ? 'location' : undefined}
          href={'#document=' + id + '&section=' + row.id} onClick={() => { setNav(false); window.scrollTo(0, 0); article.current?.focus({ preventScroll: true }) }}>
          <time>{clock(row.start)}</time><strong>{sectionName(row)}</strong>
        </a>)}
      </nav>
      <article ref={article} tabIndex={-1} className="panel article">
        {section ? <>
          <div className="section-time"><Clock3 size={16} /> {clock(section.start)} – {clock(section.stop)}</div>
          {section.blocks.map(block => <section key={block.id} id={block.id} className="article-block">
            <div className="markdown"><Markdown text={block.text} /></div>
            {citationButton(block)}
          </section>)}
          {section.tables.map(index => {
            const table = data.tables[index]
            return <section key={index} className="article-block">
              <h2>{table.title}</h2>
              <div className="table-scroll"><table className="data-table">
                <thead><tr>{table.columns.map((column, i) => <th key={i}>{column}</th>)}</tr></thead>
                <tbody>{table.rows.map((row, i) => <tr key={i}>{row.map((value, j) => <td key={j}>{value}</td>)}</tr>)}</tbody>
              </table></div>
              {citationButton(table)}
            </section>
          })}
          {section.graphs.length > 0 && response.data.graphs && <section className="article-block">
            <h2>{t('charts')}</h2>
            {section.graphs.map(index => <div key={index} className="figure-title"><strong>{data.graphs[index].title}</strong>{citationButton(data.graphs[index])}</div>)}
            <button className="button outline" type="button" onClick={() => setGraphs(!graphs)} aria-expanded={graphs}>
              {graphs ? t('hideCharts') : t('openCharts')}
            </button>
            {graphs && <iframe className="figure-frame" title={t('chartsTitle')} sandbox="allow-scripts" src={'/api' + base + '/files/graphs.html'} />}
          </section>}
          {(notes.length > 0 || checks.length > 0) && <details className="uncertainties" open={checks.some(c => c.status === 'mismatch')}><summary>
            {checks.length > 0 ? t('verificationNotesWithChecks', { count: checks.length }) : t('verificationNotes')}
          </summary>
            {checks.length > 0 && <ul className="check-list">
              {checks.map(check => <li key={check.id} className="check-item">
                <div className="check-head">
                  <span className={'check-badge ' + check.status}>{translateCheckStatus(check.status, check.status_label, lang)}</span>
                  <strong>{check.target}</strong>
                </div>
                <p>{t('docLabel')}: <code>{check.document_value}</code> · {t('evidenceLabel')}: <code>{check.evidence_value}</code></p>
                <p className="check-reason">{check.reason}</p>
                {citationButton(check)}
              </li>)}
            </ul>}
            {notes.length > 0 && <ul>
              {notes.map(note => <li key={note}>{note}</li>)}
            </ul>}
          </details>}
        </> : <p>{t('emptySection')}</p>}
      </article>
      <aside className={'panel evidence' + (sources ? ' source-open' : '')} aria-labelledby="source-title" onKeyDown={event => { if (event.key === 'Escape') closeEvidence() }}>
        <div className="evidence-title">
          <h2 id="source-title" ref={sourceHeading} tabIndex={-1}><Quote size={18} /> {t('sourcesHeading')}</h2>
          {sources && <button className="icon-button" aria-label={t('closeSources')} onClick={closeEvidence}><X size={18} /></button>}
        </div>
        {!sources ? <p className="source-placeholder">{t('selectSourceHint')}</p> :
          evidence.isPending ? <p className="source-placeholder">{t('loadingSources')}</p> :
          evidence.isError ? <p className="source-placeholder error" role="alert">{String(evidence.error)}</p> :
            evidence.data.map(row => {
              const key = row.scene_id ?? String(row.cue_id)
              return <div className="source" key={row.kind + key}>
                <strong>{row.kind === 'scene' ? <ImageIcon size={15} /> : <MessageSquare size={15} />}
                  {row.kind === 'scene' ? t('screen') : t('speech')} <time>{clock(row.time_seconds ?? row.t ?? 0)}</time></strong>
                {row.text && <p>{row.text}</p>}
                {!!row.ocr_tokens?.length && <details><summary>{t('ocrText')}</summary><p>{row.ocr_tokens.map(token => token.text).join('\n')}</p></details>}
                {row.local_meaning && <details><summary>{t('visualAnalysis')}</summary>{Object.entries(row.local_meaning).filter(([, values]) => values.length > 0).map(([label, values]) =>
                  <div key={label}><b>{translateMeaningLabel(label, lang)}</b><ul>{values.map((value, i) => <li key={i}>{value}</li>)}</ul></div>)}</details>}
                {row.image && <button className="source-button" onClick={() => setImage(image === key ? undefined : key)} aria-expanded={image === key}>
                  {image === key ? t('hideFrame') : t('viewFrame')}</button>}
                {image === key && row.image && <img src={'/api' + base + '/image/' + key} alt={t('frameAlt', { time: clock(row.time_seconds ?? 0) })} />}
              </div>
            })}
      </aside>
    </div>
  </main>
}
