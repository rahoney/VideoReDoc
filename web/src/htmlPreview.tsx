import { ChevronsDownUp, ChevronsUpDown, ExternalLink, ImageDown } from 'lucide-react'
import { useRef, useState } from 'react'
import { savePagePng } from './export'
import { useLang } from './i18n'

/**
 * Ready-made infographic component kit (KIT_CSS) + CSP-guarded inline static HTML preview.
 * Pages with no scripts render directly inside chat answers, auto-size to content, and export cleanly to 2x PNG.
 */
export const KIT_CSS = `
.ig{--tone:var(--c1);display:grid;gap:18px}
.ig h1,.ig h2,.ig h3{margin:0;line-height:1.3;font-weight:720;color:var(--ink)}
.ig h1{font-size:23px}.ig h2{font-size:18px}.ig h3{font-size:15.5px}
.ig p{margin:0}
.ig .ig-lead{font-size:14.5px;color:var(--soft)}
.ig .c1{--tone:var(--c1)}.ig .c2{--tone:var(--c2)}.ig .c3{--tone:var(--c3)}.ig .c4{--tone:var(--c4)}
.ig .c5{--tone:var(--c5)}.ig .c6{--tone:var(--c6)}.ig .c7{--tone:var(--c7)}.ig .c8{--tone:var(--c8)}
.ig-tint{background:color-mix(in srgb,var(--tone) 10%,var(--bg))}
.ig-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,180px),1fr));gap:12px}
.ig-card{display:grid;align-content:start;gap:6px;padding:15px;border-radius:12px;
  background:color-mix(in srgb,var(--tone) 8%,var(--bg));box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--tone) 22%,var(--bg))}
.ig-card>b:first-child,.ig-card>h3:first-child{color:color-mix(in srgb,var(--tone) 72%,var(--ink))}
.ig-card p,.ig-card li{font-size:13.5px;color:var(--soft)}
.ig-card ul{margin:0;padding-left:18px}
.ig-icon{display:inline-grid;place-items:center;width:38px;height:38px;border-radius:50%;font-size:19px;line-height:1;
  background:color-mix(in srgb,var(--tone) 15%,var(--bg));color:var(--tone)}
.ig-num{display:grid;gap:2px}
.ig-num b{font-size:32px;font-weight:760;line-height:1.1;letter-spacing:-.02em;color:var(--tone);font-variant-numeric:tabular-nums}
.ig-num small{font-size:13.5px;color:var(--soft)}
.ig-num em{font-style:normal;font-size:12.5px;font-weight:620;color:var(--ink)}
.ig-tag{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:620;
  background:color-mix(in srgb,var(--tone) 14%,var(--bg));color:color-mix(in srgb,var(--tone) 75%,var(--ink))}
.ig-timeline{list-style:none;margin:0;padding:0 0 0 22px;position:relative;display:grid;gap:14px}
.ig-timeline::before{content:"";position:absolute;left:6px;top:6px;bottom:6px;width:2px;background:var(--line)}
.ig-timeline>li{position:relative;display:grid;gap:2px}
.ig-timeline>li::before{content:"";position:absolute;left:-22px;top:5px;width:14px;height:14px;border-radius:50%;
  background:var(--bg);box-shadow:inset 0 0 0 3px var(--tone)}
.ig-timeline>li>b:first-child{font-size:13px;font-weight:660;color:var(--tone)}
.ig-timeline>li p{font-size:13.5px;color:var(--soft)}
.ig-timeline.ig-across{grid-auto-flow:column;grid-auto-columns:minmax(120px,1fr);padding:22px 0 0}
.ig-timeline.ig-across::before{left:6px;right:6px;top:6px;bottom:auto;width:auto;height:2px}
.ig-timeline.ig-across>li::before{left:0;top:-22px}
.ig-flow{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:8px}
.ig-flow>li{flex:1 1 120px;position:relative;display:grid;align-content:start;gap:4px;padding:12px 14px 12px 22px;
  background:color-mix(in srgb,var(--tone) 11%,var(--bg));clip-path:polygon(0 0,calc(100% - 12px) 0,100% 50%,calc(100% - 12px) 100%,0 100%,10px 50%)}
.ig-flow>li:first-child{padding-left:14px;clip-path:polygon(0 0,calc(100% - 12px) 0,100% 50%,calc(100% - 12px) 100%,0 100%)}
.ig-flow>li>b:first-child{color:color-mix(in srgb,var(--tone) 75%,var(--ink))}
.ig-flow>li p{font-size:13px;color:var(--soft)}
.ig-pyramid{list-style:none;margin:0;padding:0;display:grid;gap:4px;justify-items:center}
.ig-pyramid>li{width:calc(36% + (var(--i,1) - 1) * 15%);max-width:100%;padding:10px 14px;text-align:center;border-radius:6px;
  background:color-mix(in srgb,var(--tone) calc(34% - (var(--i,1) - 1) * 5%),var(--bg))}
.ig-pyramid>li:nth-child(1){--i:1}.ig-pyramid>li:nth-child(2){--i:2}.ig-pyramid>li:nth-child(3){--i:3}
.ig-pyramid>li:nth-child(4){--i:4}.ig-pyramid>li:nth-child(5){--i:5}
.ig-pyramid>li p{font-size:13px;color:var(--soft)}
.ig-compare{display:grid;grid-template-columns:1fr 1fr;gap:12px;position:relative}
.ig-compare>*{display:grid;align-content:start;gap:8px;padding:15px;border-radius:12px;background:color-mix(in srgb,var(--tone) 9%,var(--bg))}
.ig-compare>:nth-child(2){--tone:var(--c2)}
.ig-compare>*>h3:first-child,.ig-compare>*>b:first-child{color:color-mix(in srgb,var(--tone) 75%,var(--ink))}
.ig-compare ul{margin:0;padding-left:18px;font-size:13.5px}
.ig-compare.ig-vs{column-gap:28px}
.ig-compare.ig-vs::after{content:"VS";position:absolute;left:50%;top:50%;translate:-50% -50%;display:grid;place-items:center;
  width:36px;height:36px;border-radius:50%;font-size:12px;font-weight:800;background:var(--bg);color:var(--ink);box-shadow:0 0 0 2px var(--line)}
.ig-bars{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.ig-bars>li{display:grid;grid-template-columns:minmax(70px,auto) 1fr auto;align-items:center;gap:10px;font-size:13.5px}
.ig-bars>li::after{content:"";grid-column:2;grid-row:1;height:10px;border-radius:99px;
  background:linear-gradient(var(--tone),var(--tone)) 0/calc(var(--v,0) * 1%) 100% no-repeat,var(--fill)}
.ig-bars>li>:last-child{grid-column:3;font-weight:650;font-variant-numeric:tabular-nums}
.ig-checks{list-style:none;margin:0;padding:0;display:grid;gap:6px}
.ig-checks>li{position:relative;padding-left:26px;font-size:14px}
.ig-checks>li::before{content:"✓";position:absolute;left:0;top:1px;display:grid;place-items:center;width:18px;height:18px;border-radius:50%;
  font-size:11px;font-weight:800;background:color-mix(in srgb,var(--c5) 20%,var(--bg));color:var(--c5)}
.ig-checks>li.ig-no::before{content:"✕";background:color-mix(in srgb,var(--c4) 18%,var(--bg));color:var(--c4)}
.ig-quote{margin:0;padding:13px 17px;border-left:4px solid var(--tone);border-radius:0 10px 10px 0;
  background:color-mix(in srgb,var(--tone) 8%,var(--bg));font-size:15px}
@media (max-width:520px){.ig-compare{grid-template-columns:1fr}.ig-compare.ig-vs::after{display:none}
  .ig-timeline.ig-across{grid-auto-flow:row;padding:0 0 0 22px}}
`

export const isStaticHtml = (html: string) =>
  !/<(?:script|iframe|object|embed|link|base|form)\b|<meta[^>]+refresh|\son\w+\s*=/i.test(html)

function withOwnBase(html: string): string {
  if (/<base\b/i.test(html)) return html
  const tag = '<base href="about:srcdoc">'
  const head = /<head\b[^>]*>/i.exec(html)
  if (head) return html.slice(0, head.index + head[0].length) + tag + html.slice(head.index + head[0].length)
  const doctype = /^\s*<!doctype[^>]*>/i.exec(html)
  return doctype ? doctype[0] + tag + html.slice(doctype[0].length) : tag + html
}

function guardedHtml(html: string): string {
  const vars = [
    '--bg:#ffffff', '--side:#f7faf8', '--fill:#edf4f0', '--line:#dbe5e0', '--edge:#bfd3ca',
    '--ink:#192b27', '--soft:#546762', '--accent:#086d55',
    '--c1:#086d55', '--c2:#4f46e5', '--c3:#d97706', '--c4:#e11d48',
    '--c5:#059669', '--c6:#0284c7', '--c7:#7c3aed', '--c8:#475569',
  ].join(';')
  return withOwnBase(
    `<!doctype html><meta charset="utf-8">` +
      `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:">` +
      `<style>:root,html{${vars};background:var(--bg)}body{margin:0;padding:18px;background:var(--bg);color:var(--ink);` +
      `font:15px/1.65 Inter,"Pretendard","Malgun Gothic",system-ui,sans-serif;word-break:keep-all}` +
      `*{box-sizing:border-box}img,svg{max-width:100%}${KIT_CSS}</style>` +
      html.replace(/^\s*<!doctype[^>]*>/i, ''),
  )
}

const TALL = 680

export function HtmlPreview({ html, title, onOpenViewer }: {
  html: string
  title: string
  onOpenViewer?: () => void
}) {
  const { t } = useLang()
  const frameRef = useRef<HTMLIFrameElement>(null)
  const [height, setHeight] = useState(220)
  const [expanded, setExpanded] = useState(false)
  const [busy, setBusy] = useState(false)

  async function handleSavePng() {
    const doc = frameRef.current?.contentDocument
    if (!doc) return
    setBusy(true)
    try {
      await savePagePng(doc, title.replace(/\.html?$/i, ''), 'infographic')
    } catch { /* ignore */ } finally {
      setBusy(false)
    }
  }

  return <figure className="html-preview-card">
    <div className="html-preview-tools export-skip">
      {height > TALL && <button type="button" className="study-tool" aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
        {expanded ? <ChevronsDownUp size={14} aria-hidden="true" /> : <ChevronsUpDown size={14} aria-hidden="true" />}
        {expanded ? t('collapse') : t('expand')}
      </button>}
      <button type="button" className="study-tool" disabled={busy} onClick={() => void handleSavePng()}>
        <ImageDown size={14} aria-hidden="true" /> {t('savePng')}
      </button>
      {onOpenViewer && <button type="button" className="study-tool" onClick={onOpenViewer}>
        <ExternalLink size={14} aria-hidden="true" /> {t('chatPreview')}
      </button>}
    </div>
    <iframe
      ref={frameRef}
      className="html-preview-frame"
      title={title}
      sandbox="allow-same-origin"
      srcDoc={guardedHtml(html)}
      style={{ height: expanded ? height : Math.min(TALL, height) }}
      onLoad={e => {
        const page = e.currentTarget.contentDocument
        if (!page?.body) return
        const measure = () => {
          const root = page.documentElement
          const bar = root.scrollWidth > root.clientWidth ? 17 : 0
          setHeight(Math.max(80, root.offsetHeight + bar))
        }
        measure()
        page.addEventListener('click', ev => {
          const link = (ev.target as Element).closest?.('a[href]')
          if (link && !link.getAttribute('href')?.startsWith('#')) ev.preventDefault()
        })
        new ResizeObserver(measure).observe(page.body)
      }}
    />
  </figure>
}
