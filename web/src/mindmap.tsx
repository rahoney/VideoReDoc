import { Download, ImageDown, Maximize2 } from 'lucide-react'
import { type KeyboardEvent as ReactKeyboardEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { saveStandalonePng, saveStandaloneSvg } from './export'
import { type MessageKey, useLang } from './i18n'

/**
 * Pure TypeScript + SVG mind map engine: parses a Markdown outline into a tree and computes
 * collision-free coordinates across 4 layouts (both, right, down/org, radial) with interactive
 * branch folding and streaming incremental rendering.
 */

export const MIND_LAYOUTS = ['both', 'right', 'down', 'radial'] as const
export type MindLayout = (typeof MIND_LAYOUTS)[number]

const LAYOUT_KEYS: Record<MindLayout, MessageKey> = {
  both: 'mindLayoutBoth',
  right: 'mindLayoutRight',
  down: 'mindLayoutDown',
  radial: 'mindLayoutRadial',
}

const LAYOUT_ALIAS: Record<string, MindLayout> = {
  both: 'both', center: 'both', 양쪽: 'both', 가운데: 'both',
  right: 'right', tree: 'right', 오른쪽: 'right',
  down: 'down', org: 'down', orgchart: 'down', vertical: 'down', 아래: 'down', 아래로: 'down', 조직도: 'down',
  radial: 'radial', circle: 'radial', 방사: 'radial', 방사형: 'radial',
}

export interface MindNode {
  id: string
  text: string
  children: MindNode[]
}

export interface MindSpec {
  layout: MindLayout
  asked: boolean
  root: MindNode | null
}

const clean = (text: string) =>
  text
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/(\*\*|__|`|~~|==)/g, '')
    .replace(/^\[[ xX]\]\s+/, '')
    .trim()

export function finishedLines(code: string): string {
  const cut = code.lastIndexOf('\n')
  return cut >= 0 ? code.slice(0, cut + 1) : ''
}

function findLast<T>(arr: readonly T[], pred: (item: T) => boolean): T | undefined {
  for (let i = arr.length - 1; i >= 0; i--) {
    if (pred(arr[i])) return arr[i]
  }
  return undefined
}

export function parseMindmap(code: string): MindSpec {
  let layout: MindLayout | undefined
  let title = ''
  let root: MindNode | null = null
  const tops: MindNode[] = []
  let open: { indent: number; depth: number; node: MindNode }[] = []
  let base = 0

  const attach = (node: MindNode, depth: number) => {
    const parent = findLast(open, o => o.depth < depth)?.node
    ;(parent ? parent.children : tops).push(node)
  }

  for (const raw of code.split('\n')) {
    if (!raw.trim() || /^\s*```/.test(raw)) continue
    const key = /^\s*(layout|title|type)\s*:\s*(.*?)\s*$/i.exec(raw)
    if (key && !root && !tops.length && !open.length) {
      const name = key[1].toLowerCase()
      if (name === 'title') title = clean(key[2])
      else layout ??= LAYOUT_ALIAS[key[2].toLowerCase().replace(/[\s_-]/g, '')]
      continue
    }
    const heading = /^\s*(#{1,6})\s+(.*)$/.exec(raw)
    if (heading) {
      const text = clean(heading[2])
      if (!text) continue
      const level = heading[1].length
      if (level === 1 && !root && !tops.length) {
        root = { id: '', text, children: [] }
        open = [{ indent: -1, depth: 0, node: root }]
        base = 0
        continue
      }
      const depth = Math.max(1, level - 1)
      const node = { id: '', text, children: [] }
      open = open.filter(o => o.depth < depth && o.indent < 0)
      attach(node, depth)
      open.push({ indent: -1, depth, node })
      base = depth
      continue
    }
    const item = /^(\s*)(?:[-*+•]|\d+[.)])\s+(.*)$/.exec(raw) ?? /^(\s+)(\S.*)$/.exec(raw)
    const text = clean(item ? item[2] : raw)
    if (!text) continue
    const indent = item ? item[1].replace(/\t/g, '    ').length : 0
    const lists = open.filter(o => o.indent >= 0)
    const holder = findLast(lists, o => o.indent < indent)
    const depth = holder ? holder.depth + 1 : base + 1
    const node = { id: '', text, children: [] }
    open = open.filter(o => o.depth < depth && (o.indent < indent || o.indent < 0))
    attach(node, depth)
    open.push({ indent, depth, node })
  }

  if (!root) {
    if (tops.length === 1 && !title) root = tops[0]
    else if (tops.length) root = { id: '', text: title || 'Topic', children: tops }
  } else if (tops.length) {
    root.children.unshift(...tops)
  }
  if (root) numberTree(root, '0')
  return { layout: layout ?? 'both', asked: layout !== undefined, root }
}

function numberTree(node: MindNode, id: string) {
  node.id = id
  node.children.forEach((c, i) => numberTree(c, `${id}.${i}`))
}

export function mindmapAsText(code: string): string | undefined {
  const { root } = parseMindmap(code)
  if (!root) return undefined
  const lines = [`**${root.text}**`, '']
  const walk = (n: MindNode, depth: number) =>
    n.children.forEach(c => {
      lines.push(`${'  '.repeat(depth)}- ${c.text}`)
      walk(c, depth + 1)
    })
  walk(root, 0)
  return lines.join('\n')
}

type BoxKind = 0 | 1 | 2
const kindOf = (depth: number): BoxKind => (depth > 1 ? 2 : (depth as BoxKind))

const TYPE: Record<BoxKind, { size: number; weight: number; line: number; px: number; py: number }> = {
  0: { size: 16, weight: 720, line: 23, px: 18, py: 10 },
  1: { size: 14, weight: 650, line: 20, px: 12, py: 7 },
  2: { size: 13.5, weight: 460, line: 19, px: 10, py: 5 },
}

type Measure = (text: string, kind: BoxKind) => number

interface PlacedNode {
  id: string
  lines: string[]
  widths: number[]
  depth: number
  branch: number
  x: number
  y: number
  w: number
  h: number
  kids: number
  hidden: number
  out: { x: number; y: number }
}

interface PlacedEdge {
  id: string
  d: string
  depth: number
  branch: number
}

interface MindPicture {
  nodes: PlacedNode[]
  edges: PlacedEdge[]
  width: number
  height: number
}

const WRAP: Record<MindLayout, number> = { both: 200, right: 220, down: 132, radial: 148 }
const MARGIN = 18

function wrapText(text: string, max: number, width: (s: string) => number): string[] {
  const lines: string[] = []
  let line = ''
  for (const word of text.split(/\s+/).filter(Boolean)) {
    const next = line ? `${line} ${word}` : word
    if (width(next) <= max) {
      line = next
      continue
    }
    if (line) lines.push(line)
    line = ''
    for (const ch of word) {
      if (line && width(line + ch) > max) {
        lines.push(line)
        line = ''
      }
      line += ch
    }
  }
  if (line) lines.push(line)
  return lines.length ? lines : ['']
}

interface Box {
  node: MindNode
  depth: number
  branch: number
  lines: string[]
  widths: number[]
  w: number
  h: number
  kids: Box[]
  count: number
  hidden: number
  x: number
  y: number
  span: number
}

const descendants = (n: MindNode): number =>
  n.children.reduce((sum, c) => sum + 1 + descendants(c), 0)

function makeBoxes(root: MindNode, layout: MindLayout, measure: Measure, folded: ReadonlySet<string>): Box {
  const make = (node: MindNode, depth: number, branch: number): Box => {
    const kind = kindOf(depth)
    const t = TYPE[kind]
    const lines = wrapText(node.text, depth ? WRAP[layout] : Math.max(WRAP[layout], 196), s => measure(s, kind))
    const widths = lines.map(l => measure(l, kind))
    const maxW = Math.max(...widths)
    const shut = folded.has(node.id) && depth > 0
    return {
      node, depth, branch, lines, widths,
      w: Math.ceil(maxW + t.px * 2 + 4),
      h: lines.length * t.line + t.py * 2,
      kids: shut ? [] : node.children.map((c, i) => make(c, depth + 1, depth ? branch : i)),
      count: node.children.length,
      hidden: shut ? descendants(node) : 0,
      x: 0, y: 0, span: 0,
    }
  }
  return make(root, 0, -1)
}

const GAP_X = 42
const gapY = (depth: number) => (depth <= 1 ? 15 : 8)

function band(b: Box): number {
  const inner = b.kids.reduce((sum, k) => sum + band(k), 0) + Math.max(0, b.kids.length - 1) * gapY(b.depth + 1)
  b.span = Math.max(b.h, inner)
  return b.span
}

function sideways(kids: Box[], x: number, y: number, side: 1 | -1) {
  const total = kids.reduce((sum, k) => sum + k.span, 0) + Math.max(0, kids.length - 1) * gapY(kids[0]?.depth ?? 1)
  let top = y - total / 2
  for (const k of kids) {
    k.x = x + (side * k.w) / 2
    k.y = top + k.span / 2
    sideways(k.kids, x + side * (k.w + GAP_X), k.y, side)
    top += k.span + gapY(k.depth)
  }
}

function halves(kids: Box[]): [Box[], Box[]] {
  if (kids.length < 2) return [kids, []]
  const total = kids.reduce((sum, k) => sum + k.span, 0)
  let sum = 0
  let cut = 0
  let best = Infinity
  for (let i = 1; i < kids.length; i++) {
    sum += kids[i - 1].span
    const diff = Math.abs(total - 2 * sum)
    if (diff < best) [best, cut] = [diff, i]
  }
  return [kids.slice(0, cut), kids.slice(cut)]
}

const GAP_DOWN = 34
const GAP_ACROSS = 18
const INDENT = 18
const stacked = (b: Box) => b.depth >= 1 && b.kids.length > 0

function measureWidth(b: Box): number {
  if (!b.kids.length) b.span = b.w
  else if (stacked(b)) b.span = Math.max(b.w, INDENT + Math.max(...b.kids.map(measureWidth)))
  else b.span = Math.max(b.w, b.kids.reduce((sum, k) => sum + measureWidth(k), 0) + (b.kids.length - 1) * GAP_ACROSS)
  return b.span
}

function placeColumn(b: Box, left: number, top: number): number {
  b.x = left + b.w / 2
  b.y = top + b.h / 2
  let y = top + b.h
  for (const k of b.kids) y = placeColumn(k, left + INDENT, y + 8)
  return y
}

function downwards(b: Box, left: number, top: number) {
  b.y = top + b.h / 2
  if (!b.kids.length) {
    b.x = left + b.span / 2
    return
  }
  if (stacked(b)) {
    placeColumn(b, left, top)
    return
  }
  const row = b.kids.reduce((sum, k) => sum + k.span, 0) + (b.kids.length - 1) * GAP_ACROSS
  let x = left + (b.span - row) / 2
  for (const k of b.kids) {
    downwards(k, x, top + b.h + GAP_DOWN)
    x += k.span + GAP_ACROSS
  }
  const middle = (b.kids[0].x + b.kids[b.kids.length - 1].x) / 2
  b.x = Math.min(left + b.span - b.w / 2, Math.max(left + b.w / 2, middle))
}

function radial(root: Box) {
  const rings: Box[][] = []
  const leaves = (b: Box): number => (b.kids.length ? b.kids.reduce((sum, k) => sum + leaves(k), 0) : 1)
  const angles = new Map<Box, number>()
  const place = (b: Box, from: number, to: number) => {
    angles.set(b, (from + to) / 2)
    ;(rings[b.depth] ??= []).push(b)
    const all = leaves(b)
    let at = from
    for (const k of b.kids) {
      const share = ((to - from) * leaves(k)) / all
      place(k, at, at + share)
      at += share
    }
  }
  place(root, -Math.PI / 2, (Math.PI * 3) / 2)
  const reach = (b: Box) => Math.hypot(b.w, b.h) / 2
  const radii = [0]
  for (let d = 1; d < rings.length; d++) {
    const ring = rings[d]
    let r = radii[d - 1] + Math.max(...rings[d - 1].map(reach)) + Math.max(...ring.map(reach)) + 26
    for (let i = 0; i < ring.length; i++) {
      const [a, b] = [ring[i], ring[(i + 1) % ring.length]]
      if (a === b) break
      let step = Math.abs((angles.get(b) ?? 0) - (angles.get(a) ?? 0))
      if (i === ring.length - 1) step = Math.PI * 2 - step
      step = Math.min(step, Math.PI * 2 - step)
      const need = reach(a) + reach(b) + 6
      if (step > 0 && step < Math.PI) r = Math.max(r, need / (2 * Math.sin(step / 2)))
    }
    radii.push(r)
  }
  for (const [b, angle] of angles) {
    b.x = radii[b.depth] * Math.cos(angle)
    b.y = radii[b.depth] * Math.sin(angle)
  }
  return { angles, radii }
}

const f = (n: number) => Math.round(n * 10) / 10

function layoutMindmap(root: MindNode, layout: MindLayout, measure: Measure, folded: ReadonlySet<string>): MindPicture {
  const top = makeBoxes(root, layout, measure, folded)
  const all: Box[] = []
  const collect = (b: Box) => {
    all.push(b)
    b.kids.forEach(collect)
  }
  collect(top)

  let angles = new Map<Box, number>()
  let radii: number[] = []
  const sideOf = new Map<Box, 1 | -1>()
  if (layout === 'both' || layout === 'right') {
    band(top)
    const [right, left] = layout === 'both' ? halves(top.kids) : [top.kids, []]
    sideways(right, top.w / 2 + GAP_X, 0, 1)
    sideways(left, -top.w / 2 - GAP_X, 0, -1)
    const mark = (b: Box, side: 1 | -1) => {
      sideOf.set(b, side)
      b.kids.forEach(k => mark(k, side))
    }
    right.forEach(k => mark(k, 1))
    left.forEach(k => mark(k, -1))
  } else if (layout === 'down') {
    measureWidth(top)
    downwards(top, 0, 0)
  } else {
    ({ angles, radii } = radial(top))
  }

  const minX = Math.min(...all.map(b => b.x - b.w / 2)) - MARGIN
  const minY = Math.min(...all.map(b => b.y - b.h / 2)) - MARGIN
  const maxX = Math.max(...all.map(b => b.x + b.w / 2)) + MARGIN
  const maxY = Math.max(...all.map(b => b.y + b.h / 2)) + MARGIN
  for (const b of all) {
    b.x -= minX
    b.y -= minY
  }

  const edges: PlacedEdge[] = []
  const outs = new Map<Box, { x: number; y: number }>()
  const link = (b: Box, d: string) => edges.push({ id: b.node.id, d, depth: b.depth, branch: b.branch })
  const curve = (x1: number, y1: number, x2: number, y2: number) => {
    const m = (x1 + x2) / 2
    return `M${f(x1)} ${f(y1)}C${f(m)} ${f(y1)} ${f(m)} ${f(y2)} ${f(x2)} ${f(y2)}`
  }

  if (layout === 'both' || layout === 'right') {
    for (const b of all) {
      const side = sideOf.get(b) ?? 1
      outs.set(b, { x: b.x + (side * b.w) / 2, y: b.y })
      for (const k of b.kids) {
        const s = b === top ? (sideOf.get(k) ?? 1) : side
        link(k, curve(b.x + (s * b.w) / 2, b.y, k.x - (s * k.w) / 2, k.y))
      }
    }
  } else if (layout === 'down') {
    for (const b of all) {
      const bottom = b.y + b.h / 2
      outs.set(b, { x: b.x, y: bottom })
      if (!b.kids.length) continue
      if (stacked(b)) {
        const x = b.x - b.w / 2 + INDENT / 2
        for (const k of b.kids) {
          const left = k.x - k.w / 2
          link(k, `M${f(x)} ${f(bottom)}V${f(k.y - 6)}Q${f(x)} ${f(k.y)} ${f(x + 6)} ${f(k.y)}H${f(left)}`)
        }
        continue
      }
      const mid = bottom + GAP_DOWN / 2
      for (const k of b.kids) {
        const kt = k.y - k.h / 2
        if (Math.abs(k.x - b.x) < 1) {
          link(k, `M${f(b.x)} ${f(bottom)}V${f(kt)}`)
          continue
        }
        const turn = Math.min(8, Math.abs(k.x - b.x) / 2)
        const dir = Math.sign(k.x - b.x)
        link(
          k,
          `M${f(b.x)} ${f(bottom)}V${f(mid - turn)}Q${f(b.x)} ${f(mid)} ${f(b.x + dir * turn)} ${f(mid)}` +
            `H${f(k.x - dir * turn)}Q${f(k.x)} ${f(mid)} ${f(k.x)} ${f(mid + turn)}V${f(kt)}`,
        )
      }
    }
  } else {
    const polar = (angle: number, r: number) => [r * Math.cos(angle) - minX, r * Math.sin(angle) - minY]
    for (const b of all) {
      const a = angles.get(b) ?? 0
      const [ox, oy] = polar(a, radii[b.depth] + Math.hypot(b.w, b.h) / 2)
      outs.set(b, b.depth ? { x: ox, y: oy } : { x: b.x, y: b.y + b.h / 2 })
      for (const k of b.kids) {
        const mid = (radii[b.depth] + radii[k.depth]) / 2
        const [c1x, c1y] = b.depth ? polar(a, mid) : polar(angles.get(k) ?? 0, radii[k.depth] / 3)
        const [c2x, c2y] = polar(angles.get(k) ?? 0, mid)
        link(k, `M${f(b.x)} ${f(b.y)}C${f(c1x)} ${f(c1y)} ${f(c2x)} ${f(c2y)} ${f(k.x)} ${f(k.y)}`)
      }
    }
  }

  return {
    nodes: all.map(b => ({
      id: b.node.id,
      lines: b.lines,
      widths: b.widths.map(f),
      depth: b.depth,
      branch: b.branch,
      x: f(b.x),
      y: f(b.y),
      w: b.w,
      h: b.h,
      kids: b.count,
      hidden: b.hidden,
      out: { x: f((outs.get(b) ?? { x: b.x, y: b.y }).x), y: f((outs.get(b) ?? { x: b.x, y: b.y }).y) },
    })),
    edges,
    width: Math.ceil(maxX - minX),
    height: Math.ceil(maxY - minY),
  }
}

const BRANCH_COLORS = ['#086d55', '#4f46e5', '#d97706', '#e11d48', '#059669', '#0284c7', '#7c3aed', '#475569']
const BG = '#ffffff'
const INK = '#162e29'

function hexRgb(hex: string): [number, number, number] {
  const s = hex.length === 4 ? hex.replace(/[^#]/g, '$&$&') : hex
  return [parseInt(s.slice(1, 3), 16), parseInt(s.slice(3, 5), 16), parseInt(s.slice(5, 7), 16)]
}

function mixHex(a: string, b: string, share: number): string {
  const [x, y] = [hexRgb(a), hexRgb(b)]
  return '#' + x.map((v, i) => Math.round(v * share + y[i] * (1 - share)).toString(16).padStart(2, '0')).join('')
}

function makeMeasurer(font: string): Measure {
  const pen = document.createElement('canvas').getContext('2d')
  const cache = new Map<string, number>()
  return (text, kind) => {
    const key = kind + text
    let w = cache.get(key)
    if (w === undefined) {
      const t = TYPE[kind]
      if (pen) pen.font = `${t.weight} ${t.size}px ${font}`
      w = pen ? pen.measureText(text).width : text.length * t.size
      cache.set(key, w)
    }
    return w
  }
}

const SMALLEST_SCALE = 0.72

export function MindMapBlock({ code, streaming }: { code: string; streaming: boolean }) {
  const { t } = useLang()
  const readyCode = streaming ? finishedLines(code) : code
  const spec = useMemo(() => parseMindmap(readyCode), [readyCode])
  const [chosen, setChosen] = useState<MindLayout | null>(null)
  const [folded, setFolded] = useState<ReadonlySet<string>>(() => new Set())
  const [fontsReady, setFontsReady] = useState(false)
  const [room, setRoom] = useState(0)
  const [busy, setBusy] = useState(false)
  const drawingRef = useRef<HTMLDivElement>(null)
  const svgRef = useRef<SVGSVGElement>(null)

  useEffect(() => {
    let alive = true
    void document.fonts?.ready.then(() => { if (alive) setFontsReady(true) })
    return () => { alive = false }
  }, [])

  useLayoutEffect(() => {
    const el = drawingRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setRoom(el.clientWidth))
    ro.observe(el)
    return () => ro.disconnect()
  }, [spec.root])

  const font = useMemo(() => {
    try { return getComputedStyle(document.body).fontFamily || 'system-ui, sans-serif' } catch { return 'system-ui, sans-serif' }
  }, [fontsReady])
  const measure = useMemo(() => makeMeasurer(font), [font])
  const layout = chosen ?? spec.layout
  const picture = useMemo(
    () => (spec.root ? layoutMindmap(spec.root, layout, measure, folded) : null),
    [spec.root, layout, measure, folded],
  )

  if (!spec.root || !picture) {
    return streaming ? <div className="visual-pending">{t('chatVisualPending')}</div> : <pre><code>{code}</code></pre>
  }

  const toggleNode = (id: string) =>
    setFolded(prev => {
      const next = new Set(prev)
      if (!next.delete(id)) next.add(id)
      return next
    })
  const scale = room ? Math.min(1, Math.max(SMALLEST_SCALE, room / picture.width)) : 1
  const rootTitle = spec.root.text

  return <figure className="mindmap-card">
    {!streaming && <div className="mindmap-tools export-skip">
      <div className="mindmap-shapes" role="group" aria-label={t('taskMindmap')}>
        {MIND_LAYOUTS.map(mode => <button key={mode} type="button" aria-pressed={mode === layout}
          onClick={() => setChosen(mode)}>
          {t(LAYOUT_KEYS[mode])}
        </button>)}
      </div>
      <div className="mindmap-exports">
        <button type="button" className="study-tool" disabled={busy} onClick={() => {
          if (!svgRef.current) return
          setBusy(true)
          void saveStandalonePng(svgRef.current, rootTitle, 'mindmap').catch(() => { /* ignore */ }).finally(() => setBusy(false))
        }}><ImageDown size={14} aria-hidden="true" /> {t('savePng')}</button>
        <button type="button" className="study-tool" onClick={() => {
          if (svgRef.current) saveStandaloneSvg(svgRef.current, rootTitle, 'mindmap')
        }}><Download size={14} aria-hidden="true" /> {t('saveSvg')}</button>
        <button type="button" className="study-tool" onClick={() => void drawingRef.current?.requestFullscreen?.()}>
          <Maximize2 size={14} aria-hidden="true" /> {t('slidesFullscreen')}
        </button>
      </div>
    </div>}
    <div className="mindmap-canvas" ref={drawingRef}>
      <svg
        ref={svgRef}
        xmlns="http://www.w3.org/2000/svg"
        viewBox={`0 0 ${picture.width} ${picture.height}`}
        width={Math.round(picture.width * scale)}
        height={Math.round(picture.height * scale)}
        fontFamily={font}
        role="group"
        aria-label={`${t('taskMindmap')}: ${rootTitle}`}
      >
        <g fill="none" strokeLinecap="round">
          {picture.edges.map(e => {
            const col = e.branch < 0 ? '#9ab5ab' : BRANCH_COLORS[e.branch % BRANCH_COLORS.length]
            return <path key={e.id} d={e.d}
              stroke={mixHex(col, BG, e.depth > 1 ? 0.52 : 0.78)}
              strokeWidth={e.depth > 1 ? 1.5 : 2.3} />
          })}
        </g>
        {picture.nodes.map(n => {
          const kind = kindOf(n.depth)
          const typ = TYPE[kind]
          const col = n.branch < 0 ? '#086d55' : BRANCH_COLORS[n.branch % BRANCH_COLORS.length]
          const [fill, stroke, textInk] =
            kind === 0
              ? [INK, INK, '#ffffff']
              : kind === 1
                ? [mixHex(col, BG, 0.13), mixHex(col, BG, 0.52), mixHex(col, INK, 0.62)]
                : [BG, mixHex(col, BG, 0.42), INK]
          const left = n.x - n.w / 2
          const top = n.y - n.h / 2
          const canFold = !streaming && n.kids > 0 && n.depth > 0
          const dx = n.out.x - n.x
          const dy = n.out.y - n.y
          const away = Math.hypot(dx, dy) || 1
          const badge = { x: n.out.x + (dx / away) * 12, y: n.out.y + (dy / away) * 12 }
          const onKeyDown = (e: ReactKeyboardEvent) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              toggleNode(n.id)
            }
          }
          return <g key={n.id}
            className={canFold ? 'mindmap-node' : undefined}
            role={canFold ? 'button' : undefined}
            tabIndex={canFold ? 0 : undefined}
            aria-expanded={canFold ? !n.hidden : undefined}
            onClick={canFold ? () => toggleNode(n.id) : undefined}
            onKeyDown={canFold ? onKeyDown : undefined}
          >
            <rect x={left} y={top} width={n.w} height={n.h}
              rx={kind === 0 ? Math.min(n.h / 2, 20) : kind === 1 ? 9 : 7}
              fill={fill} stroke={stroke} strokeWidth={kind === 2 ? 1 : 1.4} />
            <text x={n.x} textAnchor="middle" dominantBaseline="central"
              fontSize={typ.size} fontWeight={typ.weight} fill={textInk}>
              {n.lines.map((line, i) => <tspan key={i} x={n.x} y={top + typ.py + typ.line * (i + 0.5)}
                textLength={n.widths[i]} lengthAdjust="spacingAndGlyphs">{line}</tspan>)}
            </text>
            {n.hidden > 0 && <g>
              <circle cx={badge.x} cy={badge.y} r={10} fill={BG} stroke={stroke} strokeWidth={1.4} />
              <text x={badge.x} y={badge.y} textAnchor="middle" dominantBaseline="central"
                fontSize={11} fontWeight={700} fill={mixHex(col, INK, 0.7)}>
                {n.hidden > 99 ? '99+' : `+${n.hidden}`}
              </text>
            </g>}
          </g>
        })}
      </svg>
    </div>
  </figure>
}
