import { AlertTriangle, FileUp, Link2, Loader2, Paperclip, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ChatAttachment } from './api'
import { useLang } from './i18n'

export type PendingAttachment = { id: string; name: string; error?: string }

/** The paperclip of the input bar: attach files or a link. */
export function AttachButton({ disabled, onFiles, onLink }: {
  disabled?: boolean
  onFiles: (files: File[]) => void
  onLink: (url: string) => Promise<void>
}) {
  const { t } = useLang()
  const [open, setOpen] = useState<'menu' | 'link' | null>(null)
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const away = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(null) }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [open])

  async function addLink() {
    if (!url.trim() || busy) return
    setBusy(true)
    setError('')
    try {
      await onLink(url.trim())
      setUrl('')
      setOpen(null)
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setBusy(false)
    }
  }

  return <div className="attach-box" ref={box} onKeyDown={e => { if (e.key === 'Escape' && open) { e.stopPropagation(); setOpen(null) } }}>
    <button type="button" className={'chat-attach-btn' + (open ? ' on' : '')} disabled={disabled} aria-haspopup="menu" aria-expanded={!!open}
      aria-label={t('attachAdd')} title={t('attachAdd')} onClick={() => setOpen(open ? null : 'menu')}>
      <Paperclip size={17} aria-hidden="true" />
    </button>
    <input ref={input} type="file" multiple hidden onChange={e => {
      const files = [...e.target.files ?? []]
      e.target.value = ''
      if (files.length) onFiles(files)
    }} />
    {open === 'menu' && <div className="attach-menu" role="menu">
      <button type="button" role="menuitem" onClick={() => { setOpen(null); input.current?.click() }}><FileUp size={15} aria-hidden="true" /> {t('attachFile')}</button>
      <button type="button" role="menuitem" onClick={() => { setError(''); setOpen('link') }}><Link2 size={15} aria-hidden="true" /> {t('attachLink')}</button>
    </div>}
    {/* Not a <form>: this sits inside the chat's form, and a nested form would send the chat instead. */}
    {open === 'link' && <div className="attach-menu link" role="group" aria-label={t('attachLink')}>
      <label>
        <span>{t('attachLink')}</span>
        <input type="url" autoFocus placeholder="https://" value={url} disabled={busy} onChange={e => setUrl(e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void addLink() } }} />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="attach-link-actions">
        <button type="button" className="button secondary" onClick={() => setOpen(null)}>{t('cancel')}</button>
        <button type="button" className="button primary" disabled={busy || !url.trim()} onClick={() => void addLink()}>{busy && <Loader2 size={14} className="spin" />} {t('attachAddLink')}</button>
      </div>
    </div>}
  </div>
}

/** What this conversation has attached, above the input. */
export function AttachList({ items, pending, disabled, onRemove, onDismiss }: {
  items: ChatAttachment[]
  pending: PendingAttachment[]
  disabled?: boolean
  onRemove: (num: number) => void
  onDismiss: (id: string) => void
}) {
  const { t } = useLang()
  if (!items.length && !pending.length) return null
  return <div className="attach-list" aria-label={t('attachListLabel')}>
    {items.map(item => <span key={item.num} className="attach-chip" title={item.url || item.name}>
      {item.kind === 'link' ? <Link2 size={13} aria-hidden="true" /> : <Paperclip size={13} aria-hidden="true" />}
      <b>F{item.num}</b>
      <span className="attach-name">{item.name}</span>
      <small>{t('attachChars', { count: item.chars.toLocaleString() })}</small>
      <button type="button" className="icon-button" disabled={disabled} aria-label={t('attachRemove', { name: item.name })} onClick={() => onRemove(item.num)}>
        <X size={13} />
      </button>
    </span>)}
    {pending.map(item => <span key={item.id} className={'attach-chip' + (item.error ? ' failed' : ' busy')} title={item.error}>
      {item.error ? <AlertTriangle size={13} aria-hidden="true" /> : <Loader2 size={13} className="spin" aria-hidden="true" />}
      <span className="attach-name">{item.name}</span>
      {item.error && <small className="attach-error" role="alert">{item.error}</small>}
      {item.error && <button type="button" className="icon-button" aria-label={t('close')} onClick={() => onDismiss(item.id)}><X size={13} /></button>}
    </span>)}
  </div>
}
