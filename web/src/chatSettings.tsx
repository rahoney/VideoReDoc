import { useQueryClient } from '@tanstack/react-query'
import { AudioLines, Check, ChevronDown, Loader2, ScrollText } from 'lucide-react'
import { useState } from 'react'
import { api, type AudioApiKind, type AudioRole, type AudioSettings, type Settings } from './api'
import { type MessageKey, useLang } from './i18n'
import { Modal } from './ui'

/** The longest chat instructions the server keeps (jobs.CHAT_INSTRUCTIONS_MAX). */
export const INSTRUCTIONS_MAX = 2000

const KINDS: { id: AudioApiKind; label: string; help: MessageKey; keyHint: string }[] = [
  { id: 'openai', label: 'OpenAI', help: 'audioApiHelpOpenai', keyHint: 'sk-…' },
  { id: 'gemini', label: 'Gemini', help: 'audioApiHelpGemini', keyHint: 'AIza…' },
  { id: 'elevenlabs', label: 'ElevenLabs', help: 'audioApiHelpElevenlabs', keyHint: 'sk_…' },
]
/** The local voice set's three voices, named by the roles the app shows for them. */
const ROLE_NAMES: Record<AudioRole, MessageKey> = { anchor_m: 'audioRoleNarrator', panel_m: 'audioRolePanel1', panel_f: 'audioRolePanel2' }

/** Settings for every AI chat: the user's instructions, and how audio overviews are spoken. */
export function ChatSettingsDialog({ settings, onClose }: { settings?: Settings; onClose: () => void }) {
  const { t } = useLang()
  const queryClient = useQueryClient()
  const initial = settings?.chat_instructions ?? ''
  const [text, setText] = useState(initial)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const changed = text.trim() !== initial.trim()

  async function save() {
    setSaving(true)
    setError('')
    try {
      queryClient.setQueryData(['settings'], await api<Settings>('/settings', { chat_instructions: text }))
      onClose()
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setSaving(false)
    }
  }

  return <Modal title={t('chatSettings')} onClose={onClose}>
    <section className="chat-settings-section">
      <h3><ScrollText size={15} aria-hidden="true" /> {t('chatInstructions')}</h3>
      <p className="guide-help">{t('chatInstructionsHelp')}</p>
      <textarea className="guide-input" rows={7} maxLength={INSTRUCTIONS_MAX} value={text}
        placeholder={t('chatInstructionsPlaceholder')} onChange={e => setText(e.target.value)} />
      <div className="guide-meta">
        <span className={text.length >= INSTRUCTIONS_MAX ? 'full' : ''}>
          {t('chatInstructionsCount', { count: text.length.toLocaleString(), max: INSTRUCTIONS_MAX.toLocaleString() })}
        </span>
        {text && <button type="button" className="guide-clear" onClick={() => setText('')}>{t('chatInstructionsClear')}</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </section>
    {settings?.audio && <AudioSettingsSection audio={settings.audio} />}
    <div className="dialog-actions">
      <button type="button" className="button secondary" onClick={onClose}>{changed ? t('cancel') : t('close')}</button>
      <button type="button" className="button primary" disabled={saving || !changed} onClick={() => void save()}>
        {saving && <Loader2 size={14} className="spin" />} {t('chatInstructionsSave')}
      </button>
    </div>
  </Modal>
}

function AudioSettingsSection({ audio }: { audio: AudioSettings }) {
  const { t } = useLang()
  const queryClient = useQueryClient()
  const saved = audio.api
  const [editing, setEditing] = useState(!saved)
  const [kind, setKind] = useState<AudioApiKind>(saved?.kind ?? 'openai')
  const [key, setKey] = useState('')
  const [model, setModel] = useState(saved?.model ?? '')
  const [baseUrl, setBaseUrl] = useState(saved?.base_url ?? '')
  const [voices, setVoices] = useState<Record<AudioRole, string>>(saved?.voices ?? { anchor_m: '', panel_m: '', panel_f: '' })
  const [busy, setBusy] = useState<'save' | 'test' | 'delete' | 'engine' | null>(null)
  const [error, setError] = useState('')
  const [checked, setChecked] = useState<{ ok: boolean; error: string; elapsed_ms: number } | null>(null)
  const spec = KINDS.find(k => k.id === kind)!
  const defaults = audio.defaults[kind]
  const endpoint = baseUrl.trim().replace(/\/+$/, '') || defaults.base_url
  const keyKept = saved?.kind === kind && saved.has_key && endpoint === (saved.base_url || defaults.base_url)

  function pick(next: AudioApiKind) {
    setKind(next)
    const same = saved?.kind === next
    setModel(same ? saved?.model ?? '' : '')
    setBaseUrl(same ? saved?.base_url ?? '' : '')
    setVoices(same && saved ? saved.voices : { anchor_m: '', panel_m: '', panel_f: '' })
    setKey('')
    setError('')
    setChecked(null)
  }

  async function run(action: 'save' | 'test' | 'delete' | 'engine', engine?: 'local' | 'api') {
    setBusy(action)
    setError('')
    if (action !== 'engine') setChecked(null)
    try {
      if (action === 'engine') {
        queryClient.setQueryData(['settings'], await api<Settings>('/settings', { audio_engine: engine }))
      } else if (action === 'delete') {
        queryClient.setQueryData(['settings'], await api<Settings>('/audio-api/delete', {}))
        setEditing(true)
        setKind('openai')
        setModel('')
        setBaseUrl('')
        setVoices({ anchor_m: '', panel_m: '', panel_f: '' })
        setKey('')
        setError('')
        setChecked(null)
      } else {
        const reply = await api<{ result: { ok: boolean; error: string; elapsed_ms: number }; settings: Settings }>(
          action === 'save' ? '/audio-api/save' : '/audio-api/test',
          action === 'save' ? { kind, api_key: key, model, base_url: baseUrl, voices } : {})
        queryClient.setQueryData(['settings'], reply.settings)
        setChecked(reply.result)
        if (action === 'save') {
          setKey('')
          setEditing(false)
        }
      }
    } catch (err) {
      setError(String((err as Error).message ?? err))
    } finally {
      setBusy(null)
    }
  }

  const apiReady = !!saved && audio.api_checked
  return <section className="chat-settings-section">
    <h3><AudioLines size={15} aria-hidden="true" /> {t('audioSettings')}</h3>
    <p className="guide-help">{t('audioSettingsHelp')}</p>
    <div className="audio-engine" role="radiogroup" aria-label={t('audioEngine')}>
      <button type="button" role="radio" aria-checked={audio.engine === 'local'} className={audio.engine === 'local' ? 'on' : ''}
        disabled={!!busy} onClick={() => audio.engine !== 'local' && void run('engine', 'local')}>
        <strong>{t('audioEngineLocalSwitch')}</strong>
        <small>{audio.local_available ? t('audioEngineLocalNote') : t('audioEngineLocalMissing')}</small>
      </button>
      <button type="button" role="radio" aria-checked={audio.engine === 'api'} className={audio.engine === 'api' ? 'on' : ''}
        disabled={!!busy || !apiReady} title={apiReady ? undefined : t('audioEngineApiLocked')}
        onClick={() => audio.engine !== 'api' && void run('engine', 'api')}>
        <strong>{t('audioEngineApi')}</strong>
        <small>{apiReady ? saved?.label : t('audioEngineApiNote')}</small>
      </button>
    </div>

    {!editing && saved ? <div className="audio-api-card">
      <p>
        <b>{saved.label}</b>
        {audio.api_checked
          ? <span className="audio-api-ok"><Check size={13} aria-hidden="true" /> {t('audioApiChecked')}</span>
          : <span className="audio-api-warn">{t('audioApiUnchecked')}</span>}
      </p>
      <p className="share-note">{t('audioApiKey')}: {saved.key_masked || '—'}</p>
      <p className="audio-api-actions">
        <button type="button" className="link-button" disabled={!!busy} onClick={() => setEditing(true)}>{t('audioApiEdit')}</button>
        <button type="button" className="link-button" disabled={!!busy} onClick={() => void run('test')}>
          {busy === 'test' && <Loader2 size={12} className="spin" />} {t('audioApiTest')}
        </button>
        <button type="button" className="link-button danger" disabled={!!busy} onClick={() => void run('delete')}>
          {busy === 'delete' && <Loader2 size={12} className="spin" />} {t('audioApiDelete')}
        </button>
      </p>
    </div> : <div className="share-setup audio-api-form">
      <div className="share-targets" role="tablist" aria-label={t('audioApiService')}>
        {KINDS.map(k => <button key={k.id} type="button" role="tab" aria-selected={k.id === kind} className={k.id === kind ? 'on' : ''}
          onClick={() => pick(k.id)}>{k.label}</button>)}
      </div>
      <p className="share-note">{t(spec.help)}</p>
      <label>
        <span>{t('audioApiKey')}</span>
        <input type="password" dir="ltr" autoComplete="off" spellCheck={false} value={key} onChange={e => setKey(e.target.value)}
          placeholder={keyKept ? t('shareKeepSecret', { masked: saved?.key_masked ?? '' }) : spec.keyHint} />
      </label>
      <label>
        <span>{t('audioApiModel')}</span>
        <input type="text" dir="ltr" autoComplete="off" spellCheck={false} value={model} onChange={e => setModel(e.target.value)}
          placeholder={defaults.model} />
      </label>
      {kind === 'openai' && <label>
        <span>{t('audioApiBaseUrl')}</span>
        <input type="text" dir="ltr" autoComplete="off" spellCheck={false} value={baseUrl} onChange={e => setBaseUrl(e.target.value)}
          placeholder={defaults.base_url} />
      </label>}
      <details className="audio-voices">
        <summary><ChevronDown size={14} aria-hidden="true" /> {t('audioVoices')}</summary>
        <p className="share-note">{t(kind === 'elevenlabs' ? 'audioVoicesHelpId' : 'audioVoicesHelp')}</p>
        {(Object.keys(ROLE_NAMES) as AudioRole[]).map(role => <label key={role}>
          <span>{t(ROLE_NAMES[role])}</span>
          <input type="text" dir="ltr" autoComplete="off" spellCheck={false} value={voices[role]} placeholder={defaults.voices[role]}
            onChange={e => setVoices(v => ({ ...v, [role]: e.target.value }))} />
        </label>)}
      </details>
      <p className="share-note">{t('audioApiPrivacy')}</p>
      <p className="audio-api-actions">
        {saved && <button type="button" className="link-button" disabled={!!busy} onClick={() => { pick(saved.kind); setEditing(false) }}>{t('cancel')}</button>}
        <button type="button" className="button secondary" disabled={!!busy || (!key.trim() && !keyKept && !(kind === 'openai' && /^https?:\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]|host\.docker\.internal)(:|\/|$)/i.test(baseUrl.trim())))}
          onClick={() => void run('save')}>
          {busy === 'save' && <Loader2 size={14} className="spin" />} {t('audioApiSaveTest')}
        </button>
      </p>
    </div>}
    {busy === 'save' || busy === 'test' ? <p className="share-note" role="status">{t('audioApiTesting')}</p> : null}
    {checked && (checked.ok
      ? <p className="share-done" role="status"><Check size={15} aria-hidden="true" /> {t('audioApiTestOk', { s: (checked.elapsed_ms / 1000).toFixed(1) })}</p>
      : <p className="error" role="alert">{t('audioApiTestFailed')}: {checked.error}</p>)}
    {error && <p className="error" role="alert">{error}</p>}
  </section>
}
