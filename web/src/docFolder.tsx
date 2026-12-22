import { useQueryClient } from '@tanstack/react-query'
import { FolderPlus, Loader2, Search, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { api, type DocFolder } from './api'
import { FOLDER_COLORS, FolderDot } from './chatFolder'
import { useLang } from './i18n'
import { docKey, type ScopeDoc } from './scope'
import { Modal } from './ui'

function matches(text: string, query: string) {
  return !query || text.toLocaleLowerCase().includes(query.toLocaleLowerCase())
}

/** Independent folder manager for organizing the Document Library (separate from AI Chat bundles). */
export function DocFolderDialog({
  docs,
  folders,
  members,
  initialFolderId,
  createNew,
  onClose,
  onSaved,
  onDeleted,
}: {
  docs: ScopeDoc[]
  folders: DocFolder[]
  members?: string[]
  initialFolderId?: string | null
  createNew?: boolean
  onClose: () => void
  onSaved?: (folder: DocFolder) => void
  onDeleted?: (id: string) => void
}) {
  const { t } = useLang()
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<string | null>(() => {
    if (createNew || members) return null
    if (initialFolderId && folders.some(f => f.id === initialFolderId)) return initialFolderId
    return folders[0]?.id ?? null
  })
  const current = folders.find(f => f.id === editing)
  const [name, setName] = useState(current?.name ?? '')
  const [color, setColor] = useState(current?.color ?? 0)
  const [picked, setPicked] = useState<Set<string>>(() => {
    if (members) return new Set(members)
    if (!current) return new Set()
    const present = new Set(docs.map(docKey))
    return new Set(current.members.filter(m => present.has(m)))
  })
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirming, setConfirming] = useState(false)

  const shown = useMemo(() => docs.filter(d => matches(d.title, query)), [docs, query])
  const docOwnerMap = useMemo(() => {
    const map = new Map<string, DocFolder>()
    for (const f of folders) {
      for (const m of f.members) map.set(m, f)
    }
    return map
  }, [folders])

  function edit(folder: DocFolder | null) {
    setEditing(folder?.id ?? null)
    setName(folder?.name ?? '')
    setColor(folder?.color ?? 0)
    if (folder) {
      const present = new Set(docs.map(docKey))
      setPicked(new Set(folder.members.filter(m => present.has(m))))
    } else {
      setPicked(new Set())
    }
    setError('')
    setConfirming(false)
  }

  async function save() {
    setBusy(true)
    setError('')
    try {
      const saved = await api<DocFolder>('/library/doc-folders', {
        id: editing ?? undefined,
        name,
        color,
        members: [...new Set(docs.map(docKey).filter(k => picked.has(k)))],
      })
      // Refresh whole list since moving a doc into this folder removes it from its previous folder.
      const refreshed = await api<DocFolder[]>('/library/doc-folders')
      queryClient.setQueryData<DocFolder[]>(['doc-folders'], refreshed)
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
      await api('/library/doc-folders/' + editing + '/delete', {})
      queryClient.setQueryData<DocFolder[]>(['doc-folders'], list => list?.filter(f => f.id !== editing))
      onDeleted?.(editing)
      edit(null)
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setBusy(false)
    }
  }

  const currentValidMembers = current
    ? [...new Set(docs.map(docKey).filter(k => current.members.includes(k)))].sort().join()
    : ''
  const unchanged = !!current
    && name.trim() === current.name
    && color === (current.color ?? 0)
    && currentValidMembers === [...picked].sort().join()

  return <Modal title={t('docFolderTitle')} onClose={onClose} wide>
    <div className="bundle-layout">
      <aside className="bundle-list">
        <button type="button" className={'bundle-item new' + (editing === null ? ' on' : '')} onClick={() => edit(null)}>
          <FolderPlus size={14} aria-hidden="true" /> {t('docFolderNew')}
        </button>
        {folders.map(folder => {
          const present = new Set(docs.map(docKey))
          const count = folder.members.filter(m => present.has(m)).length
          return <button key={folder.id} type="button" className={'bundle-item' + (folder.id === editing ? ' on' : '')} onClick={() => edit(folder)}>
            <FolderDot color={folder.color ?? 0} size={14} />
            <span className="scope-name">{folder.name}</span>
            <small>{t('scopeCount', { count })}</small>
          </button>
        })}
      </aside>
      <div className="bundle-edit">
        <label className="bundle-name">
          <span>{t('folderName')}</span>
          <input value={name} maxLength={60} placeholder={t('folderNamePlaceholder')} onChange={e => setName(e.target.value)} />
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
            const owner = docOwnerMap.get(key)
            const inOther = owner && owner.id !== editing
            return <label key={doc.doc_id} className={'scope-row check' + (picked.has(key) ? ' on' : '')}>
              <input type="checkbox" checked={picked.has(key)} onChange={() => setPicked(prev => {
                const next = new Set(prev)
                if (next.has(key)) next.delete(key)
                else next.add(key)
                return next
              })} />
              <span className={'scope-tag' + (doc.doc_kind === 'visual' ? ' visual' : '')}>
                {doc.doc_kind === 'visual' ? t('chatScopeVisual') : t('chatScopeDoc')}
              </span>
              <span className="scope-name">{doc.title}</span>
              {inOther && <small className="doc-other-folder" title={owner.name}>
                <FolderDot color={owner.color ?? 0} size={11} /> {owner.name}
              </small>}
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
              <Trash2 size={14} aria-hidden="true" /> {t('folderDelete')}
            </button>)}
          <button type="button" className="button secondary" onClick={onClose}>{t('close')}</button>
          <button type="button" className="button primary" disabled={busy || !name.trim() || unchanged} onClick={() => void save()}>
            {busy && <Loader2 size={14} className="spin" />} {t('save')}
          </button>
        </div>
      </div>
    </div>
  </Modal>
}
