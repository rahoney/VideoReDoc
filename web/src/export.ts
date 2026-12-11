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
