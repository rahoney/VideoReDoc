import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Clapperboard, FilePlus2, FileText, FolderOpen, HardDrive, Layers3, Play, RotateCcw, Subtitles, Trash2, UploadCloud, X } from 'lucide-react'
import { type FormEvent, useEffect, useRef, useState } from 'react'
import { api, clock, sizeLabel, upload, type DocumentTagCatalog, type DocumentTags, type PreflightResult, type Settings } from './api'
import { AUDIO_DESCRIPTIONS, JOB_STATE_LABELS, translateStage, translateTag, useLang } from './i18n'
import { Modal } from './ui'

type Stage = { state: string; done: number | null; total: number | null; at: number; started: number }
type Job = {
  id: string; name: string; state: string; started?: number; updated?: number; heartbeat?: number;
  destination?: string; work_directory?: string; cleaned?: number; bytes?: number | null; error?: string;
  progress: Record<string, Stage>
  synthesis_label?: string; prepare_only?: boolean
  bars?: { complete: number; total: number; label: string; done: number | null; count: number | null }
}

const extensions = /\.(mp4|mov|mkv|webm|avi|m4v|mpeg|mpg|mts|m2ts)$/i
const pendingKey = 'videoknow-pending'
type Draft = { id: string; name: string; video?: File; srt?: File; srtName?: string; error?: string; options?: Options; registered?: boolean }
type Options = {
  language: string; profile: string; audio_preset: string; sample_seconds: number | null
  ko_correction: boolean; use_local_stt: boolean; prepare_only: boolean; document_tags: DocumentTags
}
const emptyTags: DocumentTags = { topics: [], format: null, screens: [] }
const initialOptions: Options = {
  language: 'auto', profile: 'general', audio_preset: 'clean', sample_seconds: null,
  ko_correction: false, use_local_stt: false, prepare_only: false, document_tags: emptyTags,
}
function normalizeOptions(options?: Partial<Options>): Options {
  return {
    ...initialOptions,
    ...options,
    document_tags: {
      topics: options?.document_tags?.topics ?? [],
      format: options?.document_tags?.format ?? null,
      screens: options?.document_tags?.screens ?? [],
    },
  }
}
function loadPending(): Draft[] {
  try { return JSON.parse(localStorage.getItem(pendingKey) ?? '[]') } catch { return [] }
}
function windowsPath(path: string) {
  return path.replace(/^\/mnt\/([a-z])(?:\/|$)/, (_, drive: string) => drive.toUpperCase() + ':/').replace(/^(\w:.*)$/, value => value.replaceAll('/', '\\'))
}
const diskName = (path: string) => windowsPath(path).match(/^[A-Z]:/)?.[0] ?? 'WSL'
const canOpen = (job: Job) => ['saved', 'existing', 'cleanup_failed', 'cleaning', 'document', 'export_queued', 'export_failed'].includes(job.state)
const canDelete = (job: Job) => !['queued', 'running', 'cloud_queued', 'export_queued', 'cleaning'].includes(job.state)

export function Workspace({ settings, changingModel }: { settings?: Settings; changingModel: boolean }) {
  const { lang } = useLang()
  const ko = lang === 'ko'
  const labels = JOB_STATE_LABELS[lang]
  const client = useQueryClient()
  const queue = useQuery({ queryKey: ['jobs'], queryFn: () => api<Job[]>('/jobs'), refetchInterval: 3000 })
  const jobs = queue.data ?? []
  const [drafts, setDrafts] = useState<Draft[]>(loadPending)
  const [editing, setEditing] = useState<string>()
  const [drag, setDrag] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [confirm, setConfirm] = useState<'run' | 'cleanup' | null>(null)
  const [deleteTargets, setDeleteTargets] = useState<Job[] | null>(null)
  const [action, setAction] = useState<{ job: Job; type: 'resume' | 'export' } | null>(null)
  const [exportName, setExportName] = useState('')
  const [editDestination, setEditDestination] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [copy, setCopy] = useState<{ id: string; done: number; total: number; registered?: boolean }>()
  const fileInput = useRef<HTMLInputElement>(null)

  function saveDrafts(next: Draft[]) {
    setDrafts(next)
    localStorage.setItem(pendingKey, JSON.stringify(next.map(({ id, name, srtName, options }) => ({ id, name, srtName, options }))))
  }
  useEffect(() => {
    if (busy) return
    const known = new Set(queue.data?.map(job => job.id))
    const pending = drafts.filter(row => row.video || row.srt || !known.has(row.id))
    if (pending.length !== drafts.length) saveDrafts(pending)
  }, [queue.data, busy, drafts])
  function filesAdded(files: File[]) {
    const videos = files.filter(file => extensions.test(file.name))
    setError(files.length === videos.length ? '' : (ko
      ? '지원하는 영상 파일 형식을 선택하세요. SRT는 영상 옆에서 추가할 수 있습니다.'
      : 'Please select supported video files. You can attach an SRT subtitle file next to each video.'))
    saveDrafts([...drafts, ...videos.map(video => ({ id: crypto.randomUUID().replaceAll('-', ''), name: video.name, video }))])
  }
  function attach(id: string, patch: Partial<Draft>) {
    saveDrafts(drafts.map(row => row.id === id ? { ...row, ...patch, error: undefined } : row))
  }
  function registeredDraft(row: Draft) {
    return row.registered || jobs.some(job => job.id === row.id)
  }
  async function discard(row: Draft) {
    try {
      if (!registeredDraft(row)) await api('/inputs/discard', { id: row.id })
      saveDrafts(drafts.filter(draft => draft.id !== row.id))
    } catch (err) { setError(String(err)) }
  }
  async function clearSubtitle(row: Draft) {
    try {
      if (!registeredDraft(row)) await api('/inputs/discard', { id: row.id })
      attach(row.id, { srt: undefined, srtName: undefined })
    } catch (err) { setError(String(err)) }
  }
  async function launch() {
    if (!model) return
    setBusy(true)
    setConfirm(null)
    setError('')
    let remaining = [...drafts]
    try {
      const readyToCheck = drafts.filter(draft => draft.video && (!draft.srtName || draft.srt))
      let preflight: PreflightResult | undefined
      if (readyToCheck.length > 0) {
        preflight = await api<PreflightResult>('/preflight', {
          items: readyToCheck.map(draft => {
            const opts = normalizeOptions(draft.options)
            return {
              id: draft.id,
              name: draft.name,
              size: (draft.video?.size ?? 0) + (draft.srt?.size ?? 0),
              has_srt: !!draft.srt,
              options: { ...opts, synthesis_profile: model.id },
            }
          }),
        })
        if (preflight.warnings.length > 0) {
          setError(preflight.warnings.join('\n'))
        }
      }
      for (const draft of drafts) {
        try {
          if (!draft.video || (draft.srtName && !draft.srt)) {
            throw new Error(ko ? '영상과 선택한 자막 파일을 다시 고르세요.' : 'Please reselect the video and subtitle files.')
          }
          const check = preflight?.items[draft.id]
          if (check && !check.ok) {
            throw new Error(check.errors.join(' · '))
          }
          const progress = { id: draft.id, total: draft.video.size + (draft.srt?.size ?? 0), registered: check?.registered }
          setCopy({ ...progress, done: 0 })
          await upload(draft.id, 'video', draft.video, done => setCopy({ ...progress, done }))
          if (draft.srt) {
            const offset = draft.video.size
            await upload(draft.id, 'srt', draft.srt, done => setCopy({ ...progress, done: offset + done }))
          }
          await api('/jobs', {
            id: draft.id, has_srt: !!draft.srt, options: { ...normalizeOptions(draft.options), synthesis_profile: model.id },
          })
          remaining = remaining.filter(row => row.id !== draft.id)
          saveDrafts(remaining)
          void client.invalidateQueries({ queryKey: ['jobs'] })
        } catch (err) {
          const registered = preflight?.items[draft.id]?.registered || draft.registered
          remaining = remaining.map(row => row.id === draft.id ? { ...row, error: String(err), registered } : row)
          saveDrafts(remaining)
        }
      }
    } catch (err) {
      setError(String(err))
    } finally {
      setBusy(false)
      setCopy(undefined)
      void client.invalidateQueries({ queryKey: ['settings'] })
    }
  }
  const eligible = jobs.filter((job): job is Job & { work_directory: string } => Boolean(job.work_directory))
  const picked = eligible.filter(job => selected.includes(job.id))
  const totalSize = picked.reduce((total, job) => total + (job.bytes ?? 0), 0)
  const path = settings ? windowsPath(settings.destination) : (ko ? '저장 위치 읽는 중' : 'Loading export folder…')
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
    }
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
  const pending = jobs.filter(job => ['queued', 'running', 'export_queued', 'cloud_wait', 'cloud_queued'].includes(job.state)).length
  const finishedRemovable = jobs.filter(job => ['saved', 'existing'].includes(job.state))
  const model = settings?.synthesis_models.find(option => option.id === settings.synthesis_profile)
  const remoteDrafts = drafts.filter(draft => !draft.options?.prepare_only)
  const runnableRemoteDrafts = remoteDrafts.filter(draft => {
    if (!model?.available) return false
    if (!draft.srtName && draft.options?.ko_correction && settings?.codex_available === false) return false
    return true
  })
  const runnableLocalDrafts = drafts.filter(draft => draft.options?.prepare_only)
  const canStartAny = runnableRemoteDrafts.length > 0 || runnableLocalDrafts.length > 0
  const correction = remoteDrafts.some(row => !row.srtName && row.options?.ko_correction)
  const correctionUnavailable = correction && settings?.codex_available === false
  return <main className="page space-y-8">
    <div className="intro">
      <div>
        <h1>{ko ? '영상 문서화' : 'Video to Knowledge'}</h1>
        <p>{ko ? '화면과 대사를 읽을 수 있는 문서로 만듭니다.' : 'Turn spoken content and key visual slides into self-contained, source-verified documents.'}</p>
      </div>
      {settings && <div className="disk-summary">
        <DiskSpace label={ko ? '작업 디스크' : 'Work Disk'} path={settings.work_directory} free={settings.work_free} />
        <DiskSpace label={ko ? '최종 저장 디스크' : 'Export Disk'} path={settings.destination} free={settings.destination_free} />
      </div>}
    </div>

    <section className="panel intake" aria-labelledby="intake-title">
      <div className="panel-title"><div className="section-icon"><FilePlus2 size={21} /></div><h2 id="intake-title">{ko ? '새 작업' : 'New Job'}</h2></div>
      <div className={'dropzone' + (drag ? ' is-dragging' : '')}
        onDragOver={event => { event.preventDefault(); if (!busy) setDrag(true) }}
        onDragLeave={() => setDrag(false)}
        onDrop={event => { event.preventDefault(); setDrag(false); if (!busy) filesAdded(Array.from(event.dataTransfer.files)) }}>
        <div className="upload-icon"><UploadCloud size={26} /></div>
        <div>
          <strong>{ko ? '영상을 여기에 끌어 놓으세요' : 'Drop video files here'}</strong>
          <p>{ko ? '여러 파일을 한 번에 추가할 수 있습니다.' : 'You can queue multiple videos at once.'}</p>
        </div>
        <button className="button outline" disabled={busy} onClick={() => fileInput.current?.click()}><FolderOpen size={18} /> {ko ? '영상 열기' : 'Browse Videos'}</button>
        <input ref={fileInput} type="file" multiple accept="video/*,.mkv,.mts,.m2ts" hidden onChange={event => {
          filesAdded(Array.from(event.currentTarget.files ?? [])); event.currentTarget.value = ''
        }} />
      </div>
      {drafts.length > 0 && <ul className="draft-list">{drafts.map(row => <li key={row.id}>
        <Clapperboard size={20} className="muted-icon" />
        <div className="min-w-0 flex-1">
          <strong className="file-name">{row.name}</strong>
          <p>{row.video && sizeLabel(row.video.size)}{row.srtName ? ' · ' + row.srtName : (ko ? ' · 자동 전사' : ' · Auto STT')}{row.options?.prepare_only && (ko ? ' · 로컬 준비' : ' · Local Prepare')}</p>
          {row.error && <p role="alert" className="error">{row.error}</p>}
          {copy?.id === row.id && <div className="copy-progress"><progress value={copy.done} max={copy.total} /> {sizeLabel(copy.done)} / {sizeLabel(copy.total)}</div>}
        </div>
        {!row.video && <label className="button outline pick-label">{ko ? '영상 다시 선택' : 'Reselect Video'}<input type="file" accept="video/*,.mkv,.mts,.m2ts" disabled={busy}
          onChange={event => { const video = event.currentTarget.files?.[0]; if (video?.name === row.name) attach(row.id, { video }); else setError(ko ? '원래 영상과 같은 파일을 선택하세요.' : 'Please select the same video file.') }} /></label>}
        <label className="button ghost pick-label"><Subtitles size={17} />{row.srt ? (ko ? '자막 변경' : 'Change SRT') : row.srtName ? (ko ? '자막 다시 선택' : 'Reselect SRT') : (ko ? '자막 추가' : 'Add SRT')}
          <input type="file" accept=".srt" disabled={busy} onChange={event => {
            const srt = event.currentTarget.files?.[0]
            if (srt) attach(row.id, { srt, srtName: srt.name })
          }} />
        </label>
        {row.srtName && <button className="button ghost" disabled={busy} onClick={() => void clearSubtitle(row)}>{ko ? '자막 제거' : 'Remove SRT'}</button>}
        <button className="button ghost" disabled={busy} aria-expanded={editing === row.id}
          onClick={() => setEditing(editing === row.id ? undefined : row.id)}>{ko ? '영상 설정' : 'Options'}</button>
        <button aria-label={ko ? row.name + ' 제거' : 'Remove ' + row.name} className="icon-button" disabled={busy} onClick={() => void discard(row)}><X size={18} /></button>
        {editing === row.id && <div className="w-full"><Preferences options={normalizeOptions(row.options)} busy={busy} supplied={!!row.srtName}
          catalog={settings?.document_tags} onChange={next => attach(row.id, { options: next })} /></div>}
      </li>)}</ul>}
      {model && !model.available && <p className="error mt-3" role="status">
        {ko
          ? '선택한 모델의 CLI를 찾을 수 없습니다. CLI를 설치하거나 다른 모델을 선택하세요. 로컬 준비는 사용할 수 있습니다.'
          : 'The CLI for the selected synthesis model was not found. Install/sign in to the CLI or switch models. Local prepare-only mode remains available.'}
      </p>}
      {correctionUnavailable && <p className="error mt-3" role="status">
        {ko ? '한국어 AI 교정에는 Codex CLI가 필요합니다.' : 'Korean AI transcript correction requires Codex CLI.'}
      </p>}
      <div className="intake-footer">
        <button className="button primary ml-auto" disabled={!drafts.length || busy || !model || changingModel || !canStartAny}
          onClick={() => runnableRemoteDrafts.length ? setConfirm('run') : void launch()}>
          <Play size={16} />{busy && copy
            ? (copy.registered ? (ko ? '기존 입력 확인 중' : 'Verifying existing input') : (ko ? '작업 폴더로 복사 중' : 'Copying to workspace'))
            : (ko ? '작업 시작' : 'Start Jobs')}
        </button>
      </div>
    </section>

    <section className="panel" aria-labelledby="jobs-title">
      <div className="panel-title jobs-title">
        <div className="section-icon"><Layers3 size={21} /></div><h2 id="jobs-title">{ko ? '작업 목록' : 'Job Queue'}</h2>
        <span className="count">
          {ko
            ? `${jobs.length}개${pending > 0 ? ` · 진행 또는 대기 ${pending}개` : ''}`
            : `${jobs.length} ${jobs.length === 1 ? 'job' : 'jobs'}${pending > 0 ? ` · ${pending} active` : ''}`}
        </span>
        {finishedRemovable.length > 0 && <button className="button outline danger ml-auto" disabled={busy}
          onClick={() => setDeleteTargets(finishedRemovable)}>
          {ko ? `완료 목록 비우기 · ${finishedRemovable.length}개` : `Clear Completed · ${finishedRemovable.length}`}
        </button>}
      </div>
      {queue.error && <p className="alert error" role="alert">
        {ko ? '연결이 끊겼습니다. ' : 'Disconnected. '}
        {queue.dataUpdatedAt
          ? (ko ? '마지막 수신 ' : 'Last update ') + new Date(queue.dataUpdatedAt).toLocaleTimeString()
          : String(queue.error)}
      </p>}
      {error && <p className="alert error whitespace-pre-wrap" role="alert">{error}</p>}
      {jobs.length ? <div className="table-scroll"><table className="jobs-table">
        <thead><tr><th>{ko ? '영상 및 결과' : 'Video & Output'}</th><th>{ko ? '상태' : 'Status'}</th><th>{ko ? '작업' : 'Actions'}</th></tr></thead>
        <tbody>{jobs.map(job => <tr key={job.id}>
          <td><div className="job-name"><FileText size={19} /><div><strong>{job.name}</strong>{job.synthesis_label && <small>{job.synthesis_label}</small>}{job.destination && <small title={windowsPath(job.destination)}>{windowsPath(job.destination)}</small>}</div></div></td>
          <td><span className={'badge ' + job.state}>{labels[job.state] ?? job.state}</span>
            {job.bars && <div className="stages">
              <label><small>{ko ? `전체 · 완료 단계 ${job.bars.complete}/${job.bars.total}` : `Overall · Stages ${job.bars.complete}/${job.bars.total}`}</small>
                <progress value={job.bars.complete} max={job.bars.total} /></label>
              <label><small>{translateStage(job.bars.label, lang)}{job.bars.count ? ' · ' + (job.bars.done ?? 0) + '/' + job.bars.count : ''}</small>
                <progress value={job.bars.count ? job.bars.done ?? 0 : undefined} max={job.bars.count || undefined} /></label>
              {job.started && <small>{clock((queue.dataUpdatedAt || Date.now()) / 1000 - job.started)}{ko ? ' 경과' : ' elapsed'}</small>}
            </div>}
            {Object.keys(job.progress).length > 0 && <details><summary>{ko ? '단계 기록' : 'Stage Log'}</summary>
              {job.state === 'running' && job.updated && <small>{ko ? '최근 진척 ' : 'Last progress '}{new Date(job.updated * 1000).toLocaleTimeString()}</small>}
              {job.heartbeat && <small>{ko ? '실행자 응답 ' : 'Worker heartbeat '}{new Date(job.heartbeat * 1000).toLocaleTimeString()}</small>}
              {Object.entries(job.progress).map(([label, step]) => <small key={label}>{translateStage(label, lang)} {step.total != null ? step.done + '/' + step.total : ''} · {new Date(step.at * 1000).toLocaleTimeString()}</small>)}
            </details>}
            {job.error && <small className="error">{job.error}</small>}
            {job.cleaned ? <small>{ko ? '작업 파일 정리 완료' : 'Temp workspace cleaned'}</small> : job.state === 'existing' && <small>{ko ? '기존 내보내기' : 'Existing export'}</small>}
          </td>
          <td><div className="row-actions">
            {canOpen(job) && <a className="button outline" href={'#document=' + job.id}>{ko ? '문서 열기' : 'Open Document'}</a>}
            {['prepared', 'failed', 'interrupted', 'quota', 'cloud_wait'].includes(job.state) && <button className="button outline" disabled={busy} onClick={() => setAction({ job, type: 'resume' })}><RotateCcw size={15} />{job.state === 'prepared' ? (ko ? '합성 시작' : 'Start Synthesis') : (ko ? '재개' : 'Resume')}</button>}
            {['export_failed', 'document'].includes(job.state) && <button className="button outline" disabled={busy} onClick={() => { setExportName(''); setAction({ job, type: 'export' }) }}>{ko ? '저장 다시 시도' : 'Retry Export'}</button>}
            {canDelete(job) && <button className="button ghost danger" disabled={busy} onClick={() => setDeleteTargets([job])}>{ko ? '목록 삭제' : 'Remove'}</button>}
          </div></td>
        </tr>)}</tbody>
      </table></div> : <div className="empty">{queue.isPending ? (ko ? '작업을 불러오는 중입니다…' : 'Loading jobs…') : (ko ? '등록된 영상 작업이 없습니다.' : 'No video jobs queued yet.')}</div>}
      <footer className="path-strip"><FolderOpen size={16} /><span>{ko ? '최종 저장 위치' : 'Export Directory'}</span>
        <button className="path-copy" title={ko ? '경로 복사' : 'Copy path'} onClick={() => void navigator.clipboard.writeText(path)}>{path}</button>
        <button className="button outline ml-auto" disabled={busy || !settings} onClick={() => { setError(''); setEditDestination(path) }}>{ko ? '저장 위치 변경' : 'Change Folder'}</button>
      </footer>
    </section>

    <section className="panel" aria-labelledby="cleanup-title">
      <div className="panel-title jobs-title">
        <div className="section-icon"><Trash2 size={19} /></div><h2 id="cleanup-title">{ko ? '작업 파일 정리' : 'Workspace Cleanup'}</h2>
        {eligible.length > 0 && <span className="count">{ko ? `${eligible.length}개 영상` : `${eligible.length} ${eligible.length === 1 ? 'video' : 'videos'}`}</span>}
        <button className="button outline danger ml-auto" disabled={busy || !picked.length} onClick={() => setConfirm('cleanup')}>
          {ko ? `선택한 작업 파일 삭제${picked.length > 0 ? ` · ${picked.length}개` : ''}` : `Delete Selected Temp Files${picked.length > 0 ? ` · ${picked.length}` : ''}`}
        </button>
      </div>
      <p className="cleanup-note">
        {ko
          ? '최종 저장을 마친 영상의 작업 폴더입니다. 영상·자막 복사본, 중간 데이터와 캐시를 영상 단위로 정리합니다.'
          : 'Temporary working folders for exported videos. Clean up copied media, intermediate frames, and caches per video while keeping exported documents.'}
      </p>
      {eligible.length > 0 ? <div className="table-scroll"><table className="cleanup-table">
        <thead><tr><th><input aria-label={ko ? '정리 가능 작업 전체 선택' : 'Select all cleanable jobs'} type="checkbox" disabled={busy}
          checked={picked.length === eligible.length} onChange={e => setSelected(e.target.checked ? eligible.map(job => job.id) : [])} /></th>
          <th>{ko ? '작업 영상 및 폴더' : 'Video & Working Folder'}</th><th>{ko ? '작업 파일 용량' : 'Disk Usage'}</th></tr></thead>
        <tbody>{eligible.map(job => <tr key={job.id}>
          <td><input aria-label={ko ? job.name + ' 작업 파일 선택' : 'Select temp files for ' + job.name} type="checkbox" disabled={busy} checked={selected.includes(job.id)}
            onChange={e => setSelected(e.target.checked ? [...selected, job.id] : selected.filter(id => id !== job.id))} /></td>
          <td><strong>{job.name}</strong><small>{windowsPath(job.work_directory)}</small>
            {job.state === 'cleanup_failed' && <small className="error">{job.error}</small>}</td>
          <td>{job.bytes == null ? (ko ? '확인 불가' : 'Unknown') : sizeLabel(job.bytes)}</td>
        </tr>)}</tbody>
      </table></div> : <div className="empty cleanup-empty">{queue.isPending ? (ko ? '작업 폴더를 확인하는 중입니다…' : 'Scanning working folders…') : (ko ? '정리할 작업 폴더가 없습니다.' : 'No temporary folders to clean up.')}</div>}
    </section>

    {confirm === 'run' && <Modal title={ko ? '작업을 시작할까요?' : 'Start Processing?'} onClose={() => setConfirm(null)}>
      <p>{ko ? `영상 ${drafts.length}개를 점검한 뒤 준비된 작업을 작업 폴더로 복사합니다.` : `Preflight check and queue ${drafts.length} ${drafts.length === 1 ? 'video' : 'videos'} into the local workspace.`}</p>
      {runnableRemoteDrafts.length > 0 && <p>
        {ko
          ? <>최종 정리를 실행하는 영상 {runnableRemoteDrafts.length}개의 대사와 화면 관측 텍스트를 <strong>{model?.label}</strong>에 전송합니다.</>
          : <>Extracted transcripts and visual observation text (0 images) for {runnableRemoteDrafts.length} {runnableRemoteDrafts.length === 1 ? 'video' : 'videos'} will be sent to <strong>{model?.label}</strong>.</>}
      </p>}
      {runnableRemoteDrafts.some(row => !row.srtName && row.options?.ko_correction) &&
        <p>{ko ? '한국어 AI 교정을 켠 영상은 합성에 앞서 자막 텍스트도 Codex에 보냅니다.' : 'Videos with Korean AI correction enabled will also send transcript text to Codex prior to synthesis.'}</p>}
      <div className="dialog-actions"><button className="button outline" onClick={() => setConfirm(null)}>{ko ? '취소' : 'Cancel'}</button><button className="button primary" onClick={() => void launch()}>{ko ? '작업 시작' : 'Start Jobs'}</button></div>
    </Modal>}
    {confirm === 'cleanup' && <Modal title={ko ? '선택한 작업 파일을 삭제할까요?' : 'Delete Selected Temp Files?'} onClose={() => setConfirm(null)}>
      <p>{ko
        ? `${picked.length}개 작업을 정리합니다. 확인된 작업 파일 용량은 ${sizeLabel(totalSize)}입니다. 최종 추출물은 보관합니다.`
        : `Clean up ${picked.length} ${picked.length === 1 ? 'job' : 'jobs'} (${sizeLabel(totalSize)}). Final exported documents remain intact.`}</p>
      <ul className="confirm-list">{picked.map(job => <li key={job.id}><strong>{job.name}</strong><small>{windowsPath(job.work_directory)}</small></li>)}</ul>
      <div className="dialog-actions"><button className="button outline" onClick={() => setConfirm(null)}>{ko ? '취소' : 'Cancel'}</button><button className="button danger-fill" onClick={() => void clean()}>{ko ? '작업 파일 삭제' : 'Delete Temp Files'}</button></div>
    </Modal>}
    {deleteTargets && <Modal title={deleteTargets.length === 1 ? (ko ? '작업 목록에서 삭제할까요?' : 'Remove Job from List?') : (ko ? '완료된 작업 목록을 비울까요?' : 'Clear Completed Jobs?')} onClose={() => !busy && setDeleteTargets(null)}>
      <p>{ko
        ? `${deleteTargets.length}개 항목을 작업 목록에서 제거합니다. 최종 저장 폴더의 결과 문서는 그대로 유지됩니다.`
        : `Remove ${deleteTargets.length} ${deleteTargets.length === 1 ? 'entry' : 'entries'} from the queue. Exported documents in your export folder are not deleted.`}</p>
      {deleteTargets.some(job => Boolean(job.work_directory) || !['saved', 'existing'].includes(job.state)) &&
        <p>{ko ? '정리되지 않은 임시 작업 파일이 남아 있으면 함께 삭제합니다.' : 'Any remaining temporary workspace files will also be removed.'}</p>}
      <ul className="confirm-list">{deleteTargets.map(job => <li key={job.id}><strong>{job.name}</strong>{job.destination && <small>{windowsPath(job.destination)}</small>}</li>)}</ul>
      <div className="dialog-actions"><button className="button outline" disabled={busy} onClick={() => setDeleteTargets(null)}>{ko ? '취소' : 'Cancel'}</button><button className="button danger-fill" disabled={busy} onClick={() => void deleteJobs()}>{ko ? '목록에서 삭제' : 'Remove'}</button></div>
    </Modal>}
    {editDestination !== null && <Modal title={ko ? '최종 저장 위치 변경' : 'Change Export Folder'} onClose={() => !busy && setEditDestination(null)}>
      <form onSubmit={saveDestination}>
        <label className="settings-label">{ko ? '기존 폴더의 전체 경로' : 'Full path to an existing folder'}
          <input value={editDestination} disabled={busy} onChange={event => setEditDestination(event.target.value)}
            spellCheck={false} required />
        </label>
        <p>{ko ? '탐색기 주소창에서 경로를 복사해 붙여 넣으세요. 이후 내보내기부터 적용됩니다.' : 'Paste an existing directory path (Windows or Linux). Applies to subsequent exports.'}</p>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="dialog-actions"><button type="button" className="button outline" disabled={busy} onClick={() => setEditDestination(null)}>{ko ? '취소' : 'Cancel'}</button>
          <button className="button primary" disabled={busy}>{ko ? '저장' : 'Save'}</button></div>
      </form>
    </Modal>}
    {action && <Modal title={action.type === 'export' ? (ko ? '최종 저장 다시 시도' : 'Retry Export') : (ko ? '작업 이어서 실행' : 'Resume Job')} onClose={() => !busy && setAction(null)}>
      <p>{action.job.name}</p>
      {action.type === 'resume' ? action.job.prepare_only && action.job.state !== 'prepared' ?
        <p>{ko ? '이 작업의 로컬 준비를 계속합니다.' : 'Continue local extraction for this job.'}</p> :
        <p>{ko
          ? <>최종 정리에 필요한 대사와 화면 관측 텍스트를 <strong>{action.job.synthesis_label}</strong>에 전송합니다.</>
          : <>Send extracted transcripts and visual observation text to <strong>{action.job.synthesis_label}</strong> for document synthesis.</>}</p> :
        <label className="settings-label">{ko ? '새 하위 폴더 이름 (필요한 경우)' : 'New subfolder name (optional)'}<input value={exportName} onChange={e => setExportName(e.target.value)} /></label>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="dialog-actions"><button className="button outline" disabled={busy} onClick={() => setAction(null)}>{ko ? '취소' : 'Cancel'}</button>
        <button className="button primary" disabled={busy} onClick={() => void runAction()}>{action.type === 'export' ? (ko ? '저장' : 'Export') : (ko ? '실행' : 'Run')}</button></div>
    </Modal>}
  </main>
}

function DiskSpace({ label, path, free }: { label: string; path: string; free: number | null }) {
  const { lang } = useLang()
  const ko = lang === 'ko'
  return <div className="disk" title={windowsPath(path)}><HardDrive size={19} /><div>
    <span>{label} · {diskName(path)}</span><strong>{free === null ? (ko ? '폴더 확인 필요' : 'Check folder') : sizeLabel(free) + (ko ? ' 여유' : ' free')}</strong>
  </div></div>
}

function Preferences({ options, busy, supplied, catalog, onChange }: {
  options: Options; busy: boolean; supplied?: boolean; catalog?: DocumentTagCatalog; onChange: (value: Options) => void
}) {
  const { lang } = useLang()
  const ko = lang === 'ko'
  const audioDescriptions = AUDIO_DESCRIPTIONS[lang]
  const forceSttBySetting = options.profile === 'stock' || options.audio_preset !== 'clean' || options.ko_correction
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
    const current = tags[field]
    const next = current.includes(id) ? current.filter(item => item !== id) : [...current, id]
    onChange({ ...options, document_tags: { ...tags, [field]: next } })
  }
  const topicLabels = catalog
    ? tags.topics.map(id => {
      const found = catalog.topics.find(item => item.id === id)
      return translateTag(id, found?.label ?? id, lang)
    })
    : tags.topics
  const activeProfile = supplied ? 'general' : options.profile
  const profileHint = activeProfile === 'stock'
    ? (ko ? '국내 주식 단타 전용 치환 사전과 이상치 점검을 적용합니다.' : 'Applies Korean equity trading vocabulary rules and anomaly checks.')
    : activeProfile === 'none'
      ? (ko ? '주제 태그를 선택해도 전사 어휘 힌트를 적용하지 않습니다.' : 'Disables topic-based vocabulary hints for pure transcription.')
      : topicLabels.length
        ? (ko ? `선택한 주제(${topicLabels.join(', ')}) 어휘를 전사에 자동 반영합니다.` : `Auto-applies vocabulary hints for selected topics (${topicLabels.join(', ')}).`)
        : (ko ? '아래 주제를 선택하면 해당 분야 핵심 용어를 전사에 자동 반영합니다.' : 'Select topics below to guide domain terminology during transcription.')
  return <div className="settings">
    <label>{ko ? '전사 언어' : 'Speech Language'}<select value={supplied ? 'auto' : options.language} disabled={busy || supplied} onChange={e => {
      const nextLang = e.target.value
      const nextProfile = options.profile === 'stock' && !['ko', 'en'].includes(nextLang) ? 'general' : options.profile
      onChange({ ...options, language: nextLang, profile: nextProfile })
    }}>
      <option value="auto">{ko ? '자동' : 'Auto-detect'}</option>
      <option value="ko">{ko ? '한국어' : 'Korean'}</option>
      <option value="en">{ko ? '영어' : 'English'}</option>
      <option value="ja">{ko ? '일본어' : 'Japanese'}</option></select></label>
    <label>{ko ? '전사 프로필' : 'STT Profile'}<select value={activeProfile} disabled={busy || supplied} onChange={e => onChange({ ...options, profile: e.target.value })}>
      <option value="general">{ko ? '자동 (주제 태그 연동)' : 'Auto (linked to topics)'}</option>
      <option value="none">{ko ? '바이어스 없음 (순수 전사)' : 'No bias (raw STT)'}</option>
      <option value="stock" disabled={!['ko', 'en'].includes(options.language)}>{ko ? '국내 주식 단타 (전용 사전, 한·영)' : 'KR Stocks Lexicon (ko/en)'}</option></select>
      <small>{profileHint}</small></label>
    <label>{ko ? '음성 전처리' : 'Audio Preset'}<select value={supplied ? 'clean' : options.audio_preset} disabled={busy || supplied} onChange={e => onChange({ ...options, audio_preset: e.target.value })}>
      <option value="clean">{ko ? '기본 (음량 정규화)' : 'Clean (normalized)'}</option>
      <option value="boost">{ko ? '음량 증폭' : 'Boost'}</option>
      <option value="voice">{ko ? '음성 강조' : 'Voice focus'}</option>
      <option value="strong">{ko ? '강한 음성 보정' : 'Strong speech filter'}</option></select>
      <small>{audioDescriptions[supplied ? 'clean' : options.audio_preset]}</small></label>
    <label>{ko ? '화면 표본' : 'Frame Sampling'}<select value={options.sample_seconds ?? ''} disabled={busy} onChange={e => onChange({ ...options, sample_seconds: Number(e.target.value) || null })}>
      <option value="">{ko ? '기본 (장면 변화 + 30초 보강)' : 'Default (change detection + 30s)'}</option>
      <option value="60">{ko ? '60초 간격 캡처' : 'Every 60s'}</option>
      <option value="120">{ko ? '120초 간격 캡처' : 'Every 120s'}</option></select>
      <small>{ko ? '간격 모드는 끝부분과 문서 분할 경계도 보강합니다.' : 'Interval mode also covers ending frames and window boundaries.'}</small></label>
    <label className="check-option"><input type="checkbox" checked={!supplied && (options.use_local_stt || forceSttBySetting)}
      disabled={busy || supplied || forceSttBySetting}
      onChange={e => onChange({ ...options, use_local_stt: e.target.checked })} />
      <span>{ko ? '로컬 STT 사용' : 'Force Local STT'}<small className="block">{ko ? '내장 텍스트 자막이 있어도 로컬 음성 전사를 실행합니다.' : 'Run local faster-whisper even if embedded subtitles exist.'}</small></span></label>
    <label className="check-option"><input type="checkbox" checked={!supplied && options.ko_correction} disabled={busy || supplied || options.prepare_only}
      onChange={e => onChange({ ...options, ko_correction: e.target.checked })} />
      <span>{ko ? '한국어 AI 추가 교정 (Codex)' : 'Korean AI Correction (Codex)'}<small className="block">{ko ? '기본 STT의 로컬 후처리 후 한국어 자막을 추가로 검토합니다.' : 'Runs an additional Codex pass on Korean transcripts after local cleanup.'}</small></span></label>
    <label className="check-option"><input type="checkbox" checked={options.prepare_only} disabled={busy}
      onChange={e => onChange({ ...options, prepare_only: e.target.checked, ko_correction: false })} /> {ko ? '로컬 준비만 실행' : 'Local Prepare Only (no remote LLM)'}</label>
    {catalog && <div className="tag-section">
      {hasRemovedTags && <div>
        <button className="button ghost" type="button" disabled={busy}
          onClick={() => onChange({ ...options, document_tags: currentTags })}>{ko ? '목록에서 사라진 태그 제거' : 'Remove obsolete tags'}</button>
      </div>}
      <div className="tag-group">
        <span className="tag-label">{ko ? '문서 형식 (선택 1개)' : 'Format (pick one)'}</span>
        <div className="tag-chips">{catalog.formats.map(item => <button key={item.id} type="button" disabled={busy}
          className={'tag-chip' + (tags.format === item.id ? ' active' : '')}
          aria-pressed={tags.format === item.id}
          onClick={() => onChange({ ...options, document_tags: { ...tags, format: tags.format === item.id ? null : item.id } })}>
          {translateTag(item.id, item.label, lang)}</button>)}</div>
      </div>
      <div className="tag-group">
        <span className="tag-label">{ko ? '주제 (복수 선택)' : 'Topics (multi-select)'}</span>
        <div className="tag-chips">{catalog.topics.map(item => <button key={item.id} type="button" disabled={busy}
          className={'tag-chip' + (tags.topics.includes(item.id) ? ' active' : '')}
          aria-pressed={tags.topics.includes(item.id)}
          onClick={() => toggleList('topics', item.id)}>
          {translateTag(item.id, item.label, lang)}</button>)}</div>
      </div>
      <div className="tag-group">
        <span className="tag-label">{ko ? '주요 화면 (복수 선택)' : 'Key Screen Types (multi-select)'}</span>
        <div className="tag-chips">{catalog.screens.map(item => <button key={item.id} type="button" disabled={busy}
          className={'tag-chip' + (tags.screens.includes(item.id) ? ' active' : '')}
          aria-pressed={tags.screens.includes(item.id)}
          onClick={() => toggleList('screens', item.id)}>
          {translateTag(item.id, item.label, lang)}</button>)}</div>
      </div>
    </div>}
  </div>
}
