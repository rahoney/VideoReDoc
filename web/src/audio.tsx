import { Cpu, Download, Headphones, RotateCcw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import { downloadBlob, fileName } from './export'
import { useLang, type MessageKey } from './i18n'

/** Audio made from a chat: the model writes a script (an overview, briefing, interview or debate) and the app speaks
 * it with a local voice model, or the speech API chosen in the chat settings, one voice per speaker. */

export type AudioFormat = 'overview' | 'briefing' | 'interview' | 'debate'
type Speaker = 'A' | 'B' | 'C'
export type Podcast = { format: AudioFormat; title: string; lines: { speaker: Speaker; text: string }[] }

/** Each format's speakers and how the script names them; the server gives each its own voice. */
const ROLES: Record<AudioFormat, Partial<Record<Speaker, MessageKey>>> = {
  overview: { A: 'audioHostA', B: 'audioHostB' },
  briefing: { A: 'audioRoleNarrator' },
  interview: { A: 'audioRoleInterviewer', B: 'audioRoleGuest' },
  debate: { A: 'audioRoleModerator', B: 'audioRolePanel1', C: 'audioRolePanel2' },
}
const TITLES: Record<AudioFormat, MessageKey> = {
  overview: 'taskAudio', briefing: 'taskAudioBriefing', interview: 'taskAudioInterview', debate: 'taskAudioDebate',
}
type AudioStatus = {
  key: string; state: 'queued' | 'waiting' | 'running' | 'done' | 'error' | 'missing'; done: number; total: number; error: string; ahead: number
  /** Who speaks it: the local voices, or a speech API (named by `label`). */
  engine?: 'local' | 'api'; label?: string; local_available?: boolean
}

export function parsePodcast(code: string): Podcast | undefined {
  const text = code.trim()
  for (const candidate of [text, text.slice(text.indexOf('{'), text.lastIndexOf('}') + 1)]) {
    try {
      const value = JSON.parse(candidate) as { format?: unknown; title?: unknown; lines?: unknown }
      if (!value || !Array.isArray(value.lines)) continue
      const named = String(value.format ?? '').trim().toLowerCase()
      const format = (named in ROLES ? named : 'overview') as AudioFormat
      const lines = value.lines
        .map(line => (line ?? {}) as { speaker?: unknown; text?: unknown })
        .map(line => {
          const speaker = String(line.speaker ?? '').trim().toUpperCase() as Speaker
          return { speaker: ROLES[format][speaker] ? speaker : 'A' as const, text: String(line.text ?? '').trim() }
        })
        .filter(line => line.text)
      if (lines.length) return { format, title: typeof value.title === 'string' ? value.title.trim() : '', lines }
    } catch { /* try the next form */ }
  }
  return undefined
}

/** The script as Markdown, its speakers named by role: for exports, which have no player. */
export function podcastAsText(code: string, name?: (key: MessageKey) => string): string | undefined {
  const spec = parsePodcast(code)
  if (!spec) return undefined
  const role = (speaker: Speaker) => name ? name(ROLES[spec.format][speaker] ?? 'audioHostA') : speaker
  return [spec.title && `**${spec.title}**`, ...spec.lines.map(line => `- **${role(line.speaker)}**: ${line.text}`)].filter(Boolean).join('\n')
}

export function AudioOverview({ code, streaming }: { code: string; streaming?: boolean }) {
  const { t } = useLang()
  const spec = streaming ? undefined : parsePodcast(code)
  const [status, setStatus] = useState<AudioStatus>()
  const [error, setError] = useState('')
  const [url, setUrl] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [local, setLocal] = useState(false)
  const blob = useRef<Blob | null>(null)
  const body = spec && JSON.stringify(spec)

  // Ask for the audio once the script is complete: the server knows a script it has spoken before.
  useEffect(() => {
    if (!body) return
    let stopped = false
    let timer = 0
    const follow = (next: AudioStatus) => {
      if (stopped) return
      setStatus(next)
      if (next.state === 'done') {
        void fetch(`/api/library/audio/${next.key}.mp3`).then(r => r.ok ? r.blob() : Promise.reject(new Error(r.statusText || String(r.status)))).then(file => {
          if (stopped) return
          blob.current = file
          setUrl(URL.createObjectURL(file))
        }).catch(e => !stopped && setError(String(e)))
      } else if (next.state !== 'error' && next.state !== 'missing') {
        timer = window.setTimeout(() => void api<AudioStatus>(`/library/audio/${next.key}`).then(follow).catch(e => !stopped && setError(String(e.message ?? e))), 2000)
      }
    }
    setError('')
    void api<AudioStatus>('/library/audio', { script: JSON.parse(body), ...(local ? { engine: 'local' } : {}) }).then(follow).catch(e => !stopped && setError(String(e.message ?? e)))
    return () => { stopped = true; window.clearTimeout(timer) }
  }, [body, attempt, local])
  useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])

  if (!spec) return streaming ? <div className="visual-pending">{t('chatVisualPending')}</div> : <pre><code>{code}</code></pre>
  const failed = error || (status?.state === 'error' ? status.error : '')
  const missing = !url && !failed && status?.state === 'missing'
  const percent = status?.total ? Math.round(status.done / status.total * 100) : 0
  return <div className="study-block audio-block">
    <div className="study-head">
      <Headphones size={17} aria-hidden="true" className="audio-icon" />
      <strong>{spec.title || t(TITLES[spec.format])}</strong>
      {status?.engine && <span className="audio-engine-tag" title={t('audioEngineLabel')}>
        <Cpu size={12} aria-hidden="true" /> {status.engine === 'api' ? status.label || t('audioEngineApi') : t('audioEngineLocal')}
      </span>}
      {url && <button type="button" className="study-tool" onClick={() => blob.current && downloadBlob(blob.current, fileName(spec.title, 'audio-' + spec.format) + '.mp3')}>
        <Download size={14} aria-hidden="true" /> {t('audioDownload')}
      </button>}
    </div>
    {url ? <audio className="audio-player" controls preload="metadata" src={url} />
      : failed || missing ? <div className="audio-status audio-error">
        <span>{failed ? `${t('audioFailed')}: ${failed}` : t('audioFailed')}</span>
        <span className="audio-error-actions">
          <button type="button" className="study-tool" onClick={() => setAttempt(n => n + 1)}><RotateCcw size={14} aria-hidden="true" /> {t('audioRetry')}</button>
          {status?.engine === 'api' && status.local_available && <button type="button" className="study-tool" onClick={() => { setLocal(true); setAttempt(n => n + 1) }}>
            <Cpu size={14} aria-hidden="true" /> {t('audioRetryLocal')}
          </button>}
        </span>
      </div>
      : <div className="audio-status">
        <span>{status?.state === 'waiting' ? t('audioWaiting')
          : status?.state === 'running' && status.total ? t('audioMaking', { done: status.done, total: status.total })
          : status?.state === 'queued' && status.ahead ? t('audioQueued', { n: status.ahead })
          : t('audioStarting')}</span>
        <div className="audio-bar"><i style={{ width: `${Math.max(percent, status?.state === 'running' ? 3 : 0)}%` }} /></div>
      </div>}
    <details className="audio-script">
      <summary>{t('audioScript', { n: spec.lines.length })}</summary>
      <ol>
        {spec.lines.map((line, i) => <li key={i} className={'audio-line audio-' + line.speaker}>
          <b>{t(ROLES[spec.format][line.speaker] ?? 'audioHostA')}</b><span>{line.text}</span>
        </li>)}
      </ol>
    </details>
  </div>
}
