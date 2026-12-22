import { ChartColumn, ImageDown, Table2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { CitedText } from './cite'
import { fileName, savePng } from './export'
import { useLang } from './i18n'

export type ChartValue = number | number[] | null
export type ChartSeries = {
  name: string
  values: ChartValue[]
  color?: string
  /** The model named this color, so it must not be replaced by per-bar colors. */
  ownColor?: boolean
  line?: boolean
  right?: boolean
}

export type ChartSpec = {
  type: string
  title: string
  subtitle: string
  unit: string
  labels: string[]
  series: ChartSeries[]
  /** What the axes, the bubble size or a waterfall's last bar stand for, when the model named them. */
  names: { x: string; y: string; size: string; total: string }
}

export const PALETTE = [
  '#0d9488', // deep teal
  '#4f46e5', // editorial indigo
  '#d97706', // warm amber
  '#e11d48', // crisp rose
  '#059669', // emerald
  '#0284c7', // sky blue
  '#7c3aed', // violet
  '#475569', // slate
]

export function formatNum(value: number, unit?: string): string {
  if (!Number.isFinite(value)) return '0'
  const abs = Math.abs(value)
  let formatted: string
  if (abs >= 1_000_000_000) formatted = (value / 1_000_000_000).toFixed(1).replace(/\.0$/, '') + 'B'
  else if (abs >= 1_000_000) formatted = (value / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M'
  else if (abs >= 10_000) formatted = Math.round(value).toLocaleString()
  else if (Number.isInteger(value)) formatted = value.toLocaleString()
  else formatted = Number(value.toFixed(2)).toLocaleString()
  return unit ? `${formatted}${unit}` : formatted
}

/** Parse a model's JSON block, forgiving comments and trailing commas. Throws when it is still not JSON. */
function parseBlock(raw: string) {
  try {
    return JSON.parse(raw)
  } catch {
    const strings = /"(?:[^"\\]|\\.)*"/g
    const kept: string[] = []
    const bare = raw.replace(strings, text => `"${kept.push(text) - 1}"`)
      .replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g, '').replace(/,(\s*[\]}])/g, '$1')
    return JSON.parse(bare.replace(/"(\d+)"/g, (_, index) => kept[Number(index)]))
  }
}

/** A missing or unreadable value stays missing: it must never be drawn as zero. */
function toNumber(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  const text = String(value ?? '').replace(/[,%\s]/g, '')
  return text && Number.isFinite(Number(text)) ? Number(text) : null
}

/** The card tones, so that a chart can use the same colors with the same meaning. */
const TONE_COLORS: Record<string, string> = {
  teal: '#0d9488', indigo: '#4f46e5', amber: '#d97706', rose: '#e11d48', emerald: '#059669', slate: '#475569',
}

/** Types whose values are points with several numbers: [x, y] or [open, close, low, high]. */
const POINT_SIZE: Record<string, number> = { scatter: 2, bubble: 3, candlestick: 4 }

export function parseChartSpec(raw: string): ChartSpec | null {
  try {
    const obj = parseBlock(raw)
    if (!obj || typeof obj !== 'object') return null
    const type = String(obj.type ?? 'bar').toLowerCase()
    const size = POINT_SIZE[type] ?? 1
    const series: ChartSeries[] = []
    for (const item of Array.isArray(obj.series) ? obj.series : []) {
      if (!item || typeof item !== 'object' || !Array.isArray(item.values) || !item.values.length) continue
      const values: ChartValue[] = item.values.map((value: unknown) => {
        if (size === 1) return Array.isArray(value) ? null : toNumber(value)
        const point = Array.isArray(value) ? value.slice(0, size).map(toNumber) : []
        return point.length === size && point.every(n => n !== null) ? point as number[] : null
      })
      if (values.every(value => value === null)) continue
      // The model may name a tone, as on the cards, or give a color code.
      const named = TONE_COLORS[String(item.color ?? '').trim().toLowerCase()]
      const ownColor = Boolean(named) || typeof item.color === 'string' && /^#[0-9a-fA-F]{3,8}$/.test(item.color.trim())
      series.push({
        name: String(item.name ?? `Series ${series.length + 1}`),
        values,
        color: named || (ownColor ? item.color.trim() : PALETTE[series.length % PALETTE.length]),
        ownColor,
        line: item.type === 'line',
        right: item.axis === 'right',
      })
    }
    if (!series.length) return null
    let labels: string[] = Array.isArray(obj.labels) ? obj.labels.map((x: unknown) => String(x ?? '')) : []
    if (!labels.length && size > 1) labels = series[0].values.map((_, i) => String(i + 1))
    if (!labels.length) return null
    const text = (value: unknown) => typeof value === 'string' ? value : ''
    const names = { x: text(obj.x), y: text(obj.y), size: text(obj.size), total: text(obj.total) }
    // Auto-switch crowded bar charts with long labels to horizontal bars so labels never collide.
    let finalType = type
    if (finalType === 'bar' && labels.length > 3) {
      const longest = Math.max(...labels.map(l => [...l].length))
      if (labels.length > 8 || longest * labels.length > 56) finalType = 'horizontal-bar'
    }
    return { type: finalType, title: text(obj.title), subtitle: text(obj.subtitle), unit: text(obj.unit), labels, series, names }
  } catch {
    return null
  }
}

function VisualPending() {
  const { t } = useLang()
  return <div className="visual-pending">{t('chatVisualPending')}</div>
}

function ChartDataTable({ spec }: { spec: ChartSpec }) {
  const formatVal = (v: ChartValue) =>
    v === null ? '—' : Array.isArray(v) ? v.join(' / ') : formatNum(v, spec.unit)
  return <div className="table-scroll">
    <table className="data-table">
      <thead><tr><th></th>{spec.series.map((s, i) => <th key={i} className="num-cell">{s.name}</th>)}</tr></thead>
      <tbody>{spec.labels.map((label, r) => <tr key={r}>
        <td>{label}</td>
        {spec.series.map((s, c) => <td key={c} className="num-cell">{formatVal(s.values[r] ?? null)}</td>)}
      </tr>)}</tbody>
    </table>
  </div>
}

export function ChatChart({ code, streaming = false }: { code: string; streaming?: boolean }) {
  const { t } = useLang()
  const [showTable, setShowTable] = useState(false)
  const [busy, setBusy] = useState(false)
  const cardRef = useRef<HTMLElement>(null)
  const spec = parseChartSpec(code.trim())
  if (!spec) return streaming ? <VisualPending /> : <pre><code>{code}</code></pre>

  const { labels, series } = spec
  const round = spec.type === 'donut' || spec.type === 'pie'
  // Treemaps, funnels and waterfalls write their names on the shapes; a heatmap's rows are its names.
  const named = ['treemap', 'funnel', 'heatmap', 'waterfall'].includes(spec.type)
  const legend = round ? labels.map((label, i) => ({ label, color: PALETTE[i % PALETTE.length] }))
    : series.length > 1 && !named ? series.map(s => ({ label: s.name, color: s.color })) : []

  let donutLabels = labels
  let donutValues = series[0].values.map(v => typeof v === 'number' ? v : 0)
  if (round && labels.length > 6) {
    const pairs = labels.map((label, i) => ({ label, value: Math.max(0, donutValues[i] ?? 0) }))
      .sort((a, b) => b.value - a.value)
    const kept = pairs.slice(0, 5)
    const rest = pairs.slice(5)
    const restSum = rest.reduce((acc, item) => acc + item.value, 0)
    donutLabels = [...kept.map(p => p.label), t('chartOther', { count: rest.length })]
    donutValues = [...kept.map(p => p.value), restSum]
  }

  return <figure className="chat-chart-card" ref={cardRef}>
    <figcaption className="chat-chart-head">
      <div>
        {spec.title && <strong className="chat-chart-title">{spec.title}</strong>}
        {spec.subtitle && <span className="chat-chart-sub"><CitedText text={spec.subtitle} /></span>}
      </div>
      <div className="chat-chart-head-right">
        {!showTable && legend.length > 0 && <div className="chat-chart-legend">
          {legend.map((item, i) => <span key={item.label + i} className="chat-legend-item">
            <i style={{ backgroundColor: item.color }} />{item.label}
          </span>)}
        </div>}
        {!streaming && <div className="chat-chart-tools export-skip">
          <button type="button" className="study-tool" onClick={() => setShowTable(v => !v)}>
            {showTable ? <ChartColumn size={14} aria-hidden="true" /> : <Table2 size={14} aria-hidden="true" />}
            {showTable ? t('chartShowChart') : t('chartShowTable')}
          </button>
          {!showTable && <button type="button" className="study-tool" disabled={busy} onClick={() => {
            if (!cardRef.current) return
            setBusy(true)
            void savePng(cardRef.current, fileName(spec.title, 'chart')).catch(() => { /* ignore */ }).finally(() => setBusy(false))
          }}>
            <ImageDown size={14} aria-hidden="true" /> {t('savePng')}
          </button>}
        </div>}
      </div>
    </figcaption>
    {showTable ? <ChartDataTable spec={spec} />
      : round ? <DonutChart labels={donutLabels} values={donutValues} unit={spec.unit} />
        : <ChartCanvas code={code} spec={spec} />}
  </figure>
}

/** Draws with ECharts, which is downloaded only when an answer has a chart. */
function ChartCanvas({ code, spec }: { code: string; spec: ChartSpec }) {
  const box = useRef<HTMLDivElement>(null)
  const [failed, setFailed] = useState(false)
  const latest = useRef(spec)
  latest.current = spec
  const rows = spec.type === 'horizontal-bar' ? spec.labels.length * (spec.series.length * 18 + 16) + 40 : 0
  useEffect(() => {
    let dispose: (() => void) | undefined
    let alive = true
    void import('./chart-engine').then(({ drawChart }) => {
      if (alive && box.current) dispose = drawChart(box.current, latest.current)
    }).catch(() => { if (alive) setFailed(true) })
    return () => { alive = false; dispose?.() }
  }, [code])
  if (failed) return <pre><code>{code}</code></pre>
  const values = spec.series.map(s => s.name + ': ' + s.values.map((v, i) =>
    `${spec.labels[i] ?? i + 1} ${Array.isArray(v) ? v.join('/') : v ?? '–'}${spec.unit}`).join(', ')).join('; ')
  return <div ref={box} className="chat-chart-canvas" style={rows ? { height: Math.max(130, rows) } : undefined}
    role="img" aria-label={[spec.title, values].filter(Boolean).join('. ')} />
}

function DonutChart({ labels, values, unit }: { labels: string[]; values: number[]; unit: string }) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const clean = values.map(v => Math.max(0, v))
  const total = clean.reduce((a, b) => a + b, 0) || 1
  const cx = 130
  const cy = 115
  const r = 76
  const strokeW = 30
  const circ = 2 * Math.PI * r
  let offset = 0

  return <div className="chat-donut-wrap">
    <svg className="chat-donut-svg" viewBox="0 0 260 230" role="img">
      {clean.map((val, i) => {
        const frac = val / total
        const dash = frac * circ
        const curOffset = offset
        offset += dash
        const isHover = hoverIdx === i
        return <circle key={i} cx={cx} cy={cy} r={r} fill="none"
          stroke={PALETTE[i % PALETTE.length]}
          strokeWidth={isHover ? strokeW + 5 : strokeW}
          strokeDasharray={`${dash} ${circ - dash}`}
          strokeDashoffset={-curOffset}
          transform={`rotate(-90 ${cx} ${cy})`}
          opacity={hoverIdx === null || isHover ? 0.94 : 0.45}
          onMouseEnter={() => setHoverIdx(i)}
          onMouseLeave={() => setHoverIdx(null)}
        />
      })}
      <text x={cx} y={cy - 4} textAnchor="middle" className="chart-donut-big">
        {hoverIdx !== null ? formatNum(clean[hoverIdx] ?? 0, unit) : formatNum(total, unit)}
      </text>
      <text x={cx} y={cy + 16} textAnchor="middle" className="chart-axis-text">
        {hoverIdx !== null ? `${((clean[hoverIdx] / total) * 100).toFixed(1)}%` : 'Total'}
      </text>
    </svg>
    <ul className="chat-donut-list">
      {labels.map((label, i) => {
        const val = clean[i] ?? 0
        const pct = ((val / total) * 100).toFixed(1)
        return <li key={label + i} className={hoverIdx === i ? 'is-hover' : ''}
          onMouseEnter={() => setHoverIdx(i)} onMouseLeave={() => setHoverIdx(null)}>
          <i style={{ backgroundColor: PALETTE[i % PALETTE.length] }} />
          <span className="donut-name">{label}</span>
          <strong>{formatNum(val, unit)}</strong>
          <small>{pct}%</small>
        </li>
      })}
    </ul>
  </div>
}

const VALID_TONES = new Set(['teal', 'indigo', 'amber', 'rose', 'emerald', 'slate'])

type KpiItem = {
  label: string
  value: string
  delta?: string
  note?: string
  tone: string
}

function parseKpi(code: string): KpiItem[] {
  try {
    const parsed = parseBlock(code.trim())
    const arr = Array.isArray(parsed) ? parsed : Array.isArray(parsed?.items) ? parsed.items : []
    return arr
      .filter((x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object')
      .map((x: Record<string, unknown>, i: number) => {
        const rawTone = String(x.tone ?? '').toLowerCase()
        const fallbackTones = ['teal', 'indigo', 'amber', 'emerald', 'rose', 'slate']
        return {
          label: String(x.label ?? ''),
          value: String(x.value ?? ''),
          delta: x.delta ? String(x.delta) : undefined,
          note: x.note ? String(x.note) : undefined,
          tone: VALID_TONES.has(rawTone) ? rawTone : fallbackTones[i % fallbackTones.length],
        }
      })
      .filter((x: KpiItem) => x.label || x.value)
  } catch {
    return []
  }
}

export function KpiCards({ code, streaming = false }: { code: string; streaming?: boolean }) {
  const items = parseKpi(code)
  if (!items.length) {
    if (streaming) return <VisualPending />
    return <pre><code>{code}</code></pre>
  }

  return <div className="kpi-grid">
    {items.map((item, idx) => {
      const deltaClass = item.delta
        ? (/^(?:\+|▲)/.test(item.delta.trim()) ? 'delta-up' : /^(?:-|−|▼)/.test(item.delta.trim()) ? 'delta-down' : '')
        : ''
      return <div key={item.label + idx} className={'kpi-card tone-' + item.tone}>
        <span className="kpi-label">{item.label}</span>
        <div className="kpi-val-row">
          <strong className="kpi-value">{item.value}</strong>
          {item.delta && <span className={'kpi-delta ' + deltaClass}>{item.delta}</span>}
        </div>
        {item.note && <small className="kpi-note"><CitedText text={item.note} /></small>}
      </div>
    })}
  </div>
}

type StepItem = {
  step: string
  title: string
  desc?: string
  tone: string
}

function parseSteps(code: string): { title: string; items: StepItem[] } {
  try {
    const parsed = parseBlock(code.trim())
    const title = !Array.isArray(parsed) && typeof parsed?.title === 'string' ? parsed.title : ''
    const arr = Array.isArray(parsed) ? parsed : Array.isArray(parsed?.items) ? parsed.items : []
    const fallbackTones = ['teal', 'indigo', 'amber', 'emerald', 'rose', 'slate']
    const items = arr
      .filter((x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object')
      .map((x: Record<string, unknown>, i: number) => {
        const rawTone = String(x.tone ?? '').toLowerCase()
        return {
          step: String(x.step ?? String(i + 1).padStart(2, '0')),
          title: String(x.title ?? ''),
          desc: x.desc ? String(x.desc) : undefined,
          tone: VALID_TONES.has(rawTone) ? rawTone : fallbackTones[i % fallbackTones.length],
        }
      })
      .filter((x: StepItem) => x.title)
    return { title, items }
  } catch {
    return { title: '', items: [] }
  }
}

export function StepsFlow({ code, streaming = false }: { code: string; streaming?: boolean }) {
  const { title, items } = parseSteps(code)
  if (!items.length) {
    if (streaming) return <VisualPending />
    return <pre><code>{code}</code></pre>
  }

  return <div className="steps-card-wrap">
    {title && <strong className="steps-card-title">{title}</strong>}
    <ol className="steps-flow-grid">
      {items.map((item, idx) => (
        <li key={item.step + idx} className={'steps-flow-item tone-' + item.tone}>
          <span className="steps-num">{item.step}</span>
          <strong>{item.title}</strong>
          {item.desc && <p>{item.desc}</p>}
        </li>
      ))}
    </ol>
  </div>
}

/** Charts and cards written as tables and lists, so a copied answer is readable where they cannot be drawn. */
export function visualsAsText(markdown: string): string {
  const row = (cells: unknown[]) => '| ' + cells.map(cell => String(cell ?? '').replace(/\|/g, '\\|')).join(' | ') + ' |'
  return markdown.replace(/^```(chart|kpi|steps)[^\n]*\n([\s\S]*?)^```[ \t]*$/gm, (block, kind: string, code: string) => {
    if (kind === 'kpi') {
      return parseKpi(code).map(item => `- **${item.label}**: ${item.value}${item.delta ? ` (${item.delta})` : ''}${item.note ? ` — ${item.note}` : ''}`).join('\n') || block
    }
    if (kind === 'steps') {
      const { title, items } = parseSteps(code)
      const list = items.map((item, i) => `${i + 1}. **${item.title}**${item.desc ? `: ${item.desc}` : ''}`).join('\n')
      return list ? (title ? `**${title}**\n\n` : '') + list : block
    }
    const spec = parseChartSpec(code.trim())
    if (!spec) return block
    const title = [spec.title, spec.subtitle, spec.unit && `(${spec.unit})`].filter(Boolean).join(' ')
    return (title ? `**${title}**\n\n` : '') + [
      row(['', ...spec.series.map(s => s.name)]),
      row(['---', ...spec.series.map(() => '---:')]),
      ...spec.labels.map((label, i) => row([label, ...spec.series.map(s => [s.values[i] ?? ''].flat().join(' / '))])),
    ].join('\n')
  })
}
