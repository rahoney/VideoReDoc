"""Rebuild a speech-centered knowledge layer from selected, verified-bound source records."""
from __future__ import annotations
from collections import Counter,defaultdict
import json
from pathlib import Path
import tomllib

from .storage import file_hash,digest,atomic_text,write_json
from .relevance import parse_selections,pending_selection,parse_details,unit_quote,detail_input,apply_region_overrides
from .review import target,assess,additional_sources
from .compact import encode


def assemble_focused(root,pipeline):
    from .focused import read_call,checked_file,validate_crop,validate_speech_evidence
    from .assemble import read_srt,jsonl,safe,fmt
    root=Path(root).resolve();meta=tomllib.loads((root/'meta.toml').read_text())
    if meta['status'] not in ('complete','partial','prepared'):raise ValueError('선별/추출 단계가 미완료입니다')
    names=['raw/speech_source_plan.json','raw/speech_source_checks.json','raw/selection_seed.json','speech.ko.supplied.srt','speech_unit_provenance.json',
           'focused_run.json','selection_judgements.json','selection_overrides.json','relevance_plan.json','focused_jobs.json','focused_records.json','focused_extraction_checks.json']
    sources={name:file_hash(checked_file(root,name)) for name in names}
    if (root/'candidate_grouping.json').exists():sources['candidate_grouping.json']=file_hash(checked_file(root,'candidate_grouping.json'))
    plan=json.loads((root/'relevance_plan.json').read_text());seed=json.loads((root/'raw/selection_seed.json').read_text())
    source_plan=json.loads((root/'raw/speech_source_plan.json').read_text());source_checks=json.loads((root/'raw/speech_source_checks.json').read_text())
    if digest(source_plan)!=meta['input_digest'] or plan['speech_units']!=source_plan['speech_units'] or plan['source']['transcript_sha256']!=file_hash(root/'speech.ko.supplied.srt'):
        raise ValueError('STT 원본/의미 단위 연결 불일치')
    if plan['policy']!=seed['policy'] or plan['source']!={**source_plan['source'],'transcript_path':'speech.ko.supplied.srt'}:raise ValueError('선별 정책/원본 문맥 불일치')
    if plan['source']['video_sha256']!=source_plan['source']['video_sha256']:raise ValueError('영상 원본 불일치')
    cues=read_srt(root/'speech.ko.supplied.srt');validate_speech_evidence(root,source_plan,source_checks,cues)
    for ref in source_checks.get('call_proofs',[]):sources[ref['path']]=ref['sha256']
    provenance=json.loads((root/'speech_unit_provenance.json').read_text())
    if set(provenance)!={u['unit_id'] for u in source_plan['speech_units']}:raise ValueError('STT 단위 출처 누락')
    history=[ref for value in provenance.values() for ref in value.get('attempts',[])]+[ref for error in source_checks.get('errors',[]) for ref in error.get('attempts',[])]
    for ref in history:checked_file(root,ref['path'],ref['sha256']);sources[ref['path']]=ref['sha256']
    candidates={c['candidate_id']:c for c in plan['candidates']};expected=[];topics={t['topic_id']:t for t in seed['topics']};states={}
    judgements=json.loads((root/'selection_judgements.json').read_text())
    for judgement in judgements:
        batch=judgement['batch'];proof=judgement['call']
        for item in batch['items']:
            c=item['candidate'];actual=candidates.get(c['candidate_id'])
            if actual is None or any(c[k]!=actual[k] for k in ('frame_id','t','image','frame_sha256')):raise ValueError('선별 후보 대응 오류')
        if proof:
            call=read_call(root,proof);sources[proof['path']]=proof['sha256']
            for image in call['descriptor']['images']:sources[image['path']]=image['sha256']
            if call['response']['ok'] is not True:raise ValueError('실패한 선별 호출을 성공으로 적용할 수 없음')
            if call['descriptor']['stage']!='selection' or call['descriptor']['binding']['seed_sha256']!=digest(source_plan):raise ValueError('선별 호출 입력 불일치')
            from .vlm import parse_json
            if parse_json(call['prompt'].split('\n입력:\n',1)[1])!=batch['input']:raise ValueError('선별 문맥 불일치')
            result=parse_selections(call['response']['text'],batch,seed,allow_partial=True)
            superseded=judgement.get('superseded_candidate_ids',[])
            if not set(superseded)<=set(result.get('errors',{})):raise ValueError('정상 선별 결과를 임의로 교체함')
            expected.extend(s for s in result['selections'] if s['candidate_id'] not in superseded);topics.update({t['topic_id']:t for t in result['topics']});states.update(result['states'])
        else:
            reason='전송 예정 요청만 준비' if judgement['error']=='prepared' else '선별 실패: '+judgement['error']
            expected.extend(pending_selection(item,plan['policy'],reason) for item in batch['items'])
    expected=apply_region_overrides(expected,json.loads((root/'selection_overrides.json').read_text()),plan['policy'])
    if expected!=plan['selections'] or list(topics.values())!=plan['topics']:raise ValueError('선별 원문/영역 보정과 현재 계획 불일치')
    if {s['candidate_id'] for s in expected}!=set(candidates):raise ValueError('후보 판단 누락')
    included_candidates={s['candidate_id'] for s in expected if s['decision']=='include'}
    if any(s['reason_code']=='duplicate_material' and s['context'].get('duplicate_of_candidate_id') not in included_candidates for s in expected):raise ValueError('중복 자료의 대표 화면이 선택되지 않음')
    for c in candidates.values():
        checked_file(root,c['image'],c['frame_sha256']);sources[c['image']]=c['frame_sha256']
        if c['candidate_id'] in states and c['observation_state']!=states[c['candidate_id']]:raise ValueError('화면 상태 불일치')
    jobs=json.loads((root/'focused_jobs.json').read_text());job_map={j['selection_id']:j for j in jobs};selected={s['selection_id']:s for s in expected if s['decision']=='include'}
    run=json.loads((root/'focused_run.json').read_text())
    if len(job_map)!=len(jobs) or set(job_map)!=set(selected):raise ValueError('선택 영역 작업 누락/중복')
    for job in jobs:
        if job['crop']['max_width']!=run['detail_width']:raise ValueError('crop 출력 상한/실행 설정 불일치')
        if {k:job[k] for k in selected[job['selection_id']]}!=selected[job['selection_id']]:raise ValueError('상세 작업과 선택 범위 불일치')
        validate_crop(root,job,candidates[job['candidate_id']]);sources[job['crop']['path']]=job['crop']['sha256']
    records=json.loads((root/'focused_records.json').read_text());record_map={};claims=[];errors=[];by_selection=defaultdict(list)
    for record in records:
        key=(record['selection_id'],record['role'])
        if key in record_map or record['selection_id'] not in job_map or record['role'] not in ('primary','secondary'):raise ValueError('상세 역할/작업 중복/범위 오류')
        record_map[key]=record;by_selection[key[0]].append(record)
        if not record['ok']:continue
        proof=record['call'];call=read_call(root,proof);sources[proof['path']]=proof['sha256'];binding=call['descriptor']['binding']
        for image in call['descriptor']['images']:sources[image['path']]=image['sha256']
        if call['response']['ok'] is not True:raise ValueError('실패한 상세 호출을 성공으로 적용할 수 없음')
        if call['descriptor']['stage']!='detail' or call['descriptor']['role']!=record['role'] or binding['plan_sha256']!=digest(plan):raise ValueError('상세 호출 역할/계획 불일치')
        call_jobs=[job_map[i] for i in binding['selection_ids']]
        if [image['sha256'] for image in call['descriptor']['images']]!=[j['crop']['sha256'] for j in call_jobs]:raise ValueError('상세 호출이 crop만 사용하지 않음')
        from .vlm import parse_json
        if parse_json(call['prompt'].split('\n입력:\n',1)[1])!=detail_input(call_jobs,plan,cues):raise ValueError('상세 호출의 targets/발화 문맥 불일치')
        parsed=parse_details(call['response']['text'],call_jobs)
        i=record['region_index']
        if not 0<=i<len(parsed) or parsed[i]!=record['payload'] or parsed[i]['selection_id']!=record['selection_id']:raise ValueError('상세 호출과 저장 관측 불일치')
        job=job_map[key[0]];actual=call['response'].get('actual_model')
        for n,obs in enumerate(record['payload']['observations']):
            claim=dict(frame_id=job['selection_id'],selection_id=job['selection_id'],candidate_id=job['candidate_id'],t=job['t'],
                role=record['role'],actual_model=actual,actual_model_verified=actual is not None,entity=obs['entity'],region='annotation',
                label_key=obs['label'],value_type=obs['value_type'],value=obs['value'],raw_value=obs['raw_value'],unit_kind=obs['unit_kind'],data_time=obs['data_time'],
                data_time_raw=obs['data_time_raw'],data_time_precision=obs['data_time_precision'],
                target_index=obs['target_index'],target=job['targets'][obs['target_index']],origin='screen_observation',bbox=obs['bbox'],
                important=job['importance']=='core',source_path=f'regions[{i}].observations[{n}]',call=proof)
            claim['approximate']=obs['value_type']=='number' and isinstance(obs['raw_value'],str) and obs['raw_value'].lstrip().startswith('약')
            if obs.get('unit_conflict'):claim.update({k:obs[k] for k in ('unit_conflict','unit_kind_raw','unit_source')})
            if obs.get('bbox_invalid'):claim.update({k:obs[k] for k in ('bbox_invalid','bbox_raw')})
            if obs.get('numeric_unparsed'):claim.update({k:obs[k] for k in ('numeric_unparsed','value_type_raw')})
            claim['claim_id']='c-'+digest(claim)[:20];claims.append(claim)
    required={(j['selection_id'],r) for j in jobs for r in ('primary','secondary')}
    if set(record_map)!=required:raise ValueError('역할별 선택 영역 결과 누락')
    grouped=defaultdict(list)
    for c in claims:grouped[tuple(c[k] for k in ('selection_id','target_index','entity','label_key','value_type','data_time','unit_kind'))].append(c)
    facts=[]
    for key,group in grouped.items():
        values=sorted({c['value'] for c in group if c['value'] is not None});roles={c['role'] for c in group}
        actual={digest({k:c['actual_model'].get(k) for k in ('backend','model')}) for c in group if c['actual_model_verified']}
        complete=key[2] is not None and key[5] is not None and key[6]!='unknown'
        status='unreadable' if not values else ('unaligned' if key[4] in ('relationship','procedure') else 'conflict') if len(values)>1 else 'single_source' if len(roles)==1 else 'matched' if complete and len(actual)>=2 else 'unaligned'
        if status=='matched' and len({c['approximate'] for c in group})>1:status='unaligned'
        if status=='matched' and any(c.get('unit_conflict') for c in group):status='unaligned'
        if status=='matched' and any(c.get('numeric_unparsed') for c in group):status='unaligned'
        facts.append(dict(fact_id='f-'+digest([key,sorted(c['claim_id'] for c in group)])[:20],frame_id=key[0],selection_id=key[0],target_index=key[1],entity=key[2],
            region='annotation',label_key=key[3],value_type=key[4],data_time=key[5],unit_kind=key[6],status=status,
            data_time_precision=group[0]['data_time_precision'],data_time_raw=group[0]['data_time_raw'],
            reason='선택한 영역의 같은 항목 관측; 실제 값은 별도 원본 확인 필요',verified=False,important=any(c['important'] for c in group),
            values=values,claim_ids=[c['claim_id'] for c in group],value_agreement=len(values)==1 and len(roles)==2,model_identity_verified=len(actual)>=2))
        if any(c.get('unit_conflict') for c in group):facts[-1]['unit_conflict']=True
        if any(c.get('bbox_invalid') for c in group):facts[-1]['geometry_warning']=True
        if any(c.get('numeric_unparsed') for c in group):facts[-1]['numeric_unparsed']=True
    screens=[]
    for job in jobs:
        roles={}
        for record in by_selection[job['selection_id']]:
            evidence=[]
            if record['ok']:
                job=job_map[record['selection_id']]
                observation_claims=[c for c in claims if c['selection_id']==record['selection_id'] and c['role']==record['role']]
                evidence=[dict(claim_id=observation_claims[n]['claim_id'],source_path=f"observations[{n}]",raw_text=(f"{o['entity']} / {o['label']}: {o['raw_value']} / {o['unit_kind']} / 시점 {o['data_time_raw']} ({o['data_time_precision']})" if o['value'] is not None else '판독 불가: '+job['targets'][o['target_index']]),origin='screen_observation') for n,o in enumerate(record['payload']['observations'])]
            roles[record['role']]=dict(ok=record['ok'],partial=record['payload']['partial'] if record['ok'] else None,error=record['error'],evidence=evidence)
        screens.append(dict(frame_id=job['selection_id'],selection_id=job['selection_id'],candidate_id=job['candidate_id'],t=job['t'],image=job['crop']['path'],frame_sha256=job['crop']['sha256'],
                            entities=sorted({c['entity'] for c in claims if c['selection_id']==job['selection_id'] and c['entity']}),roles=roles,fact_ids=[f['fact_id'] for f in facts if f['selection_id']==job['selection_id']]))
    targets=[target('fact',f['fact_id'],dict(f),{f['frame_id']:job_map[f['frame_id']]['crop']['sha256']}) for f in facts]
    for selection in expected:
        if selection['decision']=='defer':
            c=candidates[selection['candidate_id']];targets.append(target('issue','i-relevance-'+selection['selection_id'],dict(kind='relevance_defer',**selection),{c['frame_id']:c['frame_sha256']}))
    for record in records:
        if record['ok'] and record['payload']['partial']:
            job=job_map[record['selection_id']];targets.append(target('issue','i-partial-'+record['selection_id']+'-'+record['role'],dict(kind='partial',selection_id=job['selection_id'],role=record['role']),{job['selection_id']:job['crop']['sha256']}))
        if not record['ok']:errors.append(('상세 추출 미실행: ' if record['error']=='prepared' else '상세 추출 실패: ')+record['role']+'/'+record['selection_id'])
    if source_checks['status']!='complete':errors.append('STT 분류 미완료')
    if meta['status']=='prepared':errors.append('선별 또는 상세 추출이 요청 준비 상태')
    if meta['status']=='partial' and not errors:errors.append('선별/추출 처리 미완료')
    run=json.loads((root/'focused_run.json').read_text())
    targets.append(target('issue','i-focused-coverage',dict(kind='coverage',scope=run['scope'],full_transcript_processed=source_checks['full_transcript_processed'],
                                                        reason='후보 선택/부분 시험은 영상의 모든 정보 보존을 보증하지 않음')))
    sources.update(additional_sources(root))
    if (root/'resolutions.jsonl').exists():sources['resolutions.jsonl']=file_hash(root/'resolutions.jsonl')
    code={n:file_hash(Path(__file__).parent/n) for n in ('focused.py','focused_build.py','relevance.py','review.py','quality.py','presentation.py','panels.py','media.py')}
    from .quality import evaluate
    from .review import read_ledger
    quality_decisions=[e for e in read_ledger(root/'resolutions.jsonl')[0] if e['target_type']!='final']
    quality_snapshot=digest(dict(sources={k:v for k,v in sources.items() if k!='resolutions.jsonl'},code=code,meta=meta,decisions=quality_decisions))
    quality,quality_sources=evaluate(root,quality_snapshot,plan,claims,run)
    sources.update(quality_sources)
    excluded=set(quality.get('excluded_claim_ids',[])) if quality['status']=='complete' else set()
    excluded_selections=set(quality.get('excluded_selection_ids',[])) if quality['status']=='complete' else set()
    for screen in screens:
        for role in screen['roles'].values():role['evidence']=[e for e in role['evidence'] if e['claim_id'] not in excluded]
    for fact in facts:
        if set(fact['claim_ids'])<=excluded:fact['knowledge_excluded']=True
    for i,item in enumerate(targets):
        fact=next((f for f in facts if f['fact_id']==item['target_id']),None)
        if fact and fact.get('knowledge_excluded'):targets[i]=target('fact',fact['fact_id'],dict(fact),item['evidence_images'])
    base=digest(dict(sources={k:v for k,v in sources.items() if k!='resolutions.jsonl'},code=code,meta=meta))
    gate=assess(root,targets,base,errors);lookup={t['target_id']:t for t in targets}
    gate.update(relevance_review_passed=quality['passed'],relevance_review_scope=quality['scope'],
                final_blockers=list(quality['blockers']))
    if not quality['passed']:
        gate.update(final_prerequisites_passed=False,final_review_passed=False,ready_for_export=False)
    for fact in facts:
        item=lookup[fact['fact_id']];fact.update(resolution=item['resolution'],review_state=item['review_state'],verified=item['review_state']=='verify')
    cues=read_srt(root/'speech.ko.supplied.srt');units={u['unit_id']:u for u in plan['speech_units']};selection_map={s['selection_id']:s for s in expected}
    quality_note='현재 표본 범위의 관련성 품질 평가를 통과했습니다.' if quality['passed'] else '화면 관련성 품질 평가는 미완료 또는 기준 미달입니다.'
    lines=['# 설명 중심 영상 자료','', '현재 자료는 발화와 선택한 화면 관측의 조립본입니다. '+quality_note+' 사용자 최종 승인 여부는 final_review.json을 따릅니다.','', '[검토 목록](review.md)','']
    def render_job(job):
        if job['selection_id'] in excluded_selections:return
        s=selection_map[job['selection_id']];lines.extend([f"### {fmt(job['t'])} · {safe(' / '.join(s['targets']))}",'',f"[선택 이미지]({job['crop']['path']}) · {safe(s['reason'])}",''])
        for f in (f for f in facts if f['selection_id']==job['selection_id'] and not f.get('knowledge_excluded')):
            display=f['resolution']['chosen'] if f['verified'] else f
            originals=list(dict.fromkeys(c['raw_value'] for c in claims if c['claim_id'] in f['claim_ids'] and c['claim_id'] not in excluded and c['raw_value'] is not None))
            resolved=display['raw_value'] if f['verified'] else ' / '.join(originals) or '판독 불가'
            label=display['label_key'] if f['verified'] or f['values'] else job['targets'][f['target_index']]
            time=display.get('data_time_raw',display['data_time']);time_precision=display.get('data_time_precision',f['data_time_precision'])
            precision={'year':'연','month':'월','day':'일','frame':'프레임','unknown':'불명'}[time_precision]
            lines.append(f"- {safe(label)}: {safe(resolved)} · 단위 {safe(display['unit_kind'])} · 데이터 시점 {safe(time)} ({precision}) · {'원본 확인' if f['verified'] else f['status']+'·원본 미확인'}")
        lines.append('')
    rendered=set()
    for unit in plan['speech_units']:
        if unit['classification']!='informational':continue
        lines.extend([f"## {fmt(unit['start'])} 설명",'',safe(unit_quote(unit,cues)),''])
        for job in jobs:
            if job['knowledge_use']=='main' and unit['unit_id'] in job['speech_unit_ids'] and job['selection_id'] not in rendered:render_job(job);rendered.add(job['selection_id'])
    lines.extend(['## 화면 보충 자료',''])
    for job in jobs:
        if job['selection_id'] not in rendered:render_job(job)
    review=['# 관련성·정확성 검토','', '제외/보류는 지식 본문과 기본 검색의 화면 관측에 넣지 않습니다.','']
    for selection in expected:
        c=candidates[selection['candidate_id']];review.append(f"- {fmt(c['t'])} · {selection['decision']} · {safe(selection['reason'])} · [원본]({c['image']})")
    review.extend(['','## 남은 확인','']+[f"- {t['target_id']} · {safe(t['data'])}" for t in targets if t['review_pending']])
    if excluded:review.extend(['','## 원본 대조 후 제외한 관측','', '배경 또는 현재 이미지로 확정할 수 없는 관측입니다. 원본/모델 응답은 보존하며 본문·기본 검색에서만 제외합니다. [판정 기록](quality/audit.json)','']+['- '+i for i in sorted(excluded)])
    knowledge='\n'.join(lines)+'\n';compact,compact_checks=encode(knowledge)
    extraction=json.loads((root/'focused_extraction_checks.json').read_text())
    checks=dict(status='prepared' if meta['status']=='prepared' else 'partial' if errors else 'complete',stage='focused_assemble',cache_hit=False,model_calls=0,
                frames=len(screens),claims=len(claims),facts=len(facts),candidates=len(candidates),decisions=dict(Counter(s['decision'] for s in expected)),
                selected_regions=len(jobs),important_unresolved=sum(f['important'] and lookup[f['fact_id']]['review_pending'] for f in facts),
                relevance_ready_for_review=not errors,visual_selection_status=extraction['visual_selection_status'],detail_status=extraction['detail_status'],
                **{k:v for k,v in gate.items() if k not in ('items','version')})
    for name,body in {'claims.jsonl':jsonl(claims),'facts.jsonl':jsonl(facts),'screens.jsonl':jsonl(screens),'review_items.jsonl':jsonl(targets),
        'alignment_candidates.jsonl':'','knowledge.md':knowledge,'knowledge.compact.md':compact,'review.md':'\n'.join(review)+'\n',
        'evidence.md':'# 선택 영역 관측 근거\n\n각 claim의 call/source_path와 raw/focused_calls에 원문이 있습니다.\n'}.items():atomic_text(root/name,body)
    write_json(root/'chapters.json',plan['topics']);write_json(root/'compact_checks.json',compact_checks)
    write_json(root/'relevance_checks.json',quality)
    from .presentation import write_reading_html
    write_reading_html(root,plan,[j for j in jobs if j['selection_id'] not in excluded_selections],facts,claims,gate,cues,excluded)
    write_json(root/'checks.json',checks);write_json(root/'final_review.json',{k:v for k,v in gate.items() if k!='items'})
    write_json(root/'work/focused_build_manifest.json',dict(sources=sources,code=code,base=base,quality_binding_snapshot=quality_snapshot))
    return checks
