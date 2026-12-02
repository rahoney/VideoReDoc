from __future__ import annotations
from collections import Counter
import html
import json
from pathlib import Path
import re
import tomllib
from .config import ROOT
from .facts import claims_from,reconcile,identity,VERSION,alignment_candidates
from .chapters import build_chapters
from .compact import encode
from .review import review_targets,assess,mechanical_errors,additional_sources
from .vlm import parse_json
from .storage import atomic_text,digest,file_hash,output_lock,write_json

VERSION_BUILD='assemble-v8'
OUTPUTS=('alignment_candidates.jsonl','claims.jsonl','facts.jsonl','screens.jsonl','chapters.json','knowledge.md','knowledge.compact.md','compact_checks.json','evidence.md','review.md','review_items.jsonl','final_review.json','checks.json')


def read_srt(path):
    if not path.exists():return []
    result=[]
    pattern=re.compile(r'(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[,.](\d{3})')
    content=path.read_text(encoding='utf-8-sig').strip()
    if not content:return []
    for block in re.split(r'\n\s*\n',content):
        lines=block.splitlines()
        hit=next(((i,pattern.fullmatch(line.strip())) for i,line in enumerate(lines) if pattern.fullmatch(line.strip())),None)
        if not hit:raise ValueError('SRT 시각 형식 오류')
        i,m=hit;v=list(map(int,m.groups()));a=v[0]*3600+v[1]*60+v[2]+v[3]/1000;b=v[4]*3600+v[5]*60+v[6]+v[7]/1000
        if b<a or (result and a<result[-1]['t']):raise ValueError('SRT 시간 순서 오류')
        result.append(dict(t=a,end=b,text=' '.join(lines[i+1:])))
    return result


def fmt(t):
    t=int(t);return f'{t//60:02}:{t%60:02}'


def safe(s):
    return html.escape(str(s)).replace('\n',' / ').replace('[','\\[').replace(']','\\]')


def jsonl(rows):return ''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows)


def build(folder,pipeline=ROOT/'config/pipeline.toml'):
    root=Path(folder).resolve()
    if not (root/'meta.toml').is_file():raise ValueError('가져온 지식 폴더가 아닙니다')
    with output_lock(root):
        try:
            return _build(root,pipeline)
        except BaseException:
            write_json(root/'checks.json',dict(stage='s8_assemble',status='interrupted_or_failed',ready_for_review=False,ready_for_export=False,final_review_passed=False))
            write_json(root/'final_review.json',dict(status='interrupted_or_failed',ready_for_review=False,ready_for_export=False,final_review_passed=False,original_deletion_authorized=False))
            raise


def _build(root,pipeline):
    meta=tomllib.loads((root/'meta.toml').read_text())
    if meta.get('implementation')=='focused-video-v1':
        from .focused_build import assemble_focused
        return assemble_focused(root,pipeline)
    if meta.get('implementation') not in ('offline-import-v1','live-video-v1') or meta.get('status') not in ('complete','partial'):
        raise ValueError('가져오기 단계가 완료 또는 명시적 부분 상태여야 합니다')
    structure=tomllib.loads(Path(pipeline).read_text()).get('structure',{})
    stable=structure.get('stable_observations',2);window=structure.get('chapter_window_seconds',30)
    if type(stable) is not int or stable<2 or type(window) not in (int,float) or window<=0:raise ValueError('챕터 안정화 설정 오류')
    sources={};snapshots=[];calls={}
    for role in ('primary','secondary'):
        p=root/f'raw/detail_{role}.jsonl';sources[str(p.relative_to(root))]=file_hash(p)
        seen=set()
        for line in p.read_text().splitlines():
            s=json.loads(line)
            if s['role']!=role or s['frame_id'] in seen:raise ValueError('역할 또는 프레임 중복 오류')
            seen.add(s['frame_id'])
            image=(root/s['image']).resolve()
            if not image.is_relative_to(root) or file_hash(image)!=s['frame_sha256']:raise ValueError('이미지 근거 불일치')
            archive=(root/s['source']['path']).resolve()
            if not archive.is_relative_to(root) or file_hash(archive)!=s['source']['sha256']:raise ValueError('원문 아카이브 근거 불일치')
            if s['ok']:
                rs=s['records']
                if len(rs)!=1 or rs[0]['frame_id']!=s['frame_id'] or rs[0]['payload']['t']!=s['t']:
                    raise ValueError('원문·프레임 대응 오류')
                original=archive.read_text().splitlines()[s['source_line']-1]
                if rs[0]['original_line']!=original or json.loads(original)!=rs[0]['payload']:raise ValueError('원문 내용 불일치')
                if meta['implementation']=='live-video-v1':
                    refs=s.get('calls',[])
                    if not refs:raise ValueError('실제 호출 원문 근거 누락')
                    for ref in refs:
                        call_path=(root/ref).resolve()
                        if not call_path.is_relative_to(root):raise ValueError('호출 원문 경로 오류')
                        if ref not in calls:
                            calls[ref]=json.loads(call_path.read_text());sources[ref]=file_hash(call_path)
                    call=calls[refs[-1]]
                    if call['role']!=role or call['task_key']!=s['cache_key'] or call['requested_model']!=s['declared_model'] or not call['response']['ok']:
                        raise ValueError('실제 호출 원문과 역할/모델/묶음 불일치')
                    times=[float(t) for t in re.findall(r'^\d+: ([\d.]+)초',call['prompt'],re.M)]
                    arr=parse_json(call['response']['text'])['frames']
                    if s['t'] not in times or len(arr)!=len(times):raise ValueError('호출 원문 시각 불일치')
                    obj=arr[times.index(s['t'])]
                    if {k:v for k,v in obj.items() if k not in ('t','ok')}!={k:v for k,v in rs[0]['payload'].items() if k not in ('t','ok')}:
                        raise ValueError('실제 호출 응답과 저장 결과 불일치')
            snapshots.append(s)
    speech_path=next((root/p for p in ('speech.ko.corrected.srt','speech.ko.supplied.srt') if (root/p).exists()),root/'speech.ko.supplied.srt')
    if speech_path.exists():sources[speech_path.name]=file_hash(speech_path)
    plan=None
    if meta['implementation']=='live-video-v1' and (root/'run_plan.json').exists():
        sources['run_plan.json']=file_hash(root/'run_plan.json');plan=json.loads((root/'run_plan.json').read_text())
        if not isinstance(plan,dict):raise ValueError('영상 실행 계획 형식 오류')
    if (root/'resolutions.jsonl').exists():sources['resolutions.jsonl']=file_hash(root/'resolutions.jsonl')
    sources.update(additional_sources(root))
    code_hashes={name:file_hash(Path(__file__).parent/name) for name in ('facts.py','chapters.py','assemble.py','compact.py','review.py')}
    key=digest(dict(version=VERSION_BUILD,facts_version=VERSION,code=code_hashes,structure=structure,sources=sources,input=meta['input_digest'],
                    meta={k:meta.get(k) for k in ('status','implementation','video_sha256','video_id')}))
    manifest=root/'work/build_manifest.json'
    if manifest.exists():
        try:old=json.loads(manifest.read_text())
        except (ValueError,OSError):old={}
        if set(old.get('outputs',{}))==set(OUTPUTS) and old.get('key')==key and all((root/p).is_file() and file_hash(root/p)==h for p,h in old['outputs'].items()):
            return {**json.loads((root/'checks.json').read_text()),'cache_hit':True}
    write_json(root/'checks.json',dict(stage='s8_assemble',status='running',ready_for_review=False))
    all_claims=[];by_frame={}
    for s in snapshots:
        c,e=claims_from(s);all_claims.extend(c)
        frame=by_frame.setdefault(s['frame_id'],dict(frame_id=s['frame_id'],t=s['t'],image=s['image'],frame_sha256=s['frame_sha256'],entities=[],roles={},fact_ids=[]))
        if frame['t']!=s['t'] or frame['image']!=s['image']:raise ValueError('역할 간 프레임 불일치')
        frame['roles'][s['role']]=dict(ok=s['ok'],error=s['error'],profile=s['requested_profile'],partial=bool(s['records'][0]['payload'].get('partial')) if s['ok'] else None,evidence=e)
        if s['ok']:
            subject=identity(s['records'][0]['payload'])
            if subject:frame['entities'].append(subject)
    screens=sorted(by_frame.values(),key=lambda s:s['t'])
    if len({s['t'] for s in screens})!=len(screens):raise ValueError('같은 시각에 서로 다른 이미지 ID')
    for s in screens:s['entities']=sorted(set(s['entities']))
    facts=reconcile(all_claims);candidates=alignment_candidates(all_claims);claims={c['claim_id']:c for c in all_claims}
    for f in facts:by_frame[f['frame_id']]['fact_ids'].append(f['fact_id'])
    chapters=build_chapters(screens,stable,window)
    speech=read_srt(speech_path)
    if not chapters:raise ValueError('화면 관측이 없습니다')
    if chapters[0]['start']>0:
        chapters.insert(0,dict(chapter_id='intro',identity=None,title='도입',status='provisional',start=0,end=chapters[0]['start'],observations=[],candidates=[]))
    for i,ch in enumerate(chapters):
        ch['end']=chapters[i+1]['start'] if i+1<len(chapters) else max(ch['end'],max((x['end'] for x in speech),default=ch['end']))
    # No semantic deduplication or removal of partial/typing states in this milestone.
    # Every frame occurrence and every free-text field is rendered with its source path.
    base_digest=digest(dict(sources={k:v for k,v in sources.items() if k!='resolutions.jsonl'},code=code_hashes,structure=structure,
                           input=meta['input_digest'],status=meta['status'],video_sha256=meta.get('video_sha256')))
    targets=review_targets(facts,candidates,screens,chapters,speech,meta,plan)
    gate=assess(root,targets,base_digest,mechanical_errors(meta,plan,screens,speech,chapters))
    target_map={t['target_id']:t for t in targets}
    for f in facts:
        item=target_map[f['fact_id']];f['resolution']=item['resolution'];f['review_state']=item['review_state']
        f['verified']=item['review_state']=='verify'
    for a in candidates:
        item=target_map[a['candidate_id']];a['resolution']=item['resolution'];a['review_state']=item['review_state']
    unresolved=[f for f in facts if f['important'] and target_map[f['fact_id']]['review_pending']]
    missing=sum(1 for s in screens for role in ('primary','secondary') if not s['roles'].get(role,{}).get('ok'))
    counts=Counter(f['status'] for f in facts)
    checks=dict(stage='s8_assemble',status='partial' if missing else 'complete',ready_for_review=False,
                cache_hit=False,model_calls=0,frames=len(screens),claims=len(all_claims),facts=len(facts),
                fact_statuses=dict(counts),value_agreements=sum(f['value_agreement'] for f in facts),missing_role_frames=missing,important_unresolved=len(unresolved),
                alignment_candidates=len(candidates),speech_rows=len(speech),speech_source=speech_path.name if speech_path.exists() else None,
                warnings=['원본 미검수; 모델 합의는 정답 보증이 아님','항목/단위/날짜 또는 모델 신원이 불명확한 경우 확정 일치로 처리하지 않음'])
    checks.update({k:v for k,v in gate.items() if k not in ('items','version')})
    checks['warnings'][0]=('최종 검수 승인 기록 있음; 원본 삭제 승인을 뜻하지 않음' if gate['final_review_passed'] else '전체 원본 최종 검수 미완료; 모델 합의는 정답 보증이 아님')
    if not speech:checks['warnings'].append('자막 미제공: 영상 전체 지식 폴더로 사용할 수 없음')
    if gate['exception_count']:checks['warnings'].append('예외 승인 항목이 있음: 원본 확인된 사실로 인용하지 않음')
    if gate['machine_errors']:checks['warnings'].extend(gate['machine_errors'])
    if gate['resolution_errors'] or gate['stale_resolution_ids']:checks['warnings'].append('오류/오래된 원본 확인 기록이 있음')
    review=['# 검토할 항목','',f'중요 미해결 {len(unresolved)}개, 실패 역할/프레임 {missing}개. 원본 확인 전 자동 확정하지 않습니다.','']
    for s in screens:
        for role in ('primary','secondary'):
            if not s['roles'].get(role,{}).get('ok'):review.append(f"- [{fmt(s['t'])}] {role} 결과 없음 — [이미지]({s['image']})")
    for f in unresolved:
        s=by_frame[f['frame_id']]
        review.append(f"- [{fmt(s['t'])}] {f['fact_id']} · {f['region']}/{safe(f['label_key'])} · {f['status']}: {safe(f['values'])} — [화면](knowledge.md#{s['frame_id']}) / [이미지]({s['image']})")
    for a in candidates:
        s=by_frame[a['frame_id']]
        review.append(f"- [{fmt(s['t'])}] {a['candidate_id']} · **항목 연결 불명·불일치 후보** {safe(a['label_key'])}: {safe(a['values'])} · 단위 {safe(a['unit_kinds'])} · 검토 {a['review_state']} — [이미지]({s['image']})")
    review += ['', '## 원본 확인과 최종 검수', '',
               f"기계 검토 준비: {gate['ready_for_review']} / 최종 검수: {gate['final_review_passed']} / 남은 검토: {gate['pending_review_count']}개",'']
    for item in targets:
        if item['target_type']=='issue':review.append(f"- `{item['target_id']}` · {safe(item['data'])} · 검토 {item['review_state']}")
        if item['resolution']:review.append(f"- `{item['target_id']}` · {safe(item['resolution'])}")
    for error in gate['resolution_errors']+gate['machine_errors']:review.append('- 오류: '+safe(error))
    for ident in gate['stale_resolution_ids']:review.append('- 오래된 확인 기록: '+safe(ident))
    lines=['# 영상 지식 자료','',f"입력: {safe(meta['video_id'])}",'',
           f"상태: 저장된 추출 결과의 조립본. 최종 검수 승인: {gate['final_review_passed']}. 두 모델 일치도 정답을 보증하지 않습니다.",
           '충돌·단일 출처·항목 연결 불명은 그대로 남깁니다. partial 및 입력 중 관측도 제거하지 않습니다.',
           '원본 확인 기록이 있는 항목은 선택 값과 확인자 종류를 함께 인용합니다. 기존 모델 값은 비교 이력이며 예외 승인은 값 확정이 아닙니다.',
           '', '[검토 목록](review.md)', '', '## 챕터','']
    unit_risks=[f for f in facts if not f['verified'] and f['status'] in ('single_source','conflict') and f['unit_kind'] in ('원','천원','만원','억원')]
    checks['unconfirmed_currency_units']=len(unit_risks)
    notice=['> '+safe(w) for w in checks['warnings']]+['']
    if unit_risks:
        notice += ['## 단위를 인용하기 전 확인할 사항','',
                   '**아래 금액 단위는 단일 출처 또는 충돌 상태의 모델 주장입니다. 화면에 명시된 단위로 확정하여 인용하지 마세요.**',
                   '숫자 자체와 단위의 신뢰 상태는 별개입니다. 답변에는 확인되지 않은 단위를 붙이지 말고, 단위 미확정이라고 밝혀야 합니다.','']
        for f in unit_risks:
            screen=by_frame[f['frame_id']]
            notice.append(f"- [{fmt(screen['t'])}] {safe(f['entity'])} / {safe(f['region'])} / {safe(f['label_key'])}: {safe(f['values'])}. '{safe(f['unit_kind'])}'는 **원본 미확인·확정 금지**, 상태 {f['status']}. [근거](#{screen['frame_id']})")
        notice += ['']
    lines[2:2]=notice
    for ch in chapters:lines.append(f"- [{fmt(ch['start'])} {safe(ch['title'])}](#{ch['chapter_id']}) ({ch['status']})")
    lines+=['','## 화면 목록','']
    for s in screens:lines.append(f"- [{fmt(s['t'])}](#{s['frame_id']}) · {safe(' / '.join(s['entities']) or '대상 불명')}")
    fact_map={f['fact_id']:f for f in facts}
    evidence_lines=['# 모델 원문 근거','', '각 항목은 모델이 읽었다고 기록한 내용이며 원본 검증을 뜻하지 않습니다.','']
    for ch in chapters:
        lines += ['',f'<a id="{ch["chapter_id"]}"></a>',f"## {fmt(ch['start'])} {safe(ch['title'])}",'']
        events=[(s['t'],1,s) for s in screens if s['chapter_id']==ch['chapter_id']]
        for row in speech:
            target=next((c for c in chapters if c['start']<=row['t']<c['end']),chapters[-1])
            if target['chapter_id']==ch['chapter_id']:events.append((row['t'],0,row))
        for t,kind,row in sorted(events,key=lambda e:(e[0],e[1])):
            if not kind:lines += [f"[{fmt(t)}] (말) {safe(row['text'])}",''];continue
            s=row;lines += [f'<a id="{s["frame_id"]}"></a>',f"### 화면 {fmt(t)}",f"![화면 {fmt(t)}]({s['image']})",'']
            for fid in s['fact_ids']:
                f=fact_map[fid];values=' / '.join(f"{claims[c]['role']}: {safe(claims[c]['raw_value'])} [{safe(claims[c]['unit_kind'])}]" for c in f['claim_ids'])
                lines.append(f"- `{fid}` **{f['status']}** {'(항목·값 일치, 모델 신원 미확인)' if f['value_agreement'] and not f['model_identity_verified'] else ''} · {safe(f['region'])}/{safe(claims[f['claim_ids'][0]]['label_raw'])} ({safe(f['label_key'])}) · {safe(f['data_time'])}: {values}")
                if f['resolution']:
                    r=f['resolution']
                    lines.append(f"  - **원본 확인 기록 · {r['decision']}** · {safe(r['reviewer'])} ({r['reviewer_kind']}) · {safe(r['reviewed_at'])}: {safe(r['chosen'])} · 이유: {safe(r['reason'])}")
            for a in [a for a in candidates if a['frame_id']==s['frame_id']]:
                lines.append(f"- **항목 연결 불명·불일치 후보** `{a['candidate_id']}` · {safe(a['label_key'])}: {safe(a['values'])} · 단위 {safe(a['unit_kinds'])} (다른 영역/날짜일 수 있어 자동 병합하지 않음)")
                if a['resolution']:lines.append(f"  - 검토 기록: {safe(a['resolution'])}")
            for role,obs in s['roles'].items():
                lines += ['',f"#### {role} — {safe(obs['profile'])}"]
                if not obs['ok']:lines += [f"처리 실패: {safe(obs['error'])}"];continue
                if obs['partial']:lines += ['진행 중 표시(partial). 최종값으로 확정하지 않습니다.']
                anchor=f'e-{s["frame_id"]}-{role}'
                lines.append(f'[전체 원문 필드](evidence.md#{anchor})')
                evidence_lines += ['',f'<a id="{anchor}"></a>',f"## {fmt(t)} {role}",'']
                for e in obs['evidence']:
                    prefix='설명(AI)' if e['origin']=='ai_explanation' else '화면 기록'
                    rendered=f"- {prefix} · `{e['source_path']}`: {safe(e['raw_text'])}"
                    evidence_lines.append(rendered)
                    # Structured claims are already rendered with values/units/dates above.
                    # Preserve their verbatim fields in a linked evidence file, not repeated inline.
                    if not e['source_path'].startswith('claims['):lines.append(rendered)
                lines += ['']
    knowledge='\n'.join(lines)+'\n'
    compact,compact_checks=encode(knowledge)
    outputs={'alignment_candidates.jsonl':jsonl(candidates),'claims.jsonl':jsonl(all_claims),'facts.jsonl':jsonl(facts),'screens.jsonl':jsonl(screens),
             'review_items.jsonl':jsonl(targets),'final_review.json':json.dumps({k:v for k,v in gate.items() if k!='items'},ensure_ascii=False,indent=2)+'\n',
             'chapters.json':json.dumps(chapters,ensure_ascii=False,indent=2)+'\n',
             'knowledge.md':knowledge,'knowledge.compact.md':compact,
             'compact_checks.json':json.dumps(compact_checks,ensure_ascii=False,indent=2)+'\n',
             'evidence.md':'\n'.join(evidence_lines)+'\n','review.md':'\n'.join(review)+'\n',
             'checks.json':json.dumps(checks,ensure_ascii=False,indent=2)+'\n'}
    for p,body in outputs.items():atomic_text(root/p,body)
    write_json(manifest,dict(key=key,sources=sources,version=VERSION_BUILD,
                            code_sha256=code_hashes,outputs={p:file_hash(root/p) for p in OUTPUTS}))
    return checks
