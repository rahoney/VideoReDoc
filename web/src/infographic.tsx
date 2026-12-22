import { Download, ImageDown } from 'lucide-react'
import { useRef, useState } from 'react'
import { ChatChart } from './charts'
import { CitedText } from './cite'
import { fileName, saveElementSvg, savePng } from './export'
import { useLang } from './i18n'

/** A one-page infographic: the model writes the content as JSON and this lays it out as a poster. */

const THEMES = new Set(['teal', 'indigo', 'amber', 'rose', 'emerald', 'slate'])
type Stat = { label: string; value: string; delta: string; note: string }
type Part = { heading: string; points: string[]; cite: number[] }
type Step = { title: string; desc: string }
type CompareSide = { title: string; points: string[] }
type Compare = { vs: boolean; left: CompareSide; right: CompareSide }
type TimelineItem = { date: string; title: string; desc: string }
type Timeline = { across: boolean; items: TimelineItem[] }
type BarItem = { label: string; value: string; percent: number }
type CheckItem = { text: string; ok: boolean }
type PyramidItem = { title: string; desc: string }
export type Infographic = {
  title: string; subtitle: string; message: string; theme: string; takeaway: string
  stats: Stat[]; sections: Part[]; steps: Step[]; chart?: Record<string, unknown>
  compare?: Compare; timeline?: Timeline; bars: BarItem[]; checks: CheckItem[]; pyramid: PyramidItem[]
}

function looseObject(code: string): Record<string, unknown> | undefined {
  const text = code.trim()
  for (const candidate of [text, text.slice(text.indexOf('{'), text.lastIndexOf('}') + 1)]) {
    try {
      const value = JSON.parse(candidate)
      if (value && typeof value === 'object' && !Array.isArray(value)) return value as Record<string, unknown>
    } catch { /* try the next form */ }
  }
  return undefined
}

const str = (value: unknown) => typeof value === 'string' ? value.trim() : typeof value === 'number' ? String(value) : ''
const rows = (value: unknown) => (Array.isArray(value) ? value : []).map(row => (row ?? {}) as Record<string, unknown>)
const cites = (value: unknown) => (Array.isArray(value) ? value : [value]).map(Number).filter(n => Number.isInteger(n) && n > 0)

function parseSide(raw: unknown): CompareSide {
  const obj = (raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}) as Record<string, unknown>
  return {
    title: str(obj.title ?? obj.heading),
    points: (Array.isArray(obj.points) ? obj.points : []).map(str).filter(Boolean).slice(0, 6),
  }
}

export function parseInfographic(code: string): Infographic | undefined {
  const x = looseObject(code)
  if (!x) return undefined
  const theme = str(x.theme)
  const chart = x.chart && typeof x.chart === 'object' && !Array.isArray(x.chart) ? x.chart as Record<string, unknown> : undefined
  let compare: Compare | undefined
  if (x.compare && typeof x.compare === 'object' && !Array.isArray(x.compare)) {
    const c = x.compare as Record<string, unknown>
    const left = parseSide(c.left)
    const right = parseSide(c.right)
    if ((left.title || left.points.length) && (right.title || right.points.length)) {
      compare = { vs: c.vs !== false, left, right }
    }
  }
  let timeline: Timeline | undefined
  if (x.timeline) {
    const rawTl = Array.isArray(x.timeline)
      ? { across: false, items: x.timeline }
      : (typeof x.timeline === 'object' ? x.timeline as Record<string, unknown> : {})
    const items = rows(rawTl.items).map(item => ({
      date: str(item.date ?? item.label),
      title: str(item.title),
      desc: str(item.desc ?? item.text),
    })).filter(item => item.date || item.title).slice(0, 6)
    if (items.length) timeline = { across: Boolean(rawTl.across), items }
  }
  const bars = rows(x.bars).map(b => {
    const pct = Number(b.percent ?? b.v ?? 0)
    return { label: str(b.label), value: str(b.value), percent: Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 0 }
  }).filter(b => b.label && b.value).slice(0, 8)
  const checks = rows(x.checks).map(c => ({
    text: str(c.text ?? c.label),
    ok: c.ok !== false,
  })).filter(c => c.text).slice(0, 8)
  const pyramid = rows(x.pyramid).map(p => ({
    title: str(p.title ?? p.label),
    desc: str(p.desc),
  })).filter(p => p.title).slice(0, 5)
  const result: Infographic = {
    title: str(x.title), subtitle: str(x.subtitle), message: str(x.message), takeaway: str(x.takeaway),
    theme: THEMES.has(theme) ? theme : 'teal',
    stats: rows(x.stats).map(s => ({ label: str(s.label), value: str(s.value), delta: str(s.delta), note: str(s.note) }))
      .filter(s => s.label && s.value).slice(0, 4),
    sections: rows(x.sections).map(s => ({
      heading: str(s.heading ?? s.title),
      points: (Array.isArray(s.points) ? s.points : []).map(str).filter(Boolean).slice(0, 4),
      cite: cites(s.cite),
    })).filter(s => s.heading || s.points.length).slice(0, 4),
    steps: rows(x.steps).map(s => ({ title: str(s.title), desc: str(s.desc) })).filter(s => s.title).slice(0, 6),
    chart: chart && Array.isArray(chart.series) && chart.series.length ? chart : undefined,
    compare, timeline, bars, checks, pyramid,
  }
  return result.title || result.stats.length || result.sections.length || result.compare || result.timeline || result.bars.length || result.checks.length || result.pyramid.length
    ? result
    : undefined
}

const deltaTone = (delta: string) => /^[-−▼↓]/.test(delta) ? 'down' : /^[+▲↑]/.test(delta) ? 'up' : ''

export function InfographicBlock({ code, streaming }: { code: string; streaming: boolean }) {
  const { t } = useLang()
  const poster = useRef<HTMLDivElement>(null)
  const [busy, setBusy] = useState('')
  const spec = streaming ? undefined : parseInfographic(code)
  if (!spec) return streaming ? <div className="visual-pending">{t('chatVisualPending')}</div> : <pre><code>{code}</code></pre>
  const name = fileName(spec.title, 'infographic')
  async function save(kind: 'png' | 'svg') {
    if (!poster.current) return
    setBusy(kind)
    try {
      await (kind === 'png' ? savePng(poster.current, name) : saveElementSvg(poster.current, name))
    } catch { /* ignore export failure so the UI stays responsive */ } finally {
      setBusy('')
    }
  }
  return <div className="study-block infographic-block">
    <div className="study-head">
      <strong>{t('taskInfographic')}</strong>
      <button type="button" className="study-tool" disabled={!!busy} onClick={() => void save('png')}><ImageDown size={14} aria-hidden="true" /> {t('savePng')}</button>
      <button type="button" className="study-tool" disabled={!!busy} onClick={() => void save('svg')}><Download size={14} aria-hidden="true" /> {t('saveSvg')}</button>
    </div>
    <div ref={poster} className={'ig-poster ig-' + spec.theme}>
      <header className="ig-hero">
        {spec.subtitle && <small>{spec.subtitle}</small>}
        {spec.title && <h3>{spec.title}</h3>}
        {spec.message && <p>{spec.message}</p>}
      </header>
      {!!spec.stats.length && <div className="ig-stats">
        {spec.stats.map((s, i) => <div key={i} className="ig-stat">
          <b>{s.value}</b>
          {s.delta && <em className={deltaTone(s.delta)}>{s.delta}</em>}
          <span>{s.label}</span>
          {s.note && <small><CitedText text={s.note} /></small>}
        </div>)}
      </div>}
      {spec.compare && <div className={'ig-compare' + (spec.compare.vs ? ' ig-vs' : '')}>
        <div className="ig-compare-col">
          {spec.compare.left.title && <h4>{spec.compare.left.title}</h4>}
          <ul>{spec.compare.left.points.map((p, n) => <li key={n}><CitedText text={p} /></li>)}</ul>
        </div>
        <div className="ig-compare-col alt">
          {spec.compare.right.title && <h4>{spec.compare.right.title}</h4>}
          <ul>{spec.compare.right.points.map((p, n) => <li key={n}><CitedText text={p} /></li>)}</ul>
        </div>
      </div>}
      {spec.chart && <div className="ig-chart"><ChatChart code={JSON.stringify(spec.chart)} /></div>}
      {!!spec.bars.length && <ul className="ig-bars">
        {spec.bars.map((b, i) => <li key={i}>
          <span className="ig-bar-label">{b.label}</span>
          <span className="ig-bar-track"><i style={{ width: `${b.percent}%` }} /></span>
          <b>{b.value}</b>
        </li>)}
      </ul>}
      {spec.timeline && <ol className={'ig-timeline' + (spec.timeline.across ? ' across' : '')}>
        {spec.timeline.items.map((item, i) => <li key={i}>
          {item.date && <b>{item.date}</b>}
          {item.title && <strong>{item.title}</strong>}
          {item.desc && <p><CitedText text={item.desc} /></p>}
        </li>)}
      </ol>}
      {!!spec.pyramid.length && <ol className="ig-pyramid">
        {spec.pyramid.map((p, i) => <li key={i} style={{ width: `${38 + i * 15}%` }}>
          <strong>{p.title}</strong>
          {p.desc && <span>{p.desc}</span>}
        </li>)}
      </ol>}
      {!!spec.sections.length && <div className="ig-sections">
        {spec.sections.map((s, i) => <section key={i}>
          <span className="ig-num">{i + 1}</span>
          <h4>{s.heading}{s.cite.length ? <CitedText text={' [' + s.cite.join(', ') + ']'} /> : null}</h4>
          <ul>{s.points.map((p, n) => <li key={n}><CitedText text={p} /></li>)}</ul>
        </section>)}
      </div>}
      {!!spec.steps.length && <ol className="ig-flow">
        {spec.steps.map((s, i) => <li key={i}><b>{i + 1}</b><strong>{s.title}</strong>{s.desc && <span>{s.desc}</span>}</li>)}
      </ol>}
      {!!spec.checks.length && <ul className="ig-checks">
        {spec.checks.map((c, i) => <li key={i} className={c.ok ? '' : 'no'}><CitedText text={c.text} /></li>)}
      </ul>}
      {spec.takeaway && <footer className="ig-takeaway"><CitedText text={spec.takeaway} /></footer>}
    </div>
  </div>
}

/** The infographic as Markdown, for a copied answer. */
export function infographicAsText(code: string): string | undefined {
  const spec = parseInfographic(code)
  if (!spec) return undefined
  return [
    spec.title && `**${spec.title}**`,
    spec.subtitle,
    spec.message && `> ${spec.message}`,
    ...spec.stats.map(s => `- **${s.label}**: ${s.value}${s.delta ? ` (${s.delta})` : ''}${s.note ? ` — ${s.note}` : ''}`),
    ...(spec.compare ? [
      `\n**${spec.compare.left.title}**\n${spec.compare.left.points.map(p => `- ${p}`).join('\n')}`,
      `\n**${spec.compare.right.title}**\n${spec.compare.right.points.map(p => `- ${p}`).join('\n')}`,
    ] : []),
    ...spec.bars.map(b => `- ${b.label}: ${b.value}`),
    ...(spec.timeline ? spec.timeline.items.map(t => `- **${t.date || t.title}**${t.date && t.title ? ` ${t.title}` : ''}${t.desc ? ` — ${t.desc}` : ''}`) : []),
    ...spec.pyramid.map((p, i) => `${i + 1}. **${p.title}**${p.desc ? `: ${p.desc}` : ''}`),
    ...spec.sections.map(s => `\n**${s.heading}**${s.cite.length ? ` [${s.cite.join(', ')}]` : ''}\n${s.points.map(p => `- ${p}`).join('\n')}`),
    ...spec.steps.map((s, i) => `${i + 1}. **${s.title}**${s.desc ? `: ${s.desc}` : ''}`),
    ...spec.checks.map(c => `- ${c.ok ? '✓' : '✕'} ${c.text}`),
    spec.takeaway && `\n${spec.takeaway}`,
  ].filter(Boolean).join('\n')
}
