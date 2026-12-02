import { readFileSync } from 'node:fs'
import { parse, postprocess, preprocess } from 'micromark'
import { gfm } from 'micromark-extension-gfm'
import { decodeString } from 'micromark-util-decode-string'

// Source positions use UTF-16 offsets. Keep slicing in JS so Korean, emoji,
// line endings, Markdown delimiters and every non-destination byte survive.
const destinationTokens = new Set(['resourceDestinationString', 'definitionDestinationString'])
const punctuationOrReference = /\\[!-\/:-@[-`{-~]|&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);|[?#]/g

function pathEnd(raw) {
  for (const part of raw.matchAll(punctuationOrReference)) {
    if (/^[?#]$/.test(decodeString(part[0]))) return part.index
  }
  return raw.length
}

function renamedPath(raw, names) {
  let path
  try {
    path = decodeURIComponent(decodeString(raw)).replace(/^(?:\.\/)+/, '')
  } catch {
    return undefined
  }
  return Object.hasOwn(names, path) ? names[path] : undefined
}

export function rewriteLinks(text, names, legacyOffsets = false) {
  const chunks = preprocess()(text, undefined, true)
  const events = postprocess(parse({ extensions: [gfm()] }).document().write(chunks))
  // Micromark skips the initial BOM before reporting positions.
  const bomLength = !legacyOffsets && text.startsWith('\uFEFF') ? 1 : 0
  const edits = []
  for (const [event, token] of events) {
    if (event !== 'enter' || !destinationTokens.has(token.type)) continue
    const start = token.start.offset + bomLength
    const destination = text.slice(start, token.end.offset + bomLength)
    const end = pathEnd(destination)
    const target = renamedPath(destination.slice(0, end), names)
    if (target !== undefined) edits.push({ start, end: start + end, target })
  }
  const parts = []
  let offset = 0
  for (const { start, end, target } of edits.sort((a, b) => a.start - b.start)) {
    parts.push(text.slice(offset, start), target)
    offset = end
  }
  parts.push(text.slice(offset))
  return parts.join('')
}

const { text, names, legacyOffsets } = JSON.parse(readFileSync(0, 'utf8'))
process.stdout.write(rewriteLinks(text, names, legacyOffsets))
