import { Folder, Loader2, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { api, type ChatBundle, type ChatFolder } from './api'
import { useLang } from './i18n'
import { docKey, type ScopeDoc } from './scope'
import { Modal } from './ui'

export const FOLDER_COLORS = [
  '#086d55',
  '#4f46e5',
  '#d97706',
  '#e11d48',
  '#059669',
  '#0284c7',
  '#7c3aed',
  '#475569',
] as const

export function FolderDot({ color, size = 14 }: { color: number; size?: number }) {
  const fill = FOLDER_COLORS[color % FOLDER_COLORS.length] ?? FOLDER_COLORS[0]
  return <Folder size={size} aria-hidden="true" style={{ color: fill, flex: 'none' }} />
}

export function FolderDialog({
  folder,
  documents,
  bundles,
  onSaved,
  onDeleted,
  onClose,
}: {
  folder: ChatFolder | null
  documents: ScopeDoc[]
  bundles: ChatBundle[]
  onSaved: (saved: ChatFolder) => void
  onDeleted?: (id: string) => void
  onClose: () => void
}) {
  const { t } = useLang()
  const [name, setName] = useState(folder?.name ?? '')
  const [color, setColor] = useState(folder?.color ?? 0)
  const [instructions, setInstructions] = useState(folder?.instructions ?? '')
  const [defaultScope, setDefaultScope] = useState(folder?.default_scope ?? '')
  const [saving, setSaving] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [error, setError] = useState('')

  async function save() {
    if (!name.trim() || saving) return
    setSaving(true)
    setError('')
    try {
      const saved = await api<ChatFolder>('/library/folders', {
        id: folder?.id,
        name: name.trim(),
        color,
        instructions: instructions.trim(),
        default_scope: defaultScope,
      })
      onSaved(saved)
      onClose()
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setSaving(false)
    }
  }

  async function remove() {
    if (!folder || saving) return
    setSaving(true)
    setError('')
    try {
      await api('/library/folders/' + folder.id + '/delete', {})
      onDeleted?.(folder.id)
      onClose()
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setSaving(false)
    }
  }

  return <Modal title={folder ? t('folderEdit') : t('folderNew')} onClose={onClose}>
    <div className="folder-form">
      <label className="folder-field">
        <span>{t('folderName')}</span>
        <input
          autoFocus
          value={name}
          maxLength={60}
          placeholder={t('folderNamePlaceholder')}
          onChange={e => setName(e.target.value)}
          onKeyDown={e => {
            if (!e.nativeEvent.isComposing && e.key === 'Enter' && name.trim()) {
              e.preventDefault()
              void save()
            }
          }}
        />
      </label>
      <div className="folder-field">
        <span>{t('folderColor')}</span>
        <div className="folder-color-row" role="radiogroup" aria-label={t('folderColor')}>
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
      </div>
      <label className="folder-field">
        <span>{t('folderDefaultScope')}</span>
        <select value={defaultScope} onChange={e => setDefaultScope(e.target.value)}>
          <option value="">{t('folderDefaultScopeNone')}</option>
          <option value="none">{t('chatScopeNone')}</option>
          <option value="all">{t('chatScopeAll', { count: documents.length })}</option>
          {bundles.length > 0 && <optgroup label={t('scopeBundles')}>
            {bundles.map(b => <option key={b.id} value={'bundle:' + b.id}>{b.name}</option>)}
          </optgroup>}
          {documents.length > 0 && <optgroup label={t('scopeVideos')}>
            {documents.map(d => <option key={d.doc_id} value={'docs:' + JSON.stringify([docKey(d)])}>{d.title}</option>)}
          </optgroup>}
        </select>
      </label>
      <label className="folder-field">
        <span>{t('folderInstructions')}</span>
        <textarea
          rows={3}
          maxLength={2000}
          value={instructions}
          placeholder={t('chatInstructionsPlaceholder')}
          onChange={e => setInstructions(e.target.value)}
        />
        <small>{t('folderInstructionsHint')}</small>
      </label>
      {confirmDelete && <p className="folder-del-note">{t('folderDeleteConfirm')}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dialog-actions">
        {folder && (confirmDelete
          ? <button type="button" className="button danger-fill me-auto" disabled={saving} onClick={() => void remove()}>
            {t('folderDelete')}
          </button>
          : <button type="button" className="button secondary danger me-auto" disabled={saving} onClick={() => setConfirmDelete(true)}>
            <Trash2 size={14} aria-hidden="true" /> {t('folderDelete')}
          </button>)}
        <button type="button" className="button secondary" onClick={onClose}>{t('cancel')}</button>
        <button type="button" className="button primary" disabled={saving || !name.trim()} onClick={() => void save()}>
          {saving && <Loader2 size={14} className="spin" />} {t('save')}
        </button>
      </div>
    </div>
  </Modal>
}
