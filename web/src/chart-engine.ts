import {
  BarChart, CandlestickChart, CustomChart, FunnelChart, HeatmapChart, LineChart, RadarChart, ScatterChart, TreemapChart,
} from 'echarts/charts'
import { GridComponent, RadarComponent, TooltipComponent, VisualMapContinuousComponent } from 'echarts/components'
import { init, use, type EChartsCoreOption } from 'echarts/core'
import { SVGRenderer } from 'echarts/renderers'
import { PALETTE, formatNum, type ChartSeries, type ChartSpec, type ChartValue } from './charts'

use([
  BarChart, CandlestickChart, CustomChart, FunnelChart, HeatmapChart, LineChart, RadarChart, ScatterChart, TreemapChart,
  GridComponent, RadarComponent, TooltipComponent, VisualMapContinuousComponent, SVGRenderer,
])

const INK = '#334155'
const numbers = (series: ChartSeries[]) => series.flatMap(s => s.values.flat()).filter((v): v is number => v !== null)
const shown = (value: unknown, unit = '') => typeof value === 'number' ? formatNum(value, unit) : '–'

/** Start a line's axis near its values when they are close together, so an index level does not look flat. */
function zoomed(values: number[]) {
  const low = Math.min(...values), high = Math.max(...values)
  return low > 0 && high - low < high / 2
}

/** A tooltip line as text, so names from the model are never read as HTML. */
function tip(text: string) {
  const line = document.createElement('div')
  line.textContent = text
  return line
}

function chartOption({ type, unit, labels, series, names }: ChartSpec): EChartsCoreOption {
  const base = {
    animationDuration: matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 450,
    textStyle: { fontFamily: getComputedStyle(document.body).fontFamily },
    color: PALETTE,
  }
  const tooltip = {
    confine: true, borderColor: '#d5e4dc', textStyle: { color: '#0f172a', fontSize: 12.5 },
    valueFormatter: (value: unknown) => Array.isArray(value) ? value.map(v => shown(v)).join(' / ') : shown(value, unit),
  }
  if (type === 'radar') {
    const top = Math.max(...numbers(series), 0)
    const low = Math.min(...numbers(series), 0)
    return {
      ...base, tooltip: { ...tooltip, trigger: 'item' },
      radar: {
        radius: '68%', axisName: { color: INK, fontWeight: 600 }, splitArea: { show: false },
        indicator: labels.map(name => ({ name, max: top || 1, min: low })),
      },
      series: [{
        type: 'radar', symbolSize: 6,
        data: series.map(s => ({
          name: s.name, value: labels.map((_, i) => s.values[i] ?? null),
          itemStyle: { color: s.color }, lineStyle: { width: 2.5 }, areaStyle: { opacity: .1 },
        })),
      }],
    }
  }

  const one = labels.map((name, i) => ({ name, value: series[0].values[i], color: PALETTE[i % PALETTE.length] }))
    .filter((item): item is { name: string; value: number; color: string } => typeof item.value === 'number')
  if (type === 'treemap') {
    return {
      ...base, tooltip: { ...tooltip, trigger: 'item' },
      series: [{
        type: 'treemap', roam: false, nodeClick: false, breadcrumb: { show: false }, top: 2, left: 2, right: 2, bottom: 2,
        itemStyle: { borderColor: '#fff', borderWidth: 2, gapWidth: 2 },
        label: { color: '#fff', fontWeight: 650, formatter: ({ name, value }: { name: string; value: number }) => `${name}\n${shown(value, unit)}` },
        data: one.filter(item => item.value > 0).map(item => ({ ...item, itemStyle: { color: item.color } })),
      }],
    }
  }
  if (type === 'funnel') {
    return {
      ...base, tooltip: { ...tooltip, trigger: 'item' },
      series: [{
        // Names beside the stages: the last stages are too narrow to hold them.
        type: 'funnel', sort: 'none', gap: 3, left: '6%', width: '58%', top: 6, bottom: 6, minSize: '10%',
        labelLine: { lineStyle: { color: '#94a3b8' } },
        label: { position: 'right', color: INK, fontWeight: 650, formatter: ({ name, value }: { name: string; value: number }) => `${name}  ${shown(value, unit)}` },
        data: one.filter(item => item.value > 0).map(item => ({ ...item, itemStyle: { color: item.color } })),
      }],
    }
  }
  const grid = { left: 4, right: 18, top: 20, bottom: 4, containLabel: true }
  const valueAxis = {
    type: 'value', axisLabel: { color: '#64748b', formatter: (v: number) => formatNum(v) },
    splitLine: { lineStyle: { color: '#e2e8f0', type: 'dashed' } },
  }
  const namesAxis = (data: string[]) => ({
    type: 'category', data, axisTick: { show: false }, axisLine: { lineStyle: { color: '#94a3b8' } },
    axisLabel: { color: INK, fontWeight: 560, hideOverlap: true, overflow: 'truncate', width: 150 },
  })
  if (type === 'heatmap') {
    const values = numbers(series)
    const low = Math.min(...values), high = Math.max(...values)
    // Below and above zero get two colors; otherwise one color from light to strong.
    const both = low < 0 && high > 0
    const edge = Math.max(Math.abs(low), Math.abs(high))
    return {
      ...base, grid: { ...grid, bottom: 44 },
      tooltip: {
        ...tooltip, trigger: 'item',
        formatter: ({ value }: { value: number[] }) => tip(`${series[value[1]].name} · ${labels[value[0]]}: ${shown(value[2], unit)}`),
      },
      xAxis: namesAxis(labels), yAxis: { ...namesAxis(series.map(s => s.name)), inverse: true },
      visualMap: {
        type: 'continuous', min: both ? -edge : low, max: both ? edge : high, orient: 'horizontal', left: 'center', bottom: 0,
        itemHeight: 140, itemWidth: 10, textStyle: { color: '#64748b' }, formatter: (v: number) => formatNum(v),
        inRange: { color: both ? ['#e11d48', '#f8fafc', '#0d9488'] : ['#ecfdf5', '#0d9488'] },
      },
      series: [{
        type: 'heatmap', itemStyle: { borderColor: '#fff', borderWidth: 2, borderRadius: 3 },
        label: { show: labels.length * series.length <= 60, color: '#0f172a', fontSize: 11, formatter: ({ value }: { value: number[] }) => shown(value[2]) },
        data: series.flatMap((s, y) => labels.flatMap((_, x) => typeof s.values[x] === 'number' ? [[x, y, s.values[x]]] : [])),
      }],
    }
  }
  if (type === 'waterfall') {
    // Each value is a change; a bar runs from the total before it to the total after it.
    let total = 0
    const steps = labels.flatMap((label, i) => {
      const change = series[0].values[i]
      if (typeof change !== 'number') return []
      const start = total
      total += change
      return [{ label, start, end: total, change, sum: false }]
    })
    if (names.total) steps.push({ label: names.total, start: 0, end: total, change: total, sum: true })
    const shade = (step: typeof steps[number]) => step.sum ? '#475569' : step.change < 0 ? '#e11d48' : '#059669'
    return {
      ...base, grid,
      tooltip: {
        ...tooltip, trigger: 'item',
        formatter: ({ dataIndex }: { dataIndex: number }) => {
          const step = steps[dataIndex]
          return tip(step.sum ? `${step.label}: ${shown(step.end, unit)}`
            : `${step.label}: ${step.change > 0 ? '+' : ''}${shown(step.change, unit)} → ${shown(step.end, unit)}`)
        },
      },
      xAxis: { ...namesAxis(steps.map(step => step.label)), axisLabel: { ...namesAxis([]).axisLabel, width: Math.floor(560 / Math.max(steps.length, 1)), interval: 0 } },
      yAxis: valueAxis,
      series: [{
        type: 'custom', encode: { x: 0, y: [1, 2] },
        data: steps.map((step, i) => [i, step.start, step.end]),
        renderItem: (params: { dataIndex: number }, api: { value: (n: number) => number; coord: (p: number[]) => number[]; size: (p: number[]) => number[] }) => {
          const step = steps[params.dataIndex]
          const from = api.coord([api.value(0), api.value(1)]), to = api.coord([api.value(0), api.value(2)])
          const width = api.size([1, 0])[0] * 0.56
          const top = Math.min(from[1], to[1])
          return {
            type: 'group', children: [
              { type: 'rect', shape: { x: from[0] - width / 2, y: top, width, height: Math.max(1, Math.abs(from[1] - to[1])), r: 3 }, style: { fill: shade(step) } },
              {
                type: 'text', style: {
                  text: step.sum ? shown(step.end, unit) : `${step.change > 0 ? '+' : ''}${shown(step.change, unit)}`,
                  x: from[0], y: top - 4, align: 'center', verticalAlign: 'bottom', fill: '#0f172a', font: '700 11.5px sans-serif',
                },
              },
            ],
          }
        },
      }],
    }
  }
  if (type === 'scatter' || type === 'bubble') {
    const named = labels.length === series[0].values.length && labels.some((label, i) => label !== String(i + 1))
    const sizes = series.flatMap(s => s.values).flatMap(v => Array.isArray(v) ? [Math.abs(v[2] ?? 0)] : [])
    const biggest = Math.max(...sizes, 0) || 1
    const axisName = (name: string) => name ? { name, nameLocation: 'middle', nameGap: 28, nameTextStyle: { color: '#64748b', fontWeight: 600 } } : {}
    return {
      ...base, grid: { ...grid, left: names.y ? 22 : 4, bottom: names.x ? 26 : 4, top: type === 'bubble' ? 28 : 20 },
      tooltip: {
        ...tooltip, trigger: 'item',
        formatter: (point: { seriesName: string; name: string; value: number[] }) => tip(
          `${point.name || point.seriesName}: ${names.x ? names.x + ' ' : ''}${shown(point.value[0])}, ${names.y ? names.y + ' ' : ''}${shown(point.value[1], unit)}`
          + (type === 'bubble' ? `, ${names.size ? names.size + ' ' : ''}${shown(point.value[2])}` : ''),
        ),
      },
      // Room at both ends, so that the biggest bubbles are not cut by the edge.
      xAxis: { ...valueAxis, scale: true, ...axisName(names.x), ...(type === 'bubble' && { boundaryGap: ['12%', '12%'] }) },
      yAxis: { ...valueAxis, scale: true, ...axisName(names.y), ...(type === 'bubble' && { boundaryGap: ['18%', '18%'] }) },
      series: series.map(s => ({
        name: s.name, type: 'scatter', itemStyle: { color: s.color, opacity: type === 'bubble' ? .6 : .85 },
        // The area of a bubble, not its width, follows the value.
        symbolSize: type === 'bubble' ? (value: number[]) => 12 + 44 * Math.sqrt(Math.abs(value[2]) / biggest) : 11,
        data: s.values.flatMap((value, i) => value ? [{ value, name: named ? labels[i] : '' }] : []),
        label: { show: named && labels.length <= 12, position: 'top', color: INK, formatter: '{b}' },
      })),
    }
  }

  const flat = type === 'horizontal-bar'
  const lines = type === 'line' || type === 'area'
  const stacked = type.startsWith('stacked')
  const candles = type === 'candlestick'
  const labelled = !stacked && !candles && labels.length * series.length <= (lines ? 8 : 16)
  const mixed = !lines && series.some(s => s.line)
  const negative = !candles && numbers(series).some(v => v < 0)
  const category = {
    type: 'category', data: labels, inverse: flat, boundaryGap: !lines || labelled, axisTick: { show: false },
    // Keep the names at the edge of the plot when some bars go below zero.
    axisLine: { onZero: !negative, lineStyle: { color: '#94a3b8' } },
    axisLabel: {
      color: INK, fontWeight: 560, hideOverlap: true, overflow: 'truncate', width: flat ? 150 : undefined,
      ...(!flat && labels.length <= 8 && { interval: 0, width: Math.floor(560 / labels.length) }),
    },
  }
  const right = series.some(s => s.right)
  const zoom = candles || lines && type !== 'area' && zoomed(numbers(series))
  const axes = [
    // Room below the lowest bar for its value.
    { ...valueAxis, scale: zoom, ...(negative && labelled && !lines && { boundaryGap: ['12%', 0] }) },
    ...(right ? [{ ...valueAxis, splitLine: { show: false }, scale: false }] : []),
  ]
  return {
    ...base, grid,
    tooltip: { ...tooltip, trigger: 'axis', axisPointer: { type: lines || candles ? 'line' : 'shadow', shadowStyle: { color: 'rgba(13,148,136,.06)' } } },
    xAxis: flat ? axes[0] : category,
    yAxis: flat ? category : axes,
    series: series.map(s => {
      const line = lines || s.line
      const data: ChartValue[] = labels.map((_, i) => s.values[i] ?? null)
      const common = {
        name: s.name, yAxisIndex: s.right && !flat ? 1 : 0,
        label: {
          show: labelled, color: '#0f172a', fontWeight: 700, fontSize: 11.5, position: flat ? 'right' : 'top',
          formatter: ({ value }: { value: unknown }) => shown(value, s.right ? '' : unit),
        },
        labelLayout: { hideOverlap: true },
        ...(s.right && { tooltip: { valueFormatter: (value: unknown) => shown(value) } }),
      }
      if (candles) return { name: s.name, type: 'candlestick', data, itemStyle: { color: '#e11d48', borderColor: '#e11d48', color0: '#2563eb', borderColor0: '#2563eb' } }
      if (line) return {
        ...common, type: 'line', data, symbol: 'circle', symbolSize: 7, z: 3,
        lineStyle: { width: 2.5, color: s.color }, itemStyle: { color: s.color },
        stack: stacked && lines ? 'total' : undefined, areaStyle: type === 'area' ? { opacity: .16, color: s.color } : undefined,
      }
      return {
        ...common, ...(mixed && { label: { ...common.label, position: 'insideTop', color: '#fff' } }), type: 'bar', barMaxWidth: flat ? 20 : 46, stack: stacked ? 'total' : undefined,
        itemStyle: { color: s.color, borderRadius: stacked ? 0 : 4 },
        data: data.map((value, i) => ({
          value,
          ...(flat && series.length === 1 && !s.ownColor && { itemStyle: { color: PALETTE[i % PALETTE.length] } }),
          ...(typeof value === 'number' && value < 0 && { label: { position: flat ? 'left' : 'bottom' } }),
        })),
      }
    }),
  }
}

/** Draw into `box` once it has a size, and follow its width. Returns the cleanup. */
export function drawChart(box: HTMLElement, spec: ChartSpec) {
  let chart: ReturnType<typeof init> | undefined
  const observer = new ResizeObserver(() => {
    if (!box.clientWidth) return
    if (chart) return chart.resize()
    chart = init(box, null, { renderer: 'svg' })
    chart.setOption(chartOption(spec))
  })
  observer.observe(box)
  return () => { observer.disconnect(); chart?.dispose() }
}
