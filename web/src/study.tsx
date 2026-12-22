import { ChevronLeft, ChevronRight, Download, Maximize2, Printer, RotateCcw, Shuffle } from 'lucide-react'
import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { CitedText } from './cite'
import { downloadBlob, fileName } from './export'
import { infographicAsText } from './infographic'
import { mindmapAsText } from './mindmap'
import { podcastAsText } from './audio'
import { useLang, type MessageKey } from './i18n'

/** Blocks of the chat's make-menu that the reader works with: flashcards, a quiz and a slide deck. */

type Card = { q: string; a: string; cite: number[] }
type Question = { q: string; choices: string[]; answer: number; explain: string; cite: number[] }
type Slide = { title: string; bullets: string[]; note: string; kpi: { label: string; value: string }[]; cite: number[] }
type Deck = { title: string; slides: Slide[] }

/** JSON as models write it: sometimes with words or a fence around it. */
function looseJson(code: string): unknown {
  const text = code.trim()
  try {
    return JSON.parse(text)
  } catch {
    const start = text.search(/[[{]/)
    const end = Math.max(text.lastIndexOf(']'), text.lastIndexOf('}'))
    if (start < 0 || end <= start) return undefined
    try { return JSON.parse(text.slice(start, end + 1)) } catch { return undefined }
  }
}

const str = (value: unknown) => typeof value === 'string' ? value.trim() : typeof value === 'number' ? String(value) : ''
const cites = (value: unknown) => (Array.isArray(value) ? value : [value]).map(Number).filter(n => Number.isInteger(n) && n > 0)
const list = (value: unknown, key: string) => Array.isArray(value) ? value : (value && typeof value === 'object' && Array.isArray((value as Record<string, unknown>)[key]) ? (value as Record<string, unknown[]>)[key] : [])

export function parseCards(code: string): Card[] {
  return list(looseJson(code), 'cards').map(row => {
    const x = (row ?? {}) as Record<string, unknown>
    return { q: str(x.q ?? x.front ?? x.question), a: str(x.a ?? x.back ?? x.answer), cite: cites(x.cite) }
  }).filter(card => card.q && card.a)
}

export function parseQuiz(code: string): Question[] {
  return list(looseJson(code), 'questions').map(row => {
    const x = (row ?? {}) as Record<string, unknown>
    const choices = (Array.isArray(x.choices ?? x.options) ? (x.choices ?? x.options) as unknown[] : []).map(str).filter(Boolean)
    const answer = Number(x.answer)
    return { q: str(x.q ?? x.question), choices, answer, explain: str(x.explain ?? x.explanation), cite: cites(x.cite) }
  }).filter(q => q.q && q.choices.length >= 2 && Number.isInteger(q.answer) && q.answer >= 0 && q.answer < q.choices.length)
}

export function parseDeck(code: string): Deck {
  const raw = looseJson(code)
  const x = (raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}) as Record<string, unknown>
  const slides = list(raw, 'slides').map(row => {
    const s = (row ?? {}) as Record<string, unknown>
    const kpi = (Array.isArray(s.kpi) ? s.kpi : []).map(k => {
      const item = (k ?? {}) as Record<string, unknown>
      return { label: str(item.label), value: str(item.value) }
    }).filter(k => k.label && k.value).slice(0, 4)
    return {
      title: str(s.title),
      bullets: (Array.isArray(s.bullets) ? s.bullets : []).map(str).filter(Boolean),
      note: str(s.note), kpi, cite: cites(s.cite),
    }
  }).filter(s => s.title || s.bullets.length)
  return { title: str(x.title), slides }
}

function Pending({ code, streaming, empty }: { code: string; streaming: boolean; empty: boolean }): ReactNode {
  const { t } = useLang()
  if (!empty) return null
  return streaming ? <div className="visual-pending">{t('chatVisualPending')}</div> : <pre><code>{code}</code></pre>
}

const citeMarks = (cite: number[]) => cite.length ? <CitedText text={' [' + cite.join(', ') + ']'} /> : null

export function FlashcardDeck({ code, streaming }: { code: string; streaming: boolean }) {
  const { t } = useLang()
  const parsed = streaming ? [] : parseCards(code)
  const [order, setOrder] = useState<number[]>()
  const [at, setAt] = useState(0)
  const [flipped, setFlipped] = useState(false)
  if (!parsed.length) return <Pending code={code} streaming={streaming} empty />
  const cards = (order ?? parsed.map((_, i) => i)).map(i => parsed[i]).filter(Boolean)
  const index = Math.min(at, cards.length - 1)
  const card = cards[index]
  const go = (next: number) => { setAt((next + cards.length) % cards.length); setFlipped(false) }
  return <div className="study-block flash" onKeyDown={e => {
    if (e.target !== e.currentTarget && (e.target as HTMLElement).tagName !== 'BUTTON') return
    if (e.key === 'ArrowRight') go(index + 1)
    else if (e.key === 'ArrowLeft') go(index - 1)
  }}>
    <div className="study-head">
      <strong>{t('taskFlashcards')}</strong>
      <span className="study-count">{index + 1} / {cards.length}</span>
      <button type="button" className="study-tool" onClick={() => {
        setOrder(parsed.map((_, i) => i).sort(() => Math.random() - .5)); setAt(0); setFlipped(false)
      }}><Shuffle size={14} aria-hidden="true" /> {t('flashShuffle')}</button>
    </div>
    <div role="button" tabIndex={0} className={'flash-card' + (flipped ? ' back' : '')} aria-pressed={flipped}
      onClick={e => { if ((e.target as HTMLElement).closest('button, a')) return; setFlipped(f => !f) }}
      onKeyDown={e => {
        if ((e.target as HTMLElement).closest('button, a')) return
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setFlipped(f => !f) }
      }}>
      <small>{flipped ? t('flashBack') : t('flashFront')}</small>
      <span className="flash-text">{flipped ? card.a : card.q}</span>
      {flipped && citeMarks(card.cite)}
      <small className="flash-hint">{t('flashHint')}</small>
    </div>
    <div className="study-nav">
      <button type="button" className="button secondary" onClick={() => go(index - 1)}><ChevronLeft size={15} aria-hidden="true" /> {t('prev')}</button>
      <button type="button" className="button secondary" onClick={() => go(index + 1)}>{t('next')} <ChevronRight size={15} aria-hidden="true" /></button>
    </div>
  </div>
}

export function QuizBlock({ code, streaming }: { code: string; streaming: boolean }) {
  const { t } = useLang()
  const questions = streaming ? [] : parseQuiz(code)
  const [picked, setPicked] = useState<Record<number, number>>({})
  if (!questions.length) return <Pending code={code} streaming={streaming} empty />
  const answered = Object.keys(picked).length
  const correct = questions.filter((q, i) => picked[i] === q.answer).length
  const mark = (n: number) => String.fromCharCode(65 + n)
  return <div className="study-block quiz">
    <div className="study-head">
      <strong>{t('taskQuiz')}</strong>
      <span className="study-count" role="status">{t('quizScore', { correct, answered, total: questions.length })}</span>
      {answered > 0 && <button type="button" className="study-tool" onClick={() => setPicked({})}><RotateCcw size={14} aria-hidden="true" /> {t('quizRetry')}</button>}
    </div>
    <ol className="quiz-list">
      {questions.map((q, i) => {
        const choice = picked[i]
        const done = choice !== undefined
        return <li key={i} className="quiz-item">
          <p className="quiz-q">{q.q}</p>
          <div className="quiz-choices" role="group" aria-label={q.q}>
            {q.choices.map((c, n) => <button key={n} type="button" disabled={done}
              className={'quiz-choice' + (done && n === q.answer ? ' right' : '') + (done && n === choice && n !== q.answer ? ' wrong' : '')}
              onClick={() => setPicked(prev => ({ ...prev, [i]: n }))}>
              <b>{mark(n)}</b><span>{c}</span>
            </button>)}
          </div>
          {done && <p className={'quiz-explain ' + (choice === q.answer ? 'right' : 'wrong')} role="status">
            <strong>{choice === q.answer ? t('quizRight') : t('quizWrong', { answer: mark(q.answer) })}</strong> {q.explain}{citeMarks(q.cite)}
          </p>}
        </li>
      })}
    </ol>
  </div>
}

const escapeHtml = (text: string) => text.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] ?? c)

/** The deck as one HTML file that opens anywhere: arrow keys or a click move between slides. */
function deckHtml(deck: Deck, lang: string): string {
  const slides = deck.slides.map((s, i) => `<section class="slide${i === 0 ? ' cover' : ''}"><h2>${escapeHtml(s.title)}</h2>` +
    (s.kpi.length ? `<div class="kpi">${s.kpi.map(k => `<div><b>${escapeHtml(k.value)}</b><span>${escapeHtml(k.label)}</span></div>`).join('')}</div>` : '') +
    (s.bullets.length ? `<ul>${s.bullets.map(b => `<li>${escapeHtml(b)}</li>`).join('')}</ul>` : '') +
    (s.note ? `<aside>${escapeHtml(s.note)}</aside>` : '') + `<footer>${i + 1} / ${deck.slides.length}</footer></section>`).join('\n')
  return `<!DOCTYPE html><html lang="${escapeHtml(lang)}"><head><meta charset="utf-8"><title>${escapeHtml(deck.title || 'Slides')}</title>
<style>
html,body{margin:0;height:100%;background:#0f1f1b;font-family:system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
.slide{display:none;box-sizing:border-box;width:min(100vw,177.78vh);height:min(56.25vw,100vh);margin:auto;position:absolute;inset:0;background:#fff;padding:6% 7%;color:#192b27;overflow:hidden}
.slide.on{display:flex;flex-direction:column;justify-content:center}
h2{margin:0 0 4%;font-size:min(4.2vw,7.4vh);line-height:1.25;color:#086d55}.cover h2{font-size:min(5.4vw,9.6vh)}
ul{margin:0;padding-left:1.2em;font-size:min(2.3vw,4.1vh);line-height:1.6}li{margin:.25em 0}
.kpi{display:flex;gap:3%;margin-bottom:4%}.kpi div{flex:1;padding:2% 3%;border-radius:.6em;background:#edf6f0}
.kpi b{display:block;font-size:min(3.4vw,6vh);color:#086d55}.kpi span{font-size:min(1.5vw,2.7vh);color:#546762}
aside{display:none}footer{position:absolute;right:4%;bottom:4%;font-size:min(1.3vw,2.3vh);color:#8a9a95}
</style></head><body>
${slides}
<script>
var s=document.querySelectorAll('.slide'),i=0;function show(n){s[i].classList.remove('on');i=(n+s.length)%s.length;s[i].classList.add('on')}
s[0].classList.add('on');document.addEventListener('keydown',function(e){if(e.key==='ArrowRight'||e.key===' '||e.key==='PageDown')show(i+1);if(e.key==='ArrowLeft'||e.key==='PageUp')show(i-1)});
document.addEventListener('click',function(e){show(e.clientX<innerWidth/3?i-1:i+1)});
</script></body></html>`
}

function PrintSlideDeck({ deck, onDone }: { deck: Deck; onDone: () => void }) {
  useEffect(() => {
    let alive = true
    const afterPrint = () => { if (alive) onDone() }
    window.addEventListener('afterprint', afterPrint)
    const id = window.setTimeout(() => {
      if (!alive) return
      window.print()
      window.setTimeout(() => { if (alive) onDone() }, 250)
    }, 180)
    return () => {
      alive = false
      window.clearTimeout(id)
      window.removeEventListener('afterprint', afterPrint)
    }
  }, [onDone])

  return createPortal(
    <div className="print-slide-deck" aria-hidden="true">
      {deck.slides.map((s, i) => <section key={i} className={'print-slide' + (i === 0 ? ' cover' : '')}>
        <h3>{s.title}</h3>
        {!!s.kpi.length && <div className="deck-kpi">{s.kpi.map((k, n) => <div key={n}><b>{k.value}</b><span>{k.label}</span></div>)}</div>}
        {!!s.bullets.length && <ul>{s.bullets.map((b, n) => <li key={n}>{b}</li>)}</ul>}
        {s.note && <p className="print-slide-note">{s.note}</p>}
        <span className="deck-page">{i + 1} / {deck.slides.length}</span>
      </section>)}
    </div>,
    document.body,
  )
}

export function SlideDeck({ code, streaming }: { code: string; streaming: boolean }) {
  const { lang, t } = useLang()
  const deck = streaming ? { title: '', slides: [] } : parseDeck(code)
  const [at, setAt] = useState(0)
  const [printing, setPrinting] = useState(false)
  const frame = useRef<HTMLDivElement>(null)
  const index = Math.min(at, Math.max(0, deck.slides.length - 1))
  const slide = deck.slides[index]

  useLayoutEffect(() => {
    const box = frame.current
    if (!box || !slide) return
    const fit = () => {
      let scale = 1
      box.style.setProperty('--slide-fit', '1')
      while (scale > 0.64 && box.scrollHeight > box.clientHeight + 2) {
        scale -= 0.05
        box.style.setProperty('--slide-fit', scale.toFixed(2))
      }
    }
    fit()
    const ro = new ResizeObserver(fit)
    ro.observe(box)
    return () => ro.disconnect()
  }, [slide])

  if (!deck.slides.length || !slide) return <Pending code={code} streaming={streaming} empty />
  const go = (next: number) => setAt(Math.max(0, Math.min(deck.slides.length - 1, next)))
  function download() {
    downloadBlob(new Blob([deckHtml(deck, lang)], { type: 'text/html' }), fileName(deck.title, 'slides') + '.html')
  }
  return <div className="study-block deck">
    <div className="study-head">
      <strong>{deck.title || t('taskSlides')}</strong>
      <span className="study-count">{index + 1} / {deck.slides.length}</span>
      <button type="button" className="study-tool" disabled={printing} onClick={() => setPrinting(true)}>
        <Printer size={14} aria-hidden="true" /> {t('slidesPrint')}
      </button>
      <button type="button" className="study-tool" onClick={() => void frame.current?.requestFullscreen?.()}><Maximize2 size={14} aria-hidden="true" /> {t('slidesFullscreen')}</button>
      <button type="button" className="study-tool" onClick={download}><Download size={14} aria-hidden="true" /> {t('slidesDownload')}</button>
    </div>
    <div ref={frame} className={'deck-frame' + (index === 0 ? ' cover' : '')} tabIndex={0} aria-roledescription="slide"
      onKeyDown={e => { if (e.key === 'ArrowRight') go(index + 1); else if (e.key === 'ArrowLeft') go(index - 1) }}
      onClick={e => {
        if ((e.target as HTMLElement).closest('button, a')) return
        const box = e.currentTarget.getBoundingClientRect()
        go(e.clientX - box.left < box.width / 3 ? index - 1 : index + 1)
      }}>
      <h3>{slide.title}{citeMarks(slide.cite)}</h3>
      {!!slide.kpi.length && <div className="deck-kpi">{slide.kpi.map((k, i) => <div key={i}><b>{k.value}</b><span>{k.label}</span></div>)}</div>}
      {!!slide.bullets.length && <ul>{slide.bullets.map((b, i) => <li key={i}>{b}</li>)}</ul>}
      <span className="deck-page">{index + 1} / {deck.slides.length}</span>
    </div>
    {slide.note && <p className="deck-note"><b>{t('slidesNote')}</b> {slide.note}</p>}
    <div className="study-nav">
      <button type="button" className="button secondary" disabled={index === 0} onClick={() => go(index - 1)}><ChevronLeft size={15} aria-hidden="true" /> {t('prev')}</button>
      <div className="deck-dots">{deck.slides.map((s, i) => <button key={i} type="button" aria-label={`${i + 1}. ${s.title}`} aria-current={i === index} onClick={() => go(i)} />)}</div>
      <button type="button" className="button secondary" disabled={index === deck.slides.length - 1} onClick={() => go(index + 1)}>{t('next')} <ChevronRight size={15} aria-hidden="true" /></button>
    </div>
    {printing && <PrintSlideDeck deck={deck} onDone={() => setPrinting(false)} />}
  </div>
}

/** Flashcards, quizzes, mindmaps and decks as Markdown lists, for a copied answer. */
export function studyAsText(markdown: string, name?: (key: MessageKey) => string): string {
  return markdown.replace(/^```(flashcards|quiz|slides|infographic|podcast|mindmap)[^\n]*\n([\s\S]*?)^```[ \t]*$/gm, (block, kind: string, code: string) => {
    if (kind === 'infographic') return infographicAsText(code) ?? block
    if (kind === 'mindmap') return mindmapAsText(code) ?? block
    if (kind === 'podcast') return podcastAsText(code, name) ?? block
    const cite = (c: number[]) => c.length ? ` [${c.join(', ')}]` : ''
    if (kind === 'flashcards') {
      return parseCards(code).map((c, i) => `${i + 1}. **${c.q}** — ${c.a}${cite(c.cite)}`).join('\n') || block
    }
    if (kind === 'quiz') {
      return parseQuiz(code).map((q, i) => [
        `${i + 1}. **${q.q}**`,
        ...q.choices.map((c, n) => `   - ${String.fromCharCode(65 + n)}. ${c}`),
        `   - ✔ ${String.fromCharCode(65 + q.answer)}${q.explain ? ` — ${q.explain}` : ''}${cite(q.cite)}`,
      ].join('\n')).join('\n') || block
    }
    const deck = parseDeck(code)
    return deck.slides.map((s, i) => [
      `### ${i + 1}. ${s.title}${cite(s.cite)}`,
      ...s.kpi.map(k => `- **${k.label}**: ${k.value}`),
      ...s.bullets.map(b => `- ${b}`),
      ...(s.note ? [`> ${s.note}`] : []),
    ].join('\n')).join('\n\n') || block
  })
}
