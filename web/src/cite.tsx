import { useQuery } from '@tanstack/react-query'
import { FileText, Globe, LayoutTemplate, Link2, Paperclip } from 'lucide-react'
import { createContext, type ReactNode, useContext, useEffect, useId, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, type ChatAttachment, type ChatSource, type ChatWebSource } from './api'
import { useLang } from './i18n'

type HastNode = { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: HastNode[] }

// [1], [W2], [F1] and [1, 3] as the answer prompt asks models to cite; F marks name the conversation's attachments.
const CITE_MARK = /\[([WF]?\d{1,3}(?:\s*[,，]\s*[WF]?\d{1,3})*)\]/g

function splitMarks<T>(value: string, text: (part: string) => T, mark: (part: string) => T): T[] {
  const out: T[] = []
  let last = 0
  for (const match of value.matchAll(CITE_MARK)) {
    if (match.index > last) out.push(text(value.slice(last, match.index)))
    out.push(mark(match[0]))
    last = match.index + match[0].length
  }
  if (last < value.length) out.push(text(value.slice(last)))
  return out
}

/** Put each citation mark of the answer in a <cite>, which CiteMark turns into a source preview. Code, links and formulas keep their brackets. */
export function rehypeCitations() {
  const walk = (node: HastNode) => {
    if (!node.children || ['pre', 'code', 'a', 'cite'].includes(node.tagName ?? '')) return
    if (String(node.properties?.className ?? '').includes('katex')) return
    node.children = node.children.flatMap(child => {
      if (child.type === 'text' && child.value?.includes('[')) {
        return splitMarks<HastNode>(child.value,
          value => ({ type: 'text', value }),
          value => ({ type: 'element', tagName: 'cite', properties: {}, children: [{ type: 'text', value }] }))
      }
      walk(child)
      return [child]
    })
  }
  return (tree: HastNode) => walk(tree)
}

type CiteTarget = { web: false; file?: false; source: ChatSource } | { web: true; file?: false; source: ChatWebSource } | { web: false; file: true; source: ChatAttachment }
type CiteLookup = { sources: ChatSource[]; web: ChatWebSource[]; files?: ChatAttachment[]; open: (docId: string, sectionId?: string) => void }
/** The sources of the answer being drawn; outside a chat answer there is none and marks stay text. */
export const CiteContext = createContext<CiteLookup | null>(null)

function findCite(lookup: CiteLookup, ref: string): CiteTarget | undefined {
  if (ref.startsWith('W')) {
    const source = lookup.web.find(row => row.index === Number(ref.slice(1)))
    return source && { web: true, source }
  }
  if (ref.startsWith('F')) {
    const source = lookup.files?.find(row => row.num === Number(ref.slice(1)))
    return source && { web: false, file: true, source }
  }
  const source = lookup.sources.find(row => row.index === Number(ref))
  return source && { web: false, source }
}

/** The excerpt as plain text: no Markdown marks, and not the heading the card already shows. */
function plainExcerpt(snippet: string, heading: string): string {
  const text = snippet
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\*\*([^*]+)\*\*|__([^_]+)__/g, '$1$2')
    .replace(/(^|\s)#{1,6}\s+/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
  const title = heading.replace(/\s+/g, ' ').trim()
  return title && text.startsWith(title) ? text.slice(title.length).trim() : text
}

type SectionScenes = { data: { sections: { id: string; blocks: { scene_ids?: string[] }[] }[] } }

/** The first screen of the cited section that has an image. The document is the one the reader opens, so it is fetched once for both. */
function PeekFrame({ docId, sectionId }: { docId: string; sectionId: string }) {
  const doc = useQuery({
    queryKey: ['document', docId],
    queryFn: () => api<SectionScenes>('/jobs/' + docId + '/document'),
    retry: false, staleTime: 5 * 60_000,
  })
  const [failed, setFailed] = useState(0)
  const section = doc.data?.data.sections.find(row => row.id === sectionId)
  const scenes = [...new Set(section?.blocks.flatMap(block => block.scene_ids ?? []) ?? [])].slice(0, 3)
  const scene = scenes[failed]
  if (!scene) return null
  return <img className="peek-frame" alt="" src={'/api/jobs/' + docId + '/image/' + encodeURIComponent(scene)}
    onError={() => setFailed(count => count + 1)} />
}

function PeekCard({ id, target, anchor }: { id: string; target: CiteTarget; anchor: DOMRect }) {
  const { t } = useLang()
  const width = Math.min(352, window.innerWidth - 16)
  const left = Math.max(8, Math.min(anchor.left, window.innerWidth - width - 8))
  // Below the mark when the card fits there, otherwise above it. A section card with its screen is the taller one.
  const need = target.web || target.file ? 240 : 440
  const below = window.innerHeight - anchor.bottom > need || anchor.top < window.innerHeight - anchor.bottom
  const place = below ? { top: anchor.bottom + 6 } : { bottom: window.innerHeight - anchor.top + 6 }
  let body: ReactNode
  if (target.file) {
    const { num, name, kind, url, preview } = target.source
    body = <>
      <div className="peek-head">{kind === 'link' ? <Link2 size={14} aria-hidden="true" /> : <Paperclip size={14} aria-hidden="true" />}<strong>[F{num}] {name}</strong></div>
      {url && <div className="peek-heading">{url}</div>}
      {preview && <p className="peek-snippet">{preview}</p>}
      <div className="peek-foot">{kind === 'link' ? t('peekOpenWeb') : t('attachPeekFile')}</div>
    </>
  } else if (target.web) {
    const { index, title, domain, snippet } = target.source
    body = <>
      <div className="peek-head"><Globe size={14} aria-hidden="true" /><strong>[W{index}] {title}</strong></div>
      <div className="peek-heading">{domain}</div>
      {snippet && <p className="peek-snippet">{snippet}</p>}
      <div className="peek-foot">{t('peekOpenWeb')}</div>
    </>
  } else {
    const { index, doc_kind, doc_title, doc_id, section_id, heading, time_label, snippet } = target.source
    const excerpt = plainExcerpt(snippet || '', heading || '')
    body = <>
      <div className="peek-head">
        {doc_kind === 'visual' ? <LayoutTemplate size={14} aria-hidden="true" /> : <FileText size={14} aria-hidden="true" />}
        <strong>[{index}] {doc_title}</strong>
        <time>{time_label}</time>
      </div>
      {heading && <div className="peek-heading">{heading}</div>}
      {doc_kind !== 'visual' && <PeekFrame docId={doc_id} sectionId={section_id} />}
      {excerpt && <p className="peek-snippet">{excerpt}</p>}
      <div className="peek-foot">{t('peekOpenSection')}</div>
    </>
  }
  return createPortal(<div id={id} role="tooltip" className="peek-card" style={{ left, width, ...place }}>{body}</div>, document.body)
}

/** A citation that previews its source on hover or focus and opens it on click. */
export function SourcePeek({ target, className, children }: { target: CiteTarget; className: string; children: ReactNode }) {
  const lookup = useContext(CiteContext)
  const id = useId()
  const [anchor, setAnchor] = useState<DOMRect>()
  const timer = useRef<number>(undefined)
  useEffect(() => {
    if (!anchor) return
    const hide = () => setAnchor(undefined)
    window.addEventListener('scroll', hide, true)
    window.addEventListener('resize', hide)
    return () => { window.removeEventListener('scroll', hide, true); window.removeEventListener('resize', hide) }
  }, [anchor])
  useEffect(() => () => window.clearTimeout(timer.current), [])
  const show = (el: HTMLElement, delay: number) => {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setAnchor(el.getBoundingClientRect()), delay)
  }
  const hide = () => { window.clearTimeout(timer.current); setAnchor(undefined) }
  const events = {
    'aria-describedby': anchor ? id : undefined,
    onMouseEnter: (e: { currentTarget: HTMLElement }) => show(e.currentTarget, 150),
    onMouseLeave: hide,
    onFocus: (e: { currentTarget: HTMLElement }) => show(e.currentTarget, 0),
    onBlur: hide,
    onKeyDown: (e: { key: string }) => { if (e.key === 'Escape') hide() },
  }
  const card = anchor && <PeekCard id={id} target={target} anchor={anchor} />
  if (target.file) {
    return target.source.url
      ? <a className={className + ' web'} href={target.source.url} target="_blank" rel="noreferrer" {...events}>{children}{card}</a>
      : <span tabIndex={0} className={className} {...events}>{children}{card}</span>
  }
  if (target.web) {
    return <a className={className + ' web'} href={target.source.url} target="_blank" rel="noreferrer" {...events}>{children}{card}</a>
  }
  const { doc_id, section_id } = target.source
  return <button type="button" className={className} {...events} onClick={() => { hide(); lookup?.open(doc_id, section_id) }}>{children}{card}</button>
}

function Marks({ text }: { text: string }) {
  const lookup = useContext(CiteContext)
  const refs = text.slice(1, -1).split(/\s*[,，]\s*/)
  const targets = lookup ? refs.map(ref => findCite(lookup, ref)) : []
  if (!targets.some(Boolean)) return <>{text}</>
  return <span className="cite-marks">{refs.map((ref, i) => {
    const target = targets[i]
    return target ? <SourcePeek key={i} target={target} className="cite-mark">{ref}</SourcePeek> : <span key={i} className="cite-mark missing">{ref}</span>
  })}</span>
}

/** The <cite> that rehypeCitations makes. */
export function CiteMark({ children }: { children?: ReactNode }) {
  return <Marks text={typeof children === 'string' ? children : String(children ?? '')} />
}

/** Text drawn outside Markdown, such as a KPI note or a chart subtitle, with its marks made previews too. */
export function CitedText({ text }: { text: string }) {
  if (!text.includes('[')) return <>{text}</>
  return <>{splitMarks<ReactNode>(text, part => part, part => <Marks text={part} />).map((node, i) => <span key={i}>{node}</span>)}</>
}
