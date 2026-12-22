import { Check, ChevronDown, RefreshCw, Search } from 'lucide-react'
import { Fragment, type KeyboardEvent as ReactKeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { useLang } from './i18n'

export type PickerModel = {
  id: string
  label: string
  provider_label?: string
  backend?: string
  available: boolean
  isLocal?: boolean
}

const isComposingKey = (e: ReactKeyboardEvent) =>
  e.nativeEvent.isComposing || e.keyCode === 229

export function ModelPicker({
  models,
  localModels,
  activeId,
  effort,
  disabled,
  refreshingLocal,
  onSelectModel,
  onSelectEffort,
  onRefreshLocal,
  onConnectAi,
  onDone,
}: {
  models: PickerModel[]
  localModels: PickerModel[]
  activeId: string
  effort: 'low' | 'medium' | 'high'
  disabled?: boolean
  refreshingLocal?: boolean
  onSelectModel: (id: string) => void
  onSelectEffort: (effort: 'low' | 'medium' | 'high') => void
  onRefreshLocal: () => void
  onConnectAi: () => void
  onDone?: () => void
}) {
  const { t } = useLang()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const boxRef = useRef<HTMLDivElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)

  const allAvailable = useMemo(
    () => [...models.filter(m => m.available), ...localModels.filter(m => m.available)],
    [models, localModels],
  )
  const activeModel = allAvailable.find(m => m.id === activeId) ?? models.find(m => m.id === activeId)
  const effortLabel = effort === 'low' ? t('chatEffortLow') : effort === 'high' ? t('chatEffortHigh') : t('chatEffortMedium')

  useEffect(() => {
    if (!open) return
    searchRef.current?.focus()
    const onOutside = (e: MouseEvent) => {
      if (!boxRef.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onOutside)
    return () => document.removeEventListener('mousedown', onOutside)
  }, [open])

  const groups = useMemo(() => {
    const q = query.trim().toLocaleLowerCase()
    const map = new Map<string, PickerModel[]>()
    for (const m of models) {
      const group = m.provider_label ?? m.backend ?? ''
      if (q && !`${group} ${m.label}`.toLocaleLowerCase().includes(q)) continue
      const arr = map.get(group) ?? []
      arr.push(m)
      map.set(group, arr)
    }
    const localFiltered = localModels.filter(m =>
      !q || `${m.provider_label ?? ''} ${m.label} local ollama lmstudio`.toLocaleLowerCase().includes(q)
    )
    return {
      standard: [...map.entries()],
      local: localFiltered,
      hasAnyMatch: [...map.values()].some(arr => arr.length > 0) || localFiltered.length > 0,
    }
  }, [models, localModels, query])

  const firstAvailable = useMemo(
    () => [
      ...groups.standard.flatMap(([, items]) => items),
      ...groups.local,
    ].find(m => m.available),
    [groups],
  )

  function pick(m: PickerModel) {
    setOpen(false)
    setQuery('')
    if (!m.available) {
      onConnectAi()
      return
    }
    onSelectModel(m.id)
    onDone?.()
  }

  if (!allAvailable.length) {
    return <button type="button" className="chat-model-trigger empty" disabled={disabled} onClick={onConnectAi}>
      <strong>{t('noConnectedModels')}</strong>
      <ChevronDown size={14} aria-hidden="true" />
    </button>
  }

  return <div className="chat-model-picker" ref={boxRef}
    onKeyDown={e => {
      if (e.key === 'Escape' && open) {
        e.stopPropagation()
        setOpen(false)
        setQuery('')
      }
    }}>
    <button
      type="button"
      className="chat-model-trigger"
      disabled={disabled}
      aria-haspopup="dialog"
      aria-expanded={open}
      aria-label={t('chatModelLabel')}
      title={activeModel ? `${activeModel.label} · ${effortLabel}` : t('chatModelLabel')}
      onClick={() => { setOpen(v => !v); setQuery('') }}
    >
      <strong className="chat-model-name">{activeModel?.label ?? activeId}</strong>
      <span className="chat-model-effort">{effortLabel}</span>
      <ChevronDown size={14} aria-hidden="true" />
    </button>
    {open && <div className="chat-model-pop" role="dialog" aria-label={t('chatModelLabel')}
      onKeyDown={e => {
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
        e.preventDefault()
        const items = [...e.currentTarget.querySelectorAll<HTMLElement>('input, .chat-model-opt')]
        const at = items.indexOf(document.activeElement as HTMLElement)
        const step = e.key === 'ArrowDown' ? 1 : -1
        items[(at + step + items.length) % items.length]?.focus()
      }}>
      <label className="chat-model-search">
        <Search size={14} aria-hidden="true" />
        <input
          ref={searchRef}
          type="search"
          value={query}
          placeholder={t('chatModelSearch')}
          aria-label={t('chatModelSearch')}
          autoComplete="off"
          onChange={e => setQuery(e.target.value)}
          onKeyDown={e => {
            if (isComposingKey(e)) return
            if (e.key === 'Enter' && firstAvailable) {
              e.preventDefault()
              pick(firstAvailable)
            }
          }}
        />
      </label>
      <div className="chat-model-list">
        {groups.standard.map(([group, items]) => <Fragment key={group || 'default'}>
          {group && <div className="chat-model-group-head">{group}</div>}
          {items.map(m => <button key={m.id} type="button"
            className={'chat-model-opt' + (m.id === activeId ? ' active' : '') + (!m.available ? ' dim' : '')}
            onClick={() => pick(m)}>
            <span className="chat-model-opt-label">{m.label}</span>
            {!m.available && <small className="chat-model-connect">{t('chatModelConnect')}</small>}
            {m.id === activeId && <Check size={14} aria-hidden="true" />}
          </button>)}
        </Fragment>)}
        {(!query.trim() || groups.local.length > 0) && <>
          <div className="chat-model-group-head with-act">
            <span>{t('chatLocalModels')}</span>
            <button type="button" className="icon-button chat-local-refresh"
              aria-label={t('chatLocalRefresh')} title={t('chatLocalRefresh')}
              disabled={refreshingLocal} onClick={onRefreshLocal}>
              <RefreshCw size={13} className={refreshingLocal ? 'spin' : ''} aria-hidden="true" />
            </button>
          </div>
          {groups.local.length ? groups.local.map(m => <button key={m.id} type="button"
            className={'chat-model-opt' + (m.id === activeId ? ' active' : '')}
            onClick={() => pick(m)}>
            <span className="chat-model-opt-label">{m.label}</span>
            <small className="chat-model-sub">{m.provider_label?.replace(/^Local \(|\)$/g, '')}</small>
            {m.id === activeId && <Check size={14} aria-hidden="true" />}
          </button>) : <div className="chat-model-empty">{t('chatLocalNone')}</div>}
        </>}
        {query.trim() && !groups.hasAnyMatch && <div className="chat-model-empty">{t('chatModelNoMatch')}</div>}
      </div>
      <div className="chat-model-effort-box">
        <span>{t('chatEffortLabel')}</span>
        <div className="chat-effort-seg" role="radiogroup" aria-label={t('chatEffortLabel')}>
          {(['low', 'medium', 'high'] as const).map(level => <button
            key={level}
            type="button"
            role="radio"
            aria-checked={effort === level}
            onClick={() => onSelectEffort(level)}>
            {level === 'low' ? t('chatEffortLow') : level === 'high' ? t('chatEffortHigh') : t('chatEffortMedium')}
          </button>)}
        </div>
      </div>
    </div>}
  </div>
}
