import { useState } from 'react'

export type ChartSeries = {
  name: string
  values: number[]
  color?: string
}

export type ChartSpec = {
  type?: 'bar' | 'grouped-bar' | 'horizontal-bar' | 'line' | 'area' | 'donut' | 'pie'
  title?: string
  subtitle?: string
  unit?: string
  labels: string[]
  series: ChartSeries[]
}

const PALETTE = [
  '#0d9488', // deep teal
  '#4f46e5', // editorial indigo
  '#d97706', // warm amber
  '#e11d48', // crisp rose
  '#059669', // emerald
  '#0284c7', // sky blue
  '#7c3aed', // violet
  '#475569', // slate
]

function formatNum(value: number, unit?: string): string {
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

function niceTicks(minVal: number, maxVal: number, count = 4): number[] {
  const lo = Math.min(0, minVal)
  const hi = Math.max(0, maxVal)
  const span = hi - lo || 1
  const rough = span / count
  const mag = Math.pow(10, Math.floor(Math.log10(rough)))
  const norm = rough / mag
  const step = (norm <= 1.5 ? 1 : norm <= 3 ? 2 : norm <= 7 ? 5 : 10) * mag
  const start = Math.floor(lo / step) * step
  const end = Math.ceil(hi / step) * step
  const ticks: number[] = []
  for (let v = start; v <= end + step * 0.001; v += step) {
    ticks.push(Number(v.toFixed(6)))
  }
  return ticks.length >= 2 ? ticks : [0, hi || 1]
}

export function parseChartSpec(raw: string): ChartSpec | null {
  try {
    const obj = JSON.parse(raw)
    if (!obj || typeof obj !== 'object') return null
    const labels = Array.isArray(obj.labels) ? obj.labels.map((x: unknown) => String(x ?? '')) : []
    const rawSeries = Array.isArray(obj.series) ? obj.series : []
    const series: ChartSeries[] = []
    for (let i = 0; i < rawSeries.length; i++) {
      const s = rawSeries[i]
      if (!s || typeof s !== 'object' || !Array.isArray(s.values)) continue
      const values = s.values.map((v: unknown) => {
        const n = typeof v === 'number' ? v : Number(String(v ?? '').replace(/[,%\s]/g, ''))
        return Number.isFinite(n) ? n : 0
      })
      if (!values.length) continue
      const color = typeof s.color === 'string' && /^#[0-9a-fA-F]{3,8}$/.test(s.color.trim())
        ? s.color.trim()
        : PALETTE[i % PALETTE.length]
      series.push({ name: String(s.name ?? `Series ${i + 1}`), values, color })
    }
    if (!labels.length || !series.length) return null
    return {
      type: obj.type || 'bar',
      title: typeof obj.title === 'string' ? obj.title : '',
      subtitle: typeof obj.subtitle === 'string' ? obj.subtitle : '',
      unit: typeof obj.unit === 'string' ? obj.unit : '',
      labels,
      series,
    }
  } catch {
    return null
  }
}

export function ChatChart({ code, streaming = false }: { code: string; streaming?: boolean }) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const spec = parseChartSpec(code.trim())

  if (!spec) {
    if (streaming) {
      return <div className="visual-pending">차트 생성 중…</div>
    }
    return <pre><code>{code}</code></pre>
  }

  const kind = spec.type ?? 'bar'
  const labels = spec.labels
  const series = spec.series
  const unit = spec.unit || ''

  return <figure className="chat-chart-card">
    {(spec.title || spec.subtitle || series.length > 1) && <figcaption className="chat-chart-head">
      <div>
        {spec.title && <strong className="chat-chart-title">{spec.title}</strong>}
        {spec.subtitle && <span className="chat-chart-sub">{spec.subtitle}</span>}
      </div>
      {(series.length > 1 || kind === 'donut' || kind === 'pie') && (
        <div className="chat-chart-legend">
          {(kind === 'donut' || kind === 'pie' ? labels : series.map(s => s.name)).map((label, i) => (
            <span key={label + i} className="chat-legend-item">
              <i style={{ backgroundColor: kind === 'donut' || kind === 'pie' ? PALETTE[i % PALETTE.length] : (series[i]?.color ?? PALETTE[i % PALETTE.length]) }} />
              {label}
            </span>
          ))}
        </div>
      )}
    </figcaption>}

    {kind === 'donut' || kind === 'pie' ? <DonutChart labels={labels} values={series[0].values} unit={unit} hoverIdx={hoverIdx} setHoverIdx={setHoverIdx} />
      : kind === 'horizontal-bar' ? <HorizontalBarChart labels={labels} series={series} unit={unit} hoverIdx={hoverIdx} setHoverIdx={setHoverIdx} />
        : kind === 'line' || kind === 'area' ? <LineAreaChart labels={labels} series={series} unit={unit} area={kind === 'area'} hoverIdx={hoverIdx} setHoverIdx={setHoverIdx} />
          : <VerticalBarChart labels={labels} series={series} unit={unit} hoverIdx={hoverIdx} setHoverIdx={setHoverIdx} />}
  </figure>
}

function VerticalBarChart({ labels, series, unit, hoverIdx, setHoverIdx }: {
  labels: string[]; series: ChartSeries[]; unit: string
  hoverIdx: number | null; setHoverIdx: (idx: number | null) => void
}) {
  const width = 640
  const height = 270
  const padL = 56
  const padR = 20
  const padT = 22
  const padB = 44
  const plotW = width - padL - padR
  const plotH = height - padT - padB
  const allVals = series.flatMap(s => s.values)
  const ticks = niceTicks(Math.min(0, ...allVals), Math.max(0, ...allVals))
  const minT = ticks[0]
  const maxT = ticks[ticks.length - 1] || 1
  const yOf = (v: number) => padT + plotH * (1 - (v - minT) / (maxT - minT || 1))
  const baseY = yOf(0)
  const groupW = plotW / Math.max(1, labels.length)
  const innerPad = Math.min(18, groupW * 0.2)
  const barW = Math.max(8, Math.min(44, (groupW - innerPad * 2) / Math.max(1, series.length) - 3))

  return <svg className="chat-chart-svg" viewBox={`0 0 ${width} ${height}`} role="img">
    {ticks.map(t => {
      const y = yOf(t)
      return <g key={t}>
        <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={t === 0 ? '#94a3b8' : '#e2e8f0'} strokeDasharray={t === 0 ? undefined : '3 3'} />
        <text x={padL - 8} y={y + 4} textAnchor="end" className="chart-axis-text">{formatNum(t)}</text>
      </g>
    })}
    {labels.map((label, gi) => {
      const gx = padL + gi * groupW + groupW / 2
      const totalBarsW = series.length * barW + (series.length - 1) * 4
      const startX = gx - totalBarsW / 2
      const isHover = hoverIdx === gi
      return <g key={label + gi} onMouseEnter={() => setHoverIdx(gi)} onMouseLeave={() => setHoverIdx(null)}>
        <rect x={padL + gi * groupW} y={padT} width={groupW} height={plotH} fill={isHover ? 'rgba(13,148,136,0.06)' : 'transparent'} rx={6} />
        {series.map((s, si) => {
          const val = s.values[gi] ?? 0
          const yVal = yOf(val)
          const rectY = Math.min(yVal, baseY)
          const rectH = Math.max(2, Math.abs(baseY - yVal))
          const bx = startX + si * (barW + 4)
          return <g key={s.name + si}>
            <rect x={bx} y={rectY} width={barW} height={rectH} rx={4} fill={s.color || PALETTE[si % PALETTE.length]} opacity={hoverIdx === null || isHover ? 0.92 : 0.45} />
            {(labels.length <= 8 && series.length <= 2 || isHover) && (
              <text x={bx + barW / 2} y={val >= 0 ? rectY - 5 : rectY + rectH + 12} textAnchor="middle" className="chart-val-text">
                {formatNum(val, unit)}
              </text>
            )}
          </g>
        })}
        <text x={gx} y={height - 16} textAnchor="middle" className="chart-label-text">
          {label.length > 14 ? label.slice(0, 13) + '…' : label}
        </text>
      </g>
    })}
  </svg>
}

function HorizontalBarChart({ labels, series, unit, hoverIdx, setHoverIdx }: {
  labels: string[]; series: ChartSeries[]; unit: string
  hoverIdx: number | null; setHoverIdx: (idx: number | null) => void
}) {
  const s = series[0]
  const rowH = 34
  const padL = 136
  const padR = 72
  const padT = 14
  const padB = 14
  const width = 640
  const height = Math.max(120, padT + padB + labels.length * rowH)
  const plotW = width - padL - padR
  const maxV = Math.max(1, ...s.values.map(v => Math.abs(v)))

  return <svg className="chat-chart-svg" viewBox={`0 0 ${width} ${height}`} role="img">
    {labels.map((label, i) => {
      const val = s.values[i] ?? 0
      const y = padT + i * rowH
      const barW = Math.max(4, (Math.abs(val) / maxV) * plotW)
      const isHover = hoverIdx === i
      const color = series.length === 1 ? PALETTE[i % PALETTE.length] : (s.color || PALETTE[0])
      return <g key={label + i} onMouseEnter={() => setHoverIdx(i)} onMouseLeave={() => setHoverIdx(null)}>
        <rect x={4} y={y} width={width - 8} height={rowH - 4} rx={6} fill={isHover ? 'rgba(13,148,136,0.06)' : 'transparent'} />
        <text x={padL - 10} y={y + 19} textAnchor="end" className="chart-label-text">
          {label.length > 16 ? label.slice(0, 15) + '…' : label}
        </text>
        <rect x={padL} y={y + 6} width={plotW} height={18} rx={5} fill="#f1f5f9" />
        <rect x={padL} y={y + 6} width={barW} height={18} rx={5} fill={color} opacity={hoverIdx === null || isHover ? 0.92 : 0.45} />
        <text x={padL + barW + 8} y={y + 19} textAnchor="start" className="chart-val-text">{formatNum(val, unit)}</text>
      </g>
    })}
  </svg>
}

function LineAreaChart({ labels, series, unit, area, hoverIdx, setHoverIdx }: {
  labels: string[]; series: ChartSeries[]; unit: string; area: boolean
  hoverIdx: number | null; setHoverIdx: (idx: number | null) => void
}) {
  const width = 640
  const height = 270
  const padL = 56
  const padR = 24
  const padT = 22
  const padB = 42
  const plotW = width - padL - padR
  const plotH = height - padT - padB
  const allVals = series.flatMap(s => s.values)
  const ticks = niceTicks(Math.min(...allVals), Math.max(...allVals))
  const minT = ticks[0]
  const maxT = ticks[ticks.length - 1] || 1
  const xOf = (i: number) => padL + (labels.length <= 1 ? plotW / 2 : (i / (labels.length - 1)) * plotW)
  const yOf = (v: number) => padT + plotH * (1 - (v - minT) / (maxT - minT || 1))
  const baseY = yOf(Math.max(minT, 0))

  return <svg className="chat-chart-svg" viewBox={`0 0 ${width} ${height}`} role="img">
    <defs>
      {series.map((s, si) => (
        <linearGradient key={si} id={`area-grad-${si}`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={s.color || PALETTE[si % PALETTE.length]} stopOpacity="0.28" />
          <stop offset="100%" stopColor={s.color || PALETTE[si % PALETTE.length]} stopOpacity="0.02" />
        </linearGradient>
      ))}
    </defs>
    {ticks.map(t => {
      const y = yOf(t)
      return <g key={t}>
        <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={t === 0 ? '#94a3b8' : '#e2e8f0'} strokeDasharray={t === 0 ? undefined : '3 3'} />
        <text x={padL - 8} y={y + 4} textAnchor="end" className="chart-axis-text">{formatNum(t)}</text>
      </g>
    })}
    {series.map((s, si) => {
      const pts = labels.map((_, i) => [xOf(i), yOf(s.values[i] ?? 0)] as [number, number])
      const lineD = pts.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
      const areaD = pts.length ? `${lineD} L${pts[pts.length - 1][0].toFixed(1)},${baseY.toFixed(1)} L${pts[0][0].toFixed(1)},${baseY.toFixed(1)} Z` : ''
      const color = s.color || PALETTE[si % PALETTE.length]
      return <g key={s.name + si}>
        {area && areaD && <path d={areaD} fill={`url(#area-grad-${si})`} />}
        <path d={lineD} fill="none" stroke={color} strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
        {pts.map(([x, y], i) => (
          <g key={i}>
            <circle cx={x} cy={y} r={hoverIdx === i ? 5.5 : 3.5} fill="#ffffff" stroke={color} strokeWidth="2.2" />
            {(hoverIdx === i || (labels.length <= 7 && series.length === 1)) && (
              <text x={x} y={y - 9} textAnchor="middle" className="chart-val-text">{formatNum(s.values[i] ?? 0, unit)}</text>
            )}
          </g>
        ))}
      </g>
    })}
    {labels.map((label, i) => {
      const x = xOf(i)
      const sliceW = plotW / Math.max(1, labels.length)
      return <g key={label + i} onMouseEnter={() => setHoverIdx(i)} onMouseLeave={() => setHoverIdx(null)}>
        <rect x={x - sliceW / 2} y={padT} width={sliceW} height={plotH} fill="transparent" />
        {hoverIdx === i && <line x1={x} x2={x} y1={padT} y2={padT + plotH} stroke="#94a3b8" strokeDasharray="3 3" />}
        <text x={x} y={height - 14} textAnchor="middle" className="chart-label-text">
          {label.length > 12 ? label.slice(0, 11) + '…' : label}
        </text>
      </g>
    })}
  </svg>
}

function DonutChart({ labels, values, unit, hoverIdx, setHoverIdx }: {
  labels: string[]; values: number[]; unit: string
  hoverIdx: number | null; setHoverIdx: (idx: number | null) => void
}) {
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

export function KpiCards({ code, streaming = false }: { code: string; streaming?: boolean }) {
  let items: KpiItem[] = []
  try {
    const parsed = JSON.parse(code.trim())
    const arr = Array.isArray(parsed) ? parsed : Array.isArray(parsed?.items) ? parsed.items : []
    items = arr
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
    items = []
  }

  if (!items.length) {
    if (streaming) return <div className="visual-pending">핵심 지표 카드 생성 중…</div>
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
        {item.note && <small className="kpi-note">{item.note}</small>}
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

export function StepsFlow({ code, streaming = false }: { code: string; streaming?: boolean }) {
  let title = ''
  let items: StepItem[] = []
  try {
    const parsed = JSON.parse(code.trim())
    title = !Array.isArray(parsed) && typeof parsed?.title === 'string' ? parsed.title : ''
    const arr = Array.isArray(parsed) ? parsed : Array.isArray(parsed?.items) ? parsed.items : []
    const fallbackTones = ['teal', 'indigo', 'amber', 'emerald', 'rose', 'slate']
    items = arr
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
  } catch {
    items = []
  }

  if (!items.length) {
    if (streaming) return <div className="visual-pending">단계 카드 생성 중…</div>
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
