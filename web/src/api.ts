export type TagOption = { id: string; label: string }
export type DocumentTagCatalog = { topics: TagOption[]; formats: TagOption[]; screens: TagOption[] }
export type DocumentTags = { topics: string[]; format: string | null; screens: string[] }
export type PreflightResult = {
  common_errors: string[]
  warnings: string[]
  items: Record<string, { ok: boolean; registered?: boolean; errors: string[]; warnings: string[] }>
}
export type CliProvider = {
  backend: string
  label: string
  model: string
  installed: boolean
  ok: boolean
  status: 'ok' | 'error' | 'not_installed' | 'unchecked'
  elapsed_ms: number | null
  error: string | null
}
export type LibraryDoc = {
  doc_id: string
  doc_kind?: 'document' | 'visual'
  title: string
  section_count: number
  output_language: string
  mtime: number
  /** Same for every version of the document made from one video, so saved choices follow the newest. */
  video_key?: string
}
export type LibraryHit = {
  doc_id: string
  doc_kind?: 'document' | 'visual'
  doc_title: string
  section_id: string
  heading: string
  start: number
  stop: number
  time_label: string
  snippet: string
  score: number
}
export type LibrarySearchResponse = {
  documents: LibraryDoc[]
  hits: LibraryHit[]
}
export type ChatSource = {
  index: number
  doc_id: string
  doc_kind?: 'document' | 'visual'
  doc_title: string
  section_id: string
  heading: string
  time_label: string
  snippet: string
}
export type ChatWebSource = {
  index: number
  title: string
  url: string
  domain: string
  snippet: string
}
export type ChatArtifact = {
  name: string
  path: string
  url: string
  previewable: boolean
  size?: number
}
export type ChatThreadSummary = {
  id: string
  title: string
  profile: string
  effort: string
  scope: string
  web_mode: string
  folder_id?: string
  created: number
  updated: number
  message_count?: number
}
export type ChatFolder = {
  id: string
  name: string
  color: number
  instructions: string
  default_scope: string
  created: number
  updated: number
}
export type ChatAttachment = {
  num: number
  kind: 'file' | 'link'
  name: string
  url: string
  chars: number
  preview: string
  /** Present only for in-memory ephemeral chat attachments before saving. */
  text?: string
}
export type ChatBundle = {
  id: string
  name: string
  color?: number
  members: string[]
  updated: number
}
export type DocFolder = {
  id: string
  name: string
  color: number
  members: string[]
  updated: number
}
export type ShareTarget = 'slack' | 'discord' | 'telegram' | 'notion'
export type ShareSummary = Record<ShareTarget, { ready: boolean; webhook?: string; token?: string; chat_id?: string; page?: string }>
export type ChatMetrics = {
  ttft_ms?: number | null
  total_ms?: number
  chars?: number
  steps?: string[]
  profile?: string
  effort?: string
}
export type ChatThreadDetail = ChatThreadSummary & {
  attachments?: ChatAttachment[]
  messages: {
    id: string
    role: 'user' | 'assistant'
    content: string
    sources?: ChatSource[]
    web_sources?: ChatWebSource[]
    artifacts?: ChatArtifact[]
    route?: string
    metrics?: ChatMetrics
    created: number
  }[]
}
export type ChatStreamEvent =
  | { type: 'thread'; thread: ChatThreadSummary; message_id?: string }
  | { type: 'status'; stage: string }
  | { type: 'route'; route: string; doc_count: number }
  | { type: 'sources'; sources: ChatSource[]; doc_count: number }
  | { type: 'web_sources'; web_sources: ChatWebSource[] }
  | { type: 'reasoning'; chars: number }
  | { type: 'notice'; code: 'web_failed' }
  | { type: 'delta'; text: string }
  | { type: 'replace'; text: string }
  | { type: 'artifacts'; files: ChatArtifact[] }
  | { type: 'metrics'; metrics: ChatMetrics }
  | { type: 'done' }
  | { type: 'error'; error: string }
export type CustomProviderConfig = {
  slot: number
  profile_id: string
  backend: string
  name: string
  base_url: string
  model: string
  api_format: 'openai' | 'anthropic' | 'gemini'
  effort: string
  is_local: boolean
  has_api_key: boolean
  api_key_masked: string
}
export type AudioApiKind = 'openai' | 'gemini' | 'elevenlabs'
export type AudioRole = 'anchor_m' | 'panel_m' | 'panel_f'
/** How audio overviews are spoken: the local voices or the one speech API the user connected. */
export type AudioSettings = {
  engine: 'local' | 'api'
  local_available: boolean
  api: null | { kind: AudioApiKind; model: string; base_url: string; voices: Record<AudioRole, string>; has_key: boolean; key_masked: string; label: string }
  /** The saved connection passed its check and has not changed since: only then can the API be switched on. */
  api_checked: boolean
  defaults: Record<AudioApiKind, { model: string; base_url: string; voices: Record<AudioRole, string> }>
}
export type YtDlpStatus = {
  installed: boolean
  source: 'managed' | 'venv' | 'system' | 'none'
  current_version: string | null
  previous_version: string | null
  can_rollback: boolean
  checked: boolean
  checked_at: number | null
  latest_version: string | null
  update_available: boolean
  published_at: string | null
  html_url: string | null
  active_downloads: number
  error: string | null
}
export type YouTubeProbeResult = {
  canonical_url: string
  video_id: string
  title: string
  display_name: string
  duration: number | null
  uploader: string | null
  estimated_size: number
  reusable_job_id?: string | null
  reusable_size?: number | null
  reusable_past_modes?: string[]
}
export type YouTubeDownloadStatus = {
  id: string
  state: 'starting' | 'downloading' | 'merging' | 'done' | 'failed' | 'cancelled'
  done_bytes: number
  total_bytes: number
  percent: number
  name: string
  error: string | null
  reused?: boolean
  reused_from?: string | null
}
export type ReusableSource = {
  source_job_id: string
  name: string
  size: number
  sha256: string
  source_kind: 'youtube' | 'upload'
  youtube_url: string | null
  last_mode: 'document' | 'visual' | 'subtitle'
  last_updated: number
  past_modes: ('document' | 'visual' | 'subtitle')[]
  available_artifacts: string[]
}
export type UpdateLastResult = {
  state: 'succeeded' | 'failed'
  from_version: string
  target_version: string
  error: string | null
  log_path: string
  finished_at: number
}
export type UpdateStatus = {
  checked: boolean
  checked_at: number | null
  current_version: string
  latest_version: string | null
  tag_name: string | null
  update_available: boolean
  newer_release_exists: boolean
  release_notes: string
  published_at: string | null
  html_url: string | null
  install_mode: 'release_bundle' | 'git_main' | 'blocked_dev'
  can_apply: boolean
  block_reason: 'dev_branch' | 'dirty_worktree' | 'no_bundle_asset' | string | null
  branch: string | null
  busy: boolean
  last_result: UpdateLastResult | null
  error: string | null
  ytdlp?: YtDlpStatus
  ytdlp_update_available?: boolean
  any_update_available?: boolean
  can_apply_any?: boolean
}
export type UpdateApplyResponse = {
  ok: boolean
  target_version?: string | null
  ytdlp_updated?: boolean
  ytdlp_version?: string | null
  restarting: boolean
  status?: UpdateStatus
}
export type Settings = {
  version?: string
  update_checked?: boolean
  update_available?: boolean
  latest_version?: string | null
  ytdlp_installed?: boolean
  ytdlp_version?: string | null
  ytdlp_latest_version?: string | null
  ytdlp_update_available?: boolean
  any_update_available?: boolean
  destination: string; destination_free: number | null; work_directory: string; work_free: number
  codex_available: boolean; synthesis_profile: string
  cli_checked?: boolean; cli_ready?: boolean; cli_providers?: CliProvider[]
  custom_providers?: CustomProviderConfig[]
  synthesis_models: { id: string; label: string; provider_label?: string; backend?: string; available: boolean }[]
  chat_models?: { id: string; label: string; provider_label?: string; backend?: string; available: boolean }[]
  document_tags?: DocumentTagCatalog
  chat_instructions?: string
  audio_available?: boolean
  audio?: AudioSettings
  /** The app's code changed after this server started: new screens may call what it does not have. */
  server_outdated?: boolean
}
export type LocalModelItem = {
  id: string
  label: string
  provider_label: string
  backend: string
  base_url: string
  model: string
  available: boolean
}
export type LocalModelsResponse = {
  models: LocalModelItem[]
  sources: Record<string, { ok: boolean; count: number; error: string | null }>
}
export type CliTestResponse = {
  result: CliProvider
  settings: Settings
}

export async function api<T>(path: string, body?: object): Promise<T> {
  const response = await fetch('/api' + path, body === undefined ? undefined : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  const value = await response.json()
  if (!response.ok) throw new Error(value.error ?? '요청 처리에 실패했습니다.')
  return value as T
}

export function upload(id: string, role: string, file: File, progress: (n: number) => void, customName?: string) {
  const query = new URLSearchParams({ id, role, name: customName ?? file.name })
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/inputs?' + query)
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = event => progress(event.loaded)
    xhr.onload = () => {
      if (xhr.status === 200) resolve()
      else {
        let message = '파일을 복사하지 못했습니다.'
        try { message = JSON.parse(xhr.responseText).error ?? message } catch { /* malformed response */ }
        reject(new Error(message))
      }
    }
    xhr.onerror = xhr.onabort = () => reject(new Error('로컬 파일 복사가 중단되었습니다.'))
    xhr.send(file)
  })
}

/** Attach a file to a conversation; the server keeps only its text. */
export type AttachResult = ChatAttachment & { thread: ChatThreadSummary | null }
/** Attach a file to a conversation, or to 'new' to open one with it; the server keeps only its text. */
export function uploadAttachment(threadId: string, file: File, options: Record<string, string>) {
  return new Promise<AttachResult>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', '/api/library/chats/' + threadId + '/attach?' + new URLSearchParams({ ...options, name: file.name }))
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.onload = () => {
      let body: { error?: string } & Partial<AttachResult> = {}
      try { body = JSON.parse(xhr.responseText) } catch { /* malformed response */ }
      if (xhr.status === 200) resolve(body as AttachResult)
      else reject(new Error(body.error ?? '파일을 첨부하지 못했습니다.'))
    }
    xhr.onerror = xhr.onabort = () => reject(new Error('파일을 보내지 못했습니다. 서버가 응답하지 않습니다.'))
    xhr.send(file)
  })
}

export const sizeLabel = (bytes: number) => {
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(0) + ' KB'
  if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(1) + ' MB'
  return (bytes / 1024 ** 3).toFixed(2) + ' GB'
}

export function clock(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds))
  return [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, whole % 60]
    .map(unit => String(unit).padStart(2, '0')).join(':')
}

export async function streamLibraryChat(
  body: {
    query: string
    thread_id?: string
    history: { role: 'user' | 'assistant'; content: string }[]
    profile: string
    effort: 'low' | 'medium' | 'high'
    web_mode?: 'auto' | 'on' | 'off'
    doc_ids?: string[]
    scope?: string
    output_language: string
    task?: string
    ephemeral?: boolean
    folder_id?: string
    attachments?: { num: number; kind: 'file' | 'link'; name: string; url: string; text: string }[]
  },
  onEvent: (event: ChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch('/api/library/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!response.ok) {
    let msg = '요청 처리에 실패했습니다.'
    try {
      const err = await response.json()
      msg = err.error ?? msg
    } catch { /* ignore */ }
    throw new Error(msg)
  }
  const reader = response.body?.getReader()
  if (!reader) return
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    let sep = buffer.indexOf('\n\n')
    while (sep !== -1) {
      const frame = buffer.slice(0, sep)
      buffer = buffer.slice(sep + 2)
      for (const line of frame.split('\n')) {
        if (line.startsWith('data:')) {
          const raw = line.slice(5).trim()
          if (raw) {
            try {
              onEvent(JSON.parse(raw) as ChatStreamEvent)
            } catch { /* ignore malformed frame */ }
          }
        }
      }
      sep = buffer.indexOf('\n\n')
    }
  }
}
