"""Speech-context selection contracts. Selection is separate from observation accuracy."""
from __future__ import annotations
from datetime import date
import json
import math
import re
from .storage import digest
from .facts import numeric, date as parse_date
from .vlm import parse_json

POSITIVE={'direct_speech','context_reference','procedure_step','topic_supplement'}
EXCLUDE={'background','non_information','no_visual_material','decorative','advertisement','duplicate_material'}
DEFER={'unclear_topic','unclear_entity','unclear_region','insufficient_context','invalid_transcript','budget_exceeded'}
TYPES={'number','date','text','code','formula','relationship','procedure'}


def shape(value,keys):
    if not isinstance(value,dict) or set(value)!=set(keys):raise ValueError('응답 필드 불일치')


def text(value):return isinstance(value,str) and bool(value.strip())


def identifiers(values,allowed):
    return isinstance(values,list) and all(isinstance(v,str) for v in values) and len(set(values))==len(values) and set(values)<=set(allowed)


def roi_valid(roi):
    return (isinstance(roi,list) and len(roi)==4 and all(type(n) in (int,float) and math.isfinite(n) for n in roi)
            and 0<=roi[0]<1 and 0<=roi[1]<1 and roi[2]>0 and roi[3]>0 and roi[0]+roi[2]<=1 and roi[1]+roi[3]<=1)


def unit_quote(unit,cues):
    return ' '.join(cues[s['cue_index']]['text'][s['start_char']:s['end_char']] for s in unit['cue_spans'])


def neighbors(t,units,policy):
    own=[u for u in units if u['start']<=t<=u['end']]
    before=[u for u in units if u['end']<t and t-u['end']<=policy['lookback_seconds']]
    after=[u for u in units if u['start']>t and u['start']-t<=policy['lookahead_seconds']]
    n=policy['adjacent_units_each_side']
    return own+(before[-n:] if n else [])+after[:n]


def selection_batches(candidates,plan,cues,size):
    units=plan['speech_units'];quotes={u['unit_id']:unit_quote(u,cues) for u in units};limit=plan['policy']['context_max_characters']
    prepared=[]
    for candidate in candidates:
        eligible=neighbors(candidate['t'],units,plan['policy'])
        own={u['unit_id'] for u in eligible if u['start']<=candidate['t']<=u['end']}
        ordered=sorted(eligible,key=lambda u:(u['unit_id'] not in own,min(abs(candidate['t']-u['start']),abs(candidate['t']-u['end']))))
        sent=[];omitted=[];count=0
        for unit in ordered:
            if count+len(quotes[unit['unit_id']])<=limit:sent.append(unit);count+=len(quotes[unit['unit_id']])
            else:omitted.append(unit['unit_id'])
        prepared.append(dict(candidate=candidate,units=sent,omitted=omitted,budget_exceeded=bool(own & set(omitted))))
    group=[];sent={}
    for item in prepared:
        union={**sent,**{u['unit_id']:u for u in item['units']}}
        if group and (len(group)>=size or sum(len(quotes[k]) for k in union)>limit):
            yield _batch(group,sent,quotes,plan);group=[];sent={}
        group.append(item);sent.update({u['unit_id']:u for u in item['units']})
    if group:yield _batch(group,sent,quotes,plan)


def _batch(group,sent,quotes,plan):
    sent_ids=list(sent)
    for item in group:
        item['context']=dict(unit_ids=sent_ids,omitted_unit_ids=[i for i in item['omitted'] if i not in sent],
             chars_sent=sum(len(quotes[i]) for i in sent),chars_total=sum(len(quotes[i]) for i in set(sent)|set(item['omitted'])),
             recheck_count=0,temporal_relation='unknown')
    relevant_topics={topic for unit in sent.values() for topic in unit['topic_ids']}
    return dict(items=group,input=dict(topics=[dict(topic_id=t['topic_id'],title=t['title']) for t in plan['topics'] if t['topic_id'] in relevant_topics],units=[{**u,'quote':quotes[i]} for i,u in sent.items()],
         frames=[dict(i=n+1,candidate_id=item['candidate']['candidate_id'],t=item['candidate']['t'],signals=item['candidate']['signals'],
                      allowed_unit_ids=[u['unit_id'] for u in item['units']],omitted_unit_ids=item['omitted'],budget_exceeded=item['budget_exceeded']) for n,item in enumerate(group)]))


def selection_id(selection,policy):return 'sl-'+digest(dict(policy_sha256=digest(policy),decision=selection))[:20]


def pending_selection(item,policy,reason='선별 응답/문맥 불명으로 보류',code='insufficient_context'):
    selection=dict(candidate_id=item['candidate']['candidate_id'],topic_id=None,speech_unit_ids=[],roi=None,decision='defer',relation='uncertain',
                   reason_code=code,reason=reason,targets=[],importance=None,knowledge_use='none',context={**item['context'],'temporal_relation':'unknown'})
    return dict(selection_id=selection_id(selection,policy),**selection)


def apply_region_overrides(selections,document,policy):
    shape(document,['schema_version','base_selections_sha256','reviewer','reviewer_kind','changes'])
    if document['schema_version']!=1 or type(document['schema_version']) is not int or document['base_selections_sha256']!=digest(selections):raise ValueError('영역 보정의 기준 선별 결과가 오래됐거나 다릅니다')
    if not text(document['reviewer']) or document['reviewer_kind'] not in ('human','agent','rule') or not isinstance(document['changes'],list):raise ValueError('영역 보정 확인자/기록 오류')
    by_id={s['selection_id']:s for s in selections};changes={}
    for change in document['changes']:
        shape(change,['selection_id','roi','reason']);ident=change['selection_id']
        if ident not in by_id or ident in changes or by_id[ident]['decision']!='include' or not roi_valid(change['roi']) or not text(change['reason']):raise ValueError('영역 보정의 대상/ROI/이유 오류')
        original=by_id[ident]
        def overlap(a,b):return max(0,min(a[0]+a[2],b[0]+b[2])-max(a[0],b[0]))*max(0,min(a[1]+a[3],b[1]+b[3])-max(a[1],b[1]))
        for excluded in selections:
            if excluded['candidate_id']==original['candidate_id'] and excluded['decision']=='exclude' and excluded['roi'] is not None:
                if overlap(change['roi'],excluded['roi'])>overlap(original['roi'],excluded['roi'])+1e-12:raise ValueError('영역 보정이 명시적 제외 영역을 추가로 침범함')
        changes[ident]=change
    result=[]
    for selection in selections:
        change=changes.get(selection['selection_id'])
        if change:
            value={k:v for k,v in selection.items() if k!='selection_id'}
            value.update(roi=change['roi'],reason=selection['reason']+' / 원본 대조 영역 보정: '+change['reason'])
            selection=dict(selection_id=selection_id(value,policy),**value)
        result.append(selection)
    return result


def selection_payload(body):
    """Reuse intact, explicitly indexed frame objects; never invent missing values.

    A reply may concatenate a draft and a complete object, or prematurely close
    its outer array. Conflicting drafts for the same index are rejected.
    """
    cleaned=re.sub(r'```(?:json)?','',body).strip()
    try:return json.loads(cleaned)
    except ValueError:pass
    decoder=json.JSONDecoder();frames={};pos=0
    while True:
        pos=cleaned.find('{',pos)
        if pos<0:break
        try:value,end=decoder.raw_decode(cleaned,pos)
        except ValueError:pos+=1;continue
        pos=end
        candidates=value.get('frames',[]) if isinstance(value,dict) and set(value)=={'frames'} else [value] if isinstance(value,dict) and set(value)=={'i','observation_state','decisions'} else []
        if not isinstance(candidates,list):raise ValueError('선별 프레임 배열 오류')
        for frame in candidates:
            if not isinstance(frame,dict) or type(frame.get('i')) is not int:raise ValueError('선별 복구 인덱스 오류')
            i=frame['i']
            if i in frames and frames[i]!=frame:raise ValueError('동일 프레임의 상충하는 JSON 초안')
            frames[i]=frame
    if not frames:raise ValueError('JSON 선별 프레임 없음')
    return dict(frames=[frames[i] for i in sorted(frames)])


def parse_selections(body,batch,plan,*,allow_partial=False):
    if not allow_partial:return _parse_selections(body,batch,plan)
    obj=selection_payload(body);shape(obj,['frames']);frames=obj['frames']
    if not isinstance(frames,list) or len(frames)!=len(batch['items']):raise ValueError('선별 프레임 수 불일치')
    selections=[];topics={};states={};errors={}
    for n,(frame,item) in enumerate(zip(frames,batch['items']),1):
        if not isinstance(frame,dict) or type(frame.get('i')) is not int or frame['i']!=n:raise ValueError('선별 프레임 순서 오류')
        try:
            normalized=json.loads(json.dumps(frame));context_only={};units={u['unit_id']:u for u in item['units']};duplicate_owner=None
            for decision in normalized.get('decisions',[]):
                if decision.get('reason_code')=='duplicate_material':
                    owner=decision.pop('duplicate_of_i',None)
                    if type(owner) is not int or not 1<=owner<=len(frames) or owner==n or not any(d.get('decision')=='include' for d in frames[owner-1].get('decisions',[])):
                        raise ValueError('중복 화면의 대표 include 프레임 근거 없음')
                    duplicate_owner=batch['items'][owner-1]['candidate']['candidate_id']
                links=decision.get('speech_unit_ids',[]);topic=decision.get('topic_id')
                if decision.get('decision')=='include' and decision.get('relation')!='topic_supplement' and identifiers(links,units):
                    primary=[i for i in links if units[i]['classification']=='informational' and topic in units[i]['topic_ids']]
                    other=[i for i in links if i not in primary]
                    if primary and other:
                        decision['speech_unit_ids']=primary
                        context_only.setdefault(topic,[]).extend(other)
            one=_parse_selections(json.dumps(dict(frames=[{**normalized,'i':1}]),ensure_ascii=False),dict(items=[item]),plan)
            for selection in one['selections']:
                if selection['reason_code']=='duplicate_material':
                    selection['context']['duplicate_of_candidate_id']=duplicate_owner
                    selection['selection_id']=selection_id({k:v for k,v in selection.items() if k!='selection_id'},plan['policy'])
                others=context_only.get(selection['topic_id'],[])
                if selection['decision']=='include' and others:
                    selection['context']['context_only_unit_ids']=list(dict.fromkeys(others))
                    selection['selection_id']=selection_id({k:v for k,v in selection.items() if k!='selection_id'},plan['policy'])
            selections.extend(one['selections']);topics.update({t['topic_id']:t for t in one['topics']});states.update(one['states'])
        except (ValueError,TypeError,KeyError) as exc:
            ident=item['candidate']['candidate_id'];errors[ident]=str(exc)
            selections.append(pending_selection(item,plan['policy'],'선별 프레임 검증 실패: '+str(exc)))
    included={s['candidate_id'] for s in selections if s['decision']=='include'}
    orphaned={s['candidate_id'] for s in selections if s['reason_code']=='duplicate_material' and s['context'].get('duplicate_of_candidate_id') not in included}
    for ident in orphaned:
        errors[ident]='중복 화면 대표의 선별 검증 실패: 대표와 함께 재검증 필요'
        selections=[s for s in selections if s['candidate_id']!=ident]
        item=next(i for i in batch['items'] if i['candidate']['candidate_id']==ident)
        selections.append(pending_selection(item,plan['policy'],errors[ident]));states.pop(ident,None)
    used={s['topic_id'] for s in selections}
    topics={k:v for k,v in topics.items() if k in used}
    return dict(selections=selections,topics=list(topics.values()),states=states,errors=errors)


def _parse_selections(body,batch,plan):
    obj=selection_payload(body);shape(obj,['frames']);frames=obj['frames'];topics={t['topic_id']:t for t in plan['topics']};new_topics={};selections=[];states={}
    if not isinstance(frames,list) or len(frames)!=len(batch['items']):raise ValueError('선별 프레임 수 불일치')
    all_units={u['unit_id']:u for u in plan['speech_units']}
    for n,(frame,item) in enumerate(zip(frames,batch['items']),1):
        shape(frame,['i','observation_state','decisions'])
        if type(frame['i']) is not int or frame['i']!=n or frame['observation_state'] not in ('complete','partial','unreadable'):raise ValueError('선별 프레임 순서/상태 오류')
        if not isinstance(frame['decisions'],list) or not 1<=len(frame['decisions'])<=16:raise ValueError('후보 결정 누락/초과')
        if sum(d.get('decision')=='include' for d in frame['decisions'] if isinstance(d,dict))>3:raise ValueError('한 프레임의 선택 영역 상한 초과')
        candidate=item['candidate'];states[candidate['candidate_id']]=frame['observation_state']
        for decision in frame['decisions']:
            shape(decision,['decision','relation','topic_id','visual_topic_title','speech_unit_ids','roi','reason_code','reason','targets','importance'])
            d=decision['decision'];relation=decision['relation'];topic_id=decision['topic_id'];title=decision['visual_topic_title'];links=decision['speech_unit_ids']
            if not text(decision['reason']) or not identifiers(links,[u['unit_id'] for u in item['units']]):raise ValueError('선택 이유/발화 연결 오류')
            if not isinstance(decision['targets'],list) or any(not text(t) for t in decision['targets']) or len(set(decision['targets']))!=len(decision['targets']):raise ValueError('읽을 항목 오류')
            if decision['roi'] is not None and not roi_valid(decision['roi']):raise ValueError('ROI 범위 오류')
            if d=='include':
                if item['budget_exceeded'] and relation!='topic_supplement':raise ValueError('필수 발화 문맥 누락 상태의 직접 선택')
                if relation not in POSITIVE or decision['reason_code']!=relation or not roi_valid(decision['roi']) or not decision['targets'] or decision['importance'] not in ('core','supporting'):
                    raise ValueError('선택 계약 오류')
                if title is not None:
                    if topic_id is not None or relation!='topic_supplement' or not text(title):raise ValueError('화면 전용 주제 선언 오류')
                    anchor=dict(kind='visual_title',unit_ids=[],title_text=title,source_ref='candidate:'+candidate['candidate_id'])
                    topic_id='tp-'+digest(dict(video_sha256=plan['source']['video_sha256'],title=title,anchor=anchor))[:20]
                    new_topics[topic_id]=dict(topic_id=topic_id,title=title,anchor=anchor)
                elif topic_id not in topics:raise ValueError('주제 근거 없음')
                if relation!='topic_supplement':
                    if not links or not any(all_units[i]['classification']=='informational' and topic_id in all_units[i]['topic_ids'] for i in links):raise ValueError('다른 주제/비정보성 발화로 직접 연결')
                    if any(all_units[i]['classification']=='informational' and topic_id not in all_units[i]['topic_ids'] for i in links):raise ValueError('다른 주제의 발화를 함께 연결함')
                use='supplement' if relation=='topic_supplement' else 'main'
            elif d in ('exclude','defer'):
                allowed=EXCLUDE if d=='exclude' else DEFER
                if relation!=('none' if d=='exclude' else 'uncertain') or decision['reason_code'] not in allowed or decision['targets'] or decision['importance'] is not None or title is not None:
                    raise ValueError('제외/보류 계약 오류')
                if topic_id is not None and topic_id not in topics:raise ValueError('주제 참조 오류')
                use='none'
            else:raise ValueError('알 수 없는 선별 결정')
            temporal='independent'
            if links:
                temporal=('visual_before_speech' if candidate['t']<min(all_units[i]['start'] for i in links) else
                          'visual_after_speech' if candidate['t']>max(all_units[i]['end'] for i in links) else 'concurrent')
            value=dict(candidate_id=candidate['candidate_id'],topic_id=topic_id,speech_unit_ids=links,roi=decision['roi'],decision=d,relation=relation,
                       reason_code=decision['reason_code'],reason=decision['reason'],targets=decision['targets'],importance=decision['importance'],knowledge_use=use,
                       context={**item['context'],'temporal_relation':temporal})
            selections.append(dict(selection_id=selection_id(value,plan['policy']),**value))
    # A model sometimes chooses the same table twice for different columns.
    # Keep distinct/disjoint regions, but read substantially nested same-topic
    # areas once with their union of explicit targets and speech references.
    merged=[]
    for selection in selections:
        match=None
        if selection['decision']=='include':
            for old in merged:
                if old['decision']!='include' or any(old[k]!=selection[k] for k in ('candidate_id','topic_id','knowledge_use')):continue
                a=old['roi'];b=selection['roi'];intersection=max(0,min(a[0]+a[2],b[0]+b[2])-max(a[0],b[0]))*max(0,min(a[1]+a[3],b[1]+b[3])-max(a[1],b[1]))
                if intersection/min(a[2]*a[3],b[2]*b[3])>=.8:match=old;break
        if match is None:merged.append(selection);continue
        a=match['roi'];b=selection['roi'];x=min(a[0],b[0]);y=min(a[1],b[1])
        match['roi']=[x,y,min(1,max(a[0]+a[2],b[0]+b[2]))-x,min(1,max(a[1]+a[3],b[1]+b[3]))-y]
        for key in ('targets','speech_unit_ids'):match[key]=list(dict.fromkeys(match[key]+selection[key]))
        if selection['importance']=='core':match['importance']='core'
        match['reason']+=' / '+selection['reason']
        match['selection_id']=selection_id({k:v for k,v in match.items() if k!='selection_id'},plan['policy'])
    selections=merged
    if len({s['selection_id'] for s in selections})!=len(selections):raise ValueError('중복 선택')
    return dict(selections=selections,topics=list(new_topics.values()),states=states)


def material_selected(plan,window,groups=()):
    times={c['candidate_id']:c['t'] for c in plan['candidates']}
    included={s['candidate_id'] for s in plan['selections'] if s['decision']=='include'}
    available={s['candidate_id'] for s in plan['selections'] if s['decision']=='include' or s['reason_code']=='duplicate_material' and s['context'].get('duplicate_of_candidate_id') in included}
    if any(window[0]<=times[i]<=window[1] for i in available):return True
    return any(g['start']<=window[1] and g['end']>window[0] and any(times[i]==g['representative'] for i in available) for g in groups)


def normalize_value(raw,kind,unit):
    if raw is None:return None
    if not text(raw) or kind not in TYPES:raise ValueError('관측 값/종류 오류')
    if kind=='number':
        numeric_raw=re.sub(r'^약\s*','',raw.strip())
        value,embedded,_=numeric(numeric_raw)
        if value is None and text(unit) and unit not in ('unknown','not_shown') and (numeric_raw.endswith(unit) or numeric_raw.startswith(unit)):
            prefix=numeric_raw[:-len(unit)].rstrip() if numeric_raw.endswith(unit) else numeric_raw[len(unit):].lstrip()
            value,old_unit,_=numeric(prefix)
            if old_unit!='unknown':raise ValueError('중복/모순된 숫자 단위')
            embedded=unit
        if value is None or (embedded!='unknown' and embedded!=unit):raise ValueError('숫자/단위 모순')
        return value
    if kind=='date':
        value=parse_date(raw)
        if value:return date.fromisoformat(value).isoformat()
        try:canonical,precision=normalize_data_time(raw.strip())
        except ValueError:raise ValueError('날짜 표기 오류')
        if precision not in ('year','month','day'):raise ValueError('날짜 표기 오류')
        return canonical
    return raw


def normalize_data_time(raw):
    if raw is None:return None,'unknown'
    if raw=='frame':return 'frame','frame'
    if not isinstance(raw,str):raise ValueError('데이터 시점 형식 오류')
    korean=re.fullmatch(r'(\d{4})년(?:\s*(\d{1,2})월)?(?:\s*(\d{1,2})일)?',raw)
    if korean:
        year,month,day=korean.groups()
        if day is not None and month is None:raise ValueError('월 없는 일자')
        if day is not None:return date(int(year),int(month),int(day)).isoformat(),'day'
        if month is not None:
            date(int(year),int(month),1)
            return f'{int(year):04}-{int(month):02}','month'
        if int(year)<1:raise ValueError('유효하지 않은 연도')
        return year,'year'
    if re.fullmatch(r'\d{4}',raw):
        if int(raw)<1:raise ValueError('유효하지 않은 연도')
        return raw,'year'
    match=re.fullmatch(r'(\d{4})[.\-/](\d{2})',raw)
    if match:
        year,month=map(int,match.groups());date(year,month,1)  # Validation only: no day is stored/inferred.
        return f'{year:04}-{month:02}','month'
    full=re.fullmatch(r'(\d{4})[.\-/](\d{2})[.\-/](\d{2})',raw)
    if full:return date(*map(int,full.groups())).isoformat(),'day'
    return date.fromisoformat(raw).isoformat(),'day'


def detail_batches(jobs,plan,cues,size):
    quotes={u['unit_id']:unit_quote(u,cues) for u in plan['speech_units']};limit=plan['policy']['context_max_characters']
    group=[];ids=set()
    for job in jobs:
        needed=set(job['speech_unit_ids'])
        if sum(len(quotes[i]) for i in needed)>limit:raise ValueError('상세 추출의 필수 발화 문맥 예산 초과')
        if group and (len(group)>=size or sum(len(quotes[i]) for i in ids|needed)>limit):yield group;group=[];ids=set()
        group.append(job);ids.update(needed)
    if group:yield group


def detail_input(jobs,plan,cues):
    topics={t['topic_id']:t for t in plan['topics']};units={u['unit_id']:u for u in plan['speech_units']}
    ids=list(dict.fromkeys(i for job in jobs for i in job['speech_unit_ids']))
    return dict(regions=[dict(i=n+1,selection_id=j['selection_id'],t=j['t'],targets=j['targets'],topic=topics[j['topic_id']]['title'],speech_unit_ids=j['speech_unit_ids']) for n,j in enumerate(jobs)],
                units=[dict(unit_id=i,quote=unit_quote(units[i],cues)) for i in ids])


def parse_details(body,jobs):
    obj=parse_json(body);shape(obj,['regions']);regions=obj['regions']
    if not isinstance(regions,list) or len(regions)!=len(jobs):raise ValueError('상세 영역 수 불일치')
    result=[]
    for n,(region,job) in enumerate(zip(regions,jobs),1):
        shape(region,['i','selection_id','partial','observations'])
        if type(region['i']) is not int or region['i']!=n or region['selection_id']!=job['selection_id'] or type(region['partial']) is not bool:raise ValueError('상세 영역/선택 연결 오류')
        if not isinstance(region['observations'],list) or len(region['observations'])>64:raise ValueError('상세 관측 목록 오류')
        observations=[]
        for observation in region['observations']:
            shape(observation,['target_index','entity','label','raw_value','value_type','unit_kind','data_time','bbox'])
            i=observation['target_index']
            if type(i) is not int or not 0<=i<len(job['targets']):raise ValueError('선택 범위 밖 target_index')
            if observation['entity'] is not None and not text(observation['entity']):raise ValueError('대상 표기 오류')
            if not text(observation['label']) or not text(observation['unit_kind']) or observation['value_type'] not in TYPES:raise ValueError('관측 항목 형식 오류')
            when=observation['data_time']
            canonical_time,precision=normalize_data_time(when)
            warning={};box=observation['bbox'];kind=observation['value_type']
            if box is not None and not roi_valid(box):warning.update(bbox_raw=box,bbox_invalid=True);box=None
            unit=observation['unit_kind']
            try:value=normalize_value(observation['raw_value'],observation['value_type'],unit)
            except ValueError:
                raw=observation['raw_value']
                if observation['value_type']!='number' or not isinstance(raw,str):raise
                value,literal_unit,_=numeric(re.sub(r'^약\s*','',raw.strip()))
                if value is not None and literal_unit!='unknown':
                    if unit not in ('not_shown','unknown'):raise ValueError('숫자/단위 모순')
                    warning.update(unit_kind_raw=unit,unit_conflict=True,unit_source='raw_literal');unit=literal_unit
                elif re.fullmatch(r'[+\-−]?\d[\d.,~～·/\s]*',raw.strip()):
                    warning.update(value_type_raw='number',numeric_unparsed=True);kind='text';value=raw
                else:raise ValueError('숫자/단위 모순')
            observations.append({**observation,**warning,'value_type':kind,'bbox':box,'unit_kind':unit,'data_time':canonical_time,'data_time_raw':when,'data_time_precision':precision,'value':value,'origin':'screen_observation'})
        # Omission is not a successful empty reading; explicit null observations keep targets visible.
        if {o['target_index'] for o in observations}!=set(range(len(job['targets']))):raise ValueError('선택된 읽기 항목 누락')
        result.append(dict(selection_id=job['selection_id'],partial=region['partial'],observations=observations))
    return result
