import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ExternalLink, Loader2, Send } from 'lucide-react'
import { useState } from 'react'
import { api, type ShareSummary, type ShareTarget } from './api'
import { type MessageKey, useLang } from './i18n'
import { Modal } from './ui'

const TARGETS: { id: ShareTarget; label: string; fields: { key: 'webhook' | 'token' | 'chat_id' | 'page'; label: MessageKey; secret?: boolean; placeholder: string }[]; help: MessageKey }[] = [
  { id: 'slack', label: 'Slack', help: 'shareHelpSlack', fields: [{ key: 'webhook', label: 'shareWebhook', secret: true, placeholder: 'https://hooks.slack.com/services/…' }] },
  { id: 'discord', label: 'Discord', help: 'shareHelpDiscord', fields: [{ key: 'webhook', label: 'shareWebhook', secret: true, placeholder: 'https://discord.com/api/webhooks/…' }] },
  { id: 'telegram', label: 'Telegram', help: 'shareHelpTelegram', fields: [
    { key: 'token', label: 'shareBotToken', secret: true, placeholder: '123456789:AA…' },
    { key: 'chat_id', label: 'shareChatId', placeholder: '123456789 / @channel' },
  ] },
  { id: 'notion', label: 'Notion', help: 'shareHelpNotion', fields: [
    { key: 'token', label: 'shareNotionToken', secret: true, placeholder: 'ntn_…' },
    { key: 'page', label: 'shareNotionPage', placeholder: 'https://www.notion.so/…' },
  ] },
]

/** Send one answer to a service the user connected. Each send is one press, to one place. */
export function ShareDialog({ title, markdown, raw, onClose }: { title: string; markdown: string; raw: string; onClose: () => void }) {
  const { t } = useLang()
  const queryClient = useQueryClient()
  const summary = useQuery({ queryKey: ['share'], queryFn: () => api<ShareSummary>('/share') })
  const [target, setTarget] = useState<ShareTarget>('slack')
  const [editing, setEditing] = useState(false)
  const [values, setValues] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState<'save' | 'send' | 'remove' | 'test' | null>(null)
  const [error, setError] = useState('')
  const [sent, setSent] = useState<{ target: ShareTarget; parts: number; url: string; audio: '' | 'sent' | 'too_big'; skipped: number } | null>(null)
  const [tested, setTested] = useState<{ target: ShareTarget; url: string } | null>(null)
  const spec = TARGETS.find(x => x.id === target)!
  const state = summary.data?.[target]
  const setup = editing || (summary.isSuccess && !state?.ready)
  const hasAudio = /```podcast/.test(raw)

  function pick(id: ShareTarget) {
    setTarget(id)
    setEditing(false)
    setValues({})
    setError('')
    setSent(null)
    setTested(null)
  }

  async function run(kind: 'save' | 'send' | 'remove' | 'test') {
    setBusy(kind)
    setError('')
    setTested(null)
    try {
      if (kind === 'send') {
        setSent({ target, ...await api<{ parts: number; url: string; audio: '' | 'sent' | 'too_big'; skipped: number }>('/share/send', { target, title, markdown, raw }) })
      } else if (kind === 'test') {
        setTested({ target, ...await api<{ url: string }>('/share/test', { target, message: t('shareTestMessage') }) })
      } else {
        const next = await api<ShareSummary>('/share/' + kind, { target, ...values })
        queryClient.setQueryData(['share'], next)
        setEditing(false)
        setValues({})
      }
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setBusy(null)
    }
  }

  return <Modal title={t('shareTitle')} onClose={onClose}>
    <div className="share-targets" role="tablist" aria-label={t('shareTitle')}>
      {TARGETS.map(x => <button key={x.id} type="button" role="tab" aria-selected={x.id === target} className={x.id === target ? 'on' : ''} onClick={() => pick(x.id)}>
        {x.label}{summary.data?.[x.id]?.ready && <Check size={13} aria-label={t('shareReady')} />}
      </button>)}
    </div>
    {summary.isPending ? <p><Loader2 size={16} className="spin" /></p> : setup ? <div className="share-setup">
      <p className="guide-help">{t(spec.help)}</p>
      {spec.fields.map(field => <label key={field.key}>
        <span>{t(field.label)}</span>
        <input type={field.secret ? 'password' : 'text'} autoComplete="off" spellCheck={false} value={values[field.key] ?? ''}
          placeholder={state?.ready && field.secret ? t('shareKeepSecret', { masked: state[field.key] ?? '' }) : state?.[field.key] ?? field.placeholder}
          onChange={e => setValues(v => ({ ...v, [field.key]: e.target.value }))} />
      </label>)}
      <p className="share-note">{t('shareStoredLocally')}</p>
    </div> : <div className="share-ready">
      <p>{t('shareReadyTo', { name: spec.label })} <button type="button" className="link-button" onClick={() => setEditing(true)}>{t('shareChange')}</button>
        <button type="button" className="link-button" disabled={!!busy} onClick={() => void run('test')}>
          {busy === 'test' && <Loader2 size={12} className="spin" />} {target === 'notion' ? t('shareTestNotion') : t('shareTest')}
        </button></p>
      <p className="share-note">{t('shareLimits')}</p>
      {hasAudio && <p className="share-note">{target === 'telegram' || target === 'discord' ? t('shareAudioYes') : t('shareAudioNo')}</p>}
    </div>}
    {tested && tested.target === target && <p className="share-done" role="status">
      <Check size={15} aria-hidden="true" /> {t('shareTestOk')}
      {tested.url && <> <a href={tested.url} target="_blank" rel="noreferrer"><ExternalLink size={13} aria-hidden="true" /> {t('shareOpenPage')}</a></>}
    </p>}
    {sent && sent.target === target && <>
      <p className="share-done" role="status">
        <Check size={15} aria-hidden="true" /> {t('shareSent')}
        {sent.audio === 'sent' && <> · {t('shareAudioSent')}</>}
        {sent.url && <> <a href={sent.url} target="_blank" rel="noreferrer"><ExternalLink size={13} aria-hidden="true" /> {t('shareOpenPage')}</a></>}
      </p>
      {sent.audio === 'too_big' && <p className="share-note">{t('shareAudioTooBig')}</p>}
      {sent.skipped > 0 && <p className="share-note">{t('shareSkipped', { count: sent.skipped })}</p>}
    </>}
    {error && <p className="error" role="alert">{error}</p>}
    <div className="dialog-actions">
      {setup && state?.ready && <button type="button" className="button secondary danger me-auto" disabled={!!busy} onClick={() => void run('remove')}>{t('shareRemove')}</button>}
      <button type="button" className="button secondary" onClick={onClose}>{t('close')}</button>
      {setup
        ? <button type="button" className="button primary" disabled={!!busy || (!state?.ready && spec.fields.some(f => !values[f.key]?.trim()))} onClick={() => void run('save')}>
          {busy === 'save' && <Loader2 size={14} className="spin" />} {t('save')}
        </button>
        : <button type="button" className="button primary" disabled={!!busy} onClick={() => void run('send')}>
          {busy === 'send' ? <Loader2 size={14} className="spin" /> : <Send size={14} aria-hidden="true" />} {t('shareSend', { name: spec.label })}
        </button>}
    </div>
  </Modal>
}
