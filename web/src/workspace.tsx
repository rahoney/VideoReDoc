import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronDown, Download, FilePlus2, FileText, FolderOpen, HardDrive, History, Image as ImageIcon, Layers3, LayoutTemplate, Link2, Loader2, Pencil, Play, RotateCcw, Square, Subtitles, Trash2, UploadCloud, X } from 'lucide-react'
import { type FormEvent, useEffect, useRef, useState } from 'react'
import { api, clock, sizeLabel, upload, type DocumentTagCatalog, type DocumentTags, type PreflightResult, type ReusableSource, type Settings, type YouTubeDownloadStatus, type YouTubeProbeResult, type YtDlpStatus } from './api'
import {
  type Lang,
  OUTPUT_LANGUAGE_CODES,
  SPEECH_LANGUAGE_CODES,
  formatLanguageName,
  normalizeOutputLangCode,
  translateAudioDesc,
  translateJobState,
  translateStage,
  translateTag,
  useLang,
} from './i18n'
import { Modal } from './ui'

type OutputMode = 'document' | 'subtitle' | 'visual'
type Stage = { state: string; done: number | null; total: number | null; at: number; started: number }
type Job = {
  id: string; name: string; state: string; started?: number; updated?: number; heartbeat?: number;
  destination?: string; work_directory?: string; cleaned?: number; bytes?: number | null; error?: string;
  progress: Record<string, Stage>
  output_mode?: OutputMode; subtitle_filename?: string
  synthesis_label?: string; prepare_only?: boolean; language?: string; output_language?: string; ocr_language?: string
  document_tags?: DocumentTags
  bars?: { complete: number; total: number; label: string; done: number | null; count: number | null }
}

const STAGE_LOG_ORDER: Record<OutputMode, string[]> = {
  document: ['화면 캡처', '음성 전사', 'OCR', '화면 분류', '화면 의미 분석', '최종 문서 정리', '근거 확인', '최종 저장'],
  visual: ['화면 캡처', '음성 전사', 'OCR', '화면 분류', '시각화 문서 정리', '최종 저장'],
  subtitle: ['음성 전사', '자막 번역', '최종 저장'],
}

function jobMetaParts(job: Job, mode: OutputMode, lang: Lang, autoLabel: string): string[] {
  const parts: string[] = []
  const showModel = mode === 'subtitle'
    ? job.output_language !== 'original' && Boolean(job.synthesis_label)
    : Boolean(job.synthesis_label)
  if (showModel && job.synthesis_label) parts.push(job.synthesis_label)
  const src = job.language ? (job.language === 'auto' ? autoLabel : formatLanguageName(job.language, lang)) : ''
  const dst = job.output_language ? formatLanguageName(job.output_language, lang) : ''
  if (src && dst) parts.push(`${src} → ${dst}`)
  else if (dst) parts.push(dst)
  else if (src) parts.push(src)
  if (mode !== 'subtitle' && job.document_tags) {
    const { format, topics, screens } = job.document_tags
    if (format) parts.push(translateTag(format, format, lang))
    for (const topic of topics ?? []) parts.push(translateTag(topic, topic, lang))
    for (const screen of screens ?? []) parts.push(translateTag(screen, screen, lang))
  }
  return parts
}

const extensions = /\.(mp4|mov|mkv|webm|avi|m4v|mpeg|mpg|mts|m2ts)$/i
const pendingKey = 'videoknow-pending'
const modeKey = 'videoredoc-mode'
const MAX_TOPICS = 4
const MAX_SCREENS = 3
class DownloadCancelled extends Error {}

function errorText(err: unknown): string {
  if (err instanceof Error) return err.message
  return String(err).replace(/^Error:\s*/, '')
}

function splitVideoTitle(name: string): { stem: string; ext: string } {
  const match = name.match(extensions)
  if (!match) return { stem: name, ext: '.mp4' }
  return { stem: name.slice(0, -match[0].length), ext: match[0] }
}

function sanitizeVideoTitle(raw: string): string {
  return raw
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^[ .]+|[ .]+$/g, '')
    .slice(0, 90)
}

type Draft = {
  id: string; name: string; originalFileName?: string; video?: File; srt?: File; srtName?: string
  youtubeUrl?: string; durationSec?: number | null; estimatedSize?: number | null
  reusableSourceJobId?: string; reusableSize?: number; reusablePastModes?: string[]
  error?: string; notice?: string; options?: Partial<Options>; registered?: boolean
}
type Options = {
  output_mode: OutputMode
  language: string; output_language: string; output_language_manual?: boolean; ocr_language: string
  profile: string; audio_preset: string; sample_seconds: number | null
  ko_correction: boolean; use_local_stt: boolean; prepare_only: boolean; document_tags: DocumentTags
}
const emptyTags: DocumentTags = { topics: [], format: null, screens: [] }
const initialOptions: Options = {
  output_mode: 'document',
  language: 'auto', output_language: 'en', output_language_manual: false, ocr_language: 'auto',
  profile: 'general', audio_preset: 'clean', sample_seconds: null,
  ko_correction: false, use_local_stt: true, prepare_only: false, document_tags: emptyTags,
}
function loadMode(): OutputMode {
  try {
    const saved = localStorage.getItem(modeKey)
    if (saved === 'subtitle' || saved === 'visual') return saved
    return 'document'
  } catch {
    return 'document'
  }
}
function normalizeOptions(options: Partial<Options> | undefined, uiLang: Lang, fallbackMode: OutputMode = 'document'): Options {
  const mode: OutputMode = options?.output_mode === 'subtitle'
    ? 'subtitle'
    : options?.output_mode === 'visual'
      ? 'visual'
      : options?.output_mode === 'document'
        ? 'document'
        : fallbackMode
  const rawTopics = options?.document_tags?.topics ?? []
  const rawScreens = options?.document_tags?.screens ?? []
  const topics = rawTopics.includes('general') ? ['general'] : rawTopics.slice(0, MAX_TOPICS)
  const screens = rawScreens.includes('general') ? ['general'] : rawScreens.slice(0, MAX_SCREENS)
  const rawOutputLang = options?.output_language
  let manualCode: string | null = null
  if (options?.output_language_manual) {
    if (mode === 'subtitle' && rawOutputLang === 'original') {
      manualCode = 'original'
    } else {
      manualCode = normalizeOutputLangCode(rawOutputLang)
    }
  }
  const manual = Boolean(manualCode)
  return {
    ...initialOptions,
    ...options,
    output_mode: mode,
    output_language: manualCode ?? uiLang,
    output_language_manual: manual,
    ocr_language: 'auto',
    profile: 'general',
    ko_correction: false,
    prepare_only: false,
    sample_seconds: mode === 'subtitle' ? null : (options?.sample_seconds ?? null),
    document_tags: {
      topics,
      format: options?.document_tags?.format ?? null,
      screens,
    },
  }
}
function toApiOptions(options: Options, synthesisProfile: string) {
  const { output_language_manual: _ignored, ...rest } = options
  void _ignored
  return { ...rest, synthesis_profile: synthesisProfile }
}
function isOptionsComplete(options: Options): boolean {
  if (options.output_mode === 'subtitle') return true
  const tags = options.document_tags
  return Boolean(tags.format) && tags.topics.length > 0 && tags.screens.length > 0
}
function optionsMayNeedCli(options: Options): boolean {
  if (options.output_mode === 'document' || options.output_mode === 'visual') return true
  if (options.output_language === 'original') return false
  if (options.language !== 'auto' && options.language === options.output_language) return false
  return true
}
function loadPending(): Draft[] {
  try { return JSON.parse(localStorage.getItem(pendingKey) ?? '[]') } catch { return [] }
}
function windowsPath(path: string) {
  return path.replace(/^\/mnt\/([a-z])(?:\/|$)/, (_, drive: string) => drive.toUpperCase() + ':/').replace(/^(\w:.*)$/, value => value.replaceAll('/', '\\'))
}
const diskName = (path: string) => windowsPath(path).match(/^[A-Z]:/)?.[0] ?? (/^Mac/.test(navigator.platform) ? 'Mac' : 'WSL')
const canOpenDocument = (job: Job) => job.output_mode !== 'subtitle' && ['saved', 'existing', 'cleanup_failed', 'cleaning', 'document', 'export_queued', 'export_failed'].includes(job.state)
const canDownloadSubtitle = (job: Job) => job.output_mode === 'subtitle' && ['saved', 'cleanup_failed', 'cleaning', 'export_failed'].includes(job.state)
const canDelete = (job: Job) => !['queued', 'running', 'cancelling', 'cloud_queued', 'export_queued', 'cleaning'].includes(job.state)
const canCancelJob = (job: Job) => ['queued', 'running', 'cloud_queued', 'export_queued', 'cloud_wait'].includes(job.state)

export function Workspace({ settings, changingModel, onConnectAi }: {
  settings?: Settings; changingModel: boolean; onConnectAi: () => void
}) {
  const { lang, t } = useLang()
  const client = useQueryClient()
  const queue = useQuery({
    queryKey: ['jobs'],
    queryFn: () => api<Job[]>('/jobs'),
    refetchInterval: query => (query.state.data?.some(job => job.state === 'cancelling') ? 500 : 3000),
  })
  const jobs = queue.data ?? []
  const [drafts, setDrafts] = useState<Draft[]>(loadPending)
  const [intakeMode, setIntakeModeState] = useState<OutputMode>(loadMode)
  const [editing, setEditing] = useState<string>()
  const [renamingId, setRenamingId] = useState<string>()
  const [renameText, setRenameText] = useState('')
  const renameInputRef = useRef<HTMLInputElement>(null)
  const [drag, setDrag] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [confirm, setConfirm] = useState<'run' | 'cleanup' | 'missing-options' | null>(null)
  const [appliedAll, setAppliedAll] = useState(false)
  const [deleteTargets, setDeleteTargets] = useState<Job[] | null>(null)
  const [action, setAction] = useState<{ job: Job; type: 'resume' | 'export' | 'cancel' } | null>(null)
  const [exportName, setExportName] = useState('')
  const [editDestination, setEditDestination] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [intakeError, setIntakeError] = useState('')
  const intakeAlert = useRef<HTMLParagraphElement>(null)
  const [copy, setCopy] = useState<{ id: string; done: number; total: number; registered?: boolean; phase?: 'upload' | 'downloading' | 'merging' }>()
  const cancelledDownloads = useRef<Set<string>>(new Set())
  const fileInput = useRef<HTMLInputElement>(null)
  const [ytUrl, setYtUrl] = useState('')
  const [probingYt, setProbingYt] = useState(false)
  const [reusePick, setReusePick] = useState('')
  const [reuseOpen, setReuseOpen] = useState(false)
  const reuseBoxRef = useRef<HTMLDivElement>(null)
  const ytStatus = useQuery({
    queryKey: ['youtube-status'],
    queryFn: () => api<YtDlpStatus>('/youtube/status'),
  })
  const reusableQuery = useQuery({
    queryKey: ['reusable-sources'],
    queryFn: () => api<ReusableSource[]>('/reusable-sources'),
    refetchInterval: 10000,
  })
  const reusableSources = reusableQuery.data ?? []
  const selectedReuseSource = reusableSources.find(item => item.source_job_id === reusePick)

  useEffect(() => {
    if (!reuseOpen) return
    const onOutside = (event: MouseEvent) => {
      if (!reuseBoxRef.current?.contains(event.target as Node)) setReuseOpen(false)
    }
    document.addEventListener('mousedown', onOutside)
    return () => document.removeEventListener('mousedown', onOutside)
  }, [reuseOpen])

  function saveDrafts(next: Draft[]) {
    setDrafts(next)
    localStorage.setItem(
      pendingKey,
      JSON.stringify(next.map(({ id, name, originalFileName, srtName, youtubeUrl, durationSec, estimatedSize, reusableSourceJobId, reusableSize, reusablePastModes, options }) => ({
        id, name, originalFileName, srtName, youtubeUrl, durationSec, estimatedSize, reusableSourceJobId, reusableSize, reusablePastModes, options,
      }))),
    )
  }
  function setIntakeMode(next: OutputMode) {
    setIntakeModeState(next)
    try { localStorage.setItem(modeKey, next) } catch { /* ignore */ }
    if (drafts.length > 0) {
      saveDrafts(drafts.map(row => {
        const current = normalizeOptions(row.options, lang, intakeMode)
        const nextOutputLang = next !== 'subtitle' && current.output_language === 'original'
          ? lang
          : current.output_language
        const nextManual = next !== 'subtitle' && current.output_language === 'original'
          ? false
          : current.output_language_manual
        return {
          ...row,
          options: {
            ...current,
            output_mode: next,
            output_language: nextOutputLang,
            output_language_manual: nextManual,
          },
          error: undefined,
        }
      }))
    }
  }
  useEffect(() => {
    if (busy) return
    const known = new Set(queue.data?.map(job => job.id))
    const pending = drafts.filter(row => row.video || row.srt || !known.has(row.id))
    if (pending.length !== drafts.length) saveDrafts(pending)
  }, [queue.data, busy, drafts])
  useEffect(() => { if (intakeError) intakeAlert.current?.scrollIntoView({ block: 'nearest' }) }, [intakeError])
  function filesAdded(files: File[]) {
    const videos = files.filter(file => extensions.test(file.name))
    setIntakeError(files.length === videos.length ? '' : t('errSelectVideo'))
    saveDrafts([...drafts, ...videos.map(video => ({
      id: crypto.randomUUID().replaceAll('-', ''),
      name: video.name,
      originalFileName: video.name,
      video,
      options: { output_mode: intakeMode },
    }))])
  }
  function startRenameDraft(row: Draft) {
    setRenamingId(row.id)
    setRenameText(splitVideoTitle(row.name).stem)
    window.setTimeout(() => {
      renameInputRef.current?.focus()
      renameInputRef.current?.select()
    }, 0)
  }
  function commitRenameDraft(row: Draft) {
    const cleaned = sanitizeVideoTitle(renameText)
    if (cleaned) {
      const { ext } = splitVideoTitle(row.name)
      const nextName = cleaned + ext
      if (nextName !== row.name) {
        attach(row.id, { name: nextName })
      }
    }
    setRenamingId(undefined)
  }
  function attach(id: string, patch: Partial<Draft>) {
    setAppliedAll(false)
    saveDrafts(drafts.map(row => row.id === id ? { ...row, ...patch, error: undefined, notice: undefined } : row))
  }
  function applyOptionsToAll(source: Options) {
    saveDrafts(drafts.map(row => ({
      ...row,
      options: {
        ...source,
        document_tags: {
          format: source.document_tags.format,
          topics: [...source.document_tags.topics],
          screens: [...source.document_tags.screens],
        },
      },
      error: undefined,
    })))
    setAppliedAll(true)
  }
  function registeredDraft(row: Draft) {
    return row.registered || jobs.some(job => job.id === row.id)
  }
  async function discard(row: Draft) {
    try {
      if (!registeredDraft(row)) await api('/inputs/discard', { id: row.id })
      saveDrafts(drafts.filter(draft => draft.id !== row.id))
    } catch (err) { setIntakeError(String(err)) }
  }
  async function clearSubtitle(row: Draft) {
    try {
      if (!registeredDraft(row)) await api('/inputs/discard', { id: row.id })
      attach(row.id, { srt: undefined, srtName: undefined })
    } catch (err) { setIntakeError(String(err)) }
  }
  function checkStartModel() {
    if (!anyNeedsCli || model?.available) return true
    setConfirm(null)
    onConnectAi()
    return false
  }

  function renderPastModePills(modes: string[] | undefined) {
    if (!modes?.length) return null
    return <span className="reuse-mode-tags">
      {modes.map(m => (
        <span key={m}>{renderModePill(m === 'subtitle' ? 'subtitle' : m === 'visual' ? 'visual' : 'document')}</span>
      ))}
    </span>
  }

  function addReusableSource(event: FormEvent) {
    event.preventDefault()
    const picked = reusableSources.find(item => item.source_job_id === reusePick)
    if (!picked) return
    setIntakeError('')
    saveDrafts([...drafts, {
      id: crypto.randomUUID().replaceAll('-', ''),
      name: picked.name,
      reusableSourceJobId: picked.source_job_id,
      reusableSize: picked.size,
      reusablePastModes: picked.past_modes,
      options: { output_mode: intakeMode },
    }])
    setReusePick('')
    setReuseOpen(false)
  }

  async function addYoutubeUrl(event: FormEvent) {
    event.preventDefault()
    const raw = ytUrl.trim()
    if (!raw) return
    setProbingYt(true)
    setIntakeError('')
    try {
      const probed = await api<YouTubeProbeResult>('/youtube/probe', { url: raw })
      saveDrafts([...drafts, {
        id: crypto.randomUUID().replaceAll('-', ''),
        name: probed.display_name,
        youtubeUrl: probed.canonical_url,
        durationSec: probed.duration,
        estimatedSize: probed.reusable_size ?? probed.estimated_size,
        reusableSourceJobId: probed.reusable_job_id ?? undefined,
        reusableSize: probed.reusable_size ?? undefined,
        reusablePastModes: probed.reusable_past_modes?.length ? probed.reusable_past_modes : undefined,
        options: { output_mode: intakeMode },
      }])
      setYtUrl('')
    } catch (err) {
      setIntakeError(String(err))
    } finally {
      setProbingYt(false)
    }
  }

  async function cancelActiveDownload(id: string) {
    cancelledDownloads.current.add(id)
    try {
      await api('/youtube/download/' + id + '/cancel', {})
    } catch {
      /* ignore if already finished */
    }
  }

  async function downloadYoutubeDraft(draft: Draft) {
    cancelledDownloads.current.delete(draft.id)
    const start = await api<YouTubeDownloadStatus>('/youtube/download', {
      id: draft.id,
      url: draft.youtubeUrl,
      name: draft.name,
    })
    let current = start
    while (current.state === 'starting' || current.state === 'downloading' || current.state === 'merging') {
      if (cancelledDownloads.current.has(draft.id)) {
        throw new DownloadCancelled(t('ytDownloadCancelled'))
      }
      setCopy({
        id: draft.id,
        done: current.done_bytes,
        total: current.total_bytes || draft.estimatedSize || 0,
        phase: current.state === 'merging' ? 'merging' : 'downloading',
      })
      await new Promise(resolve => window.setTimeout(resolve, 400))
      if (cancelledDownloads.current.has(draft.id)) {
        throw new DownloadCancelled(t('ytDownloadCancelled'))
      }
      current = await api<YouTubeDownloadStatus>('/youtube/download/' + draft.id)
    }
    if (current.state === 'cancelled' || cancelledDownloads.current.has(draft.id)) {
      throw new DownloadCancelled(t('ytDownloadCancelled'))
    }
    if (current.state !== 'done') {
      throw new Error(current.error || '유튜브 다운로드에 실패했습니다.')
    }
    setCopy({
      id: draft.id,
      done: current.done_bytes,
      total: current.total_bytes || current.done_bytes,
      phase: 'downloading',
    })
  }

  async function launch() {
    if (!checkStartModel()) return
    const profileId = model?.id ?? settings?.synthesis_profile ?? 'codex'
    setBusy(true)
    setConfirm(null)
    setError('')
    setIntakeError('')
    let remaining = [...drafts]
    try {
      const readyToCheck = drafts.filter(draft => (draft.video || draft.youtubeUrl || draft.reusableSourceJobId) && (!draft.srtName || draft.srt))
      let preflight: PreflightResult | undefined
      if (readyToCheck.length > 0) {
        preflight = await api<PreflightResult>('/preflight', {
          items: readyToCheck.map(draft => {
            const opts = normalizeOptions(draft.options, lang, intakeMode)
            const isReusedOnly = Boolean(draft.reusableSourceJobId && !draft.video && !draft.youtubeUrl)
            return {
              id: draft.id,
              name: draft.name,
              size: (draft.video?.size ?? draft.reusableSize ?? draft.estimatedSize ?? 50_000_000) + (draft.srt?.size ?? 0),
              has_srt: !!draft.srt,
              is_youtube: Boolean(draft.youtubeUrl && !draft.video),
              youtube_url: draft.youtubeUrl ?? undefined,
              is_reused: isReusedOnly,
              source_job_id: isReusedOnly ? draft.reusableSourceJobId : undefined,
              options: toApiOptions(opts, profileId),
            }
          }),
        })
        if (preflight.warnings.length > 0) {
          setIntakeError(preflight.warnings.join('\n'))
        }
      }
      for (const draft of drafts) {
        try {
          if ((!draft.video && !draft.youtubeUrl && !draft.reusableSourceJobId) || (draft.srtName && !draft.srt)) {
            throw new Error(t('errReselectFiles'))
          }
          const check = preflight?.items[draft.id]
          if (check && !check.ok) {
            throw new Error(check.errors.join(' · '))
          }
          remaining = remaining.map(row => row.id === draft.id ? { ...row, error: undefined, notice: undefined } : row)
          saveDrafts(remaining)
          if (draft.reusableSourceJobId && !draft.video && !draft.youtubeUrl) {
            await api('/inputs/reuse', {
              id: draft.id,
              source_job_id: draft.reusableSourceJobId,
              name: draft.name,
            })
            if (draft.srt) {
              const srtTotal = draft.srt.size
              setCopy({ id: draft.id, done: 0, total: srtTotal, phase: 'upload' })
              await upload(draft.id, 'srt', draft.srt, done => setCopy({ id: draft.id, done, total: srtTotal, phase: 'upload' }))
            }
          } else if (draft.youtubeUrl && !draft.video) {
            await downloadYoutubeDraft(draft)
            if (draft.srt) {
              const srtTotal = draft.srt.size
              setCopy({ id: draft.id, done: 0, total: srtTotal, phase: 'upload' })
              await upload(draft.id, 'srt', draft.srt, done => setCopy({ id: draft.id, done, total: srtTotal, phase: 'upload' }))
            }
          } else if (draft.video) {
            const progress = { id: draft.id, total: draft.video.size + (draft.srt?.size ?? 0), registered: check?.registered, phase: 'upload' as const }
            setCopy({ ...progress, done: 0 })
            await upload(draft.id, 'video', draft.video, done => setCopy({ ...progress, done }), draft.name)
            if (draft.srt) {
              const offset = draft.video.size
              await upload(draft.id, 'srt', draft.srt, done => setCopy({ ...progress, done: offset + done }))
            }
          }
          await api('/jobs', {
            id: draft.id, has_srt: !!draft.srt, options: toApiOptions(normalizeOptions(draft.options, lang, intakeMode), profileId),
          })
          remaining = remaining.filter(row => row.id !== draft.id)
          saveDrafts(remaining)
          void client.invalidateQueries({ queryKey: ['jobs'] })
          void client.invalidateQueries({ queryKey: ['reusable-sources'] })
        } catch (err) {
          const registered = preflight?.items[draft.id]?.registered || draft.registered
          if (err instanceof DownloadCancelled) {
            remaining = remaining.map(row => row.id === draft.id
              ? { ...row, error: undefined, notice: err.message, registered }
              : row)
          } else {
            remaining = remaining.map(row => row.id === draft.id
              ? { ...row, error: errorText(err), notice: undefined, registered }
              : row)
          }
          saveDrafts(remaining)
          void client.invalidateQueries({ queryKey: ['reusable-sources'] })
        }
      }
    } catch (err) {
      setIntakeError(errorText(err))
    } finally {
      setBusy(false)
      setCopy(undefined)
      void client.invalidateQueries({ queryKey: ['settings'] })
      void client.invalidateQueries({ queryKey: ['reusable-sources'] })
    }
  }
  const eligible = jobs.filter((job): job is Job & { work_directory: string } => Boolean(job.work_directory))
  const picked = eligible.filter(job => selected.includes(job.id))
  const totalSize = picked.reduce((total, job) => total + (job.bytes ?? 0), 0)
  const path = settings ? windowsPath(settings.destination) : t('loadingExportFolder')
  async function saveDestination(event: FormEvent) {
    event.preventDefault()
    setBusy(true); setError('')
    try {
      const next = await api<Settings>('/settings', { directory: editDestination })
      client.setQueryData(['settings'], next)
      void client.invalidateQueries({ queryKey: ['jobs'] })
      setEditDestination(null)
    } catch (err) { setError(String(err)) }
    finally { setBusy(false) }
  }
  async function clean() {
    setBusy(true); setConfirm(null); setError('')
    try {
      const result = await api<Record<string, string | null>>('/jobs/cleanup', { ids: picked.map(job => job.id) })
      const failures = picked.filter(job => result[job.id])
      setSelected(failures.map(job => job.id))
      setError(failures.map(job => job.name + ' · ' + result[job.id]).join('\n'))
    } catch (err) { setError(String(err)) }
    finally {
      setBusy(false)
      void client.invalidateQueries({ queryKey: ['jobs'] })
      void client.invalidateQueries({ queryKey: ['settings'] })
      void client.invalidateQueries({ queryKey: ['reusable-sources'] })
    }
  }
  async function deleteJobs() {
    if (!deleteTargets?.length) return
    const targets = deleteTargets
    setBusy(true); setDeleteTargets(null); setError('')
    try {
      const result = await api<Record<string, string | null>>('/jobs/delete', { ids: targets.map(job => job.id) })
      const deleted = new Set(targets.filter(job => !result[job.id]).map(job => job.id))
      setSelected(current => current.filter(id => !deleted.has(id)))
      const failures = targets.filter(job => result[job.id])
      if (failures.length) setError(failures.map(job => job.name + ' · ' + result[job.id]).join('\n'))
    } catch (err) { setError(String(err)) }
    finally {
      setBusy(false)
      void client.invalidateQueries({ queryKey: ['jobs'] })
      void client.invalidateQueries({ queryKey: ['settings'] })
      void client.invalidateQueries({ queryKey: ['reusable-sources'] })
    }
  }
  async function cancelJobNow(job: Job) {
    setBusy(true); setError('')
    try {
      await api('/jobs/' + job.id + '/cancel', {})
    } catch (err) { setError(String(err)) }
    finally { setBusy(false); void client.invalidateQueries({ queryKey: ['jobs'] }) }
  }
  async function runAction() {
    if (!action) return
    setBusy(true); setError('')
    try {
      await api('/jobs/' + action.job.id + '/' + action.type, action.type === 'export' ? { name: exportName || undefined } : {})
      setAction(null)
    } catch (err) { setError(String(err)) }
    finally { setBusy(false); void client.invalidateQueries({ queryKey: ['jobs'] }) }
  }
  const pending = jobs.filter(job => ['queued', 'running', 'cancelling', 'export_queued', 'cloud_wait', 'cloud_queued'].includes(job.state)).length
  const finishedRemovable = jobs.filter(job => ['saved', 'existing'].includes(job.state))
  const model = settings?.synthesis_models.find(option => option.id === settings.synthesis_profile)
  const normalizedDrafts = drafts.map(draft => normalizeOptions(draft.options, lang, intakeMode))
  const incompleteDrafts = drafts.filter((_, idx) => !isOptionsComplete(normalizedDrafts[idx]))
  const anyNeedsCli = normalizedDrafts.some(optionsMayNeedCli)
  const renderModePill = (mode: OutputMode | undefined) => {
    const kind: OutputMode = mode === 'subtitle' ? 'subtitle' : mode === 'visual' ? 'visual' : 'document'
    const fullLabel = kind === 'subtitle' ? t('tagModeSubtitle') : kind === 'visual' ? t('tagModeVisual') : t('tagModeDocument')
    const shortLabel = kind === 'subtitle' ? t('tagModeSubtitle') : kind === 'visual' ? t('chatScopeVisual') : t('chatScopeDoc')
    const Icon = kind === 'subtitle' ? Subtitles : kind === 'visual' ? ImageIcon : FileText
    return <span className={'mode-pill mode-' + kind} title={fullLabel}>
      <Icon size={12} aria-hidden="true" />
      <span>{shortLabel}</span>
    </span>
  }
  const heroTitle = intakeMode === 'subtitle' ? t('heroSubtitleTitle') : intakeMode === 'visual' ? t('heroVisualTitle') : t('heroTitle')
  const heroSubtitle = intakeMode === 'subtitle' ? t('heroSubtitleSubtitle') : intakeMode === 'visual' ? t('heroVisualSubtitle') : t('heroSubtitle')
  return <main className="page space-y-8">
    <div className="workspace-hero">
      <div className="workspace-hero-top">
        <div className="workspace-mode-bar" role="group" aria-label={t('outputModeLabel')}>
          <button type="button" disabled={busy} aria-pressed={intakeMode === 'document'}
            onClick={() => setIntakeMode('document')}>
            <FileText size={16} /><span>{t('modeDocument')}</span>
          </button>
          <button type="button" disabled={busy} aria-pressed={intakeMode === 'subtitle'}
            onClick={() => setIntakeMode('subtitle')}>
            <Subtitles size={16} /><span>{t('modeSubtitle')}</span>
          </button>
          <button type="button" disabled={busy} aria-pressed={intakeMode === 'visual'}
            onClick={() => setIntakeMode('visual')}>
            <LayoutTemplate size={16} /><span>{t('modeVisual')}</span>
          </button>
        </div>
        {settings && <div className="disk-summary">
          <DiskSpace label={t('workDisk')} path={settings.work_directory} free={settings.work_free} />
          <DiskSpace label={t('exportDisk')} path={settings.destination} free={settings.destination_free} />
        </div>}
      </div>
      <div className="intro">
        <div>
          <h1>{heroTitle}</h1>
          <p>{heroSubtitle}</p>
        </div>
      </div>
    </div>

    <section className="panel intake" aria-labelledby="intake-title">
      <div className="panel-title">
        <div className="section-icon">{intakeMode === 'subtitle' ? <Subtitles size={21} /> : intakeMode === 'visual' ? <LayoutTemplate size={21} /> : <FilePlus2 size={21} />}</div>
        <h2 id="intake-title">{t('newJob')}</h2>
        <span className="count">{intakeMode === 'subtitle' ? t('modeSubtitle') : intakeMode === 'visual' ? t('modeVisual') : t('modeDocument')}</span>
      </div>
      <div className={'dropzone' + (drag ? ' is-dragging' : '')}
        onDragOver={event => { event.preventDefault(); if (!busy) setDrag(true) }}
        onDragLeave={() => setDrag(false)}
        onDrop={event => { event.preventDefault(); setDrag(false); if (!busy) filesAdded(Array.from(event.dataTransfer.files)) }}>
        <div className="upload-icon"><UploadCloud size={26} /></div>
        <div>
          <strong>{t('dropTitle')}</strong>
          <p>{t('dropSubtitle')}</p>
        </div>
        <button className="button secondary" disabled={busy} onClick={() => fileInput.current?.click()}><FolderOpen size={18} /> {t('browseVideos')}</button>
        <input ref={fileInput} type="file" multiple accept="video/*,.mkv,.mts,.m2ts" hidden onChange={event => {
          filesAdded(Array.from(event.currentTarget.files ?? [])); event.currentTarget.value = ''
        }} />
      </div>
      <div className="yt-intake-box">
        <div className="yt-intake-head">
          <strong className="yt-intake-title"><Link2 size={16} aria-hidden="true" /> {t('ytIntakeLabel')}</strong>
          {ytStatus.data && !ytStatus.data.installed && <span className="yt-engine-badge is-missing">{t('ytEngineNotInstalled')}</span>}
        </div>
        <form className="yt-intake-form" onSubmit={event => void addYoutubeUrl(event)}>
          <input type="text" inputMode="url" value={ytUrl} disabled={busy || probingYt || !ytStatus.data?.installed}
            placeholder={t('ytUrlPlaceholder')}
            aria-label={t('ytIntakeLabel')}
            onChange={event => setYtUrl(event.target.value)} />
          <button type="submit" className="button secondary"
            disabled={busy || probingYt || !ytUrl.trim() || !ytStatus.data?.installed}>
            {probingYt ? <Loader2 size={15} className="spin" aria-hidden="true" /> : <Download size={15} aria-hidden="true" />}
            <span>{probingYt ? t('ytProbing') : t('ytAddBtn')}</span>
          </button>
        </form>
      </div>
      <div className="reuse-intake-box">
        <div className="yt-intake-head">
          <strong className="yt-intake-title"><History size={16} aria-hidden="true" /> {t('reuseIntakeLabel')}</strong>
        </div>
        <form className="reuse-intake-form" onSubmit={addReusableSource}>
          <div className="reuse-picker" ref={reuseBoxRef}
            onKeyDown={event => {
              if (event.key === 'Escape' && reuseOpen) {
                event.stopPropagation()
                setReuseOpen(false)
              }
            }}>
            <button type="button" className="reuse-picker-trigger"
              disabled={busy || !reusableSources.length}
              aria-haspopup="listbox"
              aria-expanded={reuseOpen}
              aria-label={t('reuseIntakeLabel')}
              onClick={() => setReuseOpen(open => !open)}>
              {selectedReuseSource ? <>
                {renderPastModePills(selectedReuseSource.past_modes)}
                <span className="reuse-option-name">{selectedReuseSource.name}</span>
                <span className="reuse-option-size">{sizeLabel(selectedReuseSource.size)}</span>
              </> : <span className="reuse-picker-placeholder">
                {reusableSources.length ? t('reusePlaceholder') : t('reuseEmpty')}
              </span>}
              <ChevronDown size={15} className="reuse-picker-chevron" aria-hidden="true" />
            </button>
            {reuseOpen && reusableSources.length > 0 && <div className="reuse-picker-menu" role="listbox" aria-label={t('reuseIntakeLabel')}>
              {reusableSources.map(item => {
                const isSelected = item.source_job_id === reusePick
                return <button type="button" key={item.source_job_id} role="option" aria-selected={isSelected}
                  className={'reuse-picker-option' + (isSelected ? ' is-selected' : '')}
                  onClick={() => { setReusePick(item.source_job_id); setReuseOpen(false) }}>
                  {renderPastModePills(item.past_modes)}
                  <span className="reuse-option-name" title={item.name}>{item.name}</span>
                  <span className="reuse-option-size">{sizeLabel(item.size)}</span>
                  {isSelected && <Check size={14} className="reuse-option-check" aria-hidden="true" />}
                </button>
              })}
            </div>}
          </div>
          <button type="submit" className="button secondary" disabled={busy || !reusePick}>
            <History size={15} aria-hidden="true" />
            <span>{t('reuseAddBtn')}</span>
          </button>
        </form>
      </div>
      {intakeError && <p ref={intakeAlert} className="alert error whitespace-pre-wrap" role="alert">{intakeError}</p>}
      {drafts.length > 0 && <ul className="draft-list">{drafts.map((row, idx) => {
        const rowOptions = normalizedDrafts[idx]
        const complete = isOptionsComplete(rowOptions)
        const isReusedOnly = Boolean(row.reusableSourceJobId && !row.video && !row.youtubeUrl)
        const isYtReuse = Boolean(row.youtubeUrl && row.reusableSourceJobId)
        return <li key={row.id}>
        <div className="min-w-0 flex-1">
          {renamingId === row.id ? <form className="draft-title-form" onSubmit={event => { event.preventDefault(); commitRenameDraft(row) }}>
            {renderModePill(rowOptions.output_mode)}
            <input ref={renameInputRef} type="text" className="draft-title-input" value={renameText} maxLength={90}
              aria-label={t('editTitleBtn')}
              onChange={event => setRenameText(event.target.value)}
              onBlur={() => commitRenameDraft(row)}
              onKeyDown={event => {
                if (event.nativeEvent.isComposing) return
                if (event.key === 'Escape') {
                  event.preventDefault()
                  setRenamingId(undefined)
                }
              }} />
          </form> : <div className="draft-title-row">
            <strong className="file-name">
              {renderModePill(rowOptions.output_mode)}
              {row.youtubeUrl && <span className="srt-pill yt-pill">{t('ytBadge')}</span>}
              {isYtReuse && <span className="srt-pill yt-reuse-pill">{t('ytReuseBadge')}</span>}
              {isReusedOnly && <span className="srt-pill reuse-pill">{t('reuseBadge')}</span>} {row.name}
            </strong>
            <button type="button" className="icon-button draft-edit-btn" disabled={busy}
              title={t('editTitleBtn')} aria-label={t('editTitleBtn')}
              onClick={() => startRenameDraft(row)}>
              <Pencil size={14} aria-hidden="true" />
            </button>
          </div>}
          <p className="draft-meta">
            {row.reusablePastModes?.length ? <span className="draft-past-wrap">{renderPastModePills(row.reusablePastModes)}</span> : null}
            {row.video
              ? sizeLabel(row.video.size)
              : isReusedOnly
                ? (row.reusableSize ? sizeLabel(row.reusableSize) : '')
                : row.youtubeUrl
                  ? [row.durationSec ? clock(row.durationSec) : '', row.reusableSize ? sizeLabel(row.reusableSize) : (row.estimatedSize ? '~' + sizeLabel(row.estimatedSize) : '')].filter(Boolean).join(' · ')
                  : ''}
            {row.srtName ? ' · ' + row.srtName : ' · ' + t('autoStt')} · {formatLanguageName(rowOptions.output_language, lang)}
            {!complete && <span className="error"> · {t('optionsRequiredBadge')}</span>}
          </p>
          {row.notice && <p role="status" className="draft-notice">{row.notice}</p>}
          {row.error && <p role="alert" className="error">{row.error}</p>}
          {copy?.id === row.id && <div className="copy-progress">
            {copy.phase === 'merging'
              ? <span>{t('ytMerging')}</span>
              : <>
                <progress value={copy.total > 0 ? copy.done : undefined} max={copy.total > 0 ? copy.total : undefined} />
                <span>{copy.phase === 'downloading' ? t('ytDownloading') + ' ' : ''}{copy.total > 0 ? `${sizeLabel(copy.done)} / ${sizeLabel(copy.total)}` : sizeLabel(copy.done)}</span>
              </>}
            {(copy.phase === 'downloading' || copy.phase === 'merging') && <button type="button" className="button secondary danger copy-stop-btn"
              onClick={() => void cancelActiveDownload(row.id)}>
              <Square size={12} aria-hidden="true" /><span>{t('stopDownloadBtn')}</span>
            </button>}
          </div>}
        </div>
        {!row.video && !row.youtubeUrl && !row.reusableSourceJobId && <label className="button secondary pick-label">{t('reselectVideo')}<input type="file" accept="video/*,.mkv,.mts,.m2ts" disabled={busy}
          onChange={event => { const video = event.currentTarget.files?.[0]; const expected = row.originalFileName ?? row.name; if (video?.name === expected) { setIntakeError(''); attach(row.id, { video }) } else setIntakeError(t('errSameVideo')) }} /></label>}
        <button className={complete ? 'button ghost' : 'button secondary'} disabled={busy} aria-expanded={editing === row.id}
          onClick={() => { setAppliedAll(false); setEditing(editing === row.id ? undefined : row.id) }}>{t('optionsBtn')}</button>
        <button aria-label={t('removeItem', { name: row.name })} className="icon-button" disabled={busy} onClick={() => void discard(row)}><X size={18} /></button>
        {editing === row.id && <div className="w-full"><Preferences options={rowOptions} busy={busy} srt={row.srt} srtName={row.srtName}
          onPickSrt={srt => attach(row.id, { srt, srtName: srt.name })}
          onClearSrt={() => void clearSubtitle(row)}
          catalog={settings?.document_tags} multiDraft={drafts.length > 1} appliedAll={appliedAll}
          onApplyAll={() => applyOptionsToAll(rowOptions)}
          onChange={next => attach(row.id, { options: next })} /></div>}
      </li>})}</ul>}
      <div className="intake-footer">
        <button className="button primary ms-auto" disabled={!settings || !drafts.length || busy || (anyNeedsCli && changingModel)}
          onClick={() => {
            if (checkStartModel()) setConfirm(incompleteDrafts.length ? 'missing-options' : 'run')
          }}>
          <Play size={16} />{busy && copy
            ? (copy.phase === 'merging'
              ? t('ytMerging')
              : copy.phase === 'downloading'
                ? t('ytDownloading')
                : (copy.registered ? t('verifyingInput') : t('copyingWorkspace')))
            : t('startJobs')}
        </button>
      </div>
    </section>

    <section className="panel" aria-labelledby="jobs-title">
      <div className="panel-title jobs-title">
        <div className="section-icon"><Layers3 size={21} /></div><h2 id="jobs-title">{t('jobQueue')}</h2>
        <span className="count">
          {pending > 0 ? t('jobsCountActive', { count: jobs.length, active: pending }) : t('jobsCount', { count: jobs.length })}
        </span>
        {finishedRemovable.length > 0 && <button className="button secondary danger ms-auto" disabled={busy}
          onClick={() => setDeleteTargets(finishedRemovable)}>
          {t('clearCompleted', { count: finishedRemovable.length })}
        </button>}
      </div>
      <p className="cleanup-note">{t('queueNote')}</p>
      {queue.error && <p className="alert error" role="alert">
        {t('disconnected')}
        {queue.dataUpdatedAt
          ? t('lastUpdate') + new Date(queue.dataUpdatedAt).toLocaleTimeString()
          : String(queue.error)}
      </p>}
      {error && <p className="alert error whitespace-pre-wrap" role="alert">{error}</p>}
      {jobs.length ? <div className="table-scroll"><table className="jobs-table">
        <thead><tr><th>{t('colVideoOutput')}</th><th>{t('colStatus')}</th><th>{t('colActions')}</th></tr></thead>
        <tbody>{jobs.map(job => {
          const jMode: OutputMode = job.output_mode === 'subtitle' ? 'subtitle' : job.output_mode === 'visual' ? 'visual' : 'document'
          const meta = jobMetaParts(job, jMode, lang, t('chatWebAuto'))
          const stageRows = STAGE_LOG_ORDER[jMode]
            .filter(label => label in job.progress)
            .map(label => [label, job.progress[label]] as const)
          return <tr key={job.id}>
          <td><div className="job-name"><div><strong>{renderModePill(jMode)} {job.name}</strong>{meta.length > 0 && <small className="job-meta">{meta.map((part, idx) => <span key={idx}>{idx > 0 && <span className="job-meta-sep" aria-hidden="true">|</span>}{part}</span>)}</small>}{job.destination && <small title={windowsPath(job.destination)}>{windowsPath(job.destination)}</small>}</div></div></td>
          <td><span className={'badge ' + job.state}>{translateJobState(job.state, lang)}</span>
            {job.bars && <div className="stages">
              <label><small>{t('overallStages', { complete: job.bars.complete, total: job.bars.total })}</small>
                <progress value={job.bars.complete} max={job.bars.total} /></label>
              <label><small>{translateStage(job.bars.label, lang)}{job.bars.count ? ' · ' + (job.bars.done ?? 0) + '/' + job.bars.count : ''}</small>
                <progress value={job.bars.count ? job.bars.done ?? 0 : undefined} max={job.bars.count || undefined} /></label>
              {job.started && <small>{t('elapsed', { time: clock((queue.dataUpdatedAt || Date.now()) / 1000 - job.started) })}</small>}
            </div>}
            {stageRows.length > 0 && <details><summary>{t('stageLog')}</summary>
              {job.state === 'running' && job.updated && <small>{t('lastProgress')}{new Date(job.updated * 1000).toLocaleTimeString()}</small>}
              {job.heartbeat && <small>{t('workerHeartbeat')}{new Date(job.heartbeat * 1000).toLocaleTimeString()}</small>}
              {stageRows.map(([label, step]) => <small key={label}>{translateStage(label, lang)} {step.total != null ? step.done + '/' + step.total : ''} · {new Date(step.at * 1000).toLocaleTimeString()}</small>)}
            </details>}
            {job.error && <small className="error">{job.error}</small>}
            {job.cleaned ? <small>{t('tempCleaned')}</small> : job.state === 'existing' && <small>{t('existingExport')}</small>}
          </td>
          <td><div className="row-actions">
            {canOpenDocument(job) && <a className="button secondary" href={'#document=' + job.id}>{t('openDocument')}</a>}
            {canDownloadSubtitle(job) && <a className="button secondary" href={'/api/jobs/' + job.id + '/subtitle'}><Download size={15} /> {t('downloadSrt')}</a>}
            {canCancelJob(job) && <button className="button secondary danger" disabled={busy}
              onClick={() => {
                if (job.state === 'running') {
                  setError('')
                  setAction({ job, type: 'cancel' })
                } else {
                  void cancelJobNow(job)
                }
              }}><Square size={13} aria-hidden="true" />{t('stopBtn')}</button>}
            {job.state === 'cancelling' && <button className="button secondary" disabled>
              <Loader2 size={14} className="spin" aria-hidden="true" />{t('stoppingBtn')}
            </button>}
            {['prepared', 'failed', 'interrupted', 'cancelled', 'quota', 'cloud_wait'].includes(job.state) && <button className="button secondary" disabled={busy} onClick={() => setAction({ job, type: 'resume' })}><RotateCcw size={15} />{job.state === 'prepared' ? t('startSynthesis') : t('resume')}</button>}
            {['export_failed', 'document'].includes(job.state) && <button className="button secondary" disabled={busy} onClick={() => { setExportName(''); setAction({ job, type: 'export' }) }}>{t('retryExport')}</button>}
            {canDelete(job) && <button className="button ghost danger" disabled={busy} onClick={() => setDeleteTargets([job])}>{t('remove')}</button>}
          </div></td>
        </tr>})}</tbody>
      </table></div> : <div className="empty">{queue.isPending ? t('loadingJobs') : t('noJobs')}</div>}
      <footer className="path-strip"><FolderOpen size={16} /><span>{t('exportDirectory')}</span>
        <button className="path-copy" title={t('copyPath')} onClick={() => void navigator.clipboard.writeText(path)}>{path}</button>
        <button className="button secondary ms-auto" disabled={busy || !settings} onClick={() => { setError(''); setEditDestination(path) }}>{t('changeFolder')}</button>
      </footer>
    </section>

    <section className="panel" aria-labelledby="cleanup-title">
      <div className="panel-title jobs-title">
        <div className="section-icon"><Trash2 size={19} /></div><h2 id="cleanup-title">{t('workspaceCleanup')}</h2>
        {eligible.length > 0 && <span className="count">{t('videosCount', { count: eligible.length })}</span>}
        <button className="button secondary danger ms-auto" disabled={busy || !picked.length} onClick={() => setConfirm('cleanup')}>
          {picked.length > 0 ? t('deleteTempFilesCount', { count: picked.length }) : t('deleteTempFiles')}
        </button>
      </div>
      <p className="cleanup-note">{t('cleanupNote')}</p>
      {eligible.length > 0 ? <div className="table-scroll"><table className="cleanup-table">
        <thead><tr><th><input aria-label={t('selectAllCleanable')} type="checkbox" disabled={busy}
          checked={picked.length === eligible.length} onChange={e => setSelected(e.target.checked ? eligible.map(job => job.id) : [])} /></th>
          <th>{t('colVideoWorkFolder')}</th><th>{t('colDiskUsage')}</th></tr></thead>
        <tbody>{eligible.map(job => {
          const jMode: OutputMode = job.output_mode === 'subtitle' ? 'subtitle' : job.output_mode === 'visual' ? 'visual' : 'document'
          return <tr key={job.id}>
          <td><input aria-label={t('selectTempFor', { name: job.name })} type="checkbox" disabled={busy} checked={selected.includes(job.id)}
            onChange={e => setSelected(e.target.checked ? [...selected, job.id] : selected.filter(id => id !== job.id))} /></td>
          <td><strong>{renderModePill(jMode)} {job.name}</strong><small>{windowsPath(job.work_directory)}</small>
            {job.state === 'cleanup_failed' && <small className="error">{job.error}</small>}</td>
          <td>{job.bytes == null ? t('unknown') : sizeLabel(job.bytes)}</td>
        </tr>})}</tbody>
      </table></div> : <div className="empty cleanup-empty">{queue.isPending ? t('scanningFolders') : t('noTempFolders')}</div>}
    </section>

    {confirm === 'missing-options' && <Modal title={t('modalMissingTitle')} onClose={() => setConfirm(null)}>
      <p>{t('modalMissingDesc')}</p>
      <ul className="confirm-list">{incompleteDrafts.map(row => <li key={row.id}><strong>{row.name}</strong></li>)}</ul>
      <div className="dialog-actions">
        <button className="button primary" onClick={() => {
          setConfirm(null)
          if (incompleteDrafts[0]) setEditing(incompleteDrafts[0].id)
        }}>{t('openOptions')}</button>
      </div>
    </Modal>}
    {confirm === 'run' && <Modal title={t('modalRunTitle')} onClose={() => setConfirm(null)}>
      <p>{t('modalRunDesc', { count: drafts.length })}</p>
      {(() => {
        const allSubtitle = normalizedDrafts.every(o => o.output_mode === 'subtitle')
        const allVisual = normalizedDrafts.every(o => o.output_mode === 'visual')
        const outputLabels = [...new Set(normalizedDrafts.map(o => formatLanguageName(o.output_language, lang)))].join(', ')
        if (allSubtitle && !anyNeedsCli) {
          return <p>{t('modalRunSubtitleLocal', { count: drafts.length })}</p>
        }
        if (allSubtitle) {
          return <p>
            {t('modalRunSubtitleTranslatePrefix', { count: drafts.length })}<strong>{model?.label}</strong>{t('modalRunSubtitleTranslateMid')}<strong>{outputLabels}</strong>{t('modalRunSubtitleTranslateSuffix')}
          </p>
        }
        if (allVisual) {
          return <p>
            {t('modalRunVisualPrefix', { count: drafts.length })}<strong>{model?.label}</strong>{t('modalRunVisualMid')}<strong>{outputLabels}</strong>{t('modalRunVisualSuffix')}
          </p>
        }
        return <p>
          {t('modalRunSendPrefix', { count: drafts.length })}<strong>{model?.label}</strong>{t('modalRunSendMid')}<strong>{outputLabels}</strong>{t('modalRunSendSuffix')}
        </p>
      })()}
      <div className="dialog-actions"><button className="button secondary" onClick={() => setConfirm(null)}>{t('cancel')}</button><button className="button primary" onClick={() => void launch()}>{t('startJobs')}</button></div>
    </Modal>}
    {confirm === 'cleanup' && <Modal title={t('modalCleanupTitle')} onClose={() => setConfirm(null)}>
      <p>{t('modalCleanupDesc', { count: picked.length, size: sizeLabel(totalSize) })}</p>
      <ul className="confirm-list">{picked.map(job => <li key={job.id}><strong>{job.name}</strong><small>{windowsPath(job.work_directory)}</small></li>)}</ul>
      <div className="dialog-actions"><button className="button secondary" onClick={() => setConfirm(null)}>{t('cancel')}</button><button className="button danger-fill" onClick={() => void clean()}>{t('deleteTempFiles')}</button></div>
    </Modal>}
    {deleteTargets && <Modal title={deleteTargets.length === 1 ? t('modalRemoveOneTitle') : t('modalClearCompletedTitle')} onClose={() => !busy && setDeleteTargets(null)}>
      <p>{t('modalDeleteDesc', { count: deleteTargets.length })}</p>
      {deleteTargets.some(job => Boolean(job.work_directory) || !['saved', 'existing'].includes(job.state)) &&
        <p>{t('modalDeleteTempNote')}</p>}
      <ul className="confirm-list">{deleteTargets.map(job => <li key={job.id}><strong>{job.name}</strong>{job.destination && <small>{windowsPath(job.destination)}</small>}</li>)}</ul>
      <div className="dialog-actions"><button className="button secondary" disabled={busy} onClick={() => setDeleteTargets(null)}>{t('cancel')}</button><button className="button danger-fill" disabled={busy} onClick={() => void deleteJobs()}>{t('remove')}</button></div>
    </Modal>}
    {editDestination !== null && <Modal title={t('modalExportDirTitle')} onClose={() => !busy && setEditDestination(null)}>
      <form onSubmit={saveDestination}>
        <label className="settings-label">{t('modalExportDirLabel')}
          <input value={editDestination} disabled={busy} onChange={event => setEditDestination(event.target.value)}
            spellCheck={false} required />
        </label>
        <p>{t('modalExportDirHint')}</p>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="dialog-actions"><button type="button" className="button secondary" disabled={busy} onClick={() => setEditDestination(null)}>{t('cancel')}</button>
          <button className="button primary" disabled={busy}>{t('save')}</button></div>
      </form>
    </Modal>}
    {action && <Modal title={action.type === 'export' ? t('modalRetryExportTitle') : action.type === 'cancel' ? t('modalCancelTitle') : t('modalResumeTitle')} onClose={() => !busy && setAction(null)}>
      <p>{action.job.name}</p>
      {action.type === 'cancel' ?
        <p>{t('modalCancelDesc')}</p> :
      action.type === 'resume' ? (action.job.prepare_only && action.job.state !== 'prepared') || (action.job.output_mode === 'subtitle' && action.job.output_language === 'original') ?
        <p>{t('modalResumeLocal')}</p> :
        action.job.output_mode === 'subtitle' ?
          <p>{t('modalResumeTranslatePrefix')}<strong>{action.job.synthesis_label}</strong>{t('modalResumeTranslateSuffix')}</p> :
          <p>{t('modalResumeSendPrefix')}<strong>{action.job.synthesis_label}</strong>{t('modalResumeSendSuffix')}</p> :
        <label className="settings-label">{action.job.output_mode === 'subtitle' ? t('modalSubtitleFilenameLabel') : t('modalSubfolderLabel')}<input value={exportName} onChange={e => setExportName(e.target.value)} /></label>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dialog-actions"><button className="button secondary" disabled={busy} onClick={() => setAction(null)}>{t('cancel')}</button>
        <button className={action.type === 'cancel' ? 'button danger-fill' : 'button primary'} disabled={busy} onClick={() => void runAction()}>{action.type === 'export' ? t('exportBtn') : action.type === 'cancel' ? t('stopBtn') : t('runBtn')}</button></div>
    </Modal>}
  </main>
}

function DiskSpace({ label, path, free }: { label: string; path: string; free: number | null }) {
  const { t } = useLang()
  return <div className="disk" title={windowsPath(path)}><HardDrive size={19} /><div>
    <span>{label} · {diskName(path)}</span><strong>{free === null ? t('checkFolder') : t('diskFree', { size: sizeLabel(free) })}</strong>
  </div></div>
}

function Preferences({ options, busy, srt, srtName, onPickSrt, onClearSrt, catalog, multiDraft, appliedAll, onApplyAll, onChange }: {
  options: Options; busy: boolean; srt?: File; srtName?: string
  onPickSrt: (file: File) => void; onClearSrt: () => void
  catalog?: DocumentTagCatalog
  multiDraft?: boolean; appliedAll?: boolean; onApplyAll?: () => void
  onChange: (value: Options) => void
}) {
  const { lang, t } = useLang()
  const supplied = Boolean(srtName)
  const forceSttBySetting = options.audio_preset !== 'clean'
  const tags = options.document_tags
  const currentTags = catalog && {
    topics: tags.topics.filter(id => catalog.topics.some(item => item.id === id)),
    format: catalog.formats.some(item => item.id === tags.format) ? tags.format : null,
    screens: tags.screens.filter(id => catalog.screens.some(item => item.id === id)),
  }
  const hasRemovedTags = currentTags && (
    currentTags.topics.length !== tags.topics.length ||
    currentTags.format !== tags.format ||
    currentTags.screens.length !== tags.screens.length
  )
  function toggleList(field: 'topics' | 'screens', id: string) {
    const limit = field === 'topics' ? MAX_TOPICS : MAX_SCREENS
    const current = tags[field]
    if (current.includes(id)) {
      onChange({ ...options, document_tags: { ...tags, [field]: current.filter(item => item !== id) } })
      return
    }
    if (id === 'general') {
      onChange({ ...options, document_tags: { ...tags, [field]: ['general'] } })
      return
    }
    const specific = current.filter(item => item !== 'general')
    if (specific.length >= limit) return
    onChange({ ...options, document_tags: { ...tags, [field]: [...specific, id] } })
  }
  const topicLimitReached = tags.topics.length >= MAX_TOPICS
  const screenLimitReached = tags.screens.length >= MAX_SCREENS
  const isSubtitle = options.output_mode === 'subtitle'
  return <div className={'settings' + (isSubtitle ? ' settings-subtitle' : '')}>
    <label>{t('videoLanguage')}<select value={supplied ? 'auto' : options.language} disabled={busy || supplied}
      onChange={e => onChange({ ...options, language: e.target.value })}>
      <option value="auto">{t('autoDetect')}</option>
      {SPEECH_LANGUAGE_CODES.map(code => <option key={code} value={code}>{formatLanguageName(code, lang)}</option>)}</select></label>
    <label>{isSubtitle ? t('subtitleLanguage') : t('outputLanguage')}<select value={options.output_language} disabled={busy}
      onChange={e => onChange({ ...options, output_language: e.target.value, output_language_manual: true })}>
      {isSubtitle && <option value="original">{t('subtitleOriginal')}</option>}
      {OUTPUT_LANGUAGE_CODES.map(code => <option key={code} value={code}>{formatLanguageName(code, lang)}</option>)}
    </select></label>
    <label>{t('audioPreset')}<select value={supplied ? 'clean' : options.audio_preset} disabled={busy || supplied} onChange={e => {
      const nextPreset = e.target.value
      onChange({ ...options, audio_preset: nextPreset, use_local_stt: nextPreset !== 'clean' ? true : options.use_local_stt })
    }}>
      <option value="clean">{t('audioClean')}</option>
      <option value="boost">{t('audioBoost')}</option>
      <option value="voice">{t('audioVoice')}</option>
      <option value="strong">{t('audioStrong')}</option></select>
      <small>{translateAudioDesc(supplied ? 'clean' : options.audio_preset, lang)}</small></label>
    {!isSubtitle && <label>{t('frameSampling')}<select value={options.sample_seconds ?? ''} disabled={busy} onChange={e => onChange({ ...options, sample_seconds: Number(e.target.value) || null })}>
      <option value="">{t('frameDefault')}</option>
      <option value="60">{t('frame60')}</option>
      <option value="120">{t('frame120')}</option></select>
      <small>{t('frameHint')}</small></label>}
    <div className="tag-section">
      <div className="tag-group">
        <span className="tag-label">{t('speechSettings')}</span>
        <div className="speech-row">
          <small>{t('attachSrtOptional')}</small>
          <label className="button secondary pick-label">
            <Subtitles size={16} />
            {srt ? t('changeSrt') : srtName ? t('reselectSrt') : t('addSrt')}
            <input type="file" accept=".srt" disabled={busy} onChange={event => {
              const file = event.currentTarget.files?.[0]
              if (file) onPickSrt(file)
              event.currentTarget.value = ''
            }} />
          </label>
          {srtName && <>
            <small>{srtName}</small>
            <button type="button" className="button ghost" disabled={busy} onClick={onClearSrt}>{t('removeSrt')}</button>
          </>}
        </div>
        <div className="tag-chips" role="group" aria-label={t('speechSettings')}>
          <button type="button" disabled={busy || supplied}
            className={'tag-chip' + (!supplied && (options.use_local_stt || forceSttBySetting) ? ' active' : '')}
            aria-pressed={!supplied && (options.use_local_stt || forceSttBySetting)}
            onClick={() => onChange({ ...options, use_local_stt: true })}>
            {t('localSttDefault')}
          </button>
          <button type="button" disabled={busy || supplied || forceSttBySetting}
            className={'tag-chip' + (!supplied && !options.use_local_stt && !forceSttBySetting ? ' active' : '')}
            aria-pressed={!supplied && !options.use_local_stt && !forceSttBySetting}
            onClick={() => onChange({ ...options, use_local_stt: false })}>
            {t('allowEmbeddedSubtitles')}
          </button>
        </div>
        <small>{supplied ? t('srtUsingSupplied') : t('srtEmbeddedHint')}</small>
      </div>
    </div>
    {!isSubtitle && catalog && <div className="tag-section">
      {hasRemovedTags && <div>
        <button className="button ghost" type="button" disabled={busy}
          onClick={() => onChange({ ...options, document_tags: currentTags })}>{t('removeObsoleteTags')}</button>
      </div>}
      <div className="tag-group">
        <span className="tag-label">{t('videoFormatLabel')}</span>
        <div className="tag-chips">{catalog.formats.map(item => <button key={item.id} type="button" disabled={busy}
          className={'tag-chip' + (tags.format === item.id ? ' active' : '')}
          aria-pressed={tags.format === item.id}
          onClick={() => onChange({ ...options, document_tags: { ...tags, format: tags.format === item.id ? null : item.id } })}>
          {translateTag(item.id, item.label, lang)}</button>)}</div>
      </div>
      <div className="tag-group">
        <span className="tag-label">{t('topicsLabel', { max: MAX_TOPICS, current: tags.topics.length })}</span>
        <div className="tag-chips">{catalog.topics.map(item => {
          const active = tags.topics.includes(item.id)
          return <button key={item.id} type="button" disabled={busy || (!active && topicLimitReached)}
            className={'tag-chip' + (active ? ' active' : '')}
            aria-pressed={active}
            onClick={() => toggleList('topics', item.id)}>
            {translateTag(item.id, item.label, lang)}</button>
        })}</div>
      </div>
      <div className="tag-group">
        <span className="tag-label">{t('screensLabel', { max: MAX_SCREENS, current: tags.screens.length })}</span>
        <div className="tag-chips">{catalog.screens.map(item => {
          const active = tags.screens.includes(item.id)
          return <button key={item.id} type="button" disabled={busy || (!active && screenLimitReached)}
            className={'tag-chip' + (active ? ' active' : '')}
            aria-pressed={active}
            onClick={() => toggleList('screens', item.id)}>
            {translateTag(item.id, item.label, lang)}</button>
        })}</div>
      </div>
    </div>}
    {multiDraft && onApplyAll && <div className="tag-section">
      <div className="speech-row">
        <button type="button" className="button secondary" disabled={busy} onClick={onApplyAll}>
          {t('applyAllBtn')}
        </button>
        {appliedAll && <small>{t('appliedAllMsg')}</small>}
      </div>
    </div>}
  </div>
}
