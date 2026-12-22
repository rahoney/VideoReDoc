import type { ChatAttachment, ChatBundle } from './api'
import { bundleDocs, docKey, type ScopeDoc } from './scope'

export type ActiveMention = {
  start: number
  end: number
  query: string
}

export type MentionCandidate =
  | { id: string; kind: 'bundle'; label: string; meta: string; insert: string; docIds: string[] }
  | { id: string; kind: 'doc'; label: string; meta: string; docKind: 'document' | 'visual'; insert: string; docIds: string[] }
  | { id: string; kind: 'file'; label: string; meta: string; insert: string; docIds: string[] }

const MENTION_BEFORE_CURSOR = /(?:^|\s)@([^\s@]*)$/

export function findActiveMention(text: string, cursor: number): ActiveMention | null {
  const before = text.slice(0, cursor)
  const match = MENTION_BEFORE_CURSOR.exec(before)
  if (!match) return null
  const query = match[1]
  const start = before.length - query.length - 1
  return { start, end: cursor, query }
}

function mentionToken(label: string): string {
  const clean = label.replace(/"/g, "'").trim()
  return `@"${clean}"`
}

export function buildMentionCandidates(
  documents: ScopeDoc[],
  bundles: ChatBundle[],
  attachments: ChatAttachment[],
  query: string,
  labels: { bundleCount: (n: number) => string; docTag: string; visualTag: string; fileTag: string },
  limit = 10,
): MentionCandidate[] {
  const q = query.trim().toLocaleLowerCase()
  const all: MentionCandidate[] = []

  for (const att of attachments) {
    all.push({
      id: `file:${att.num}`,
      kind: 'file',
      label: `[F${att.num}] ${att.name}`,
      meta: labels.fileTag,
      insert: `[F${att.num}]`,
      docIds: [],
    })
  }

  for (const bundle of bundles) {
    const docs = bundleDocs(bundle, documents)
    if (!docs.length) continue
    all.push({
      id: `bundle:${bundle.id}`,
      kind: 'bundle',
      label: bundle.name,
      meta: labels.bundleCount(docs.length),
      insert: mentionToken(bundle.name),
      docIds: docs.map(d => d.doc_id),
    })
  }

  // Group docs sharing a video_key into one mention entry when both document & visual exist,
  // keeping doc_id uniqueness if titles differ.
  const seenKeys = new Set<string>()
  for (const doc of documents) {
    const key = docKey(doc)
    if (seenKeys.has(key)) continue
    seenKeys.add(key)
    const matchingIds = documents.filter(d => docKey(d) === key).map(d => d.doc_id)
    const docKind = doc.doc_kind === 'visual' ? 'visual' : 'document'
    all.push({
      id: `doc:${doc.doc_id}`,
      kind: 'doc',
      label: doc.title,
      meta: docKind === 'visual' ? labels.visualTag : labels.docTag,
      docKind,
      insert: mentionToken(doc.title),
      docIds: matchingIds,
    })
  }

  if (!q) return all.slice(0, limit)

  const scored = all
    .map(item => {
      const lower = item.label.toLocaleLowerCase()
      if (lower.startsWith(q)) return { item, rank: 0 }
      if (lower.includes(q)) return { item, rank: 1 }
      return null
    })
    .filter((entry): entry is { item: MentionCandidate; rank: number } => entry !== null)
    .sort((a, b) => a.rank - b.rank || a.item.label.length - b.item.label.length)

  return scored.slice(0, limit).map(entry => entry.item)
}

export function insertMentionToken(
  text: string,
  mention: ActiveMention,
  token: string,
): { text: string; cursor: number } {
  const insertion = `${token} `
  const next = text.slice(0, mention.start) + insertion + text.slice(mention.end)
  return { text: next, cursor: mention.start + insertion.length }
}
