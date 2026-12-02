import { useQuery } from '@tanstack/react-query'
import { BookOpen, ChevronDown, Clock3, Download, FileText, Image as ImageIcon, List, MessageSquare, Quote, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, clock } from './api'
import { MEANING_LABELS, translateCheckStatus, useLang } from './i18n'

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
  const { lang } = useLang()
  const ko = lang === 'ko'
  const list = useQuery({ queryKey: ['jobs'], queryFn: () => api<{ id: string; name: string; state: string }[]>('/jobs'), refetchInterval: 3000 })
  const [expanded, setExpanded] = useState(true)
  const [page, setPage] = useState(0)
  const complete = (list.data ?? []).filter(job => ['saved', 'existing', 'cleaning', 'cleanup_failed'].includes(job.state))
  const pageCount = Math.max(1, Math.ceil(complete.length / PAGE_SIZE))
  const visiblePage = Math.min(page, pageCount - 1)
  return <>
    <section className="page document-library" aria-labelledby="library-title">
      <div className="panel">
        <div className="panel-title jobs-title">
          <div className="section-icon"><BookOpen size={20} /></div>
          <h2 id="library-title">{ko ? '완료된 문서' : 'Completed Documents'}</h2>
          <span className="count">{ko ? `${complete.length}개` : `${complete.length}`}</span>
          <button className="button outline ml-auto" aria-expanded={expanded} aria-controls="document-list"
            onClick={() => setExpanded(!expanded)}><ChevronDown size={16} />{expanded ? (ko ? '목록 접기' : 'Collapse') : (ko ? '목록 펼치기' : 'Expand')}</button>
        </div>
        <div id="document-list" hidden={!expanded}>
          {list.isError && <p className="alert error" role="alert">{String(list.error)}</p>}
          {complete.length ? <ul className="document-choices">
            {complete.slice(visiblePage * PAGE_SIZE, (visiblePage + 1) * PAGE_SIZE).map(job => <li key={job.id}>
              <a href={'#document=' + job.id} aria-current={job.id === id ? 'page' : undefined}><FileText size={16} />{job.name}</a>
            </li>)}
          </ul> : <p className="empty">{list.isPending ? (ko ? '문서를 찾는 중입니다…' : 'Searching for documents…') : (ko ? '완료된 문서가 없습니다.' : 'No completed documents yet.')}</p>}
          {pageCount > 1 && <nav className="document-pagination" aria-label={ko ? '문서 목록 페이지' : 'Document list pages'}>
            <button type="button" className="button outline" disabled={visiblePage === 0} onClick={() => setPage(visiblePage - 1)}>{ko ? '이전' : 'Previous'}</button>
            <span>{visiblePage + 1} / {pageCount}</span>
            <button type="button" className="button outline" disabled={visiblePage + 1 === pageCount} onClick={() => setPage(visiblePage + 1)}>{ko ? '다음' : 'Next'}</button>
          </nav>}
        </div>
      </div>
    </section>
    {id && <Reader key={id} id={id} />}
  </>
}

function Reader({ id }: { id: string }) {
  const { lang } = useLang()
  const ko = lang === 'ko'
  const meaningLabels = MEANING_LABELS[lang]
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
  if (response.isPending) return <main className="page">{ko ? '문서를 불러오는 중입니다…' : 'Loading document…'}</main>
  if (response.isError) return <main className="page"><p role="alert" className="error">{String(response.error)}</p><a href="#">{ko ? '작업 공간으로 돌아가기' : 'Back to Workspace'}</a></main>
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
    }}><Quote size={15} /> {ko ? `출처 ${count}개` : `${count} ${count === 1 ? 'source' : 'sources'}`}</button>
  }
  return <main className="page reader-page">
    <div className="reader-top">
      <div><a href="#" className="back-link">{ko ? '작업 목록' : 'Job Queue'}</a><h1>{response.data.name}</h1></div>
      <div className="reader-actions">
        <button type="button" className="button outline toc-toggle" aria-expanded={nav} onClick={() => setNav(!nav)}><List size={17} /> {ko ? '목차' : 'Contents'}</button>
        <a className="button outline" href={'/api' + base + '/files/knowledge.md'}><Download size={17} /> Markdown</a>
        <a className="button outline" href={'/api' + base + '/files/data.json'}><Download size={17} /> JSON</a>
        <a className="button outline" href={'/api' + base + '/files/evidence.jsonl'}><Download size={17} /> {ko ? '근거 JSONL' : 'Evidence JSONL'}</a>
        {response.data.review && <a className="button outline" href={'/api' + base + '/files/review.md'}><FileText size={17} /> {ko ? '검수 메모' : 'Review Notes'}</a>}
      </div>
    </div>
    <div className="reader-grid">
      <nav aria-label={ko ? '문서 목차' : 'Table of contents'} className={'panel toc' + (nav ? ' toc-open' : '')}>
        <h2><BookOpen size={18} /> {ko ? '목차' : 'Contents'} <span>{ko ? `${data.sections.length}개 구간` : `${data.sections.length} ${data.sections.length === 1 ? 'section' : 'sections'}`}</span></h2>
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
            <h2>{ko ? '그래프' : 'Charts'}</h2>
            {section.graphs.map(index => <div key={index} className="figure-title"><strong>{data.graphs[index].title}</strong>{citationButton(data.graphs[index])}</div>)}
            <button className="button outline" type="button" onClick={() => setGraphs(!graphs)} aria-expanded={graphs}>
              {graphs ? (ko ? '그래프 닫기' : 'Hide charts') : (ko ? '그래프와 값 표 열기' : 'Open interactive charts & data table')}
            </button>
            {graphs && <iframe className="figure-frame" title={ko ? '그래프와 값 표' : 'Charts and data table'} sandbox="allow-scripts" src={'/api' + base + '/files/graphs.html'} />}
          </section>}
          {(notes.length > 0 || checks.length > 0) && <details className="uncertainties" open={checks.some(c => c.status === 'mismatch')}><summary>
            {ko
              ? `추가 확인이 필요한 내용${checks.length > 0 ? ` · 근거 대조 ${checks.length}건` : ''}`
              : `Verification & Notes${checks.length > 0 ? ` · ${checks.length} fact ${checks.length === 1 ? 'check' : 'checks'}` : ''}`}
          </summary>
            {checks.length > 0 && <ul className="check-list">
              {checks.map(check => <li key={check.id} className="check-item">
                <div className="check-head">
                  <span className={'check-badge ' + check.status}>{translateCheckStatus(check.status, check.status_label, lang)}</span>
                  <strong>{check.target}</strong>
                </div>
                <p>{ko ? '문서' : 'Document'}: <code>{check.document_value}</code> · {ko ? '근거' : 'Evidence'}: <code>{check.evidence_value}</code></p>
                <p className="check-reason">{check.reason}</p>
                {citationButton(check)}
              </li>)}
            </ul>}
            {notes.length > 0 && <ul>
              {notes.map(note => <li key={note}>{note}</li>)}
            </ul>}
          </details>}
        </> : <p>{ko ? '문서 구간이 비어 있습니다.' : 'This section is empty.'}</p>}
      </article>
      <aside className={'panel evidence' + (sources ? ' source-open' : '')} aria-labelledby="source-title" onKeyDown={event => { if (event.key === 'Escape') closeEvidence() }}>
        <div className="evidence-title">
          <h2 id="source-title" ref={sourceHeading} tabIndex={-1}><Quote size={18} /> {ko ? '출처' : 'Sources'}</h2>
          {sources && <button className="icon-button" aria-label={ko ? '출처 닫기' : 'Close sources'} onClick={closeEvidence}><X size={18} /></button>}
        </div>
        {!sources ? <p className="source-placeholder">{ko ? '본문이나 표의 출처 버튼을 선택하세요.' : 'Select a source button in any paragraph or table.'}</p> :
          evidence.isPending ? <p className="source-placeholder">{ko ? '출처를 불러오는 중입니다…' : 'Loading sources…'}</p> :
          evidence.isError ? <p className="source-placeholder error" role="alert">{String(evidence.error)}</p> :
            evidence.data.map(row => {
              const key = row.scene_id ?? String(row.cue_id)
              return <div className="source" key={row.kind + key}>
                <strong>{row.kind === 'scene' ? <ImageIcon size={15} /> : <MessageSquare size={15} />}
                  {row.kind === 'scene' ? (ko ? '화면' : 'Screen') : (ko ? '대사' : 'Speech')} <time>{clock(row.time_seconds ?? row.t ?? 0)}</time></strong>
                {row.text && <p>{row.text}</p>}
                {!!row.ocr_tokens?.length && <details><summary>{ko ? '화면에서 읽은 글자' : 'OCR text'}</summary><p>{row.ocr_tokens.map(token => token.text).join('\n')}</p></details>}
                {row.local_meaning && <details><summary>{ko ? '화면 분석' : 'Visual analysis'}</summary>{Object.entries(row.local_meaning).filter(([, values]) => values.length > 0).map(([label, values]) =>
                  <div key={label}><b>{meaningLabels[label] ?? label}</b><ul>{values.map((value, i) => <li key={i}>{value}</li>)}</ul></div>)}</details>}
                {row.image && <button className="source-button" onClick={() => setImage(image === key ? undefined : key)} aria-expanded={image === key}>
                  {image === key ? (ko ? '이미지 닫기' : 'Hide frame') : (ko ? '이미지 보기' : 'View frame')}</button>}
                {image === key && row.image && <img src={'/api' + base + '/image/' + key} alt={clock(row.time_seconds ?? 0) + (ko ? ' 화면 근거' : ' frame evidence')} />}
              </div>
            })}
      </aside>
    </div>
  </main>
}
