"""A local, readable HTML view of the same speech and reviewed observations."""
from html import escape

from .storage import atomic_text
from .relevance import unit_quote


def write_reading_html(root,plan,jobs,facts,claims,gate,cues,excluded=None):
    def e(value):return escape(str(value),quote=True)
    rendered=set();excluded=set(excluded or [])
    rows=['<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">',
          '<title>'+e(plan['video_id'])+'</title>',
          '<style>body{font:17px/1.7 system-ui,sans-serif;max-width:1100px;margin:auto;padding:24px;background:#f4f5f7;color:#20242b}header,article,section{background:white;border-radius:12px;padding:24px;margin:20px 0}h1{font-size:1.6em}h2{font-size:1.2em}img{width:100%;height:auto;border:1px solid #ddd;border-radius:6px}figure{margin:20px 0}figcaption,.notice{font-size:.9em;color:#5c6370}input{box-sizing:border-box;width:100%;padding:12px;font:inherit}table{width:100%;border-collapse:collapse;font-size:.9em}td,th{padding:8px;text-align:left;border-bottom:1px solid #ddd;vertical-align:top;overflow-wrap:anywhere}.quote{white-space:pre-wrap}details{margin:15px 0}a{color:#2458ad}[hidden]{display:none!important}</style>',
          '<header><h1>'+e(plan['video_id'].rsplit('-',1)[0])+'</h1>',
          '<p class="notice">'+('현재 범위의 품질 대조를 마친 자료입니다.' if gate['relevance_review_passed'] else '자동 추출 자료입니다. 원본 대조가 필요한 항목이 있습니다.')+' '+('최종 승인 완료.' if gate['final_review_passed'] else '최종 승인 전입니다.')+'</p>',
          '<label>자료에서 찾기<input id="find" type="search" placeholder="설명이나 항목 검색"></label></header><main>']

    def visual(job):
        result=['<figure><a href="'+e(job['crop']['path'])+'"><img loading="lazy" src="'+e(job['crop']['path'])+'" alt="'+e(' / '.join(job['targets']))+'"></a><figcaption>'+e(f"{int(job['t'])//60:02d}:{int(job['t'])%60:02d} · "+' / '.join(job['targets']))+'</figcaption></figure>']
        items=[f for f in facts if f['selection_id']==job['selection_id'] and not f.get('knowledge_excluded')]
        if items:
            result.append('<details><summary>화면에서 읽은 내용 ('+str(len(items))+'항목)</summary><table><thead><tr><th>항목</th><th>내용</th><th>단위·시점</th></tr></thead><tbody>')
            for fact in items:
                verified=fact.get('verified');chosen=fact['resolution']['chosen'] if verified else fact
                originals=list(dict.fromkeys(c['raw_value'] for c in claims if c['claim_id'] in fact['claim_ids'] and c['claim_id'] not in excluded and c['raw_value'] is not None))
                value=chosen['raw_value'] if verified else ' / '.join(originals) or '판독 불가'
                label=chosen['label_key'] if verified or originals else job['targets'][fact['target_index']]
                unit={'not_shown':'단위 표시 없음','unknown':'단위 불명'}.get(chosen['unit_kind'],chosen['unit_kind'])
                time=chosen.get('data_time_raw',chosen.get('data_time'));time='이 화면' if time=='frame' else '시점 불명' if time is None else time
                result.append('<tr><td>'+e(label)+'</td><td style="white-space:pre-wrap">'+e(value)+'</td><td>'+e(str(unit)+' · '+str(time))+'</td></tr>')
            result.append('</tbody></table></details>')
        return result

    for unit in plan['speech_units']:
        if unit['classification']!='informational':continue
        rows.extend(['<article><h2>'+e(f"{int(unit['start'])//60:02d}:{int(unit['start'])%60:02d} 설명")+'</h2><p class="quote">'+e(unit_quote(unit,cues))+'</p>'])
        for job in jobs:
            if job['knowledge_use']=='main' and unit['unit_id'] in job['speech_unit_ids'] and job['selection_id'] not in rendered:
                rows.extend(visual(job));rendered.add(job['selection_id'])
        rows.append('</article>')
    if any(j['selection_id'] not in rendered for j in jobs):
        rows.append('<section><h2>화면 보충 자료</h2>')
        for job in jobs:
            if job['selection_id'] not in rendered:rows.extend(visual(job))
        rows.append('</section>')
    rows.append('</main><script>document.getElementById("find").addEventListener("input",function(){const q=this.value.toLocaleLowerCase();document.querySelectorAll("main>article,main>section").forEach(el=>el.hidden=!el.textContent.toLocaleLowerCase().includes(q));});</script></html>')
    atomic_text(root/'index.html','\n'.join(rows))
