export type TagOption = { id: string; label: string }
export type DocumentTagCatalog = { topics: TagOption[]; formats: TagOption[]; screens: TagOption[] }
export type DocumentTags = { topics: string[]; format: string | null; screens: string[] }
export type PreflightResult = {
  common_errors: string[]
  warnings: string[]
  items: Record<string, { ok: boolean; registered?: boolean; errors: string[]; warnings: string[] }>
}
export type CliProvider = {
  backend: 'codex' | 'agy' | 'claude'
  label: string
  model: string
  installed: boolean
  ok: boolean
  status: 'ok' | 'error' | 'not_installed' | 'unchecked'
  elapsed_ms: number | null
  error: string | null
}
export type Settings = {
  destination: string; destination_free: number | null; work_directory: string; work_free: number
  codex_available: boolean; synthesis_profile: string
  cli_checked?: boolean; cli_ready?: boolean; cli_providers?: CliProvider[]
  synthesis_models: { id: string; label: string; provider_label?: string; backend?: string; available: boolean }[]
  document_tags?: DocumentTagCatalog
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

export function upload(id: string, role: string, file: File, progress: (n: number) => void) {
  const query = new URLSearchParams({ id, role, name: file.name })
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
