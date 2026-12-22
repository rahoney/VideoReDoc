import { useQueryClient } from '@tanstack/react-query'
import { ChevronDown, FolderPlus, Loader2, MessageSquare, Search, Settings2, Trash2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, type ChatBundle } from './api'
import { FOLDER_COLORS, FolderDot } from './chatFolder'
import { useLang } from './i18n'
import { Modal } from './ui'

/** What the chat talks about: no documents, every document, some videos, or a saved set of them. */
export type Scope = { kind: 'none' } | { kind: 'all' } | { kind: 'docs'; keys: string[] } | { kind: 'bundle'; id: string }
export type ScopeDoc = { doc_id: string; doc_kind?: 'document' | 'visual'; title: string; video_key?: string }

/** Choosing several videos only helps once there are three: with two, "all" or one of them covers every case. */
export const MULTI_FROM = 3

export const docKey = (doc: ScopeDoc) => doc.video_key ?? doc.doc_id

export function scopeText(scope: Scope): string {
  if (scope.kind === 'none') return 'none'
  return scope.kind === 'all' ? 'all' : scope.kind === 'bundle' ? 'bundle:' + scope.id : 'docs:' + JSON.stringify(scope.keys)
}

/** The scope a conversation was saved with. Older conversations saved one document id. */
export function parseScope(raw: string | undefined, docs: ScopeDoc[]): Scope {
  if (raw === 'none') return { kind: 'none' }
  if (!raw || raw === 'all') return { kind: 'all' }
  if (raw.startsWith('bundle:')) return { kind: 'bundle', id: raw.slice(7) }
  if (raw.startsWith('docs:')) {
    try {
      const keys = JSON.parse(raw.slice(5))
      if (Array.isArray(keys) && keys.length) return { kind: 'docs', keys: keys.filter(k => typeof k === 'string') }
    } catch { /* fall through */ }
    return { kind: 'all' }
  }
  const doc = docs.find(d => d.doc_id === raw)
  return doc ? { kind: 'docs', keys: [docKey(doc)] } : { kind: 'all' }
}

export function bundleDocs(bundle: ChatBundle, docs: ScopeDoc[]) {
  const members = new Set(bundle.members)
  return docs.filter(d => members.has(docKey(d)))
}

/** Members whose video is gone. Nothing is called gone until the library has been read: an empty list while it
 * loads, or while its drive is away, must not empty the sets. */
export function missingOf(bundle: ChatBundle, docs: ScopeDoc[]) {
  if (!docs.length) return []
  const present = new Set(docs.map(docKey))
  return bundle.members.filter(m => !present.has(m))
}

/** The document ids to send: undefined for all, [] for explicit no-docs or when nothing chosen is left. */
export function scopeDocIds(scope: Scope, docs: ScopeDoc[], bundles: ChatBundle[]): string[] | undefined {
  if (scope.kind === 'none') return []
  if (scope.kind === 'all') return undefined
  if (scope.kind === 'bundle') {
    const bundle = bundles.find(b => b.id === scope.id)
    return bundle ? bundleDocs(bundle, docs).map(d => d.doc_id) : []
  }
  const keys = new Set(scope.keys)
  return docs.filter(d => keys.has(docKey(d))).map(d => d.doc_id)
}

function matches(text: string, query: string) {
  return !query || text.toLocaleLowerCase().includes(query.toLocaleLowerCase())
}

/** Once the user has clicked a set that shows "N missing", take those videos out of it. */
function usePrune() {
  const queryClient = useQueryClient()
  return (bundle: ChatBundle, docs: ScopeDoc[]) => {
    const gone = missingOf(bundle, docs)
    if (!gone.length) return
    void api<ChatBundle>('/library/bundles/' + bundle.id + '/prune', { gone })
      .then(saved => queryClient.setQueryData<ChatBundle[]>(['chat-bundles'], list => list?.map(b => b.id === saved.id ? saved : b)))
  }
}

function MissingBadge({ count }: { count: number }) {
  const { t } = useLang()
  return count > 0 ? <em className="scope-missing" title={t('scopeMissingHint')}>{t('scopeMissing', { count })}</em> : null
}

function DocTag({ doc }: { doc: ScopeDoc }) {
  const { t } = useLang()
  return <span className={'scope-tag' + (doc.doc_kind === 'visual' ? ' visual' : '')}>{doc.doc_kind === 'visual' ? t('chatScopeVisual') : t('chatScopeDoc')}</span>
}

export function ScopePicker({ scope, onChange, docs, bundles, disabled }: {
  scope: Scope
  onChange: (scope: Scope) => void
  docs: ScopeDoc[]
  bundles: ChatBundle[]
  disabled?: boolean
}) {
  const { t } = useLang()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [managing, setManaging] = useState<{ members?: string[] } | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const search = useRef<HTMLInputElement>(null)
  const prune = usePrune()
  const multi = docs.length >= MULTI_FROM
  const checked = scope.kind === 'docs' ? new Set(scope.keys) : new Set<string>()

  useEffect(() => {
    if (!open) return
    search.current?.focus()
    const away = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [open])

  function choose(next: Scope) {
    onChange(next)
    setOpen(false)
  }

  function toggle(key: string) {
    const keys = new Set(checked)
    if (keys.has(key)) keys.delete(key)
    else keys.add(key)
    onChange(keys.size ? { kind: 'docs', keys: [...new Set(docs.map(docKey).filter(k => keys.has(k)))] } : { kind: 'all' })
  }

  function pickBundle(bundle: ChatBundle) {
    prune(bundle, docs)
    choose({ kind: 'bundle', id: bundle.id })
  }

  const label = scopeLabel(scope, docs, bundles, t)
  const activeBundle = scope.kind === 'bundle' ? bundles.find(b => b.id === scope.id) : undefined
  const shownBundles = bundles.filter(b => matches(b.name, query))
  const shownDocs = docs.filter(d => matches(d.title, query))
  return <div className="scope-picker" ref={box} onKeyDown={e => { if (e.key === 'Escape' && open) { e.stopPropagation(); setOpen(false) } }}>
    <button type="button" className={'scope-button' + (scope.kind === 'none' ? ' is-none' : '')} disabled={disabled} aria-haspopup="dialog" aria-expanded={open}
      title={label} onClick={() => setOpen(!open)}>
      {scope.kind === 'none' && <MessageSquare size={14} aria-hidden="true" />}
      {scope.kind === 'bundle' && <FolderDot color={activeBundle?.color ?? 0} size={14} />}
      <span>{label}</span>
      <ChevronDown size={15} aria-hidden="true" />
    </button>
    {open && <div className="scope-pop" role="dialog" aria-label={t('chatScopeLabel')}>
      {multi && <label className="scope-search">
        <Search size={14} aria-hidden="true" />
        <input ref={search} value={query} placeholder={t('scopeSearch')} aria-label={t('scopeSearch')} onChange={e => setQuery(e.target.value)} />
      </label>}
      <div className="scope-list">
        {!query && <>
          <button type="button" className={'scope-row scope-none-row' + (scope.kind === 'none' ? ' on' : '')} onClick={() => choose({ kind: 'none' })}>
            <MessageSquare size={14} aria-hidden="true" />
            <span className="scope-name">{t('chatScopeNone')}</span>
          </button>
          <button type="button" className={'scope-row' + (scope.kind === 'all' ? ' on' : '')} onClick={() => choose({ kind: 'all' })}>
            <span className="scope-name">{t('chatScopeAll', { count: docs.length })}</span>
          </button>
        </>}
        {shownBundles.length > 0 && <>
          <div className="scope-head">
            {t('scopeBundles')}
            <button type="button" className="scope-manage" onClick={() => { setOpen(false); setManaging({}) }}>
              <Settings2 size={13} aria-hidden="true" /> {t('scopeManage')}
            </button>
          </div>
          {shownBundles.map(bundle => {
            return <button key={bundle.id} type="button" className={'scope-row' + (scope.kind === 'bundle' && scope.id === bundle.id ? ' on' : '')}
              onClick={() => pickBundle(bundle)}>
              <FolderDot color={bundle.color ?? 0} size={14} />
              <span className="scope-name">{bundle.name}</span>
              <small>{t('scopeCount', { count: bundleDocs(bundle, docs).length })}</small>
              <MissingBadge count={missingOf(bundle, docs).length} />
            </button>
          })}
        </>}
        <div className="scope-head">
          {t('scopeVideos')}
          {!shownBundles.length && docs.length > 0 && <button type="button" className="scope-manage" onClick={() => { setOpen(false); setManaging({}) }}>
            <Settings2 size={13} aria-hidden="true" /> {t('scopeManage')}
          </button>}
        </div>
        {shownDocs.map(doc => {
          const key = docKey(doc)
          return multi
            ? <div key={doc.doc_id} className={'scope-row check' + (checked.has(key) ? ' on' : '')}>
              <label>
                <input type="checkbox" checked={checked.has(key)} onChange={() => toggle(key)} />
                <DocTag doc={doc} />
                <span className="scope-name">{doc.title}</span>
              </label>
              <button type="button" className="scope-only" onClick={() => choose({ kind: 'docs', keys: [key] })}>{t('scopeOnly')}</button>
            </div>
            : <button key={doc.doc_id} type="button" className={'scope-row' + (checked.has(key) ? ' on' : '')}
              onClick={() => choose({ kind: 'docs', keys: [key] })}>
              <DocTag doc={doc} />
              <span className="scope-name">{doc.title}</span>
            </button>
        })}
        {query && !shownDocs.length && !shownBundles.length && <p className="scope-empty">{t('scopeNoMatch')}</p>}
      </div>
      {multi && checked.size > 0 && <div className="scope-foot">
        <span>{t('scopeChecked', { count: checked.size })}</span>
        <button type="button" onClick={() => onChange({ kind: 'all' })}>{t('scopeClear')}</button>
        {checked.size > 1 && <button type="button" className="primary" onClick={() => { setOpen(false); setManaging({ members: [...checked] }) }}>
          <FolderPlus size={13} aria-hidden="true" /> {t('scopeSaveBundle')}
        </button>}
      </div>}
    </div>}
    {managing && <BundleDialog docs={docs} bundles={bundles} members={managing.members}
      onClose={() => setManaging(null)}
      onSaved={bundle => { if (managing.members) onChange({ kind: 'bundle', id: bundle.id }) }}
      onDeleted={id => { if (scope.kind === 'bundle' && scope.id === id) onChange({ kind: 'all' }) }} />}
  </div>
}

export function scopeLabel(scope: Scope, docs: ScopeDoc[], bundles: ChatBundle[], t: ReturnType<typeof useLang>['t']) {
  if (scope.kind === 'none') return t('chatScopeNone')
  if (scope.kind === 'all') return t('chatScopeAll', { count: docs.length })
  if (scope.kind === 'bundle') {
    const bundle = bundles.find(b => b.id === scope.id)
    return bundle ? `${bundle.name} (${bundleDocs(bundle, docs).length})` : t('scopeBundleGone')
  }
  const keys = new Set(scope.keys)
  const chosen = docs.filter(d => keys.has(docKey(d)))
  if (chosen.length === 1) return chosen[0].title
  return chosen.length ? t('scopeSomeDocs', { count: chosen.length }) : t('scopeNothingLeft')
}

/** Make, rename, refill and delete the saved sets (folders) of videos, shared by Documents and AI Chat. */
export function BundleDialog({ docs, bundles, members, initialBundleId, createNew, onClose, onSaved, onDeleted }: {
  docs: ScopeDoc[]
  bundles: ChatBundle[]
  /** Videos to start a new set with, when it is made from the current choice. */
  members?: string[]
  /** Specific bundle to open for editing. */
  initialBundleId?: string | null
  /** Open directly in "new bundle" creation mode. */
  createNew?: boolean
  onClose: () => void
  onSaved?: (bundle: ChatBundle) => void
  onDeleted?: (id: string) => void
}) {
  const { t } = useLang()
  const queryClient = useQueryClient()
  const prune = usePrune()
  const [editing, setEditing] = useState<string | null>(() => {
    if (createNew || members) return null
    if (initialBundleId && bundles.some(b => b.id === initialBundleId)) return initialBundleId
    return bundles[0]?.id ?? null
  })
  const current = bundles.find(b => b.id === editing)
  const [name, setName] = useState(current?.name ?? '')
  const [color, setColor] = useState(current?.color ?? 0)
  const [picked, setPicked] = useState<Set<string>>(() => new Set(members ?? (current ? bundleDocs(current, docs).map(docKey) : [])))
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirming, setConfirming] = useState(false)
  const shown = useMemo(() => docs.filter(d => matches(d.title, query)), [docs, query])

  function edit(bundle: ChatBundle | null) {
    if (bundle) prune(bundle, docs)
    setEditing(bundle?.id ?? null)
    setName(bundle?.name ?? '')
    setColor(bundle?.color ?? 0)
    setPicked(new Set(bundle ? bundleDocs(bundle, docs).map(docKey) : []))
    setError('')
    setConfirming(false)
  }

  async function save() {
    setBusy(true)
    setError('')
    try {
      const saved = await api<ChatBundle>('/library/bundles', {
        id: editing ?? undefined,
        name,
        color,
        members: [...new Set(docs.map(docKey).filter(k => picked.has(k)))],
      })
      queryClient.setQueryData<ChatBundle[]>(['chat-bundles'], list => [...(list ?? []).filter(b => b.id !== saved.id), saved].sort((a, b) => a.name.localeCompare(b.name)))
      setEditing(saved.id)
      onSaved?.(saved)
      if (members || createNew) onClose()
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    if (!editing) return
    setBusy(true)
    try {
      await api('/library/bundles/' + editing + '/delete', {})
      queryClient.setQueryData<ChatBundle[]>(['chat-bundles'], list => list?.filter(b => b.id !== editing))
      onDeleted?.(editing)
      edit(null)
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setBusy(false)
    }
  }

  const unchanged = !!current
    && name.trim() === current.name
    && color === (current.color ?? 0)
    && [...new Set(bundleDocs(current, docs).map(docKey))].sort().join() === [...picked].sort().join()
  return <Modal title={t('bundleTitle')} onClose={onClose} wide>
    <div className="bundle-layout">
      <aside className="bundle-list">
        <button type="button" className={'bundle-item new' + (editing === null ? ' on' : '')} onClick={() => edit(null)}>
          <FolderPlus size={14} aria-hidden="true" /> {t('bundleNew')}
        </button>
        {bundles.map(bundle => {
          return <button key={bundle.id} type="button" className={'bundle-item' + (bundle.id === editing ? ' on' : '')} onClick={() => edit(bundle)}>
            <FolderDot color={bundle.color ?? 0} size={14} />
            <span className="scope-name">{bundle.name}</span>
            <small>{t('scopeCount', { count: bundleDocs(bundle, docs).length })}</small>
            <MissingBadge count={missingOf(bundle, docs).length} />
          </button>
        })}
      </aside>
      <div className="bundle-edit">
        <label className="bundle-name">
          <span>{t('bundleName')}</span>
          <input value={name} maxLength={60} placeholder={t('bundleNamePlaceholder')} onChange={e => setName(e.target.value)} />
        </label>
        <div className="bundle-color-row" role="radiogroup" aria-label={t('folderColor')}>
          {FOLDER_COLORS.map((hex, i) => <button
            key={hex}
            type="button"
            role="radio"
            aria-checked={color === i}
            aria-label={`${t('folderColor')} ${i + 1}`}
            className={'folder-color-dot' + (color === i ? ' on' : '')}
            style={{ '--dot': hex } as React.CSSProperties}
            onClick={() => setColor(i)}
          />)}
        </div>
        <label className="scope-search">
          <Search size={14} aria-hidden="true" />
          <input value={query} placeholder={t('scopeSearch')} aria-label={t('scopeSearch')} onChange={e => setQuery(e.target.value)} />
        </label>
        <div className="bundle-docs">
          {shown.map(doc => {
            const key = docKey(doc)
            return <label key={doc.doc_id} className={'scope-row check' + (picked.has(key) ? ' on' : '')}>
              <input type="checkbox" checked={picked.has(key)} onChange={() => setPicked(prev => {
                const next = new Set(prev)
                if (next.has(key)) next.delete(key)
                else next.add(key)
                return next
              })} />
              <DocTag doc={doc} />
              <span className="scope-name">{doc.title}</span>
            </label>
          })}
          {!shown.length && <p className="scope-empty">{t('scopeNoMatch')}</p>}
        </div>
        <small className="bundle-count">{t('scopeChecked', { count: picked.size })}</small>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="dialog-actions">
          {editing && (confirming
            ? <button type="button" className="button danger-fill" disabled={busy} onClick={() => void remove()}>{t('bundleDeleteConfirm')}</button>
            : <button type="button" className="button secondary danger me-auto" disabled={busy} onClick={() => setConfirming(true)}>
              <Trash2 size={14} aria-hidden="true" /> {t('bundleDelete')}
            </button>)}
          <button type="button" className="button secondary" onClick={onClose}>{t('close')}</button>
          <button type="button" className="button primary" disabled={busy || !name.trim() || !picked.size || unchanged} onClick={() => void save()}>
            {busy && <Loader2 size={14} className="spin" />} {t('save')}
          </button>
        </div>
      </div>
    </div>
  </Modal>
}
