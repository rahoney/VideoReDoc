import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, BookOpen, ChevronDown, Clock3, Download, ExternalLink, FileCode2, FileText, Globe, Image as ImageIcon, Info, LayoutTemplate, Lightbulb, List, Loader2, MessageSquare, Plus, Quote, Search, Send, Sparkles, Square, Trash2, X } from 'lucide-react'
import { Children, cloneElement, isValidElement, type FormEvent, type ReactNode, useEffect, useId, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, clock, streamLibraryChat, type ChatArtifact, type ChatSource, type ChatThreadDetail, type ChatThreadSummary, type ChatWebSource, type LibrarySearchResponse, type Settings } from './api'
import { ChatChart, KpiCards, StepsFlow } from './charts'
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

function collapseMultilineQuotes(src: string): string {
  // Collapse literal newlines inside "..." node labels into <br/> so Mermaid 12.x never hits EOF/token errors
  let out = ''
  let inQuote = false
  for (let i = 0; i < src.length; i++) {
    const ch = src[i]
    if (ch === '"' && src[i - 1] !== '\\') {
      inQuote = !inQuote
      out += ch
    } else if (ch === '\n' && inQuote) {
      out += '<br/>'
      while (i + 1 < src.length && (src[i + 1] === ' ' || src[i + 1] === '\t')) i++
    } else {
      out += ch
    }
  }
  return out
}

function sanitizeMermaidCode(raw: string, strict = false): string {
  let code = raw.replace(/\r\n/g, '\n').trim()
  // Replace smart quotes with straight quotes
  code = code.replace(/[“”]/g, '"').replace(/[‘’]/g, "'")
  code = collapseMultilineQuotes(code)

  let sgIndex = 0
  const lines = code.split('\n').map(line => {
    const trimmed = line.trim()
    if (!trimmed || trimmed.startsWith('%%') || trimmed.startsWith('classDef ') || trimmed.startsWith('style ') || trimmed.startsWith('class ')) {
      return line
    }
    let next = line
    // Fix subgraph with spaces/parentheses lacking quotes: `subgraph 1단계 (준비)` -> `subgraph sg1["1단계 (준비)"]`
    const sgMatch = /^(\s*subgraph\s+)(?!\S+\[)(.+)$/.exec(next)
    if (sgMatch) {
      const title = sgMatch[2].trim()
      if (!/^"[^"]*"$/.test(title) && /[\s():/%&,'"-]/.test(title)) {
        sgIndex += 1
        const cleanTitle = title.replace(/^"|"$/g, '').replace(/"/g, "'")
        next = `${sgMatch[1]}sg_${sgIndex}["${cleanTitle}"]`
      }
    }
    // Fix nested double quotes inside ["..."] / ("...") / {"..."} node shapes
    next = next.replace(/(\b[A-Za-z0-9_-]+)\["(.*?)"\]/g, (_m, id: string, inner: string) => {
      let clean = inner.replace(/\*\*/g, '').replace(/"/g, "'")
      if (strict) clean = clean.replace(/[[\](){}|`]/g, ' ').replace(/\s+/g, ' ').trim()
      return `${id}["${clean}"]`
    })
    next = next.replace(/(\b[A-Za-z0-9_-]+)\("(.*?)"\)/g, (_m, id: string, inner: string) => {
      let clean = inner.replace(/\*\*/g, '').replace(/"/g, "'")
      if (strict) clean = clean.replace(/[[\](){}|`]/g, ' ').replace(/\s+/g, ' ').trim()
      return `${id}("${clean}")`
    })
    next = next.replace(/(\b[A-Za-z0-9_-]+)\{"(.*?)"\}/g, (_m, id: string, inner: string) => {
      let clean = inner.replace(/\*\*/g, '').replace(/"/g, "'")
      if (strict) clean = clean.replace(/[[\](){}|`]/g, ' ').replace(/\s+/g, ' ').trim()
      return `${id}{"${clean}"}`
    })
    // Auto-quote unquoted square/curly node labels containing special chars or punctuation
    next = next.replace(/(\b[A-Za-z0-9_-]+)\[([^"\[\]\n]+)\]/g, (_m, id: string, inner: string) => {
      const cleaned = inner.replace(/\*\*/g, '').replace(/"/g, "'").trim()
      if (strict || /[():/%&,'"<>;~]/.test(cleaned)) {
        const safe = strict ? cleaned.replace(/[[\](){}|`]/g, ' ').replace(/\s+/g, ' ').trim() : cleaned
        return `${id}["${safe}"]`
      }
      return `${id}[${cleaned}]`
    })
    next = next.replace(/(\b[A-Za-z0-9_-]+)\{([^"\{\}\n]+)\}/g, (_m, id: string, inner: string) => {
      const cleaned = inner.replace(/\*\*/g, '').replace(/"/g, "'").trim()
      if (strict || /[():/%&,'"<>;~]/.test(cleaned)) {
        const safe = strict ? cleaned.replace(/[[\](){}|`]/g, ' ').replace(/\s+/g, ' ').trim() : cleaned
        return `${id}{"${safe}"}`
      }
      return `${id}{${cleaned}}`
    })
    // Quote edge labels with special characters: -->|조건 (A)| -> -->|"조건 (A)"|
    next = next.replace(/(-->|==>|-\.->)\|([^"|\n]+)\|/g, (_m, arrow: string, lbl: string) => {
      const clean = lbl.replace(/\*\*/g, '').replace(/"/g, "'").trim()
      if (strict || /[():/%&,'"<>;~]/.test(clean)) {
        return `${arrow}|"${clean}"|`
      }
      return `${arrow}|${clean}|`
    })
    return next
  })
  return lines.join('\n')
}

let mermaidReady = false
function MermaidBlock({ code, streaming = false }: { code: string; streaming?: boolean }) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, '')
  const [svg, setSvg] = useState('')
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (streaming) return
    let alive = true
    const src = code.trim()
    if (!src) return
    void (async () => {
      try {
        const mod = await import('mermaid')
        const mermaid = mod.default
        if (!mermaidReady) {
          mermaid.initialize({
            startOnLoad: false,
            securityLevel: 'strict',
            suppressErrorRendering: true,
            theme: 'base',
            flowchart: {
              htmlLabels: true,
              curve: 'basis',
              nodeSpacing: 46,
              rankSpacing: 52,
              padding: 14,
            },
            themeVariables: {
              fontFamily: '"Pretendard", "Noto Sans KR", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
              fontSize: '14px',
              primaryColor: '#e6f6f3',
              primaryBorderColor: '#0d9488',
              primaryTextColor: '#0f172a',
              lineColor: '#475569',
              secondaryColor: '#eef2ff',
              secondaryBorderColor: '#4f46e5',
              tertiaryColor: '#fef3c7',
              tertiaryBorderColor: '#d97706',
              clusterBkg: '#f8fafc',
              clusterBorder: '#cbd5e1',
              edgeLabelBackground: '#ffffff',
            },
          })
          mermaidReady = true
        }
        const candidates = [sanitizeMermaidCode(src, false), sanitizeMermaidCode(src, true), src]
        let validSource: string | null = null
        for (const cand of candidates) {
          try {
            const ok = await mermaid.parse(cand, { suppressErrors: true })
            if (ok) {
              validSource = cand
              break
            }
          } catch {
            // Try next sanitized pass
          }
        }
        if (!validSource) {
          if (alive) setFailed(true)
          return
        }
        const renderId = 'mmd_' + uid + '_' + Date.now()
        const { svg: out } = await mermaid.render(renderId, validSource)
        if (alive) {
          setSvg(out)
          setFailed(false)
        }
      } catch {
        if (alive) setFailed(true)
      }
    })()
    return () => { alive = false }
  }, [code, uid, streaming])

  if (streaming) {
    return <div className="visual-pending"><Loader2 size={15} className="spin" /> 다이어그램 생성 중…</div>
  }
  if (svg && !failed) {
    return <div className="mermaid-box" dangerouslySetInnerHTML={{ __html: svg }} />
  }
  return <pre className="mermaid-fallback"><code>{code}</code></pre>
}

function renderHighlightedText(node: ReactNode): ReactNode {
  if (typeof node === 'string') {
    if (!node.includes('==')) return node
    const parts = node.split(/(==[^=\n]+==)/g)
    if (parts.length === 1) return node
    return parts.map((part, i) =>
      part.startsWith('==') && part.endsWith('==') && part.length > 4
        ? <mark key={i} className="md-mark">{part.slice(2, -2)}</mark>
        : part
    )
  }
  if (Array.isArray(node)) return node.map((child, i) => <span key={i}>{renderHighlightedText(child)}</span>)
  if (isValidElement<{ children?: ReactNode }>(node) && node.props.children) {
    return cloneElement(node, undefined, renderHighlightedText(node.props.children))
  }
  return node
}

function extractPlainText(node: ReactNode): string {
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(extractPlainText).join('')
  if (isValidElement<{ children?: ReactNode }>(node)) return extractPlainText(node.props.children)
  return ''
}

function classifyTableCell(text: string): string {
  const s = text.trim()
  if (!s) return ''
  if (/^(?:\+|▲)\s*[\d,.]+(?:\s*[%pP원억만조$€¥])?/.test(s)) return 'num-cell delta-up'
  if (/^(?:-|−|▼)\s*[\d,.]+(?:\s*[%pP원억만조$€¥])?/.test(s)) return 'num-cell delta-down'
  if (/^[₩$€¥£]?\s*[\d,.]+\s*(?:[%원억만조배건명개초분시일년개월KBMBGBTB]+)?$/.test(s)) return 'num-cell'
  return ''
}

const CALLOUT_META: Record<string, { label: string; cls: string }> = {
  NOTE: { label: 'NOTE', cls: 'callout-note' },
  TIP: { label: 'TIP', cls: 'callout-tip' },
  IMPORTANT: { label: 'IMPORTANT', cls: 'callout-important' },
  WARNING: { label: 'WARNING', cls: 'callout-warning' },
  CAUTION: { label: 'CAUTION', cls: 'callout-caution' },
}

function stripCalloutTag(children: ReactNode): { kind: string; content: ReactNode } | null {
  const arr = Children.toArray(children)
  for (let idx = 0; idx < arr.length; idx++) {
    const child = arr[idx]
    if (!isValidElement<{ children?: ReactNode }>(child)) continue
    const rawText = extractPlainText(child.props.children).trim()
    const m = /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*([\s\S]*)$/i.exec(rawText)
    if (!m) return null
    const kind = m[1].toUpperCase()
    const restText = m[2].trim()
    const nextArr = [...arr]
    if (restText) {
      nextArr[idx] = cloneElement(child, undefined, renderHighlightedText(restText))
    } else {
      nextArr.splice(idx, 1)
    }
    return { kind, content: nextArr }
  }
  return null
}

function Markdown({ text, rich = false, isStreaming = false }: { text: string; rich?: boolean; isStreaming?: boolean }) {
  return <ReactMarkdown remarkPlugins={[remarkGfm]} skipHtml components={{
    img: () => null,
    a: ({ href, children }) => rich && href && /^https?:\/\//i.test(href)
      ? <a href={href} target="_blank" rel="noreferrer">{children}</a>
      : <span>{children}</span>,
    p: ({ children }) => <p>{rich ? renderHighlightedText(children) : children}</p>,
    li: ({ children }) => <li>{rich ? renderHighlightedText(children) : children}</li>,
    blockquote: ({ children }) => {
      if (rich) {
        const callout = stripCalloutTag(children)
        if (callout) {
          const meta = CALLOUT_META[callout.kind] ?? CALLOUT_META.NOTE
          const Icon = callout.kind === 'TIP' ? Lightbulb
            : (callout.kind === 'WARNING' || callout.kind === 'CAUTION') ? AlertTriangle
              : Info
          return <div className={'md-callout ' + meta.cls}>
            <div className="md-callout-head"><Icon size={15} /><span>{meta.label}</span></div>
            <div className="md-callout-body">{callout.content}</div>
          </div>
        }
      }
      return <blockquote>{children}</blockquote>
    },
    table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
    td: ({ children }) => {
      if (!rich) return <td>{children}</td>
      const cls = classifyTableCell(extractPlainText(children))
      return <td className={cls || undefined}>{renderHighlightedText(children)}</td>
    },
    pre: ({ children }) => {
      if (rich && isValidElement<{ className?: string }>(children)) {
        const cls = children.props.className || ''
        if (/language-(mermaid|chart|kpi|steps|artifact:)/.test(cls)) return <>{children}</>
      }
      return <pre>{children}</pre>
    },
    code: ({ className, children, ...rest }) => {
      const langMatch = /language-([^\s]+)/.exec(className || '')
      const raw = String(children ?? '').replace(/\n$/, '')
      if (rich && langMatch?.[1] === 'kpi') {
        return <KpiCards code={raw} streaming={isStreaming} />
      }
      if (rich && langMatch?.[1] === 'steps') {
        return <StepsFlow code={raw} streaming={isStreaming} />
      }
      if (rich && langMatch?.[1] === 'chart') {
        return <ChatChart code={raw} streaming={isStreaming} />
      }
      if (rich && langMatch?.[1] === 'mermaid') {
        return <MermaidBlock code={raw} streaming={isStreaming} />
      }
      if (rich && langMatch?.[1]?.startsWith('artifact:')) {
        const fname = langMatch[1].slice('artifact:'.length)
        return <div className="artifact-code-note"><FileCode2 size={14} /> <code>{fname}</code></div>
      }
      return <code className={className} {...rest}>{children}</code>
    },
  }}>{text}</ReactMarkdown>
}

const PAGE_SIZE = 20

export default function Documents({ id, settings }: { id: string | null; settings?: Settings }) {
  const { t } = useLang()
  const list = useQuery({ queryKey: ['jobs'], queryFn: () => api<{ id: string; name: string; state: string; output_mode?: string }[]>('/jobs'), refetchInterval: 3000 })
  const [subTab, setSubTab] = useState<'browse' | 'chat'>('browse')
  const [expanded, setExpanded] = useState(true)
  const [filter, setFilter] = useState<'all' | 'document' | 'visual'>('all')
  const [page, setPage] = useState(0)
  const [searchText, setSearchText] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')

  useEffect(() => {
    const handle = window.setTimeout(() => setDebouncedQuery(searchText.trim()), 250)
    return () => window.clearTimeout(handle)
  }, [searchText])

  const searchRes = useQuery({
    queryKey: ['library-search', debouncedQuery],
    queryFn: () => api<LibrarySearchResponse>('/library/search?q=' + encodeURIComponent(debouncedQuery)),
    staleTime: 10000,
  })

  const allComplete = (list.data ?? []).filter(job => job.output_mode !== 'subtitle' && ['saved', 'existing', 'cleaning', 'cleanup_failed'].includes(job.state))
  const complete = filter === 'all'
    ? allComplete
    : allComplete.filter(job => (job.output_mode === 'visual' ? 'visual' : 'document') === filter)
  const selectedJob = allComplete.find(job => job.id === id)
  const pageCount = Math.max(1, Math.ceil(complete.length / PAGE_SIZE))
  const visiblePage = Math.min(page, pageCount - 1)

  function openSource(docId: string, sectionId?: string) {
    setSubTab('browse')
    location.hash = '#document=' + docId + (sectionId ? '&section=' + sectionId : '')
  }

  return <>
    <section className="page document-library" aria-labelledby="library-title">
      <div className="workspace-mode-bar mb-5" role="group" aria-label={t('navDocuments')}>
        <button type="button" aria-pressed={subTab === 'browse'} onClick={() => setSubTab('browse')}>
          <BookOpen size={16} /><span>{t('docTabBrowse')}</span>
        </button>
        <button type="button" aria-pressed={subTab === 'chat'} onClick={() => setSubTab('chat')}>
          <Sparkles size={16} /><span>{t('docTabAiChat')}</span>
        </button>
      </div>

      {subTab === 'chat' ? <LibraryChat
        settings={settings}
        documents={searchRes.data?.documents ?? []}
        onOpenSource={openSource}
      /> : <div className="panel">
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
          <div className="library-search-box">
            <div className="library-search-input">
              <Search size={16} aria-hidden="true" />
              <input type="search" value={searchText} placeholder={t('searchPlaceholder')}
                onChange={e => setSearchText(e.target.value)} />
              {searchText && <button type="button" className="button ghost" onClick={() => setSearchText('')}>{t('searchClear')}</button>}
            </div>
            <small>{t('searchLatestNote')}</small>
          </div>
          {debouncedQuery ? <div className="search-hits">
            {searchRes.isFetching && <p className="empty">{t('searchingDocs')}</p>}
            {!searchRes.isFetching && (searchRes.data?.hits.length ? <>
              <div className="search-hits-head"><small>{t('searchHitsCount', { count: searchRes.data.hits.length })}</small></div>
              <ul>{searchRes.data.hits.map(hit => <li key={hit.doc_id + ':' + hit.section_id}>
                <a href={'#document=' + hit.doc_id + '&section=' + hit.section_id}>
                  <div className="hit-head">
                    <span className={'mode-pill ' + (hit.doc_kind === 'visual' ? 'mode-visual' : 'mode-document')}>
                      {hit.doc_kind === 'visual' ? t('tagModeVisual') : t('tagModeDocument')}
                    </span>
                    <strong>{hit.doc_title}</strong>
                    <time>{hit.time_label}</time>
                  </div>
                  <div className="hit-sub">{hit.heading}</div>
                  <p>{hit.snippet}</p>
                </a>
              </li>)}</ul>
            </> : <p className="empty">{t('searchNoHits')}</p>)}
          </div> : <>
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
          </>}
        </div>
      </div>}
    </section>
    {subTab === 'browse' && id && (selectedJob?.output_mode === 'visual'
      ? <VisualViewer key={id} id={id} name={selectedJob.name} />
      : <Reader key={id} id={id} />)}
  </>
}

type ChatMessage = {
  id: string
  role: 'user' | 'assistant'
  content: string
  sources?: ChatSource[]
  web_sources?: ChatWebSource[]
  artifacts?: ChatArtifact[]
  route?: string
  statusStage?: string
  startedAt?: number
  error?: string
  streaming?: boolean
}

function ChatLoadingCard({ stage, startedAt }: { stage?: string; startedAt?: number }) {
  const { t } = useLang()
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    const base = startedAt ?? Date.now()
    const tick = () => setElapsed(Math.max(0, (Date.now() - base) / 1000))
    tick()
    const id = window.setInterval(tick, 400)
    return () => window.clearInterval(id)
  }, [startedAt])

  const label = stage === 'searching_docs' ? t('chatStageDocs')
    : stage === 'searching_web' ? t('chatStageWeb')
      : stage === 'reasoning' ? t('chatStageReasoning')
        : stage === 'writing' ? t('chatStageWriting')
          : t('chatStageThinking')

  return <div className="chat-loading-card" role="status" aria-live="polite">
    <div className="chat-loading-head">
      <span className="chat-pulse-dot" aria-hidden="true" />
      <strong>{label}</strong>
      <span className="chat-loading-timer">{elapsed.toFixed(1)}s</span>
    </div>
    <div className="chat-progress-track" aria-hidden="true"><div className="chat-progress-fill" /></div>
    <div className="chat-skeleton-lines" aria-hidden="true">
      <span style={{ width: '88%' }} />
      <span style={{ width: '72%' }} />
      <span style={{ width: '54%' }} />
    </div>
  </div>
}

function LibraryChat({ settings, documents, onOpenSource }: {
  settings?: Settings
  documents: { doc_id: string; doc_kind?: 'document' | 'visual'; title: string }[]
  onOpenSource: (docId: string, sectionId?: string) => void
}) {
  const { lang, t } = useLang()
  const queryClient = useQueryClient()
  const modelList = settings?.chat_models ?? settings?.synthesis_models ?? []
  const availableModels = modelList.filter(m => m.available)
  const threadsQuery = useQuery({
    queryKey: ['chat-threads'],
    queryFn: () => api<ChatThreadSummary[]>('/library/chats'),
    staleTime: 5000,
  })
  const [threadId, setThreadId] = useState<string | null>(null)
  const [profile, setProfile] = useState('')
  const [effort, setEffort] = useState<'low' | 'medium' | 'high'>('medium')
  const [scope, setScope] = useState<string>('all')
  const [input, setInput] = useState('')
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [streaming, setStreaming] = useState(false)
  const [loadingThread, setLoadingThread] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const bottomRef = useRef<HTMLDivElement>(null)

  const activeProfile = availableModels.some(m => m.id === profile)
    ? profile
    : (availableModels.some(m => m.id === settings?.synthesis_profile)
      ? (settings?.synthesis_profile ?? '')
      : (availableModels[0]?.id ?? ''))

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages])

  async function selectThread(id: string) {
    if (streaming || id === threadId) return
    setLoadingThread(true)
    try {
      const detail = await api<ChatThreadDetail>('/library/chats/' + id)
      setThreadId(detail.id)
      setMessages(detail.messages.map(m => ({ ...m })))
      if (availableModels.some(m => m.id === detail.profile)) setProfile(detail.profile)
      if (detail.effort === 'low' || detail.effort === 'medium' || detail.effort === 'high') setEffort(detail.effort)
      setScope(detail.scope || 'all')
    } finally {
      setLoadingThread(false)
    }
  }

  function startNewChat() {
    if (streaming) return
    setThreadId(null)
    setMessages([])
  }

  async function deleteThread(id: string) {
    if (streaming) return
    await api('/library/chats/' + id + '/delete', {})
    if (threadId === id) {
      setThreadId(null)
      setMessages([])
    }
    void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
  }

  async function send(event?: FormEvent) {
    event?.preventDefault()
    const query = input.trim()
    if (!query || streaming || !activeProfile) return
    const userMsg: ChatMessage = { id: crypto.randomUUID(), role: 'user', content: query }
    const assistantId = crypto.randomUUID()
    const history = messages
      .filter(m => !m.error && m.content.trim())
      .map(m => ({ role: m.role, content: m.content }))
    setMessages(prev => [...prev, userMsg, { id: assistantId, role: 'assistant', content: '', statusStage: 'thinking', startedAt: Date.now(), streaming: true }])
    setInput('')
    setStreaming(true)
    const controller = new AbortController()
    abortRef.current = controller
    try {
      await streamLibraryChat(
        {
          query,
          thread_id: threadId ?? undefined,
          history,
          profile: activeProfile,
          effort,
          web_mode: 'auto',
          doc_ids: scope === 'all' ? undefined : [scope],
          output_language: lang,
        },
        ev => {
          if (ev.type === 'thread') {
            setThreadId(ev.thread.id)
            void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
          } else if (ev.type === 'status') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, statusStage: ev.stage } : m))
          } else if (ev.type === 'route') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, route: ev.route } : m))
          } else if (ev.type === 'sources') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, sources: ev.sources } : m))
          } else if (ev.type === 'web_sources') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, web_sources: ev.web_sources } : m))
          } else if (ev.type === 'delta') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, content: m.content + ev.text } : m))
          } else if (ev.type === 'artifacts') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, artifacts: ev.files } : m))
          } else if (ev.type === 'error') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, error: ev.error, streaming: false } : m))
          } else if (ev.type === 'done') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, streaming: false } : m))
            void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
          }
        },
        controller.signal,
      )
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, error: String(err), streaming: false } : m))
      }
    } finally {
      abortRef.current = null
      setStreaming(false)
      setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, streaming: false } : m))
    }
  }

  function stop() {
    abortRef.current?.abort()
  }

  function routeBadge(route: string | undefined) {
    if (!route) return null
    const label = route === 'docs+web' ? t('chatRouteDocsWeb')
      : route === 'docs' ? t('chatRouteDocs')
        : route === 'web' ? t('chatRouteWeb')
          : t('chatRouteFast')
    return <span className={'chat-route-pill route-' + route.replace('+', '-')}>{label}</span>
  }

  const groups = new Map<string, typeof availableModels>()
  for (const model of availableModels) {
    const key = model.provider_label ?? model.backend ?? ''
    const arr = groups.get(key) ?? []
    arr.push(model)
    groups.set(key, arr)
  }

  const threads = threadsQuery.data ?? []

  return <div className="chat-layout">
    <aside className="panel chat-sidebar" aria-label={t('chatHistory')}>
      <div className="chat-sidebar-head">
        <strong>{t('chatHistory')}</strong>
        <button type="button" className="button primary chat-new-btn" disabled={streaming} onClick={startNewChat}>
          <Plus size={15} /> {t('chatClear')}
        </button>
      </div>
      <div className="chat-thread-list">
        {!threads.length ? <p className="chat-thread-empty">{t('chatNoHistory')}</p>
          : threads.map(th => <div key={th.id} className={'chat-thread-item' + (th.id === threadId ? ' active' : '')}>
            <button type="button" className="chat-thread-open" disabled={streaming} onClick={() => void selectThread(th.id)}>
              <span>{th.title}</span>
              <small>{new Date(th.updated * 1000).toLocaleDateString()}</small>
            </button>
            <button type="button" className="icon-button chat-thread-del" aria-label={t('chatDeleteThread')}
              disabled={streaming} onClick={() => void deleteThread(th.id)}>
              <Trash2 size={14} />
            </button>
          </div>)}
      </div>
    </aside>

    <div className="panel chat-shell">
      <div className="chat-controls">
        <label>
          <span>{t('chatScopeLabel')}</span>
          <select value={scope} disabled={streaming} onChange={e => setScope(e.target.value)}>
            <option value="all">{t('chatScopeAll', { count: documents.length })}</option>
            {documents.map(doc => <option key={doc.doc_id} value={doc.doc_id}>
              [{doc.doc_kind === 'visual' ? t('tagModeVisual') : t('tagModeDocument')}] {doc.title}
            </option>)}
          </select>
        </label>
        <label>
          <span>{t('chatModelLabel')}</span>
          <select value={activeProfile} disabled={streaming || !availableModels.length} onChange={e => setProfile(e.target.value)}>
            {!availableModels.length && <option value="">{t('noConnectedModels')}</option>}
            {[...groups.entries()].map(([group, models]) =>
              group
                ? <optgroup key={group} label={group}>{models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}</optgroup>
                : models.map(m => <option key={m.id} value={m.id}>{m.label}</option>)
            )}
          </select>
        </label>
        <label>
          <span>{t('chatEffortLabel')}</span>
          <select value={effort} disabled={streaming} onChange={e => setEffort(e.target.value as 'low' | 'medium' | 'high')}>
            <option value="low">{t('chatEffortLow')}</option>
            <option value="medium">{t('chatEffortMedium')}</option>
            <option value="high">{t('chatEffortHigh')}</option>
          </select>
        </label>
      </div>

      <div className="chat-messages">
        {loadingThread ? <div className="chat-empty"><Loader2 size={24} className="spin" /></div>
          : !messages.length ? <div className="chat-empty">
            <Sparkles size={28} />
            <h3>{t('chatEmptyTitle')}</h3>
            <p>{t('chatEmptySubtitle')}</p>
          </div> : messages.map(msg => <div key={msg.id} className={'chat-bubble ' + msg.role}>
            {msg.role === 'user' ? <p>{msg.content}</p> : <>
              {msg.route && <div className="chat-bubble-meta">{routeBadge(msg.route)}</div>}
              {msg.content ? <>
                <div className="markdown"><Markdown text={msg.content} rich isStreaming={!!msg.streaming} /></div>
                {msg.streaming && <div className="chat-stream-live"><span className="chat-pulse-dot" /><span>{t('chatStageWriting')}</span></div>}
              </>
                : msg.streaming && <ChatLoadingCard stage={msg.statusStage} startedAt={msg.startedAt} />}
              {msg.error && <p className="error" role="alert">{msg.error}</p>}
              {!!msg.artifacts?.length && <div className="chat-sources">
                <small>{t('chatArtifactsLabel')}</small>
                <div className="chat-artifacts">
                  {msg.artifacts.map(file => <div key={file.name} className="chat-artifact-card">
                    <FileCode2 size={16} />
                    <strong>{file.name}</strong>
                    <div className="chat-artifact-actions">
                      {file.previewable && <a className="button outline" href={file.url} target="_blank" rel="noreferrer">
                        <ExternalLink size={14} /> {t('chatPreview')}
                      </a>}
                      <a className="button outline" href={file.url + '?download=1'}>
                        <Download size={14} /> {t('save')}
                      </a>
                    </div>
                  </div>)}
                </div>
              </div>}
              {!!msg.sources?.length && <div className="chat-sources">
                <small>{t('chatSourcesLabel')}</small>
                <div className="chat-source-chips">
                  {msg.sources.slice(0, 6).map(src => <button key={src.index + ':' + src.doc_id + ':' + src.section_id}
                    type="button" className="source-button"
                    title={src.heading}
                    onClick={() => onOpenSource(src.doc_id, src.section_id)}>
                    [{src.index}] {src.doc_title} · {src.time_label}
                  </button>)}
                </div>
              </div>}
              {!!msg.web_sources?.length && <div className="chat-sources">
                <small>{t('chatWebSourcesLabel')}</small>
                <div className="chat-source-chips">
                  {msg.web_sources.map(ws => <a key={ws.index + ':' + ws.url}
                    className="source-button web-chip"
                    href={ws.url} target="_blank" rel="noreferrer" title={ws.snippet}>
                    <Globe size={13} /> [W{ws.index}] {ws.title} ({ws.domain})
                  </a>)}
                </div>
              </div>}
            </>}
          </div>)}
        <div ref={bottomRef} />
      </div>

      <form className="chat-input-bar" onSubmit={e => void send(e)}>
        <textarea rows={2} value={input} disabled={streaming || !availableModels.length}
          placeholder={t('chatInputPlaceholder')}
          onChange={e => setInput(e.target.value)}
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              void send()
            }
          }} />
        {streaming
          ? <button type="button" className="button outline danger" onClick={stop}><Square size={15} /> {t('chatStop')}</button>
          : <button type="submit" className="button primary" disabled={!input.trim() || !activeProfile}><Send size={15} /> {t('chatSend')}</button>}
      </form>
    </div>
  </div>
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
