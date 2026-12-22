/** Saving what the chat draws as files the reader keeps. */

/** A file name from a title: no characters Windows refuses, not too long. */
export function fileName(title: string, fallback: string): string {
  return title.replace(/[\\/:*?"<>|\n\r\t]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 80) || fallback
}

export function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

// Citation marks point to the chat's source list, which a saved picture does not have.
const keep = (node: HTMLElement) => !node.classList?.contains('cite-marks') && !node.classList?.contains('export-skip')

// Copied heights would keep a line's old height where the copy wraps text a little differently.
const styleProperties = () => Array.from(getComputedStyle(document.body)).filter(p => !/^(height|block-size|min-height|min-block-size)$/.test(p))

/** The element as a PNG at twice its size, on white. */
export async function savePng(node: HTMLElement, name: string) {
  const { toBlob } = await import('html-to-image')
  const blob = await toBlob(node, { pixelRatio: 2, backgroundColor: '#ffffff', filter: keep, cacheBust: true, includeStyleProperties: styleProperties() })
  if (blob) downloadBlob(blob, name + '.png')
}

/** The element as an SVG file that keeps its text sharp at any size. */
export async function saveElementSvg(node: HTMLElement, name: string) {
  const { toSvg } = await import('html-to-image')
  const url = await toSvg(node, { backgroundColor: '#ffffff', filter: keep, includeStyleProperties: styleProperties() })
  const svg = decodeURIComponent(url.slice(url.indexOf(',') + 1))
  downloadBlob(new Blob([svg], { type: 'image/svg+xml' }), name + '.svg')
}

/** An SVG drawn by a library, saved as it is. */
export function saveSvgText(svg: string, name: string) {
  const text = /\sxmlns=/.test(svg) ? svg : svg.replace(/<svg/i, '<svg xmlns="http://www.w3.org/2000/svg"')
  downloadBlob(new Blob([text], { type: 'image/svg+xml' }), name + '.svg')
}

function wrapStandaloneSvg(svg: SVGSVGElement, title: string): { text: string; width: number; height: number } {
  const rect = svg.getBoundingClientRect()
  const w = Math.max(1, Math.ceil(rect.width || Number(svg.getAttribute('width')) || 640))
  const h = Math.max(1, Math.ceil(rect.height || Number(svg.getAttribute('height')) || 360))
  const pad = 24
  const head = title ? 34 : 0
  const width = w + pad * 2
  const height = h + pad * 2 + head
  const ns = 'http://www.w3.org/2000/svg'
  const out = document.createElementNS(ns, 'svg')
  const set = (el: Element, attrs: Record<string, string | number>) => {
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v))
  }
  const font = getComputedStyle(svg.parentElement ?? document.body).fontFamily
  set(out, { xmlns: ns, width, height, viewBox: `0 0 ${width} ${height}`, 'font-family': font })
  const back = document.createElementNS(ns, 'rect')
  set(back, { width: '100%', height: '100%', fill: '#ffffff' })
  out.append(back)
  if (title) {
    const label = document.createElementNS(ns, 'text')
    set(label, { x: pad, y: pad + 16, 'font-size': 17, 'font-weight': 700, fill: '#192b27' })
    label.textContent = title
    out.append(label)
  }
  const copy = svg.cloneNode(true) as SVGSVGElement
  copy.removeAttribute('style')
  set(copy, { x: pad, y: pad + head, width: w, height: h })
  out.append(copy)
  return { text: new XMLSerializer().serializeToString(out), width, height }
}

async function rasterizeSvgToPng(svgText: string, width: number, height: number, name: string) {
  const img = new Image()
  img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svgText)
  await img.decode()
  const canvas = Object.assign(document.createElement('canvas'), { width: width * 2, height: height * 2 })
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('canvas')
  ctx.drawImage(img, 0, 0, canvas.width, canvas.height)
  const blob = await new Promise<Blob | null>(done => canvas.toBlob(done, 'image/png'))
  if (!blob) throw new Error('png')
  downloadBlob(blob, name + '.png')
}

export function saveStandaloneSvg(svg: SVGSVGElement, title: string, fallback: string) {
  const { text } = wrapStandaloneSvg(svg, title)
  downloadBlob(new Blob([text], { type: 'image/svg+xml' }), fileName(title, fallback) + '.svg')
}

export async function saveStandalonePng(svg: SVGSVGElement, title: string, fallback: string) {
  const { text, width, height } = wrapStandaloneSvg(svg, title)
  await rasterizeSvgToPng(text, width, height, fileName(title, fallback))
}

/** Save a static HTML preview document (no external resources) as a 2x PNG via SVG foreignObject. */
export async function savePagePng(page: Document, title: string, fallback: string) {
  const root = page.documentElement
  const width = Math.max(1, root.scrollWidth)
  const height = Math.max(1, root.scrollHeight)
  const html = new XMLSerializer().serializeToString(root)
  const text = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><foreignObject x="0" y="0" width="100%" height="100%">${html}</foreignObject></svg>`
  await rasterizeSvgToPng(text, width, height, fileName(title, fallback))
}
