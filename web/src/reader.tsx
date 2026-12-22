import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowDown, ArrowLeft, BookOpen, ChartPie, Check, ChevronDown, ChevronRight, ClipboardList, Clock3, Copy, Download, ExternalLink, FileCode2, FileText, FolderInput, FolderOpen, FolderPlus, Globe, GraduationCap, Headphones, Image as ImageIcon, ImageDown, Inbox, Info, Layers, LayoutTemplate, Lightbulb, List, ListChecks, Loader2, Maximize2, MessageCircleQuestion, MessageSquare, MessageSquareDashed, Mic, Network, NotebookPen, PanelLeft, Paperclip, Pencil, Plus, Presentation, Quote, Radio, RotateCcw, Save, Search, Send, Settings as SettingsIcon, Settings2, Share2, Sparkles, Square, Trash2, Undo2, Users, WandSparkles, X, type LucideIcon } from 'lucide-react'
import { Children, cloneElement, createContext, isValidElement, type CSSProperties, type DragEvent, type FormEvent, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject, useContext, useEffect, useId, useMemo, useRef, useState } from 'react'
import ReactMarkdown, { type Components, type Options } from 'react-markdown'
import remarkCjkFriendly from 'remark-cjk-friendly'
import remarkGfm from 'remark-gfm'
import { api, clock, streamLibraryChat, uploadAttachment, type AttachResult, type ChatArtifact, type ChatAttachment, type ChatBundle, type ChatFolder, type ChatMetrics, type ChatSource, type ChatThreadDetail, type ChatThreadSummary, type ChatWebSource, type DocFolder, type LibrarySearchResponse, type LocalModelsResponse, type Settings } from './api'
import { AttachButton, AttachList, type PendingAttachment } from './attach'
import { FolderDialog, FolderDot } from './chatFolder'
import { buildMentionCandidates, findActiveMention, insertMentionToken, type ActiveMention, type MentionCandidate } from './chatMentions'
import { ChatViewerPanel, type ChatViewerTarget } from './chatViewer'
import { DocFolderDialog } from './docFolder'
import { FigureGuard } from './guard'
import { HtmlPreview, isStaticHtml } from './htmlPreview'
import { MindMapBlock } from './mindmap'
import { ModelPicker } from './modelPicker'
import { ScopePicker, docKey, parseScope, scopeDocIds, scopeLabel, scopeText, type Scope, type ScopeDoc } from './scope'
import { ShareDialog } from './share'
import { ChatChart, KpiCards, StepsFlow, visualsAsText } from './charts'
import { CiteContext, CiteMark, SourcePeek, rehypeCitations } from './cite'
import { FlashcardDeck, QuizBlock, SlideDeck, studyAsText } from './study'
import { InfographicBlock } from './infographic'
import { AudioOverview } from './audio'
import { ChatSettingsDialog } from './chatSettings'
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

function CodeBlockPre({ children }: { children?: ReactNode }) {
  const { t } = useLang()
  const streaming = useContext(Streaming)
  const preRef = useRef<HTMLPreElement>(null)
  const [copied, setCopied] = useState(false)
  const cls = isValidElement<{ className?: string; children?: ReactNode }>(children) ? children.props.className || '' : ''
  const lang = /language-([^\s]+)/.exec(cls)?.[1] ?? ''
  const raw = isValidElement<{ children?: ReactNode }>(children) ? extractPlainText(children.props.children).replace(/\n$/, '') : ''

  useEffect(() => {
    if (!copied) return
    const id = window.setTimeout(() => setCopied(false), 1800)
    return () => window.clearTimeout(id)
  }, [copied])

  if (/^(mermaid|chart|kpi|steps|svg|mindmap|flashcards|quiz|slides|infographic|podcast)$/.test(lang) || lang.startsWith('artifact:')) {
    return <>{children}</>
  }
  if (lang === 'html' && !streaming && isStaticHtml(raw)) {
    return <>{children}</>
  }
  return <div className="md-code-box">
    <div className="md-code-head">
      <span>{lang || t('codeLabel')}</span>
      <button type="button" onClick={() => void navigator.clipboard.writeText(preRef.current?.textContent ?? raw).then(() => setCopied(true))}>
        {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
        <span>{copied ? t('chatCopied') : t('chatCopy')}</span>
      </button>
    </div>
    <pre ref={preRef}>{children}</pre>
  </div>
}

function RichCode({ className, children }: { className?: string; children?: ReactNode }) {
  const streaming = useContext(Streaming)
  const kind = /language-([^\s]+)/.exec(className || '')?.[1] ?? ''
  const raw = extractPlainText(children).replace(/\n$/, '')
  const fallback = <pre><code>{raw}</code></pre>
  if (kind === 'kpi') return <FigureGuard source={raw} fallback={fallback}><KpiCards code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'steps') return <FigureGuard source={raw} fallback={fallback}><StepsFlow code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'chart') return <FigureGuard source={raw} fallback={fallback}><ChatChart code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'mermaid') return <FigureGuard source={raw} fallback={fallback}><MermaidBlock code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'mindmap') return <FigureGuard source={raw} fallback={fallback}><MindMapBlock code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'svg') return <FigureGuard source={raw} fallback={fallback}><SvgBlock code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'flashcards') return <FigureGuard source={raw} fallback={fallback}><FlashcardDeck code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'quiz') return <FigureGuard source={raw} fallback={fallback}><QuizBlock code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'slides') return <FigureGuard source={raw} fallback={fallback}><SlideDeck code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'infographic') return <FigureGuard source={raw} fallback={fallback}><InfographicBlock code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'podcast') return <FigureGuard source={raw} fallback={fallback}><AudioOverview code={raw} streaming={streaming} /></FigureGuard>
  if (kind === 'html' && !streaming && isStaticHtml(raw)) {
    return <FigureGuard source={raw} fallback={fallback}><HtmlPreview html={raw} title="infographic.html" /></FigureGuard>
  }
  if (kind.startsWith('artifact:')) {
    const fname = kind.slice('artifact:'.length)
    if (!streaming && /\.html?$/i.test(fname) && isStaticHtml(raw)) {
      return <FigureGuard source={raw} fallback={fallback}><HtmlPreview html={raw} title={fname} /></FigureGuard>
    }
    return <div className="artifact-code-note"><FileCode2 size={14} /> <code>{fname}</code></div>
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
  pre: ({ children }) => <CodeBlockPre>{children}</CodeBlockPre>,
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
  return codeExtras ??= { remark: [], rehype: [[highlight.default, { plainText: ['svg', 'chart', 'kpi', 'steps', 'mermaid', 'mindmap', 'flashcards', 'quiz', 'slides', 'infographic', 'podcast'] }]] }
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

export default function Documents({ id, mode, settings, onConnectAi }: {
  id: string | null; mode: 'browse' | 'chat'; settings?: Settings; onConnectAi: () => void
}) {
  const { t } = useLang()
  const queryClient = useQueryClient()
  const list = useQuery({ queryKey: ['jobs'], queryFn: () => api<{ id: string; name: string; state: string; output_mode?: string }[]>('/jobs'), refetchInterval: 3000 })
  const docFoldersQuery = useQuery({ queryKey: ['doc-folders'], queryFn: () => api<DocFolder[]>('/library/doc-folders'), staleTime: 30_000 })
  const docFolders = docFoldersQuery.data ?? []
  const [chatOpened, setChatOpened] = useState(mode === 'chat')
  const [pendingChatScope, setPendingChatScope] = useState<Scope | null>(null)
  useEffect(() => { if (mode === 'chat') setChatOpened(true) }, [mode])
  // The document already scrolled to: switching tabs must not scroll to it again.
  const revealed = useRef<string | null>(null)
  useEffect(() => { if (!id) revealed.current = null }, [id])
  const [expanded, setExpanded] = useState(true)
  const [openingDir, setOpeningDir] = useState(false)
  const [filter, setFilter] = useState<'all' | 'document' | 'visual'>('all')
  const [folderFilter, setFolderFilter] = useState<string>('all')
  const [folderQuery, setFolderQuery] = useState('')
  const [docSidebarFolded, setDocSidebarFolded] = useState(() => {
    try { return localStorage.getItem('vrd:doc-sidebar-folded') === '1' } catch { return false }
  })
  const [folderModal, setFolderModal] = useState<{ open: boolean; folderId?: string | null; createNew?: boolean; members?: string[] }>({ open: false })
  const [assignDocId, setAssignDocId] = useState<string | null>(null)
  const [dragDocKey, setDragDocKey] = useState<string | null>(null)
  const [dragOverTarget, setDragOverTarget] = useState<string | null>(null)
  const [page, setPage] = useState(0)
  const [searchText, setSearchText] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')

  useEffect(() => {
    const handle = window.setTimeout(() => setDebouncedQuery(searchText.trim()), 250)
    return () => window.clearTimeout(handle)
  }, [searchText])

  useEffect(() => {
    if (!assignDocId) return
    const close = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (!target?.closest('.doc-card-move-wrap')) setAssignDocId(null)
    }
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setAssignDocId(null) }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', onKey)
    }
  }, [assignDocId])

  const searchRes = useQuery({
    queryKey: ['library-search', debouncedQuery],
    queryFn: () => api<LibrarySearchResponse>('/library/search?q=' + encodeURIComponent(debouncedQuery)),
    staleTime: 10000,
  })
  const searchDocs = searchRes.data?.documents ?? []
  const docById = useMemo(() => new Map(searchDocs.map(d => [d.doc_id, d])), [searchDocs])
  const jobKey = (jobId: string) => {
    const meta = docById.get(jobId)
    return meta ? docKey(meta) : jobId
  }

  const allComplete = (list.data ?? []).filter(job => job.output_mode !== 'subtitle' && ['saved', 'existing', 'cleaning', 'cleanup_failed'].includes(job.state))
  const complete = filter === 'all'
    ? allComplete
    : allComplete.filter(job => (job.output_mode === 'visual' ? 'visual' : 'document') === filter)

  const docFolderByMember = useMemo(() => {
    const map = new Map<string, DocFolder>()
    for (const f of docFolders) {
      for (const m of f.members) map.set(m, f)
    }
    return map
  }, [docFolders])

  const activeDocFolder = docFolders.find(f => f.id === folderFilter) ?? null
  const effectiveFolder = folderFilter === 'all' || folderFilter === 'unfiled' || activeDocFolder ? folderFilter : 'all'
  const unfiledCount = complete.filter(j => !docFolderByMember.has(jobKey(j.id))).length
  const folderMemberSets = useMemo(() => new Map(docFolders.map(f => [f.id, new Set(f.members)])), [docFolders])
  const visibleComplete = effectiveFolder === 'all'
    ? complete
    : effectiveFolder === 'unfiled'
      ? complete.filter(j => !docFolderByMember.has(jobKey(j.id)))
      : complete.filter(j => folderMemberSets.get(effectiveFolder)?.has(jobKey(j.id)))

  const selectedJob = allComplete.find(job => job.id === id)
  const pageCount = Math.max(1, Math.ceil(visibleComplete.length / PAGE_SIZE))
  const visiblePage = Math.min(page, pageCount - 1)

  async function moveDocToFolder(key: string, targetFolderId: string | null) {
    try {
      const updated = await api<DocFolder[]>('/library/doc-folders/move', { member: key, folder_id: targetFolderId ?? '' })
      queryClient.setQueryData<DocFolder[]>(['doc-folders'], updated)
    } catch { /* ignore */ }
  }

  async function handleDropOnTarget(target: string, e: DragEvent) {
    e.preventDefault()
    const key = dragDocKey || e.dataTransfer.getData('text/plain')
    setDragOverTarget(null)
    setDragDocKey(null)
    if (!key) return
    await moveDocToFolder(key, target === 'unfiled' ? null : target)
  }

  function toggleDocSidebar() {
    setDocSidebarFolded(v => {
      const next = !v
      try { localStorage.setItem('vrd:doc-sidebar-folded', next ? '1' : '0') } catch { /* ignore */ }
      return next
    })
  }

  const trimmedFolderQuery = folderQuery.trim().toLocaleLowerCase()
  const shownDocFolders = trimmedFolderQuery
    ? docFolders.filter(f => f.name.toLocaleLowerCase().includes(trimmedFolderQuery))
    : docFolders

  function openChatWithFolder(folder: DocFolder) {
    const present = new Set(searchDocs.map(docKey))
    const keys = folder.members.filter(m => present.has(m))
    if (!keys.length) return
    setPendingChatScope({ kind: 'docs', keys })
    setChatOpened(true)
    location.hash = '#chat'
  }

  function openSource(docId: string, sectionId?: string) {
    revealed.current = null
    location.hash = '#document=' + docId + (sectionId ? '&section=' + sectionId : '')
  }

  return <>
    <section
      className={'page document-library' + (mode === 'chat' ? ' chat-mode' : '')}
      aria-labelledby={mode === 'browse' ? 'library-title' : undefined}
      aria-label={mode === 'chat' ? t('navAiChat') : undefined}
    >
      {chatOpened && <div hidden={mode !== 'chat'}><LibraryChat
        settings={settings}
        documents={searchDocs}
        pendingScope={pendingChatScope}
        onConsumePendingScope={() => setPendingChatScope(null)}
        onOpenSource={openSource}
        onConnectAi={onConnectAi}
      /></div>}
      {mode === 'browse' && <div className="panel">
        <div className="panel-title jobs-title">
          {docSidebarFolded && expanded && <button type="button" className="icon-button doc-sidebar-unfold"
            aria-label={t('chatToggleSidebar')} title={t('chatToggleSidebar')} onClick={toggleDocSidebar}>
            <PanelLeft size={16} aria-hidden="true" />
          </button>}
          <div className="section-icon"><BookOpen size={20} /></div>
          <h2 id="library-title">{t('completedDocs')}</h2>
          <span className="count">{t('docsCount', { count: visibleComplete.length })}</span>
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
        <div id="document-list" hidden={!expanded} className={'doc-browser-grid' + (docSidebarFolded ? ' folded' : '')}>
          {!docSidebarFolded && <aside className="doc-folder-sidebar" aria-label={t('docFolderTitle')}>
            <div className="doc-folder-sidebar-head">
              <strong>{t('folderHeading')}</strong>
              <div className="doc-folder-sidebar-actions">
                <button type="button" className="icon-button doc-sb-act" aria-label={t('docFolderNew')} title={t('docFolderNew')}
                  onClick={() => setFolderModal({ open: true, createNew: true })}>
                  <FolderPlus size={14} aria-hidden="true" />
                </button>
                {docFolders.length > 0 && <button type="button" className="icon-button doc-sb-act" aria-label={t('docFolderManage')} title={t('docFolderManage')}
                  onClick={() => setFolderModal({ open: true, folderId: activeDocFolder?.id ?? docFolders[0]?.id })}>
                  <Settings2 size={14} aria-hidden="true" />
                </button>}
                <button type="button" className="icon-button doc-sb-act" aria-label={t('chatToggleSidebar')} title={t('chatToggleSidebar')}
                  onClick={toggleDocSidebar}>
                  <PanelLeft size={14} aria-hidden="true" />
                </button>
              </div>
            </div>
            {docFolders.length >= 6 && <label className="doc-folder-search">
              <Search size={13} aria-hidden="true" />
              <input type="search" value={folderQuery} placeholder={t('docFolderSearch')}
                aria-label={t('docFolderSearch')} autoComplete="off"
                onChange={e => setFolderQuery(e.target.value)} />
            </label>}
            <div className="doc-folder-nav">
              <button type="button" className={'doc-folder-row-btn' + (effectiveFolder === 'all' ? ' on' : '')}
                aria-pressed={effectiveFolder === 'all'}
                onClick={() => { setFolderFilter('all'); setPage(0); setSearchText('') }}>
                <BookOpen size={14} aria-hidden="true" />
                <span className="doc-folder-name">{t('docFolderAll')}</span>
                <small>{complete.length}</small>
              </button>
              <button type="button"
                className={'doc-folder-row-btn' + (effectiveFolder === 'unfiled' ? ' on' : '') + (dragOverTarget === 'unfiled' ? ' drop-into' : '')}
                aria-pressed={effectiveFolder === 'unfiled'}
                onClick={() => { setFolderFilter('unfiled'); setPage(0); setSearchText('') }}
                onDragOver={e => { if (dragDocKey) { e.preventDefault(); setDragOverTarget('unfiled') } }}
                onDragLeave={() => setDragOverTarget(prev => prev === 'unfiled' ? null : prev)}
                onDrop={e => void handleDropOnTarget('unfiled', e)}>
                <Inbox size={14} aria-hidden="true" />
                <span className="doc-folder-name">{t('docFolderUnfiled')}</span>
                <small>{unfiledCount}</small>
              </button>
              <div className="doc-folder-divider" role="separator" />
              <div className="doc-folder-scroll">
                {!docFolders.length ? <p className="doc-folder-hint">{t('docFolderHint')}</p>
                  : !shownDocFolders.length ? <p className="doc-folder-hint">{t('scopeNoMatch')}</p>
                    : shownDocFolders.map(folder => {
                      const memberSet = folderMemberSets.get(folder.id)
                      const count = memberSet ? complete.filter(j => memberSet.has(jobKey(j.id))).length : 0
                      const isOn = effectiveFolder === folder.id
                      return <div key={folder.id}
                        className={'doc-folder-item' + (isOn ? ' on' : '') + (dragOverTarget === folder.id ? ' drop-into' : '')}
                        onDragOver={e => { if (dragDocKey) { e.preventDefault(); setDragOverTarget(folder.id) } }}
                        onDragLeave={() => setDragOverTarget(prev => prev === folder.id ? null : prev)}
                        onDrop={e => void handleDropOnTarget(folder.id, e)}>
                        <button type="button" className="doc-folder-item-open" aria-pressed={isOn} title={folder.name}
                          onClick={() => { setFolderFilter(folder.id); setPage(0); setSearchText('') }}>
                          <FolderDot color={folder.color ?? 0} size={14} />
                          <span className="doc-folder-name">{folder.name}</span>
                          <small>{count}</small>
                        </button>
                        <button type="button" className="icon-button doc-folder-item-edit" aria-label={t('docFolderEdit')} title={t('docFolderEdit')}
                          onClick={() => setFolderModal({ open: true, folderId: folder.id })}>
                          <Pencil size={12} aria-hidden="true" />
                        </button>
                      </div>
                    })}
              </div>
            </div>
          </aside>}
          <div className="doc-browser-main">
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
                      <span
                        className={'mode-pill ' + (hit.doc_kind === 'visual' ? 'mode-visual' : 'mode-document')}
                        title={hit.doc_kind === 'visual' ? t('tagModeVisual') : t('tagModeDocument')}
                      >
                        {hit.doc_kind === 'visual' ? <ImageIcon size={12} aria-hidden="true" /> : <FileText size={12} aria-hidden="true" />}
                        <span>{hit.doc_kind === 'visual' ? t('chatScopeVisual') : t('chatScopeDoc')}</span>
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
              {activeDocFolder && <div className="doc-active-folder-bar">
                <div className="doc-active-folder-title">
                  <FolderDot color={activeDocFolder.color ?? 0} size={15} />
                  <strong>{activeDocFolder.name}</strong>
                  <small>{t('docsCount', { count: visibleComplete.length })}</small>
                </div>
                <div className="doc-folder-actions">
                  {activeDocFolder.members.length > 0 && <button type="button" className="doc-folder-act-btn accent"
                    onClick={() => openChatWithFolder(activeDocFolder)}>
                    <Sparkles size={13} aria-hidden="true" /><span>{t('docFolderChatWith')}</span>
                  </button>}
                  <button type="button" className="doc-folder-act-btn"
                    onClick={() => setFolderModal({ open: true, folderId: activeDocFolder.id })}>
                    <Pencil size={13} aria-hidden="true" /><span>{t('docFolderEdit')}</span>
                  </button>
                </div>
              </div>}
              {list.isError && <p className="alert error" role="alert">{String(list.error)}</p>}
              {visibleComplete.length ? <ul className="document-choices">
                {visibleComplete.slice(visiblePage * PAGE_SIZE, (visiblePage + 1) * PAGE_SIZE).map(job => {
                  const isVisual = job.output_mode === 'visual'
                  const key = jobKey(job.id)
                  const assignedFolder = docFolderByMember.get(key)
                  const menuOpen = assignDocId === job.id
                  return <li key={job.id}
                    className={'doc-card-item' + (dragDocKey === key ? ' dragging' : '') + (menuOpen ? ' menu-open' : '')}
                    draggable
                    onDragStart={e => {
                      setDragDocKey(key)
                      e.dataTransfer.effectAllowed = 'move'
                      e.dataTransfer.setData('text/plain', key)
                    }}
                    onDragEnd={() => { setDragDocKey(null); setDragOverTarget(null) }}>
                    <a href={'#document=' + job.id} aria-current={job.id === id ? 'page' : undefined}
                      onClick={event => revealIfOpen(event.currentTarget.hash)}>
                      <span
                        className={'mode-pill ' + (isVisual ? 'mode-visual' : 'mode-document')}
                        title={isVisual ? t('tagModeVisual') : t('tagModeDocument')}
                      >
                        {isVisual ? <ImageIcon size={12} aria-hidden="true" /> : <FileText size={12} aria-hidden="true" />}
                        <span>{isVisual ? t('chatScopeVisual') : t('chatScopeDoc')}</span>
                      </span>
                      <span className="doc-card-title">{job.name}</span>
                      {effectiveFolder === 'all' && assignedFolder && <span className="doc-card-badges">
                        <span className="doc-card-badge" title={assignedFolder.name}>
                          <FolderDot color={assignedFolder.color ?? 0} size={11} />
                          <span>{assignedFolder.name}</span>
                        </span>
                      </span>}
                    </a>
                    <div className="doc-card-move-wrap">
                      <button type="button" className={'icon-button doc-card-move-btn' + (menuOpen ? ' on' : '')}
                        aria-label={t('docFolderAssign')} title={t('docFolderAssign')} aria-expanded={menuOpen}
                        onClick={e => { e.stopPropagation(); setAssignDocId(prev => prev === job.id ? null : job.id) }}>
                        <FolderInput size={14} aria-hidden="true" />
                      </button>
                      {menuOpen && <div className="doc-move-pop" role="menu">
                        {docFolders.map(f => {
                          const inIt = assignedFolder?.id === f.id
                          return <button key={f.id} type="button" role="menuitemradio" aria-checked={inIt}
                            className={inIt ? 'active' : ''}
                            onClick={() => { setAssignDocId(null); void moveDocToFolder(key, inIt ? null : f.id) }}>
                            <FolderDot color={f.color ?? 0} size={13} />
                            <span>{f.name}</span>
                            {inIt && <Check size={12} aria-hidden="true" />}
                          </button>
                        })}
                        {assignedFolder && <button type="button" role="menuitem" className="remove"
                          onClick={() => { setAssignDocId(null); void moveDocToFolder(key, null) }}>
                          <X size={13} aria-hidden="true" /><span>{t('docFolderRemoveAll')}</span>
                        </button>}
                        <button type="button" role="menuitem" className="create"
                          onClick={() => { setAssignDocId(null); setFolderModal({ open: true, createNew: true, members: [key] }) }}>
                          <FolderPlus size={13} aria-hidden="true" /><span>{t('docFolderNew')}</span>
                        </button>
                      </div>}
                    </div>
                  </li>
                })}
              </ul> : <p className="empty">
                {list.isPending ? t('searchingDocs') : effectiveFolder !== 'all' ? t('docFolderEmpty') : t('noCompletedDocs')}
              </p>}
              {pageCount > 1 && <nav className="document-pagination" aria-label={t('docListPages')}>
                <button type="button" className="button secondary" disabled={visiblePage === 0} onClick={() => setPage(visiblePage - 1)}>{t('prev')}</button>
                <span>{visiblePage + 1} / {pageCount}</span>
                <button type="button" className="button secondary" disabled={visiblePage + 1 === pageCount} onClick={() => setPage(visiblePage + 1)}>{t('next')}</button>
              </nav>}
            </>}
          </div>
        </div>
      </div>}
    </section>
    {folderModal.open && <DocFolderDialog
      docs={searchDocs}
      folders={docFolders}
      initialFolderId={folderModal.folderId}
      createNew={folderModal.createNew}
      members={folderModal.members}
      onClose={() => setFolderModal({ open: false })}
      onSaved={saved => {
        if (folderModal.createNew) {
          setFolderFilter(saved.id)
          setPage(0)
        }
      }}
      onDeleted={deletedId => {
        if (folderFilter === deletedId) setFolderFilter('all')
      }}
    />}
    {mode === 'browse' && id && (list.isPending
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
  metrics?: ChatMetrics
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

const chatDrafts = new Map<string, string>()
const LONG_QUESTION_CHARS = 400
const LONG_QUESTION_LINES = 6
const isLongQuestion = (text: string) =>
  text.length > LONG_QUESTION_CHARS || text.split('\n').length > LONG_QUESTION_LINES
const isComposingKey = (e: ReactKeyboardEvent) =>
  e.nativeEvent.isComposing || e.keyCode === 229

function groupThreadsByDate(threads: ChatThreadSummary[], t: (key: MessageKey) => string) {
  const now = new Date()
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000
  const yesterdayStart = todayStart - 86400
  const weekStart = todayStart - 7 * 86400
  const buckets: { key: string; label: string; items: ChatThreadSummary[] }[] = [
    { key: 'today', label: t('chatDateToday'), items: [] },
    { key: 'yesterday', label: t('chatDateYesterday'), items: [] },
    { key: 'week', label: t('chatDateWeek'), items: [] },
    { key: 'older', label: t('chatDateOlder'), items: [] },
  ]
  for (const th of threads) {
    if (th.updated >= todayStart) buckets[0].items.push(th)
    else if (th.updated >= yesterdayStart) buckets[1].items.push(th)
    else if (th.updated >= weekStart) buckets[2].items.push(th)
    else buckets[3].items.push(th)
  }
  return buckets.filter(b => b.items.length > 0)
}

function QuestionInlineEditor({ initialText, hasFollowing, onCancel, onSubmit }: {
  initialText: string
  hasFollowing: boolean
  onCancel: () => void
  onSubmit: (nextText: string) => void
}) {
  const { t } = useLang()
  const [value, setValue] = useState(initialText)
  const submit = () => {
    const trimmed = value.trim()
    if (trimmed) onSubmit(trimmed)
  }
  return <div className="chat-edit-box">
    <textarea
      autoFocus
      rows={3}
      aria-label={t('chatEditQuestion')}
      value={value}
      onFocus={e => e.target.setSelectionRange(value.length, value.length)}
      onChange={e => setValue(e.target.value)}
      onKeyDown={e => {
        if (isComposingKey(e)) return
        if (e.key === 'Escape') {
          e.preventDefault()
          onCancel()
        } else if (e.key === 'Enter' && !e.shiftKey) {
          e.preventDefault()
          submit()
        }
      }}
    />
    <div className="chat-edit-foot">
      {hasFollowing && <small>{t('chatEditBackupNote')}</small>}
      <div className="chat-edit-btns">
        <button type="button" className="button secondary" onClick={onCancel}>{t('cancel')}</button>
        <button type="button" className="button primary" disabled={!value.trim()} onClick={submit}>{t('chatEditSave')}</button>
      </div>
    </div>
  </div>
}

function AnswerMetaBar({ msg, routeNode, modelLabel }: {
  msg: ChatMessage
  routeNode: ReactNode
  modelLabel?: string
}) {
  const { t } = useLang()
  const [open, setOpen] = useState(false)
  const metrics = msg.metrics
  const rawSteps = metrics?.steps?.length ? metrics.steps : (msg.steps ?? [])
  const hasDetails = Boolean(
    (metrics && (metrics.total_ms != null || metrics.ttft_ms != null || metrics.chars != null))
    || rawSteps.length > 0
  )
  if (!routeNode && !hasDetails) return null
  const parts: string[] = []
  if (metrics?.ttft_ms != null) parts.push(t('chatMetricsTtft', { s: (metrics.ttft_ms / 1000).toFixed(1) }))
  if (metrics?.total_ms != null) parts.push(t('chatMetricsTotal', { s: (metrics.total_ms / 1000).toFixed(1) }))
  if (metrics?.chars != null && metrics.chars > 0) parts.push(t('chatMetricsChars', { count: metrics.chars.toLocaleString() }))
  if (modelLabel) parts.push(modelLabel)
  if (metrics?.effort) parts.push(metrics.effort)

  const stepLabelKey = (s: string): MessageKey =>
    s === 'searching_docs' || s === 'docs' ? 'chatStepDocs'
      : s === 'searching_web' || s === 'web' ? 'chatStepWeb'
        : s === 'reasoning' ? 'chatStepReasoning'
          : 'chatStepWriting'

  return <div className="chat-run-meta">
    <span className={'chat-rail-node' + (msg.streaming ? ' now' : msg.error ? ' bad' : ' ok')} aria-hidden="true">
      {msg.streaming ? <Loader2 size={12} className="spin" /> : msg.error ? <AlertTriangle size={11} /> : <Check size={11} />}
    </span>
    <div className="chat-meta-row">
      {routeNode}
      {hasDetails && !msg.streaming && <button type="button" className={'chat-meta-toggle' + (open ? ' open' : '')}
        aria-expanded={open} onClick={() => setOpen(v => !v)}>
        {metrics?.total_ms != null && <span>{(metrics.total_ms / 1000).toFixed(1)}s</span>}
        <ChevronRight size={13} aria-hidden="true" />
      </button>}
    </div>
    {open && !msg.streaming && <div className="chat-meta-details">
      {rawSteps.length > 0 && <ol className="chat-meta-steps">
        {rawSteps.map((s, idx) => <li key={s + ':' + idx}><Check size={11} aria-hidden="true" /> {t(stepLabelKey(s))}</li>)}
      </ol>}
      {parts.length > 0 && <p className="chat-metrics-line">{parts.join(' · ')}</p>}
    </div>}
  </div>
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
/** The largest file the server reads (attachments.MAX_FILE_BYTES). */
const ATTACH_MAX_MB = 30

function LibraryChat({ settings, documents, pendingScope, onConsumePendingScope, onOpenSource, onConnectAi }: {
  settings?: Settings
  documents: ScopeDoc[]
  pendingScope?: Scope | null
  onConsumePendingScope?: () => void
  onOpenSource: (docId: string, sectionId?: string) => void
  onConnectAi: () => void
}) {
  const { lang, t } = useLang()
  const queryClient = useQueryClient()
  const modelList = settings?.chat_models ?? settings?.synthesis_models ?? []
  const localModelsQuery = useQuery({
    queryKey: ['local-models'],
    queryFn: () => api<LocalModelsResponse>('/local-models'),
    staleTime: 60_000,
    retry: false,
  })
  const [refreshingLocal, setRefreshingLocal] = useState(false)
  const localModels = useMemo(() => {
    const configuredLocal = new Set(
      (settings?.custom_providers ?? []).filter(p => p.is_local).map(p => p.model.toLowerCase()),
    )
    return (localModelsQuery.data?.models ?? [])
      .filter(m => !configuredLocal.has(m.model.toLowerCase()))
      .map(m => ({ ...m, isLocal: true }))
  }, [localModelsQuery.data, settings?.custom_providers])
  const availableModels = useMemo(
    () => [...modelList.filter(m => m.available), ...localModels.filter(m => m.available)],
    [modelList, localModels],
  )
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
  const foldersQuery = useQuery({ queryKey: ['chat-folders'], queryFn: () => api<ChatFolder[]>('/library/folders'), staleTime: 30_000 })
  const folders = foldersQuery.data ?? []
  const [activeFolderId, setActiveFolderId] = useState<string | null>(null)
  const [openFolders, setOpenFolders] = useState<Set<string>>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem('vrd:chat-open-folders') || '[]')
      return new Set(Array.isArray(saved) ? saved.filter((x): x is string => typeof x === 'string') : [])
    } catch { return new Set() }
  })
  const [folderDialog, setFolderDialog] = useState<{ open: boolean; folder: ChatFolder | null }>({ open: false, folder: null })
  const [dragThreadId, setDragThreadId] = useState<string | null>(null)
  const [dragOverFolder, setDragOverFolder] = useState<string | null>(null)
  const [moveThreadId, setMoveThreadId] = useState<string | null>(null)
  const [attachments, setAttachments] = useState<ChatAttachment[]>([])
  const [pending, setPending] = useState<PendingAttachment[]>([])
  const [dragging, setDragging] = useState(false)
  const [sharing, setSharing] = useState<ChatMessage | null>(null)
  // The conversation attachments go to; a ref, so files dropped together all reach the one the first opened.
  const attachThread = useRef<string | null>(null)
  const attachEpoch = useRef(0)
  const tempAttachNum = useRef(0)
  const [input, setInput] = useState(() => chatDrafts.get('new') ?? '')
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [streaming, setStreaming] = useState(false)
  const [loadingThread, setLoadingThread] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const messagesRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const follow = useRef(true)
  const lastTop = useRef(0)
  const [away, setAway] = useState(false)
  const [sidebarFolded, setSidebarFolded] = useState(() => {
    try { return localStorage.getItem('vrd:chat-sidebar-folded') === '1' } catch { return false }
  })
  const [threadQuery, setThreadQuery] = useState('')
  const [renamingId, setRenamingId] = useState<string | null>(null)
  const renameCancelled = useRef(false)
  const [editingMsgId, setEditingMsgId] = useState<string | null>(null)
  const [expandedMsgs, setExpandedMsgs] = useState<Set<string>>(() => new Set())
  const [deleting, setDeleting] = useState<ChatThreadSummary | null>(null)
  const [deleteError, setDeleteError] = useState('')
  const [undoing, setUndoing] = useState(false)
  const [undoError, setUndoError] = useState('')
  const [makeOpen, setMakeOpen] = useState(false)
  const [editingGuide, setEditingGuide] = useState(false)
  const [ephemeral, setEphemeral] = useState(false)
  const [savingTemp, setSavingTemp] = useState(false)
  const [saveTempError, setSaveTempError] = useState('')
  const [viewerTarget, setViewerTarget] = useState<ChatViewerTarget | null>(null)
  const [viewerWidth, setViewerWidth] = useState(() => {
    try {
      const saved = Number(localStorage.getItem('vrd:chat-viewer-width'))
      return Number.isFinite(saved) && saved >= 320 && saved <= 860 ? saved : 440
    } catch { return 440 }
  })
  const [activeMention, setActiveMention] = useState<ActiveMention | null>(null)
  const [mentionIdx, setMentionIdx] = useState(0)
  const mentionDocMap = useRef<Map<string, string[]>>(new Map())
  const instructions = settings?.chat_instructions ?? ''
  const lastQuestion = messages.filter(m => m.role === 'user').at(-1)
  const draftKey = ephemeral ? 'temp' : (threadId ?? 'new')

  const activeProfile = availableModels.some(m => m.id === profile)
    ? profile
    : (availableModels.some(m => m.id === settings?.synthesis_profile)
      ? (settings?.synthesis_profile ?? '')
      : (availableModels[0]?.id ?? ''))

  useEffect(() => {
    chatDrafts.set(draftKey, input)
  }, [draftKey, input])

  useEffect(() => {
    if (!pendingScope || streaming) return
    attachEpoch.current += 1
    attachThread.current = null
    setThreadId(null)
    setEphemeral(false)
    setSaveTempError('')
    setActiveFolderId(null)
    setMessages([])
    setAttachments([])
    setPending([])
    setEditingMsgId(null)
    setAway(false)
    setScope(pendingScope)
    setInput(chatDrafts.get('new') ?? '')
    onConsumePendingScope?.()
  }, [pendingScope, streaming, onConsumePendingScope])

  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    if (el.scrollHeight > 0) {
      el.style.height = Math.min(Math.max(el.scrollHeight, 44), 180) + 'px'
    } else {
      el.style.height = ''
    }
  }, [input])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'b') {
        e.preventDefault()
        setSidebarFolded(v => {
          const next = !v
          try { localStorage.setItem('vrd:chat-sidebar-folded', next ? '1' : '0') } catch { /* ignore */ }
          return next
        })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  function refreshLocalModels() {
    setRefreshingLocal(true)
    void api<LocalModelsResponse>('/local-models?refresh=1')
      .then(data => queryClient.setQueryData(['local-models'], data))
      .catch(() => { /* ignore local probe error */ })
      .finally(() => setRefreshingLocal(false))
  }

  function toggleSidebar() {
    setSidebarFolded(v => {
      const next = !v
      try { localStorage.setItem('vrd:chat-sidebar-folded', next ? '1' : '0') } catch { /* ignore */ }
      return next
    })
  }

  function resizeViewer(next: number) {
    setViewerWidth(next)
    try { localStorage.setItem('vrd:chat-viewer-width', String(Math.round(next))) } catch { /* ignore */ }
  }

  function openSourceInViewer(docId: string, sectionId?: string, hint?: { title?: string; docKind?: 'document' | 'visual' }) {
    const found = documents.find(d => d.doc_id === docId)
    setViewerTarget({
      kind: 'source',
      docId,
      sectionId,
      docKind: hint?.docKind ?? found?.doc_kind,
      title: hint?.title ?? found?.title,
    })
  }

  function updateMentionFromInput(nextText: string, cursor: number | null) {
    if (cursor === null) {
      setActiveMention(null)
      return
    }
    const found = findActiveMention(nextText, cursor)
    setActiveMention(found)
    setMentionIdx(0)
  }

  function applyMention(candidate: MentionCandidate) {
    if (!activeMention) return
    const { text: next, cursor } = insertMentionToken(input, activeMention, candidate.insert)
    if (candidate.docIds.length) {
      mentionDocMap.current.set(candidate.insert, candidate.docIds)
    }
    setInput(next)
    setActiveMention(null)
    setMentionIdx(0)
    window.requestAnimationFrame(() => {
      const el = textareaRef.current
      if (!el) return
      el.focus()
      el.setSelectionRange(cursor, cursor)
    })
  }

  function toggleFolder(id: string) {
    setOpenFolders(prev => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      try { localStorage.setItem('vrd:chat-open-folders', JSON.stringify([...next])) } catch { /* ignore */ }
      return next
    })
  }

  async function moveThreadToFolder(tid: string, folderId: string | null) {
    setMoveThreadId(null)
    try {
      await api('/library/chats/' + tid + '/move', { folder_id: folderId ?? '' })
      if (tid === threadId) setActiveFolderId(folderId)
      if (folderId) {
        setOpenFolders(prev => {
          const next = new Set(prev).add(folderId)
          try { localStorage.setItem('vrd:chat-open-folders', JSON.stringify([...next])) } catch { /* ignore */ }
          return next
        })
      }
      void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
    } catch { /* ignore */ }
  }

  function startNewChatInFolder(folder: ChatFolder) {
    if (streaming) return
    attachEpoch.current += 1
    attachThread.current = null
    tempAttachNum.current = 0
    setThreadId(null)
    setActiveFolderId(folder.id)
    setEphemeral(false)
    setSaveTempError('')
    setMessages([])
    setAttachments([])
    setPending([])
    setEditingMsgId(null)
    setAway(false)
    if (folder.default_scope) {
      setScope(parseScope(folder.default_scope, documents))
    }
    setInput(chatDrafts.get('new') ?? '')
  }

  function toggleTempChat() {
    if (streaming) return
    if (ephemeral) {
      if (messages.length > 0) return
      attachEpoch.current += 1
      tempAttachNum.current = 0
      setEphemeral(false)
      setSaveTempError('')
      setAttachments([])
      setPending([])
      setInput(chatDrafts.get('new') ?? '')
      return
    }
    attachEpoch.current += 1
    attachThread.current = null
    tempAttachNum.current = 0
    setThreadId(null)
    setEphemeral(true)
    setSaveTempError('')
    setMessages([])
    setAttachments([])
    setPending([])
    setEditingMsgId(null)
    setAway(false)
    setInput(chatDrafts.get('temp') ?? '')
  }

  async function saveTempChat() {
    if (!ephemeral || streaming || !messages.length || savingTemp) return
    setSavingTemp(true)
    setSaveTempError('')
    try {
      const payload = messages
        .filter(m => !m.error && m.content.trim())
        .map(m => ({
          role: m.role,
          content: m.content,
          sources: m.sources ?? [],
          web_sources: m.web_sources ?? [],
          artifacts: m.artifacts ?? [],
          route: m.route ?? '',
          metrics: m.metrics ?? {},
        }))
      const attPayload = attachments
        .filter(a => a.text)
        .map(a => ({ num: a.num, kind: a.kind, name: a.name, url: a.url, text: a.text ?? '' }))
      const saved = await api<ChatThreadDetail>('/library/chats/save-temp', {
        title: '',
        profile: activeProfile,
        effort,
        scope: scopeText(scope),
        web_mode: 'auto',
        messages: payload,
        attachments: attPayload,
        folder_id: activeFolderId ?? undefined,
      })
      chatDrafts.delete('temp')
      tempAttachNum.current = 0
      attachThread.current = saved.id
      setEphemeral(false)
      setThreadId(saved.id)
      setMessages(saved.messages.map(m => ({ ...m, saved: true })))
      setAttachments(saved.attachments ?? [])
      void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
    } catch (err) {
      setSaveTempError(String((err as Error).message ?? err))
    } finally {
      setSavingTemp(false)
    }
  }

  function scrollToLatest() {
    const box = messagesRef.current
    follow.current = true
    setAway(false)
    if (box) box.scrollTop = box.scrollHeight
  }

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
    setAway(!follow.current && gap > 80)
  }

  async function selectThread(id: string) {
    if (streaming || id === threadId) return
    attachEpoch.current += 1
    setLoadingThread(true)
    setEditingMsgId(null)
    setEphemeral(false)
    setSaveTempError('')
    try {
      const detail = await api<ChatThreadDetail>('/library/chats/' + id)
      follow.current = true
      setAway(false)
      attachThread.current = detail.id
      setThreadId(detail.id)
      setActiveFolderId(detail.folder_id || null)
      setMessages(detail.messages.map(m => ({ ...m, saved: true })))
      setInput(chatDrafts.get(detail.id) ?? '')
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
    tempAttachNum.current = 0
    setThreadId(null)
    setActiveFolderId(null)
    setEphemeral(false)
    setSaveTempError('')
    setMessages([])
    setAttachments([])
    setPending([])
    setEditingMsgId(null)
    setAway(false)
    setInput(chatDrafts.get('new') ?? '')
  }

  async function renameThread(id: string, title: string) {
    const trimmed = title.trim()
    if (!trimmed) return
    try {
      await api('/library/chats/' + id + '/rename', { title: trimmed })
      void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
    } catch { /* ignore */ }
  }

  useEffect(() => { attachThread.current = threadId }, [threadId])

  /** Keep an attachment; one made without a conversation opened it, named after the file until the first question. */
  function attached({ thread, ...added }: AttachResult) {
    if (ephemeral) {
      const nextNum = ++tempAttachNum.current
      setAttachments(prev => [...prev, { ...added, num: nextNum }])
      return
    }
    if (thread) {
      attachThread.current = thread.id
      setThreadId(thread.id)
      void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
    }
    setAttachments(prev => [...prev, added])
  }

  // The OCR model for pictures: Korean with English, or the many-language one.
  const attachOptions = () => ({
    profile: activeProfile,
    effort,
    scope: scopeText(scope),
    ocr: lang === 'ko' ? 'ko' : 'multi',
    ...(activeFolderId ? { folder_id: activeFolderId } : {}),
  })

  async function attachFiles(files: File[]) {
    const epoch = attachEpoch.current
    const ids = files.map(() => crypto.randomUUID())
    setPending(prev => [...prev, ...files.map((file, i) => ({ id: ids[i], name: file.name }))])
    let tempCount = attachments.length
    for (const [i, file] of files.entries()) {
      if (attachEpoch.current !== epoch) return
      if (ephemeral && tempCount >= 20) {
        setPending(prev => prev.map(p => p.id === ids[i] ? { ...p, error: '한 대화에는 20개까지 첨부할 수 있습니다' } : p))
        continue
      }
      if (file.size > ATTACH_MAX_MB * 1024 * 1024) {
        // Refused before sending: a server that stops reading mid-upload looks like a broken connection.
        setPending(prev => prev.map(p => p.id === ids[i] ? { ...p, error: t('attachTooBig', { max: ATTACH_MAX_MB }) } : p))
        continue
      }
      try {
        const target = ephemeral ? 'temp' : (attachThread.current ?? 'new')
        const result = await uploadAttachment(target, file, attachOptions())
        if (attachEpoch.current !== epoch) return
        attached(result)
        tempCount += 1
        setPending(prev => prev.filter(p => p.id !== ids[i]))
      } catch (err) {
        if (attachEpoch.current !== epoch) return
        setPending(prev => prev.map(p => p.id === ids[i] ? { ...p, error: String((err as Error).message ?? err) } : p))
      }
    }
  }

  async function attachLink(url: string) {
    const epoch = attachEpoch.current
    if (ephemeral && attachments.length >= 20) {
      throw new Error('한 대화에는 20개까지 첨부할 수 있습니다')
    }
    const target = ephemeral ? 'temp' : (attachThread.current ?? 'new')
    const result = await api<AttachResult>('/library/chats/' + target + '/link', { url, ...attachOptions() })
    if (attachEpoch.current !== epoch) return
    attached(result)
  }

  async function removeAttachment(num: number) {
    if (ephemeral) {
      setAttachments(prev => prev.filter(a => a.num !== num))
      return
    }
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
    chatDrafts.delete(id)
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

  /** Send a query (typed, make-menu, edited, or regenerated) onto `baseMessages`. */
  async function runQuery(query: string, opts?: { task?: MakeTask; baseMessages?: ChatMessage[]; clearInput?: boolean }) {
    if (!settings || !query || streaming || scopeEmpty) return
    if (!activeProfile) {
      onConnectAi()
      return
    }
    const base = opts?.baseMessages ?? messages
    const userMsg: ChatMessage = { id: crypto.randomUUID(), role: 'user', content: query }
    const assistantId = crypto.randomUUID()
    const history = base
      .filter(m => !m.error && m.content.trim())
      .map(m => ({ role: m.role, content: m.content }))
    follow.current = true
    setAway(false)
    setEditingMsgId(null)
    setMessages([...base, userMsg, { id: assistantId, role: 'assistant', content: '', statusStage: 'thinking', startedAt: Date.now(), streaming: true }])
    if (opts?.clearInput) {
      setInput('')
      chatDrafts.delete(draftKey)
    }
    setStreaming(true)
    const controller = new AbortController()
    abortRef.current = controller
    const mentionedDocIds: string[] = []
    if (scope.kind !== 'none') {
      for (const [token, ids] of mentionDocMap.current.entries()) {
        if (query.includes(token)) mentionedDocIds.push(...ids)
      }
    }
    const effectiveDocIds = scope.kind === 'none'
      ? []
      : (mentionedDocIds.length ? [...new Set([...(docIds ?? []), ...mentionedDocIds])] : docIds)
    try {
      await streamLibraryChat(
        {
          query,
          thread_id: ephemeral ? undefined : (threadId ?? undefined),
          history,
          profile: activeProfile,
          effort,
          web_mode: 'auto',
          doc_ids: effectiveDocIds,
          scope: scopeText(scope),
          output_language: lang,
          task: opts?.task,
          ephemeral: ephemeral || undefined,
          folder_id: !threadId && activeFolderId ? activeFolderId : undefined,
          attachments: ephemeral && attachments.length
            ? attachments.filter(a => a.text).map(a => ({ num: a.num, kind: a.kind, name: a.name, url: a.url, text: a.text ?? '' }))
            : undefined,
        },
        ev => {
          if (ev.type === 'thread') {
            if (!threadId) chatDrafts.delete('new')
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
          } else if (ev.type === 'metrics') {
            setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, metrics: ev.metrics } : m))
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

  /** Send the typed question, or a make-menu item under its own name. */
  async function send(event?: FormEvent, task?: MakeTask) {
    event?.preventDefault()
    const made = task && MAKE_GROUPS.flatMap(([, items]) => items).find(([id]) => id === task)
    const query = made ? t(made[1]) : input.trim()
    await runQuery(query, { task, clearInput: !made })
  }

  /** Replace a user question (and everything after it) with a fresh answer, keeping a backup copy if later turns exist. */
  async function resendFrom(userIndex: number, newText: string, keepCopy: boolean) {
    if (streaming) return
    const target = messages[userIndex]
    if (!target || target.role !== 'user') return
    if (target.saved && threadId) {
      try {
        await api('/library/chats/' + threadId + '/replace', {
          message_id: target.id,
          keep_copy: keepCopy,
          copy_suffix: t('chatCopySuffix'),
        })
        void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
      } catch (err) {
        setMessages(prev => prev.map(m => m.id === target.id ? { ...m, error: String(err) } : m))
        return
      }
    }
    const prior = messages.slice(0, userIndex)
    await runQuery(newText, { baseMessages: prior })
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

  const threads = threadsQuery.data ?? []
  const folderIdSet = useMemo(() => new Set(folders.map(f => f.id)), [folders])
  const activeFolder = useMemo(() => folders.find(f => f.id === activeFolderId) ?? null, [folders, activeFolderId])
  const trimmedThreadQuery = threadQuery.trim().toLowerCase()
  const folderSections = useMemo(() => folders.map(folder => {
    const folderHit = !!trimmedThreadQuery && folder.name.toLowerCase().includes(trimmedThreadQuery)
    const items = threads.filter(th => th.folder_id === folder.id && (!trimmedThreadQuery || folderHit || th.title.toLowerCase().includes(trimmedThreadQuery)))
    return { folder, items, visible: !trimmedThreadQuery || folderHit || items.length > 0 }
  }).filter(entry => entry.visible), [folders, threads, trimmedThreadQuery])
  const looseThreads = useMemo(() => threads.filter(th =>
    !folderIdSet.has(th.folder_id ?? '') && (!trimmedThreadQuery || th.title.toLowerCase().includes(trimmedThreadQuery))
  ), [threads, folderIdSet, trimmedThreadQuery])
  const groupedThreads = useMemo(() => groupThreadsByDate(looseThreads, t), [looseThreads, t])
  const draggedThread = threads.find(th => th.id === dragThreadId) ?? null

  function dropZoneProps(targetFolderId: string) {
    return {
      onDragOver: (e: DragEvent) => {
        if (!draggedThread || streaming) return
        e.preventDefault()
        setDragOverFolder((draggedThread.folder_id ?? '') === targetFolderId ? null : targetFolderId)
      },
      onDragLeave: (e: DragEvent) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOverFolder(null)
      },
      onDrop: (e: DragEvent) => {
        if (!draggedThread || streaming) return
        e.preventDefault()
        setDragOverFolder(null)
        setDragThreadId(null)
        if ((draggedThread.folder_id ?? '') !== targetFolderId) {
          void moveThreadToFolder(draggedThread.id, targetFolderId || null)
        }
      },
    }
  }

  function renderThreadRow(th: ChatThreadSummary) {
    return <div key={th.id}
      className={'chat-thread-item' + (th.id === threadId ? ' active' : '') + (dragThreadId === th.id ? ' dragging' : '')}
      draggable={!streaming && renamingId !== th.id}
      onDragStart={e => {
        e.dataTransfer.effectAllowed = 'move'
        e.dataTransfer.setData('text/plain', th.title)
        setDragThreadId(th.id)
        setDragOverFolder(null)
      }}
      onDragEnd={() => {
        setDragThreadId(null)
        setDragOverFolder(null)
      }}>
      {renamingId === th.id ? <input
        autoFocus
        className="chat-thread-rename"
        defaultValue={th.title}
        maxLength={60}
        aria-label={t('chatRename')}
        onFocus={e => e.target.select()}
        onBlur={e => {
          const next = e.target.value.trim()
          if (!renameCancelled.current && next && next !== th.title) void renameThread(th.id, next)
          setRenamingId(null)
        }}
        onKeyDown={e => {
          if (isComposingKey(e)) return
          if (e.key === 'Enter' || e.key === 'Escape') {
            e.preventDefault()
            renameCancelled.current = e.key === 'Escape'
            e.currentTarget.blur()
          }
        }}
      /> : <>
        <button type="button" className="chat-thread-open" disabled={streaming} title={th.title}
          onClick={() => void selectThread(th.id)}>
          <span>{th.title}</span>
        </button>
        {folders.length > 0 && <div className="chat-thread-move-wrap">
          <button type="button" className="icon-button chat-thread-act" aria-label={t('folderMoveTo')}
            title={t('folderMoveTo')} disabled={streaming}
            onClick={() => setMoveThreadId(prev => prev === th.id ? null : th.id)}>
            <FolderInput size={13} />
          </button>
          {moveThreadId === th.id && <div className="chat-move-pop" role="menu">
            {folders.map(f => <button key={f.id} type="button" role="menuitem"
              className={th.folder_id === f.id ? 'active' : ''}
              onClick={() => void moveThreadToFolder(th.id, f.id)}>
              <FolderDot color={f.color} size={13} />
              <span>{f.name}</span>
              {th.folder_id === f.id && <Check size={12} />}
            </button>)}
            {th.folder_id && <button type="button" role="menuitem" className="remove"
              onClick={() => void moveThreadToFolder(th.id, null)}>
              <X size={13} /><span>{t('folderRemoveFrom')}</span>
            </button>}
          </div>}
        </div>}
        <button type="button" className="icon-button chat-thread-act" aria-label={t('chatRename')}
          title={t('chatRename')} disabled={streaming}
          onClick={() => { renameCancelled.current = false; setMoveThreadId(null); setRenamingId(th.id) }}>
          <Pencil size={13} />
        </button>
        <button type="button" className="icon-button chat-thread-del" aria-label={t('chatDeleteThread')}
          title={t('chatDeleteThread')} disabled={streaming}
          onClick={() => { setMoveThreadId(null); setDeleteError(''); setDeleting(th) }}>
          <Trash2 size={13} />
        </button>
      </>}
    </div>
  }
  const modelLabelMap = useMemo(
    () => new Map([...modelList, ...localModels].map(m => [m.id, m.label])),
    [modelList, localModels],
  )
  const docIds = scopeDocIds(scope, documents, bundles)
  // A chosen set whose videos are all gone must not quietly become the whole library; explicit 'none' is valid.
  const scopeEmpty = scope.kind !== 'none' && !!docIds && !docIds.length && (scope.kind !== 'bundle' || bundlesQuery.isSuccess)
  const currentScope = scopeLabel(scope, documents, bundles, t)
  const mentionCandidates = useMemo(() => {
    if (!activeMention) return []
    const mentionDocs = scope.kind === 'none' ? [] : documents
    const mentionBundles = scope.kind === 'none' ? [] : bundles
    return buildMentionCandidates(mentionDocs, mentionBundles, attachments, activeMention.query, {
      bundleCount: count => t('scopeCount', { count }),
      docTag: t('chatScopeDoc'),
      visualTag: t('chatScopeVisual'),
      fileTag: t('attachPeekFile'),
    })
  }, [activeMention, scope.kind, documents, bundles, attachments, t])

  return <div className={'chat-layout' + (sidebarFolded ? ' folded' : '') + (viewerTarget ? ' has-viewer' : '')}
    style={viewerTarget ? ({ '--viewer-w': `${viewerWidth}px` } as CSSProperties) : undefined}>
    {!sidebarFolded && <aside className="panel chat-sidebar" aria-label={t('chatHistory')}>
      <div className="chat-sidebar-head">
        <strong>{t('chatHistory')}</strong>
        <div className="chat-sidebar-actions">
          <button type="button" className="icon-button primary chat-new-btn" disabled={streaming}
            aria-label={t('chatClear')} title={t('chatClear')} onClick={startNewChat}>
            <Plus size={16} aria-hidden="true" />
          </button>
          <button type="button" className={'icon-button chat-guide-btn' + (instructions || settings?.audio?.engine === 'api' ? ' set' : '')}
            aria-label={t('chatSettings')} title={t('chatSettings')}
            onClick={() => setEditingGuide(true)}>
            <SettingsIcon size={16} aria-hidden="true" />
          </button>
          <button type="button" className="icon-button chat-fold-btn"
            aria-label={t('chatToggleSidebar')} title={t('chatToggleSidebar')}
            onClick={toggleSidebar}>
            <PanelLeft size={16} aria-hidden="true" />
          </button>
        </div>
      </div>
      {threads.length > 0 && <label className="chat-thread-search">
        <Search size={14} aria-hidden="true" />
        <input type="search" value={threadQuery} placeholder={t('chatSearchThreads')}
          aria-label={t('chatSearchThreads')} autoComplete="off"
          onChange={e => setThreadQuery(e.target.value)} />
      </label>}
      <div className="chat-thread-list">
        {(!trimmedThreadQuery || folderSections.length > 0) && <div className="chat-folder-head-row">
          <span>{t('folderHeading')}</span>
          <button type="button" className="icon-button chat-folder-add" aria-label={t('folderNew')} title={t('folderNew')}
            disabled={streaming} onClick={() => setFolderDialog({ open: true, folder: null })}>
            <FolderPlus size={14} aria-hidden="true" />
          </button>
        </div>}
        {!trimmedThreadQuery && folders.length === 0 && <p className="chat-folder-tip">{t('folderHint')}</p>}
        {folderSections.map(({ folder, items }) => {
          const isOpen = !!trimmedThreadQuery || openFolders.has(folder.id)
          return <section key={folder.id} className={'chat-folder' + (dragOverFolder === folder.id ? ' drop-into' : '')}
            {...dropZoneProps(folder.id)}>
            <div className="chat-folder-row">
              <button type="button" className="chat-folder-toggle" aria-expanded={isOpen} title={folder.name}
                onClick={() => toggleFolder(folder.id)}>
                <ChevronRight size={13} className={'chat-folder-arrow' + (isOpen ? ' open' : '')} aria-hidden="true" />
                <FolderDot color={folder.color} size={14} />
                <span className="chat-folder-name">{folder.name}</span>
                <small>{items.length}</small>
              </button>
              <button type="button" className="icon-button chat-folder-act" aria-label={t('folderNewChat')}
                title={t('folderNewChat')} disabled={streaming} onClick={() => startNewChatInFolder(folder)}>
                <Plus size={13} />
              </button>
              <button type="button" className="icon-button chat-folder-act" aria-label={t('folderEdit')}
                title={t('folderEdit')} disabled={streaming} onClick={() => setFolderDialog({ open: true, folder })}>
                <Pencil size={12} />
              </button>
            </div>
            {isOpen && <div className="chat-folder-items">
              {items.length ? items.map(renderThreadRow) : <p className="chat-folder-empty">{t('folderEmptyDrop')}</p>}
            </div>}
          </section>
        })}
        <section className={'chat-loose-zone' + (dragOverFolder === '' ? ' drop-into' : '')} {...dropZoneProps('')}>
          {!threads.length ? <p className="chat-thread-empty">{t('chatNoHistory')}</p>
            : !groupedThreads.length && !(trimmedThreadQuery && folderSections.length > 0)
              ? <p className="chat-thread-empty">{trimmedThreadQuery ? t('chatNoSearchMatch') : ''}</p>
              : groupedThreads.map(group => <div key={group.key} className="chat-date-group">
                <div className="chat-date-label">{group.label}</div>
                {group.items.map(renderThreadRow)}
              </div>)}
        </section>
      </div>
    </aside>}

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
        {sidebarFolded && <div className="chat-folded-tools">
          <button type="button" className="icon-button chat-fold-btn" aria-label={t('chatToggleSidebar')}
            title={t('chatToggleSidebar')} onClick={toggleSidebar}>
            <PanelLeft size={16} aria-hidden="true" />
          </button>
          <button type="button" className="icon-button primary chat-new-btn" disabled={streaming}
            aria-label={t('chatClear')} title={t('chatClear')} onClick={startNewChat}>
            <Plus size={16} aria-hidden="true" />
          </button>
          <button type="button" className={'icon-button chat-guide-btn' + (instructions || settings?.audio?.engine === 'api' ? ' set' : '')}
            aria-label={t('chatSettings')} title={t('chatSettings')} onClick={() => setEditingGuide(true)}>
            <SettingsIcon size={16} aria-hidden="true" />
          </button>
        </div>}
        <div className="chat-scope-field">
          <span>{t('chatScopeLabel')}</span>
          <ScopePicker scope={scope} onChange={setScope} docs={documents} bundles={bundles} disabled={streaming} />
          <button type="button"
            className={'chat-temp-toggle' + (ephemeral ? ' on' : '')}
            disabled={streaming || (ephemeral && messages.length > 0)}
            aria-pressed={ephemeral}
            aria-label={t('chatTempChat')}
            title={t('chatTempChat')}
            onClick={toggleTempChat}>
            <MessageSquareDashed size={15} aria-hidden="true" />
            <span>{t('chatTempChat')}</span>
          </button>
          {activeFolder && !ephemeral && <span className="chat-active-folder-pill">
            <FolderDot color={activeFolder.color} size={13} />
            <span>{activeFolder.name}</span>
            {!threadId && <button type="button" aria-label={t('folderRemoveFrom')} onClick={() => setActiveFolderId(null)}>
              <X size={12} />
            </button>}
          </span>}
          {scopeEmpty && <small className="scope-warning" role="alert">{t('scopeNothingLeftHelp')}</small>}
        </div>
      </div>

      {ephemeral && <div className="chat-temp-banner" role="status">
        <div className="chat-temp-banner-text">
          <MessageSquareDashed size={15} aria-hidden="true" />
          <span>{t('chatTempNotice')}</span>
          {saveTempError && <small className="error">{saveTempError}</small>}
        </div>
        {messages.length > 0 && !streaming && <button type="button" className="button primary chat-save-temp-btn"
          disabled={savingTemp} onClick={() => void saveTempChat()}>
          {savingTemp ? <Loader2 size={13} className="spin" /> : <Save size={13} aria-hidden="true" />} {t('chatSaveTemp')}
        </button>}
      </div>}

      <div className="chat-messages" ref={messagesRef} onScroll={trackScroll}>
        {loadingThread ? <div className="chat-empty"><Loader2 size={24} className="spin" /></div>
          : !messages.length ? <div className="chat-empty">
            {ephemeral ? <MessageSquareDashed size={28} /> : <Sparkles size={28} />}
            <h3>{ephemeral ? t('chatTempChat') : t('chatEmptyTitle')}</h3>
            <p>{ephemeral ? t('chatTempNotice') : t('chatEmptySubtitle')}</p>
            {documents.length > 0 && <small className="chat-empty-hint">{t('chatMentionHint')}</small>}
          </div> : <div className="chat-messages-col">{messages.map((msg, msgIdx) => {
            const isLastAssistant = msg.role === 'assistant' && msgIdx === messages.length - 1
            const prevUserIdx = isLastAssistant && msgIdx > 0 && messages[msgIdx - 1]?.role === 'user' ? msgIdx - 1 : -1
            const longUser = msg.role === 'user' && isLongQuestion(msg.content)
            const userExpanded = expandedMsgs.has(msg.id)
            const isLastTurn = msgIdx >= messages.length - 2
            return <div key={msg.id} className={'chat-turn ' + msg.role + (isLastTurn ? ' is-last' : '')}>
              {msg.role === 'user' && editingMsgId === msg.id ? <QuestionInlineEditor
                initialText={msg.content}
                hasFollowing={!ephemeral && messages.length > msgIdx + 2}
                onCancel={() => setEditingMsgId(null)}
                onSubmit={nextText => void resendFrom(msgIdx, nextText, !ephemeral && messages.length > msgIdx + 2)}
              /> : msg.role === 'user' ? <div className={'chat-bubble user' + (longUser && !userExpanded ? ' clipped' : '')}>
                <p>{msg.content}</p>
              </div> : <div className={'chat-run' + (msg.streaming ? ' live' : '') + (msg.error ? ' bad' : '')}>
                <div className="chat-rail" aria-hidden="true" />
                <CiteContext value={{
                  sources: msg.sources ?? [],
                  web: msg.web_sources ?? [],
                  files: attachments,
                  open: (docId, sectionId) => {
                    const hit = msg.sources?.find(s => s.doc_id === docId)
                    openSourceInViewer(docId, sectionId, hit ? { title: hit.doc_title, docKind: hit.doc_kind } : undefined)
                  },
                }}>
                  <AnswerMetaBar
                    msg={msg}
                    routeNode={routeBadge(msg.route)}
                    modelLabel={msg.metrics?.profile ? (modelLabelMap.get(msg.metrics.profile) ?? msg.metrics.profile) : undefined}
                  />
                  <div className="chat-doc">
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
                            <button type="button" className="button secondary"
                              onClick={() => setViewerTarget({ kind: 'artifact', file })}>
                              <ExternalLink size={14} /> {t('chatPreview')}
                            </button>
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
                  </div>
                </CiteContext>
              </div>}
              {!msg.streaming && editingMsgId !== msg.id && <div className="chat-actions">
                {longUser && <button type="button" onClick={() => setExpandedMsgs(prev => {
                  const next = new Set(prev)
                  if (next.has(msg.id)) next.delete(msg.id)
                  else next.add(msg.id)
                  return next
                })}>{userExpanded ? t('chatShowLess') : t('chatShowMore')}</button>}
                {msg.content && <CopyButton text={() => msg.role === 'user' ? msg.content : answerText(msg, t('chatSourcesLabel'), t, attachments)} />}
                {msg.role === 'user' && !streaming && <button type="button" onClick={() => setEditingMsgId(msg.id)}>
                  <Pencil size={13} aria-hidden="true" /> {t('chatEditQuestion')}
                </button>}
                {isLastAssistant && prevUserIdx >= 0 && !streaming && <button type="button"
                  onClick={() => void resendFrom(prevUserIdx, messages[prevUserIdx].content, false)}>
                  <RotateCcw size={13} aria-hidden="true" /> {t('chatRegenerate')}
                </button>}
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
            </div>
          })}</div>}
      </div>

      <div className="chat-composer-dock">
        {away && messages.length > 0 && <button type="button" className="chat-scroll-latest" onClick={scrollToLatest}>
          <ArrowDown size={14} aria-hidden="true" /> {t('chatScrollLatest')}
        </button>}
        {makeOpen && <div id="chat-make-strip" className="chat-make-strip" role="toolbar" aria-label={t('chatMake')}
          onKeyDown={e => { if (e.key === 'Escape') setMakeOpen(false) }}>
          {MAKE_GROUPS.map(([group, items]) => <div key={group} className="chat-make-group">
            <span>{t(group)}</span>
            {items.map(([task, label, Icon]) => <button key={task} type="button"
              disabled={!settings || streaming || scopeEmpty || (task.startsWith('audio') && settings.audio_available === false)}
              title={task.startsWith('audio') && settings?.audio_available === false ? t('audioUnavailable') : undefined}
              onClick={() => { setMakeOpen(false); void send(undefined, task) }}>
              <Icon size={15} aria-hidden="true" /> {t(label)}
            </button>)}
          </div>)}
          <small className="chat-make-scope">{t('chatMakeScope', { target: currentScope })}
            {attachments.length > 0 && <> · {t('chatMakeWithFiles', { count: attachments.length })}</>}</small>
        </div>}
        {activeMention && !streaming && <div className="chat-mention-pop" role="listbox" aria-label={t('chatScopeLabel')}>
          {mentionCandidates.length ? mentionCandidates.map((item, idx) => <button
            key={item.id}
            type="button"
            role="option"
            aria-selected={idx === mentionIdx}
            className={'chat-mention-row' + (idx === mentionIdx ? ' active' : '')}
            onMouseDown={e => { e.preventDefault(); applyMention(item) }}
            onMouseEnter={() => setMentionIdx(idx)}>
            {item.kind === 'bundle' ? <Layers size={14} aria-hidden="true" />
              : item.kind === 'file' ? <Paperclip size={14} aria-hidden="true" />
                : item.docKind === 'visual' ? <LayoutTemplate size={14} aria-hidden="true" />
                  : <FileText size={14} aria-hidden="true" />}
            <span className="chat-mention-label">{item.label}</span>
            <small className="chat-mention-meta">{item.meta}</small>
          </button>) : <div className="chat-mention-empty">{t('chatMentionEmpty')}</div>}
        </div>}
        <form className="chat-composer-card" onSubmit={e => void send(e)}>
          <AttachList items={attachments} pending={pending} disabled={streaming} onRemove={num => void removeAttachment(num)}
            onDismiss={id => setPending(prev => prev.filter(p => p.id !== id))} />
          <textarea ref={textareaRef} rows={1} value={input} disabled={streaming}
            placeholder={t('chatInputPlaceholder')}
            onChange={e => {
              const val = e.target.value
              setInput(val)
              updateMentionFromInput(val, e.target.selectionStart)
            }}
            onClick={e => updateMentionFromInput(e.currentTarget.value, e.currentTarget.selectionStart)}
            onKeyUp={e => {
              if (!['ArrowUp', 'ArrowDown', 'Enter', 'Tab', 'Escape'].includes(e.key)) {
                updateMentionFromInput(e.currentTarget.value, e.currentTarget.selectionStart)
              }
            }}
            onBlur={() => window.setTimeout(() => setActiveMention(null), 120)}
            onPaste={e => {
              const pasted = Array.from(e.clipboardData.files)
              if (!pasted.length || streaming) return
              e.preventDefault()
              void attachFiles(pasted)
            }}
            onKeyDown={e => {
              if (isComposingKey(e)) return
              if (activeMention && mentionCandidates.length) {
                if (e.key === 'ArrowDown') {
                  e.preventDefault()
                  setMentionIdx(i => (i + 1) % mentionCandidates.length)
                  return
                }
                if (e.key === 'ArrowUp') {
                  e.preventDefault()
                  setMentionIdx(i => (i - 1 + mentionCandidates.length) % mentionCandidates.length)
                  return
                }
                if (e.key === 'Enter' || e.key === 'Tab') {
                  e.preventDefault()
                  applyMention(mentionCandidates[Math.min(mentionIdx, mentionCandidates.length - 1)])
                  return
                }
                if (e.key === 'Escape') {
                  e.preventDefault()
                  setActiveMention(null)
                  return
                }
              }
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault()
                void send()
              }
            }} />
          <div className="chat-composer-bar">
            <div className="chat-composer-left">
              <button type="button" className={'chat-make-btn' + (makeOpen ? ' on' : '')} aria-expanded={makeOpen}
                aria-controls="chat-make-strip" disabled={!settings} onClick={() => setMakeOpen(!makeOpen)}>
                <WandSparkles size={16} aria-hidden="true" /><span>{t('chatMake')}</span>
              </button>
              <AttachButton disabled={streaming} onFiles={files => void attachFiles(files)} onLink={attachLink} />
            </div>
            <div className="chat-composer-right">
              <ModelPicker
                models={modelList}
                localModels={localModels}
                activeId={activeProfile}
                effort={effort}
                disabled={streaming}
                refreshingLocal={refreshingLocal || localModelsQuery.isFetching}
                onSelectModel={setProfile}
                onSelectEffort={setEffort}
                onRefreshLocal={refreshLocalModels}
                onConnectAi={onConnectAi}
                onDone={() => textareaRef.current?.focus()}
              />
              {streaming
                ? <button type="button" className="button secondary danger chat-send-btn" onClick={stop}><Square size={14} /> {t('chatStop')}</button>
                : <button type="submit" className="button primary chat-send-btn" disabled={!settings || !input.trim() || scopeEmpty}><Send size={14} /> {t('chatSend')}</button>}
            </div>
          </div>
        </form>
      </div>
    </div>
    {viewerTarget && <ChatViewerPanel
      target={viewerTarget}
      width={viewerWidth}
      onResize={resizeViewer}
      onClose={() => setViewerTarget(null)}
      onOpenFull={(docId, sectionId) => { setViewerTarget(null); onOpenSource(docId, sectionId) }}
      onChangeSection={secId => setViewerTarget(prev => prev?.kind === 'source' ? { ...prev, sectionId: secId } : prev)}
    />}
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
    {editingGuide && <ChatSettingsDialog settings={settings} onClose={() => setEditingGuide(false)} />}
    {folderDialog.open && <FolderDialog
      folder={folderDialog.folder}
      documents={documents}
      bundles={bundles}
      onSaved={saved => {
        void queryClient.invalidateQueries({ queryKey: ['chat-folders'] })
        setOpenFolders(prev => {
          const next = new Set(prev).add(saved.id)
          try { localStorage.setItem('vrd:chat-open-folders', JSON.stringify([...next])) } catch { /* ignore */ }
          return next
        })
      }}
      onDeleted={deletedId => {
        if (activeFolderId === deletedId) setActiveFolderId(null)
        void queryClient.invalidateQueries({ queryKey: ['chat-folders'] })
        void queryClient.invalidateQueries({ queryKey: ['chat-threads'] })
      }}
      onClose={() => setFolderDialog({ open: false, folder: null })}
    />}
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
