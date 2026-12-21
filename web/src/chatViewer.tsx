import { useQuery } from '@tanstack/react-query'
import { Check, Clock3, Copy, Download, ExternalLink, FileCode2, FileText, LayoutTemplate, Loader2, X } from 'lucide-react'
import { type CSSProperties, useEffect, useMemo, useState } from 'react'
import ReactMarkdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { api, clock, type ChatArtifact } from './api'
import { useLang } from './i18n'

export type ChatViewerTarget =
  | { kind: 'artifact'; file: ChatArtifact }
  | { kind: 'source'; docId: string; sectionId?: string; docKind?: 'document' | 'visual'; title?: string }

type ViewerBlock = { id: string; text: string; scene_ids?: string[] }
type ViewerTable = { title: string; columns: string[]; rows: (string | number | null)[][] }
type ViewerSection = {
  id: string
  start: number
  stop: number
  blocks: ViewerBlock[]
  tables: number[]
}
type ViewerDocResponse = {
  data: {
    sections: ViewerSection[]
    tables: ViewerTable[]
  }
  name: string
}

const viewerMdComponents: Components = {
  img: () => null,
  a: ({ children }) => <span>{children}</span>,
  table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
}

const sectionHeading = (s: ViewerSection) =>
  s.blocks[0]?.text.split('\n').find(line => line.trim())?.replace(/^#+\s*/, '').slice(0, 80) || clock(s.start)

function extOf(name: string): string {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i).toLowerCase() : ''
}

function ArtifactBody({ file, tab, content, loading, error }: {
  file: ChatArtifact
  tab: 'preview' | 'source'
  content: string | null
  loading: boolean
  error: string
}) {
  const { t } = useLang()
  const ext = extOf(file.name)
  if (loading) return <div className="chat-viewer-state"><Loader2 size={20} className="spin" /></div>
  if (error) return <p className="error chat-viewer-pad" role="alert">{error}</p>
  const text = content ?? ''
  if (tab === 'source') {
    return <pre className="chat-viewer-source"><code>{text}</code></pre>
  }
  if (ext === '.html' || ext === '.htm') {
    // Opaque sandbox origin keeps generated HTML isolated from the app.
    return <iframe
      className="chat-viewer-frame"
      title={file.name}
      sandbox="allow-scripts allow-forms allow-modals allow-popups"
      srcDoc={text}
    />
  }
  if (ext === '.svg') {
    const src = /\sxmlns=/.test(text) ? text : text.replace(/<svg/i, '<svg xmlns="http://www.w3.org/2000/svg"')
    return <div className="chat-viewer-pad">
      <img className="chat-viewer-svg" alt={file.name} src={'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(src)} />
    </div>
  }
  if (ext === '.md' || ext === '.markdown') {
    return <div className="chat-viewer-pad markdown">
      <ReactMarkdown remarkPlugins={[[remarkGfm, { singleTilde: false }]]} skipHtml components={viewerMdComponents}>{text}</ReactMarkdown>
    </div>
  }
  if (!text) return <p className="chat-viewer-state">{t('emptySection')}</p>
  return <pre className="chat-viewer-source"><code>{text}</code></pre>
}

function SourceBody({ docId, sectionId, docKind, onSelectSection }: {
  docId: string
  sectionId?: string
  docKind?: 'document' | 'visual'
  onSelectSection: (id: string) => void
}) {
  const { t } = useLang()
  const isVisual = docKind === 'visual'
  const docQuery = useQuery({
    queryKey: ['document', docId],
    queryFn: () => api<ViewerDocResponse>('/jobs/' + docId + '/document'),
    enabled: !isVisual,
    retry: false,
    staleTime: 5 * 60_000,
  })
  const [hiddenScenes, setHiddenScenes] = useState<Set<string>>(() => new Set())
  useEffect(() => { setHiddenScenes(new Set()) }, [docId, sectionId])

  if (isVisual) {
    return <iframe className="chat-viewer-frame" title={docId} src={'/api/jobs/' + docId + '/visual/visual.html'} />
  }
  if (docQuery.isPending) {
    return <div className="chat-viewer-state"><Loader2 size={20} className="spin" /></div>
  }
  if (docQuery.isError) {
    return <p className="error chat-viewer-pad" role="alert">{String(docQuery.error)}</p>
  }
  const sections = docQuery.data.data.sections
  const section = sections.find(s => s.id === sectionId) ?? sections[0]
  if (!section) return <p className="chat-viewer-state">{t('emptySection')}</p>
  const scenes = [...new Set(section.blocks.flatMap(b => b.scene_ids ?? []))].filter(id => !hiddenScenes.has(id)).slice(0, 6)

  return <div className="chat-viewer-pad">
    {sections.length > 1 && <div className="chat-viewer-sec-pick">
      <select aria-label={t('contents')} value={section.id} onChange={e => onSelectSection(e.target.value)}>
        {sections.map(s => <option key={s.id} value={s.id}>{clock(s.start)} · {sectionHeading(s)}</option>)}
      </select>
    </div>}
    <div className="section-time"><Clock3 size={14} /> {clock(section.start)} – {clock(section.stop)}</div>
    {scenes.length > 0 && <div className="chat-viewer-frames">
      {scenes.map(scene => <img key={scene} src={'/api/jobs/' + docId + '/image/' + encodeURIComponent(scene)}
        alt="" loading="lazy" onError={() => setHiddenScenes(prev => new Set(prev).add(scene))} />)}
    </div>}
    {section.blocks.map(block => <div key={block.id} className="chat-viewer-block markdown">
      <ReactMarkdown remarkPlugins={[[remarkGfm, { singleTilde: false }]]} skipHtml components={viewerMdComponents}>{block.text}</ReactMarkdown>
    </div>)}
    {section.tables.map(idx => {
      const table = docQuery.data.data.tables[idx]
      if (!table) return null
      return <div key={idx} className="chat-viewer-block">
        <h4>{table.title}</h4>
        <div className="table-scroll"><table className="data-table">
          <thead><tr>{table.columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
          <tbody>{table.rows.map((row, i) => <tr key={i}>{row.map((val, j) => <td key={j}>{val}</td>)}</tr>)}</tbody>
        </table></div>
      </div>
    })}
  </div>
}

export function ChatViewerPanel({ target, width, onResize, onClose, onOpenFull, onChangeSection }: {
  target: ChatViewerTarget
  width: number
  onResize: (w: number) => void
  onClose: () => void
  onOpenFull: (docId: string, sectionId?: string) => void
  onChangeSection: (sectionId: string) => void
}) {
  const { t } = useLang()
  const [tab, setTab] = useState<'preview' | 'source'>('preview')
  const [copied, setCopied] = useState(false)
  const [content, setContent] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const artifactUrl = target.kind === 'artifact' ? target.file.url : null
  const artifactExt = target.kind === 'artifact' ? extOf(target.file.name) : ''
  const hasPreviewToggle = target.kind === 'artifact' && ['.html', '.htm', '.svg', '.md', '.markdown'].includes(artifactExt)

  useEffect(() => {
    setTab('preview')
    setCopied(false)
    if (!artifactUrl) {
      setContent(null)
      setLoading(false)
      setError('')
      return
    }
    let alive = true
    setLoading(true)
    setError('')
    void fetch(artifactUrl)
      .then(async res => {
        if (!res.ok) throw new Error(res.statusText || 'Failed to load file')
        return res.text()
      })
      .then(text => { if (alive) setContent(text) })
      .catch(err => { if (alive) setError(String((err as Error).message ?? err)) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [artifactUrl])

  useEffect(() => {
    if (!copied) return
    const id = window.setTimeout(() => setCopied(false), 1800)
    return () => window.clearTimeout(id)
  }, [copied])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const title = useMemo(() => {
    if (target.kind === 'artifact') return target.file.name
    return target.title || t('sourcesHeading')
  }, [target, t])

  return <aside
    className="panel chat-viewer"
    style={{ '--viewer-w': `${width}px` } as CSSProperties}
    aria-label={t('chatViewerAria')}
  >
    <div
      className="chat-viewer-resizer"
      role="separator"
      aria-orientation="vertical"
      onPointerDown={e => {
        e.currentTarget.setPointerCapture(e.pointerId)
        document.body.classList.add('resizing')
      }}
      onPointerMove={e => {
        if (e.currentTarget.hasPointerCapture(e.pointerId)) {
          onResize(Math.min(Math.max(window.innerWidth - e.clientX - 24, 320), 860))
        }
      }}
      onLostPointerCapture={() => document.body.classList.remove('resizing')}
    />
    <header className="chat-viewer-head">
      {target.kind === 'artifact'
        ? <FileCode2 size={16} aria-hidden="true" />
        : target.docKind === 'visual'
          ? <LayoutTemplate size={16} aria-hidden="true" />
          : <FileText size={16} aria-hidden="true" />}
      <h3 title={title}>{title}</h3>
      <div className="chat-viewer-tools">
        {target.kind === 'artifact' && content !== null && <button type="button" className="icon-button"
          aria-label={copied ? t('chatCopied') : t('chatCopy')} title={copied ? t('chatCopied') : t('chatCopy')}
          onClick={() => void navigator.clipboard.writeText(content).then(() => setCopied(true))}>
          {copied ? <Check size={15} /> : <Copy size={15} />}
        </button>}
        {target.kind === 'artifact' && target.file.previewable && <a className="icon-button" href={target.file.url}
          target="_blank" rel="noreferrer" aria-label={t('openInNewTab')} title={t('openInNewTab')}>
          <ExternalLink size={15} />
        </a>}
        {target.kind === 'artifact' && <a className="icon-button" href={target.file.url + '?download=1'}
          aria-label={t('save')} title={t('save')}>
          <Download size={15} />
        </a>}
        {target.kind === 'source' && <button type="button" className="button secondary chat-viewer-open-btn"
          onClick={() => onOpenFull(target.docId, target.sectionId)}>
          <ExternalLink size={13} aria-hidden="true" /> {t('chatViewerOpenDoc')}
        </button>}
        <button type="button" className="icon-button" aria-label={t('close')} title={t('close')} onClick={onClose}>
          <X size={16} />
        </button>
      </div>
    </header>
    {hasPreviewToggle && <div className="chat-viewer-bar">
      <div className="chat-viewer-seg" role="group">
        <button type="button" aria-pressed={tab === 'preview'} onClick={() => setTab('preview')}>{t('chatPreview')}</button>
        <button type="button" aria-pressed={tab === 'source'} onClick={() => setTab('source')}>{t('chatViewerSource')}</button>
      </div>
    </div>}
    <div className="chat-viewer-body">
      {target.kind === 'artifact'
        ? <ArtifactBody file={target.file} tab={tab} content={content} loading={loading} error={error} />
        : <SourceBody docId={target.docId} sectionId={target.sectionId} docKind={target.docKind} onSelectSection={onChangeSection} />}
    </div>
  </aside>
}
