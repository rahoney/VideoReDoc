import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, BookOpen, ChartPie, Check, ChevronDown, ClipboardList, Clock3, Copy, Download, ExternalLink, FileCode2, FileText, FolderOpen, Globe, GraduationCap, Headphones, Image as ImageIcon, ImageDown, Info, Layers, LayoutTemplate, Lightbulb, List, ListChecks, Loader2, Maximize2, MessageCircleQuestion, MessageSquare, Mic, Network, NotebookPen, Plus, Presentation, Quote, Radio, ScrollText, Paperclip, Search, Send, Share2, Sparkles, Square, Trash2, Undo2, Users, WandSparkles, X, type LucideIcon } from 'lucide-react'
import { Children, cloneElement, createContext, isValidElement, type FormEvent, type ReactNode, type RefObject, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import ReactMarkdown, { type Components, type Options } from 'react-markdown'
import remarkCjkFriendly from 'remark-cjk-friendly'
import remarkGfm from 'remark-gfm'
import { api, clock, streamLibraryChat, uploadAttachment, type AttachResult, type ChatArtifact, type ChatAttachment, type ChatBundle, type ChatSource, type ChatThreadDetail, type ChatThreadSummary, type ChatWebSource, type LibrarySearchResponse, type Settings } from './api'
import { AttachButton, AttachList, type PendingAttachment } from './attach'
import { ScopePicker, parseScope, scopeDocIds, scopeLabel, scopeText, type Scope, type ScopeDoc } from './scope'
import { ShareDialog } from './share'
import { ChatChart, KpiCards, StepsFlow, visualsAsText } from './charts'
import { CiteContext, CiteMark, SourcePeek, rehypeCitations } from './cite'
import { FlashcardDeck, QuizBlock, SlideDeck, studyAsText } from './study'
import { InfographicBlock } from './infographic'
import { AudioOverview } from './audio'
import { fileName, savePng, saveSvgText } from './export'
import { type MessageKey, translateCheckStatus, translateMeaningLabel, useLang } from './i18n'
import { Modal } from './ui'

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
  const { t } = useLang()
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
    return <div className="visual-pending"><Loader2 size={15} className="spin" /> {t('chatVisualPending')}</div>
  }
  if (svg && !failed) return <MermaidFigure svg={svg} code={code} />
  return <pre className="mermaid-fallback"><code>{code}</code></pre>
}

/** A drawn diagram with buttons to save it or see it full screen. */
function MermaidFigure({ svg, code }: { svg: string; code: string }) {
  const { t } = useLang()
  const box = useRef<HTMLDivElement>(null)
  const [busy, setBusy] = useState(false)
  // A mind map is named after its centre; other diagrams after their kind.
  const root = /root\s*\(\((.+?)\)\)/.exec(code)?.[1] ?? /^\s*(\w[\w-]*)/.exec(code)?.[1] ?? ''
  const name = fileName(root, 'diagram')
  return <figure className="mermaid-figure">
    <div className="mermaid-tools export-skip">
      <button type="button" className="study-tool" disabled={busy} onClick={() => {
        if (!box.current) return
        setBusy(true)
        void savePng(box.current, name).catch(() => { /* ignore export failure */ }).finally(() => setBusy(false))
      }}><ImageDown size={14} aria-hidden="true" /> {t('savePng')}</button>
      <button type="button" className="study-tool" onClick={() => saveSvgText(svg, name)}><Download size={14} aria-hidden="true" /> {t('saveSvg')}</button>
      <button type="button" className="study-tool" onClick={() => void box.current?.requestFullscreen?.()}><Maximize2 size={14} aria-hidden="true" /> {t('slidesFullscreen')}</button>
    </div>
    <div ref={box} className="mermaid-box" dangerouslySetInnerHTML={{ __html: svg }} />
  </figure>
}

function renderHighlightedText(node: ReactNode): ReactNode {
  // Leave everything without a ==mark== as it is: extra wrappers would break the layout of formulas.
  if (!extractPlainText(node).includes('==')) return node
  if (typeof node === 'string') {
    const parts = node.split(/(==[^=\n]+==)/g)
    if (parts.length === 1) return node
    return parts.map((part, i) =>
      part.startsWith('==') && part.endsWith('==') && part.length > 4
        ? <mark key={i} className="md-mark">{part.slice(2, -2)}</mark>
        : part
    )
  }
  if (Array.isArray(node)) return node.map((child, i) => <span key={i}>{renderHighlightedText(child)}</span>)
  if (isValidElement<{ children?: ReactNode; className?: string }>(node) && node.props.children && !node.props.className?.includes('katex')) {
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

type HastNode = { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: HastNode[] }
const hastText = (node: HastNode): string => node.value ?? (node.children ?? []).map(hastText).join('')
const hastTags = (node: HastNode, ...tags: string[]): HastNode[] =>
  (node.children ?? []).flatMap(child => tags.includes(child.tagName ?? '') ? [child] : hastTags(child, ...tags))

/** Right-align whole numeric columns, header included. The first column holds row labels and stays as written. */
function rehypeNumericColumns() {
  return (tree: HastNode) => {
    for (const table of hastTags(tree, 'table')) {
      const rows = hastTags(table, 'tr').map(row => hastTags(row, 'th', 'td'))
      rows[0]?.forEach((_, column) => {
        const cells = rows.map(row => row[column]).filter(Boolean)
        const body = cells.filter(cell => cell.tagName === 'td')
        const filled = body.filter(cell => hastText(cell).trim())
        const numeric = column > 0 && filled.length > 0 &&
          filled.filter(cell => classifyTableCell(hastText(cell))).length * 2 > filled.length
        for (const cell of cells) {
          const delta = cell.tagName === 'td' ? classifyTableCell(hastText(cell)).replace('num-cell', '').trim() : ''
          const className = [numeric && 'num-cell', delta].filter(Boolean)
          cell.properties = { ...cell.properties, ...(numeric && { align: undefined }), ...(className.length && { className }) }
        }
      })
    }
  }
}

const CALLOUT_META: Record<string, { label: string; cls: string }> = {
  NOTE: { label: 'NOTE', cls: 'callout-note' },
  TIP: { label: 'TIP', cls: 'callout-tip' },
  IMPORTANT: { label: 'IMPORTANT', cls: 'callout-important' },
  WARNING: { label: 'WARNING', cls: 'callout-warning' },
  CAUTION: { label: 'CAUTION', cls: 'callout-caution' },
}

/** Remove the leading [!NOTE] tag and keep the formatting of the text after it. */
function withoutCalloutTag(node: ReactNode): ReactNode {
  if (typeof node === 'string') return node.replace(/^\s*\[![A-Za-z]+\]\s*/, '')
  const [first, ...rest] = Children.toArray(node)
  return typeof first === 'string' ? [withoutCalloutTag(first), ...rest] : node
}

function stripCalloutTag(children: ReactNode): { kind: string; content: ReactNode } | null {
  const arr = Children.toArray(children)
  const index = arr.findIndex(child => isValidElement(child))
  const child = arr[index]
  if (!isValidElement<{ children?: ReactNode }>(child)) return null
  const m = /^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*([\s\S]*)$/i.exec(extractPlainText(child.props.children))
  if (!m) return null
  if (m[2].trim()) arr[index] = cloneElement(child, undefined, withoutCalloutTag(child.props.children))
  else arr.splice(index, 1)
  return { kind: m[1].toUpperCase(), content: arr }
}

/** An SVG shown as an image cannot run scripts, load files or change the page around it. */
function SvgBlock({ code, streaming }: { code: string; streaming: boolean }) {
  const { t } = useLang()
  const [failed, setFailed] = useState(false)
  useEffect(() => setFailed(false), [code])
  if (streaming && !/<\/svg>\s*$/i.test(code)) return <div className="visual-pending">{t('chatVisualPending')}</div>
  if (failed || !/^\s*(?:<\?xml[^>]*>\s*)?<svg[\s>]/i.test(code)) return <pre><code>{code}</code></pre>
  const source = /\sxmlns=/.test(code) ? code : code.replace(/<svg/i, '<svg xmlns="http://www.w3.org/2000/svg"')
  const title = /<title[^>]*>([^<]*)<\/title>/i.exec(code)?.[1] ?? 'SVG'
  return <img className="svg-box" alt={title} src={'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(source)} onError={() => setFailed(true)} />
}

const Streaming = createContext(false)

function RichCode({ className, children }: { className?: string; children?: ReactNode }) {
  const streaming = useContext(Streaming)
  const kind = /language-([^\s]+)/.exec(className || '')?.[1] ?? ''
  const raw = extractPlainText(children).replace(/\n$/, '')
  if (kind === 'kpi') return <KpiCards code={raw} streaming={streaming} />
  if (kind === 'steps') return <StepsFlow code={raw} streaming={streaming} />
  if (kind === 'chart') return <ChatChart code={raw} streaming={streaming} />
  if (kind === 'mermaid') return <MermaidBlock code={raw} streaming={streaming} />
  if (kind === 'svg') return <SvgBlock code={raw} streaming={streaming} />
  if (kind === 'flashcards') return <FlashcardDeck code={raw} streaming={streaming} />
  if (kind === 'quiz') return <QuizBlock code={raw} streaming={streaming} />
  if (kind === 'slides') return <SlideDeck code={raw} streaming={streaming} />
  if (kind === 'infographic') return <InfographicBlock code={raw} streaming={streaming} />
  if (kind === 'podcast') return <AudioOverview code={raw} streaming={streaming} />
  if (kind.startsWith('artifact:')) {
    return <div className="artifact-code-note"><FileCode2 size={14} /> <code>{kind.slice('artifact:'.length)}</code></div>
  }
  return <code className={className}>{children}</code>
}

const plainComponents: Components = {
  img: () => null,
  a: ({ children }) => <span>{children}</span>,
  table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
}

// These stay the same objects between renders: new ones would rebuild every chart at each piece of a streamed answer.
const richComponents: Components = {
  ...plainComponents,
  a: ({ href, children }) => href && /^https?:\/\//i.test(href)
    ? <a href={href} target="_blank" rel="noreferrer">{children}</a>
    : <span>{children}</span>,
  p: ({ children }) => <p>{renderHighlightedText(children)}</p>,
  li: ({ children }) => <li>{renderHighlightedText(children)}</li>,
  blockquote: ({ children }) => {
    const callout = stripCalloutTag(children)
    if (!callout) return <blockquote>{children}</blockquote>
    const meta = CALLOUT_META[callout.kind] ?? CALLOUT_META.NOTE
    const Icon = callout.kind === 'TIP' ? Lightbulb
      : (callout.kind === 'WARNING' || callout.kind === 'CAUTION') ? AlertTriangle
        : Info
    return <div className={'md-callout ' + meta.cls}>
      <div className="md-callout-head"><Icon size={15} /><span>{meta.label}</span></div>
      <div className="md-callout-body">{callout.content}</div>
    </div>
  },
  td: ({ children, className, style }) => <td className={className} style={style}>{renderHighlightedText(children)}</td>,
  pre: ({ children }) => {
    const cls = isValidElement<{ className?: string }>(children) ? children.props.className || '' : ''
    return /language-(mermaid|chart|kpi|steps|svg|flashcards|quiz|slides|infographic|podcast|artifact:)/.test(cls) ? <>{children}</> : <pre>{children}</pre>
  },
  code: RichCode,
  cite: CiteMark,
}

/** Bring the ways models write formulas to the $$ form, leaving code and prices like $120 alone. */
function normalizeMath(text: string): string {
  return text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g).map((part, i) => i % 2 ? part : part
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, math: string) => `$$${math.trim()}$$`)
    .replace(/\\\((.+?)\\\)/g, (_, math: string) => `$$${math.trim()}$$`)
    .replace(/(?<![\\$\w])\$(?=[^\s\d$])([A-Za-z]|[^$\n]*[\\^_=][^$\n]*)(?<=\S)\$(?![\w$])/g, (_, math: string) => `$$${math}$$`)
    .replace(/^([ \t]*)\$\$([^$]+)\$\$[ \t]*$/gm, (_, indent: string, math: string) => `${indent}$$\n${indent}${math.trim()}\n${indent}$$`)
  ).join('')
}

type Plugins = NonNullable<Options['rehypePlugins']>
type Extras = { remark: Plugins; rehype: Plugins }
let mathExtras: Extras | undefined
let codeExtras: Extras | undefined

/** Load formula and code coloring support the first time an answer needs it. */
function useExtras(wanted: boolean, load: () => Promise<Extras>, loaded: Extras | undefined) {
  const [extras, setExtras] = useState(loaded)
  useEffect(() => {
    if (!wanted || extras) return
    let alive = true
    load().then(found => { if (alive) setExtras(found) }, () => { /* the text stays readable without it */ })
    return () => { alive = false }
  }, [wanted, extras, load])
  return wanted ? extras : undefined
}

async function loadMath() {
  const [math, katex] = await Promise.all([import('remark-math'), import('rehype-katex'), import('katex/dist/katex.min.css')])
  return mathExtras ??= {
    remark: [[math.default, { singleDollarTextMath: false }]],
    rehype: [[katex.default, { throwOnError: false, strict: 'ignore' }]],
  }
}

async function loadCode() {
  const highlight = await import('rehype-highlight')
  return codeExtras ??= { remark: [], rehype: [[highlight.default, { plainText: ['svg', 'chart', 'kpi', 'steps', 'mermaid', 'flashcards', 'quiz', 'slides', 'infographic', 'podcast'] }]] }
}

// Only ~~text~~ is struck out: a single ~ is a range here, as in "5~7 or 8~9 months".
const gfm: Plugins[number] = [remarkGfm, { singleTilde: false }]

function Markdown({ text }: { text: string }) {
  return <ReactMarkdown remarkPlugins={[gfm]} skipHtml components={plainComponents}>{text}</ReactMarkdown>
}

function RichMarkdown({ text, streaming }: { text: string; streaming: boolean }) {
  const source = useMemo(() => normalizeMath(text), [text])
  const math = useExtras(source.includes('$$'), loadMath, mathExtras)
  const code = useExtras(!streaming && /^\s*```[a-z+#]+\s*$/im.test(source), loadCode, codeExtras)
  return <Streaming value={streaming}>
    <ReactMarkdown skipHtml components={richComponents}
      remarkPlugins={[gfm, remarkCjkFriendly, ...(math?.remark ?? [])]}
      rehypePlugins={[rehypeCitations, rehypeNumericColumns, ...(math?.rehype ?? []), ...(code?.rehype ?? [])]}>{source}</ReactMarkdown>
  </Streaming>
}

const PAGE_SIZE = 20

/** A link to the page that is already open fires no hashchange, so bring the reader into view directly. */
function revealIfOpen(href: string) {
  if (location.hash === href) document.querySelector('.reader-page')?.scrollIntoView()
}

export default function Documents({ id, settings }: { id: string | null; settings?: Settings }) {
  const { t } = useLang()
  const list = useQuery({ queryKey: ['jobs'], queryFn: () => api<{ id: string; name: string; state: string; output_mode?: string }[]>('/jobs'), refetchInterval: 3000 })
  const [subTab, setSubTab] = useState<'browse' | 'chat'>('browse')
  const [chatOpened, setChatOpened] = useState(false)
  // The document already scrolled to: switching tabs must not scroll to it again.
  const revealed = useRef<string | null>(null)
  useEffect(() => { if (!id) revealed.current = null }, [id])
  const [expanded, setExpanded] = useState(true)
  const [openingDir, setOpeningDir] = useState(false)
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
    revealed.current = null
    setSubTab('browse')
    location.hash = '#document=' + docId + (sectionId ? '&section=' + sectionId : '')
  }

  return <>
    <section className="page document-library" aria-labelledby="library-title">
      <div className="workspace-mode-bar mb-5" role="group" aria-label={t('navDocuments')}>
        <button type="button" aria-pressed={subTab === 'browse'} onClick={() => setSubTab('browse')}>
          <BookOpen size={16} /><span>{t('docTabBrowse')}</span>
        </button>
        <button type="button" aria-pressed={subTab === 'chat'} onClick={() => { setSubTab('chat'); setChatOpened(true) }}>
          <Sparkles size={16} /><span>{t('docTabAiChat')}</span>
        </button>
      </div>

      {chatOpened && <div hidden={subTab !== 'chat'}><LibraryChat
        settings={settings}
        documents={searchRes.data?.documents ?? []}
        onOpenSource={openSource}
      /></div>}
      {subTab === 'browse' && <div className="panel">
        <div className="panel-title jobs-title">
          <div className="section-icon"><BookOpen size={20} /></div>
          <h2 id="library-title">{t('completedDocs')}</h2>
          <span className="count">{t('docsCount', { count: complete.length })}</span>
          <div className="doc-filter" role="group" aria-label={t('outputModeLabel')}>
            <button type="button" aria-pressed={filter === 'all'} onClick={() => { setFilter('all'); setPage(0) }}>{t('filterAll')}</button>
            <button type="button" aria-pressed={filter === 'document'} onClick={() => { setFilter('document'); setPage(0) }}>{t('tagModeDocument')}</button>
            <button type="button" aria-pressed={filter === 'visual'} onClick={() => { setFilter('visual'); setPage(0) }}>{t('tagModeVisual')}</button>
          </div>
          <button type="button" className="button secondary ms-auto" disabled={openingDir}
            onClick={() => {
              setOpeningDir(true)
              void api('/open-export-dir', { job_id: id ?? '' })
                .catch(err => window.alert(String(err)))
                .finally(() => window.setTimeout(() => setOpeningDir(false), 500))
            }}>
            {openingDir ? <Loader2 size={16} className="spin" /> : <FolderOpen size={16} />}{t('openOutputFolder')}
          </button>
          <button className="button secondary" aria-expanded={expanded} aria-controls="document-list"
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
                <a href={'#document=' + hit.doc_id + '&section=' + hit.section_id}
                  onClick={event => revealIfOpen(event.currentTarget.hash)}>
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
                  <a href={'#document=' + job.id} aria-current={job.id === id ? 'page' : undefined}
                    onClick={event => revealIfOpen(event.currentTarget.hash)}>
                    {isVisual ? <LayoutTemplate size={16} /> : <FileText size={16} />}
                    <span className={'mode-pill ' + (isVisual ? 'mode-visual' : 'mode-document')}>{isVisual ? t('tagModeVisual') : t('tagModeDocument')}</span>
                    <span>{job.name}</span>
                  </a>
                </li>
              })}
            </ul> : <p className="empty">{list.isPending ? t('searchingDocs') : t('noCompletedDocs')}</p>}
            {pageCount > 1 && <nav className="document-pagination" aria-label={t('docListPages')}>
              <button type="button" className="button secondary" disabled={visiblePage === 0} onClick={() => setPage(visiblePage - 1)}>{t('prev')}</button>
              <span>{visiblePage + 1} / {pageCount}</span>
              <button type="button" className="button secondary" disabled={visiblePage + 1 === pageCount} onClick={() => setPage(visiblePage + 1)}>{t('next')}</button>
            </nav>}
          </>}
        </div>
      </div>}
    </section>
    {subTab === 'browse' && id && (list.isPending
      ? <main className="page">{t('loadingDocument')}</main>
      : selectedJob?.output_mode === 'visual'
        ? <VisualViewer key={id} id={id} name={selectedJob.name} revealed={revealed} />
        : <Reader key={id} id={id} revealed={revealed} />)}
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
  steps?: ChatStep[]
  reasoned?: number
  webFailed?: boolean
  startedAt?: number
  error?: string
  streaming?: boolean
  /** A question the server has stored under this id. */
  saved?: boolean
}

function CopyButton({ text }: { text: () => string }) {
  const { t } = useLang()
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const id = window.setTimeout(() => setCopied(false), 2000)
    return () => window.clearTimeout(id)
  }, [copied])
  return <button type="button" onClick={() => void navigator.clipboard.writeText(text()).then(() => setCopied(true))}>
    {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
    <span role="status">{copied ? t('chatCopied') : t('chatCopy')}</span>
  </button>
}

/** The whole answer as Markdown, with the list its [1] and [W1] marks point to. */
function answerText(msg: ChatMessage, sourcesLabel: string, name?: (key: MessageKey) => string, files: ChatAttachment[] = []): string {
  const cited = new Set([...msg.content.matchAll(/\bF(\d{1,3})(?=[\],，\s])/g)].map(m => Number(m[1])))
  const sources = [
    ...(msg.sources ?? []).map(src => `- [${src.index}] ${src.doc_title} · ${src.time_label}`),
    ...(msg.web_sources ?? []).map(src => `- [W${src.index}] ${src.title} — ${src.url}`),
    ...files.filter(file => cited.has(file.num)).map(file => `- [F${file.num}] ${file.name}${file.url ? ' — ' + file.url : ''}`),
  ]
  return studyAsText(visualsAsText(msg.content), name).trim() + (sources.length ? `\n\n${sourcesLabel}\n${sources.join('\n')}` : '')
}

function useElapsed(startedAt?: number) {
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    const base = startedAt ?? Date.now()
    const tick = () => setElapsed(Math.max(0, (Date.now() - base) / 1000))
    tick()
    const id = window.setInterval(tick, 300)
    return () => window.clearInterval(id)
  }, [startedAt])
  return elapsed
}

/** Three dots that light up in turn. The timer moves them, so they also move where CSS animation is turned off. */
function WorkingDots({ elapsed }: { elapsed: number }) {
  const active = Math.floor(elapsed / .3) % 4
  return <span className="chat-dots" aria-hidden="true">{[0, 1, 2].map(i => <i key={i} className={i === active ? 'on' : ''} />)}</span>
}

const CHAT_STEPS = { docs: 'chatStepDocs', web: 'chatStepWeb', reasoning: 'chatStepReasoning', writing: 'chatStepWriting' } as const
type ChatStep = keyof typeof CHAT_STEPS
const stepOf = (stage?: string): ChatStep =>
  stage === 'searching_docs' ? 'docs' : stage === 'searching_web' ? 'web' : stage === 'writing' ? 'writing' : 'reasoning'

/** Shows what is really happening: the finished steps, the current one, its time and how much was reasoned. */
function ChatLoadingCard({ stage, steps = [], startedAt, reasoned = 0 }: { stage?: string; steps?: ChatStep[]; startedAt?: number; reasoned?: number }) {
  const { t } = useLang()
  const elapsed = useElapsed(startedAt)
  const current = stepOf(stage)
  const label = stage === 'searching_docs' ? t('chatStageDocs')
    : stage === 'searching_web' ? t('chatStageWeb')
      : stage === 'reasoning' ? t('chatStageReasoning')
        : stage === 'writing' ? t('chatStageWriting')
          : t('chatStageThinking')
  return <div className="chat-loading-card">
    <div className="chat-loading-head">
      <WorkingDots elapsed={elapsed} />
      <strong role="status">{label}</strong>
      <span className="chat-loading-timer">{elapsed.toFixed(1)}s</span>
    </div>
    <ol className="chat-steps">
      {[...steps.filter(step => step !== current), current].map(step => <li key={step} className={step === current ? 'now' : 'done'}>
        {step !== current && <Check size={13} aria-hidden="true" />}
        {t(CHAT_STEPS[step])}
        {step === 'reasoning' && reasoned > 0 && <small>{t('chatReasoned', { count: reasoned.toLocaleString() })}</small>}
      </li>)}
    </ol>
  </div>
}

function ChatWriting({ startedAt }: { startedAt?: number }) {
  const { t } = useLang()
  return <div className="chat-stream-live"><WorkingDots elapsed={useElapsed(startedAt)} /><span>{t('chatStageWriting')}</span></div>
}

type MakeTask = 'summary' | 'detailed' | 'briefing' | 'qa' | 'audio' | 'audio_briefing' | 'audio_interview' | 'audio_debate' | 'slides' | 'mindmap' | 'infographic' | 'flashcards' | 'quiz' | 'study'
/** The make-menu, in the groups it is shown in. Each item runs over the documents chosen as the chat's target. */
const MAKE_GROUPS: [MessageKey, [MakeTask, MessageKey, LucideIcon][]][] = [
  ['chatMakeWrite', [['summary', 'taskSummary', FileText], ['detailed', 'taskDetailed', NotebookPen], ['briefing', 'taskBriefing', ClipboardList], ['qa', 'taskQa', MessageCircleQuestion]]],
  ['chatMakeListen', [['audio', 'taskAudio', Headphones], ['audio_briefing', 'taskAudioBriefing', Radio], ['audio_interview', 'taskAudioInterview', Mic], ['audio_debate', 'taskAudioDebate', Users]]],
  ['chatMakeVisual', [['slides', 'taskSlides', Presentation], ['mindmap', 'taskMindmap', Network], ['infographic', 'taskInfographic', ChartPie]]],
  ['chatMakeLearn', [['flashcards', 'taskFlashcards', Layers], ['quiz', 'taskQuiz', ListChecks], ['study', 'taskStudy', GraduationCap]]],
]
const INSTRUCTIONS_MAX = 2000
/** The largest file the server reads (attachments.MAX_FILE_BYTES). */
const ATTACH_MAX_MB = 30

/** Instructions the user writes once for every chat. The server keeps them and adds them to each request. */
function InstructionsDialog({ initial, onClose }: { initial: string; onClose: () => void }) {
  const { t } = useLang()
  const queryClient = useQueryClient()
  const [text, setText] = useState(initial)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  async function save() {
    setSaving(true)
    setError('')
    try {
      queryClient.setQueryData(['settings'], await api<Settings>('/settings', { chat_instructions: text }))
      onClose()
    } catch (err) {
      setError(String(err))
    } finally {
      setSaving(false)
    }
  }
  return <Modal title={t('chatInstructions')} onClose={onClose}>
    <p className="guide-help">{t('chatInstructionsHelp')}</p>
    <textarea className="guide-input" rows={11} maxLength={INSTRUCTIONS_MAX} value={text} autoFocus
      placeholder={t('chatInstructionsPlaceholder')} onChange={e => setText(e.target.value)} />
    <div className="guide-meta">
      <span className={text.length >= INSTRUCTIONS_MAX ? 'full' : ''}>
        {t('chatInstructionsCount', { count: text.length.toLocaleString(), max: INSTRUCTIONS_MAX.toLocaleString() })}
      </span>
      {text && <button type="button" className="guide-clear" onClick={() => setText('')}>{t('chatInstructionsClear')}</button>}
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="dialog-actions">
      <button type="button" className="button secondary" onClick={onClose}>{t('cancel')}</button>
      <button type="button" className="button primary" disabled={saving || text.trim() === initial.trim()} onClick={() => void save()}>
        {saving && <Loader2 size={14} className="spin" />} {t('save')}
      </button>
    </div>
  </Modal>
}

function LibraryChat({ settings, documents, onOpenSource }: {
  settings?: Settings
  documents: ScopeDoc[]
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
  const [scope, setScope] = useState<Scope>({ kind: 'all' })
  const bundlesQuery = useQuery({ queryKey: ['chat-bundles'], queryFn: () => api<ChatBundle[]>('/library/bundles'), staleTime: 30_000 })
  const bundles = bundlesQuery.data ?? []
  const [attachments, setAttachments] = useState<ChatAttachment[]>([])
  const [pending, setPending] = useState<PendingAttachment[]>([])
  const [dragging, setDragging] = useState(false)
  const [sharing, setSharing] = useState<ChatMessage | null>(null)
  // The conversation attachments go to; a ref, so files dropped together all reach the one the first opened.
  const attachThread = useRef<string | null>(null)
  const attachEpoch = useRef(0)
  const [input, setInput] = useState('')
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [streaming, setStreaming] = useState(false)
  const [loadingThread, setLoadingThread] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const messagesRef = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const lastTop = useRef(0)
  const [deleting, setDeleting] = useState<ChatThreadSummary | null>(null)
  const [deleteError, setDeleteError] = useState('')
  const [undoing, setUndoing] = useState(false)
  const [undoError, setUndoError] = useState('')
  const [makeOpen, setMakeOpen] = useState(false)
  const [editingGuide, setEditingGuide] = useState(false)
  const instructions = settings?.chat_instructions ?? ''
  const lastQuestion = messages.filter(m => m.role === 'user').at(-1)

  const activeProfile = availableModels.some(m => m.id === profile)
    ? profile
    : (availableModels.some(m => m.id === settings?.synthesis_profile)
      ? (settings?.synthesis_profile ?? '')
      : (availableModels[0]?.id ?? ''))

  useEffect(() => {
    const box = messagesRef.current
    if (box && follow.current) box.scrollTop = box.scrollHeight
  }, [messages])

  // Follow the answer until the reader scrolls up; resume once they return to the bottom.
  function trackScroll() {
    const box = messagesRef.current
    if (!box) return
    const gap = box.scrollHeight - box.clientHeight - box.scrollTop
    if (box.scrollTop < lastTop.current) follow.current = gap < 4
    else if (gap < 40) follow.current = true
    lastTop.current = box.scrollTop
  }

  async function selectThread(id: string) {
    if (streaming || id === threadId) return
    attachEpoch.current += 1
    setLoadingThread(true)
    try {
      const detail = await api<ChatThreadDetail>('/library/chats/' + id)
      follow.current = true
      attachThread.current = detail.id
      setThreadId(detail.id)
      setMessages(detail.messages.map(m => ({ ...m, saved: true })))
      if (availableModels.some(m => m.id === detail.profile)) setProfile(detail.profile)
      if (detail.effort === 'low' || detail.effort === 'medium' || detail.effort === 'high') setEffort(detail.effort)
      setScope(parseScope(detail.scope, documents))
      setAttachments(detail.attachments ?? [])
      setPending([])
    } finally {
      setLoadingThread(false)
    }
  }

  function startNewChat() {
    if (streaming) return
    attachEpoch.current += 1
    attachThread.current = null
    setThreadId(null)
    setMessages([])
    setAttachments([])
    setPending([])
  }

  useEffect(() => { attachThread.current = threadId }, [threadId])

  /** Keep an attachment; one made without a conversation opened it, named after the file until the first question. */
  function attached({ thread, ...added }: AttachResult) {
    if (thread) {
      attachThread.current = thread.id
      setThreadId(thread.id)
      void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
    }
    setAttachments(prev => [...prev, added])
  }

  // The OCR model for pictures: Korean with English, or the many-language one.
  const attachOptions = () => ({ profile: activeProfile, effort, scope: scopeText(scope), ocr: lang === 'ko' ? 'ko' : 'multi' })

  async function attachFiles(files: File[]) {
    const epoch = attachEpoch.current
    const ids = files.map(() => crypto.randomUUID())
    setPending(prev => [...prev, ...files.map((file, i) => ({ id: ids[i], name: file.name }))])
    for (const [i, file] of files.entries()) {
      if (attachEpoch.current !== epoch) return
      if (file.size > ATTACH_MAX_MB * 1024 * 1024) {
        // Refused before sending: a server that stops reading mid-upload looks like a broken connection.
        setPending(prev => prev.map(p => p.id === ids[i] ? { ...p, error: t('attachTooBig', { max: ATTACH_MAX_MB }) } : p))
        continue
      }
      try {
        const result = await uploadAttachment(attachThread.current ?? 'new', file, attachOptions())
        if (attachEpoch.current !== epoch) return
        attached(result)
        setPending(prev => prev.filter(p => p.id !== ids[i]))
      } catch (err) {
        if (attachEpoch.current !== epoch) return
        setPending(prev => prev.map(p => p.id === ids[i] ? { ...p, error: String((err as Error).message ?? err) } : p))
      }
    }
  }

  async function attachLink(url: string) {
    const epoch = attachEpoch.current
    const result = await api<AttachResult>('/library/chats/' + (attachThread.current ?? 'new') + '/link', { url, ...attachOptions() })
    if (attachEpoch.current !== epoch) return
    attached(result)
  }

  async function removeAttachment(num: number) {
    if (!threadId) return
    try {
      await api('/library/chats/' + threadId + '/attachments/' + num + '/delete', {})
      setAttachments(prev => prev.filter(a => a.num !== num))
    } catch (err) {
      setPending(prev => [...prev, { id: crypto.randomUUID(), name: attachments.find(a => a.num === num)?.name ?? '', error: String((err as Error).message ?? err) }])
    }
  }

  async function deleteThread(id: string) {
    if (streaming) return
    setDeleteError('')
    try {
      await api('/library/chats/' + id + '/delete', {})
    } catch (err) {
      setDeleteError(String(err))
      return
    }
    setDeleting(null)
    if (threadId === id) {
      attachEpoch.current += 1
      attachThread.current = null
      setThreadId(null)
      setMessages([])
      setAttachments([])
      setPending([])
    }
    void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
  }

  /** Take back the last question with its answer, and put its text back in the input box. */
  async function undoQuestion() {
    if (!lastQuestion) return
    setUndoError('')
    abortRef.current?.abort()
    try {
      if (lastQuestion.saved && threadId) {
        const left = await api<{ thread_exists: boolean }>('/library/chats/' + threadId + '/undo', { message_id: lastQuestion.id })
        if (!left.thread_exists) {
          setThreadId(null)
          setAttachments([])
        }
      }
    } catch (err) {
      setUndoError(String(err))
      setUndoing(true)
      return
    }
    setUndoing(false)
    setMessages(prev => prev.slice(0, prev.findIndex(m => m.id === lastQuestion.id)))
    setInput(current => current.trim() ? current : lastQuestion.content)
    void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
  }

  /** Send the typed question, or a make-menu item under its own name. */
  async function send(event?: FormEvent, task?: MakeTask) {
    event?.preventDefault()
    const made = task && MAKE_GROUPS.flatMap(([, items]) => items).find(([id]) => id === task)
    const query = made ? t(made[1]) : input.trim()
    if (!query || streaming || !activeProfile || scopeEmpty) return
    const userMsg: ChatMessage = { id: crypto.randomUUID(), role: 'user', content: query }
    const assistantId = crypto.randomUUID()
    const history = messages
      .filter(m => !m.error && m.content.trim())
      .map(m => ({ role: m.role, content: m.content }))
    follow.current = true
    setMessages(prev => [...prev, userMsg, { id: assistantId, role: 'assistant', content: '', statusStage: 'thinking', startedAt: Date.now(), streaming: true }])
    if (!made) setInput('')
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
          doc_ids: docIds,
          scope: scopeText(scope),
          output_language: lang,
          task,
        },
        ev => {
          if (ev.type === 'thread') {
            setThreadId(ev.thread.id)
            setMessages(prev => prev.map(m => m.id === userMsg.id ? { ...m, id: ev.message_id ?? m.id, saved: true } : m))
            void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
          } else if (ev.type === 'status') {
            setMessages(prev => prev.map(m => m.id === assistantId ? {
              ...m, statusStage: ev.stage, steps: [...new Set([...m.steps ?? [], stepOf(ev.stage)])],
            } : m))
          } else if (ev.type === 'reasoning') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, reasoned: ev.chars } : m))
          } else if (ev.type === 'notice') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, webFailed: true } : m))
          } else if (ev.type === 'replace') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, content: ev.text } : m))
          } else if (ev.type === 'route') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, route: ev.route } : m))
          } else if (ev.type === 'sources') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, sources: ev.sources } : m))
          } else if (ev.type === 'web_sources') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, web_sources: ev.web_sources, webFailed: false } : m))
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

  function routeBadge(full: string | undefined) {
    if (!full) return null
    // Attachments are a pill of their own next to the way the answer was found.
    const files = full.split('+').includes('files')
    const route = full.split('+').filter(part => part !== 'files').join('+')
    const label = route === 'docs+web' ? t('chatRouteDocsWeb')
      : route === 'docs' ? t('chatRouteDocs')
        : route === 'web' ? t('chatRouteWeb')
          : t('chatRouteFast')
    return <>
      {(route || !files) && <span className={'chat-route-pill route-' + (route || 'fast').replace('+', '-')}>{label}</span>}
      {files && <span className="chat-route-pill route-files"><Paperclip size={12} aria-hidden="true" /> {t('chatRouteFiles')}</span>}
    </>
  }

  const groups = new Map<string, typeof availableModels>()
  for (const model of availableModels) {
    const key = model.provider_label ?? model.backend ?? ''
    const arr = groups.get(key) ?? []
    arr.push(model)
    groups.set(key, arr)
  }

  const threads = threadsQuery.data ?? []
  const docIds = scopeDocIds(scope, documents, bundles)
  // A chosen set whose videos are all gone must not quietly become the whole library.
  const scopeEmpty = !!docIds && !docIds.length && (scope.kind !== 'bundle' || bundlesQuery.isSuccess)
  const currentScope = scopeLabel(scope, documents, bundles, t)

  return <div className="chat-layout">
    <aside className="panel chat-sidebar" aria-label={t('chatHistory')}>
      <div className="chat-sidebar-head">
        <strong>{t('chatHistory')}</strong>
        <div className="chat-sidebar-actions">
          <button type="button" className="icon-button primary chat-new-btn" disabled={streaming}
            aria-label={t('chatClear')} title={t('chatClear')} onClick={startNewChat}>
            <Plus size={16} aria-hidden="true" />
          </button>
          <button type="button" className={'icon-button chat-guide-btn' + (instructions ? ' set' : '')}
            aria-label={instructions ? t('chatInstructionsSet') : t('chatInstructions')}
            title={instructions ? t('chatInstructionsSet') : t('chatInstructions')}
            onClick={() => setEditingGuide(true)}>
            <ScrollText size={16} aria-hidden="true" />
          </button>
        </div>
      </div>
      <div className="chat-thread-list">
        {!threads.length ? <p className="chat-thread-empty">{t('chatNoHistory')}</p>
          : threads.map(th => <div key={th.id} className={'chat-thread-item' + (th.id === threadId ? ' active' : '')}>
            <button type="button" className="chat-thread-open" disabled={streaming} onClick={() => void selectThread(th.id)}>
              <span>{th.title}</span>
              <small>{new Date(th.updated * 1000).toLocaleDateString()}</small>
            </button>
            <button type="button" className="icon-button chat-thread-del" aria-label={t('chatDeleteThread')}
              disabled={streaming} onClick={() => { setDeleteError(''); setDeleting(th) }}>
              <Trash2 size={14} />
            </button>
          </div>)}
      </div>
    </aside>

    <div className={'panel chat-shell' + (dragging ? ' dropping' : '')}
      onDragOver={e => { if (!streaming && e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragging(true) } }}
      onDragLeave={e => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false) }}
      onDrop={e => {
        if (!e.dataTransfer.files.length) return
        e.preventDefault()
        setDragging(false)
        if (!streaming) void attachFiles([...e.dataTransfer.files])
      }}>
      <div className="chat-controls">
        <div className="chat-scope-field">
          <span>{t('chatScopeLabel')}</span>
          <ScopePicker scope={scope} onChange={setScope} docs={documents} bundles={bundles} disabled={streaming} />
          {scopeEmpty && <small className="scope-warning" role="alert">{t('scopeNothingLeftHelp')}</small>}
        </div>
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

      <div className="chat-messages" ref={messagesRef} onScroll={trackScroll}>
        {loadingThread ? <div className="chat-empty"><Loader2 size={24} className="spin" /></div>
          : !messages.length ? <div className="chat-empty">
            <Sparkles size={28} />
            <h3>{t('chatEmptyTitle')}</h3>
            <p>{t('chatEmptySubtitle')}</p>
          </div> : messages.map(msg => <div key={msg.id} className={'chat-turn ' + msg.role}><div className={'chat-bubble ' + msg.role}>
            {msg.role === 'user' ? <p>{msg.content}</p> : <CiteContext value={{ sources: msg.sources ?? [], web: msg.web_sources ?? [], files: attachments, open: onOpenSource }}>
              {msg.route && <div className="chat-bubble-meta">{routeBadge(msg.route)}</div>}
              {msg.content ? <>
                <div className="markdown"><RichMarkdown text={msg.content} streaming={!!msg.streaming} /></div>
                {msg.streaming && <ChatWriting startedAt={msg.startedAt} />}
              </>
                : msg.streaming && <ChatLoadingCard stage={msg.statusStage} steps={msg.steps} startedAt={msg.startedAt} reasoned={msg.reasoned} />}
              {msg.webFailed && <p className="chat-notice" role="status"><Globe size={14} aria-hidden="true" /> {t('chatWebFailed')}</p>}
              {msg.error && <p className="error" role="alert">{msg.error}</p>}
              {!!msg.artifacts?.length && <div className="chat-sources">
                <small>{t('chatArtifactsLabel')}</small>
                <div className="chat-artifacts">
                  {msg.artifacts.map(file => <div key={file.name} className="chat-artifact-card">
                    <FileCode2 size={16} />
                    <strong>{file.name}</strong>
                    <div className="chat-artifact-actions">
                      {file.previewable && <a className="button secondary" href={file.url} target="_blank" rel="noreferrer">
                        <ExternalLink size={14} /> {t('chatPreview')}
                      </a>}
                      <a className="button secondary" href={file.url + '?download=1'}>
                        <Download size={14} /> {t('save')}
                      </a>
                    </div>
                  </div>)}
                </div>
              </div>}
              {!!msg.sources?.length && <div className="chat-sources">
                <small>{t('chatSourcesLabel')}</small>
                <div className="chat-source-chips">
                  {msg.sources.slice(0, 6).map(src => <SourcePeek key={src.index + ':' + src.doc_id + ':' + src.section_id}
                    target={{ web: false, source: src }} className="source-button">
                    [{src.index}] {src.doc_title} · {src.time_label}
                  </SourcePeek>)}
                </div>
              </div>}
              {!!msg.web_sources?.length && <div className="chat-sources">
                <small>{t('chatWebSourcesLabel')}</small>
                <div className="chat-source-chips">
                  {msg.web_sources.map(ws => <SourcePeek key={ws.index + ':' + ws.url}
                    target={{ web: true, source: ws }} className="source-button web-chip">
                    <Globe size={13} /> [W{ws.index}] {ws.title} ({ws.domain})
                  </SourcePeek>)}
                </div>
              </div>}
            </CiteContext>}
          </div>
            {!msg.streaming && <div className="chat-actions">
              {msg.content && <CopyButton text={() => msg.role === 'user' ? msg.content : answerText(msg, t('chatSourcesLabel'), t, attachments)} />}
              {msg.role === 'assistant' && msg.content && !msg.error && <button type="button" onClick={() => setSharing(msg)}>
                <Share2 size={14} aria-hidden="true" /> {t('shareButton')}
              </button>}
              {msg === lastQuestion && (msg.saved || !streaming) && <button type="button" onClick={() => {
                setUndoError('')
                // Ask first only when a finished answer would be lost.
                if (!streaming && messages.at(-1)?.content && messages.at(-1) !== msg) setUndoing(true)
                else void undoQuestion()
              }}><Undo2 size={14} aria-hidden="true" /> {t('chatUndo')}</button>}
            </div>}
          </div>)}
      </div>

      {makeOpen && <div id="chat-make-strip" className="chat-make-strip" role="toolbar" aria-label={t('chatMake')}
        onKeyDown={e => { if (e.key === 'Escape') setMakeOpen(false) }}>
        {MAKE_GROUPS.map(([group, items]) => <div key={group} className="chat-make-group">
          <span>{t(group)}</span>
          {items.map(([task, label, Icon]) => <button key={task} type="button"
            disabled={streaming || !activeProfile || scopeEmpty || (task.startsWith('audio') && settings?.audio_available === false)}
            title={task.startsWith('audio') && settings?.audio_available === false ? t('audioUnavailable') : undefined}
            onClick={() => { setMakeOpen(false); void send(undefined, task) }}>
            <Icon size={15} aria-hidden="true" /> {t(label)}
          </button>)}
        </div>)}
        <small className="chat-make-scope">{t('chatMakeScope', { target: currentScope })}
          {attachments.length > 0 && <> · {t('chatMakeWithFiles', { count: attachments.length })}</>}</small>
      </div>}
      <AttachList items={attachments} pending={pending} disabled={streaming} onRemove={num => void removeAttachment(num)}
        onDismiss={id => setPending(prev => prev.filter(p => p.id !== id))} />
      <form className="chat-input-bar" onSubmit={e => void send(e)}>
        <button type="button" className={'chat-make-btn' + (makeOpen ? ' on' : '')} aria-expanded={makeOpen}
          aria-controls="chat-make-strip" disabled={!availableModels.length} onClick={() => setMakeOpen(!makeOpen)}>
          <WandSparkles size={17} aria-hidden="true" /><span>{t('chatMake')}</span>
        </button>
        <AttachButton disabled={streaming} onFiles={files => void attachFiles(files)} onLink={attachLink} />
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
          ? <button type="button" className="button secondary danger" onClick={stop}><Square size={15} /> {t('chatStop')}</button>
          : <button type="submit" className="button primary" disabled={!input.trim() || !activeProfile || scopeEmpty}><Send size={15} /> {t('chatSend')}</button>}
      </form>
    </div>
    {undoing && lastQuestion && <Modal title={t('chatUndo')} onClose={() => setUndoing(false)}>
      <p><strong className="chat-undo-question">{lastQuestion.content}</strong></p>
      <p>{t('chatUndoConfirm')}</p>
      {undoError && <p className="error" role="alert">{undoError}</p>}
      <div className="dialog-actions">
        <button type="button" className="button secondary" onClick={() => setUndoing(false)}>{t('close')}</button>
        <button type="button" className="button danger-fill" onClick={() => void undoQuestion()}>{t('chatUndo')}</button>
      </div>
    </Modal>}
    {sharing && <ShareDialog title={messages[messages.indexOf(sharing) - 1]?.content ?? ''}
      markdown={answerText(sharing, t('chatSourcesLabel'), t, attachments)} raw={sharing.content} onClose={() => setSharing(null)} />}
    {editingGuide && <InstructionsDialog initial={instructions} onClose={() => setEditingGuide(false)} />}
    {deleting && <Modal title={t('chatDeleteThread')} onClose={() => setDeleting(null)}>
      <p><strong>{deleting.title}</strong></p>
      <p>{t('chatDeleteConfirm')}</p>
      {deleteError && <p className="error" role="alert">{deleteError}</p>}
      <div className="dialog-actions">
        <button type="button" className="button secondary" onClick={() => setDeleting(null)}>{t('cancel')}</button>
        <button type="button" className="button danger-fill" onClick={() => void deleteThread(deleting.id)}>{t('chatDeleteThread')}</button>
      </div>
    </Modal>}
  </div>
}

/** Scroll to a newly opened document once it has content. */
function useReveal(id: string, ready: boolean, revealed: RefObject<string | null>) {
  const page = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!ready || revealed.current === id) return
    revealed.current = id
    page.current?.scrollIntoView()
  }, [id, ready, revealed])
  return page
}

function VisualViewer({ id, name, revealed }: { id: string; name: string; revealed: RefObject<string | null> }) {
  const { t } = useLang()
  const page = useReveal(id, true, revealed)
  const src = '/api/jobs/' + id + '/visual/visual.html'
  return <main ref={page} className="page reader-page">
    <div className="reader-top">
      <div><a href="#" className="back-link"><ArrowLeft size={15} className="rtl:rotate-180" /> {t('jobQueue')}</a><h1>{name}</h1></div>
      <div className="reader-actions">
        <a className="button secondary" href={src} target="_blank" rel="noreferrer"><ExternalLink size={17} /> {t('openInNewTab')}</a>
        <a className="button secondary" href={src + '?download=1'}><Download size={17} /> {t('downloadHtml')}</a>
      </div>
    </div>
    <iframe className="visual-frame" title={name} src={src} />
  </main>
}

function Reader({ id, revealed }: { id: string; revealed: RefObject<string | null> }) {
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
  const page = useReveal(id, response.isSuccess, revealed)
  const [visit, setVisit] = useState(0)
  useEffect(() => {
    function sync() {
      const target = new URLSearchParams(location.hash.slice(1))
      if (target.get('document') !== id) return
      setSectionId(target.get('section'))
      setVisit(count => count + 1)
      setSources(undefined)
      setImage(undefined)
      setGraphs(false)
    }
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [id])
  useEffect(() => { if (visit) article.current?.scrollIntoView() }, [visit])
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
  return <main ref={page} className="page reader-page">
    <div className="reader-top">
      <div><a href="#" className="back-link"><ArrowLeft size={15} className="rtl:rotate-180" /> {t('jobQueue')}</a><h1>{response.data.name}</h1></div>
      <div className="reader-actions">
        <button type="button" className="button secondary toc-toggle" aria-expanded={nav} onClick={() => setNav(!nav)}><List size={17} /> {t('contents')}</button>
        <a className="button secondary" href={'/api' + base + '/bundle.zip'}><Download size={17} /> {t('downloadBundle')}</a>
        {response.data.review && <a className="button secondary" href={'/api' + base + '/files/review.md'}><FileText size={17} /> {t('reviewNotes')}</a>}
      </div>
    </div>
    <div className="reader-grid">
      <nav aria-label={t('tocAria')} className={'panel toc' + (nav ? ' toc-open' : '')}>
        <h2><BookOpen size={18} /> {t('contents')} <span>{t('sectionsCount', { count: data.sections.length })}</span></h2>
        {data.sections.map(row => <a key={row.id} className={row.id === section?.id ? 'active' : ''}
          aria-current={row.id === section?.id ? 'location' : undefined}
          href={'#document=' + id + '&section=' + row.id} onClick={() => { setNav(false); article.current?.scrollIntoView(); article.current?.focus({ preventScroll: true }) }}>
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
            <button className="button secondary" type="button" onClick={() => setGraphs(!graphs)} aria-expanded={graphs}>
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
