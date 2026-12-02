"""Text-only semantic units. Source offsets/times/IDs are computed, never authored by a model."""
from __future__ import annotations
from collections import Counter
from dataclasses import asdict
import json
import math
from pathlib import Path
import re
import uuid

from .assemble import read_srt
from .config import ROOT, load_models, resolve_profile
from .media import probe
from .storage import atomic_text, digest, file_hash, output_lock, write_json
from .vlm import CLIClient, LIMIT, parse_json

VERSION='speech-units-v1'
TEXT_BASIS='srt-read-text-v1'
FUNCTIONS={'explanation','comparison','example','instruction','question','greeting','joke','advertisement','transition','other'}
CLASSES={'informational','non_informational','uncertain'}
NEEDS={'likely','unlikely','uncertain'}
DEFAULTS=dict(profile='claude_sonnet:medium',active_max_characters=4000,context_max_characters=6000,
              context_cues_each_side=2,context_seconds_each_side=30,max_attempts=2)
POLICY=dict(lookback_seconds=30,lookahead_seconds=30,adjacent_units_each_side=2,
            context_max_characters=6000,max_rechecks_per_candidate=1)


def _string(value):
    return isinstance(value,str) and bool(value.strip())


def _shape(value,keys):
    if not isinstance(value,dict) or set(value)!=set(keys):raise ValueError('응답 필드 형식 오류')


def unit_id(transcript_hash,spans):
    return 'su-'+digest(dict(transcript_sha256=transcript_hash,text_basis=TEXT_BASIS,cue_spans=spans))[:20]


def fragments(cues,indices,limit):
    """Split long input without dropping text; boundaries do not assert semantic units."""
    result=[]
    for index in indices:
        text=cues[index]['text'];a=0
        while a<len(text):
            b=min(a+limit,len(text))
            if b<len(text):
                cuts=[m.end() for m in re.finditer(r'[.!?。！？]\s+|\s+',text[a:b])]
                if cuts and cuts[-1]>=limit//2:b=a+cuts[-1]
            if text[a:b].strip():
                result.append(dict(fragment_id=f'{index}:{a}:{b}',cue_index=index,start_char=a,end_char=b,
                                   start=cues[index]['t'],end=cues[index]['end'],text=text[a:b]))
            a=b
    return result


def batches(parts,cfg):
    groups=[];active=[];size=0
    for part in parts:
        if active and size+len(part['text'])>cfg['active_max_characters']:
            groups.append(active);active=[];size=0
        active.append(part);size+=len(part['text'])
    if active:groups.append(active)
    positions={p['fragment_id']:i for i,p in enumerate(parts)}
    for group in groups:
        start=positions[group[0]['fragment_id']];end=positions[group[-1]['fragment_id']]+1
        allowance=cfg['context_max_characters']-sum(len(p['text']) for p in group)
        sides=[];omitted=[]
        for candidates in (list(reversed(parts[:start])),parts[end:]):
            accepted=[];seen=set()
            for part in candidates:
                if len(seen|{part['cue_index']})>cfg['context_cues_each_side']:break
                distance=max(group[0]['start']-part['end'],part['start']-group[-1]['end'],0)
                if distance>cfg['context_seconds_each_side']:break
                seen.add(part['cue_index'])
                if len(part['text'])<=allowance:accepted.append(part);allowance-=len(part['text'])
                else:omitted.append(part['fragment_id'])
            sides.append(sorted(accepted,key=lambda p:(p['cue_index'],p['start_char'])))
        yield dict(active_fragments=group,before_context=sides[0],after_context=sides[1],omitted_context_fragment_ids=omitted)


def interpret(body,batch,cues,transcript_hash,video_hash,available_topics):
    obj=parse_json(body);_shape(obj,['topics','units'])
    if not isinstance(obj['topics'],list) or not isinstance(obj['units'],list):raise ValueError('주제/단위 목록 필요')
    declarations={}
    for topic in obj['topics']:
        _shape(topic,['key','title','reuse_topic_id'])
        if not _string(topic['key']) or not _string(topic['title']) or topic['key'] in declarations:raise ValueError('주제 선언 오류')
        reuse=topic['reuse_topic_id']
        if reuse is not None and (not isinstance(reuse,str) or reuse not in available_topics or topic['title']!=available_topics[reuse]['title']):
            raise ValueError('기존 주제 참조 오류')
        declarations[topic['key']]=topic
    parts=batch['active_fragments'];position=0;offset=0;units=[];used=set()
    def skip_space():
        nonlocal position,offset
        while position<len(parts):
            text=parts[position]['text']
            while offset<len(text) and text[offset].isspace():offset+=1
            if offset<len(text):break
            position+=1;offset=0
    for raw in obj['units']:
        _shape(raw,['parts','classification','functions','visual_need','topic_keys','reason'])
        if raw['classification'] not in CLASSES or raw['visual_need'] not in NEEDS or not _string(raw['reason']):raise ValueError('단위 분류 오류')
        for key,allowed in [('functions',FUNCTIONS),('topic_keys',set(declarations))]:
            values=raw[key]
            if not isinstance(values,list) or any(not isinstance(x,str) for x in values) or len(set(values))!=len(values) or not set(values)<=allowed:
                raise ValueError('기능/주제 참조 오류')
        if not raw['functions'] or (raw['classification']=='informational' and not raw['topic_keys']):raise ValueError('정보성 단위의 주제/기능 누락')
        if raw['classification']=='non_informational' and raw['visual_need']!='unlikely':raise ValueError('비정보성 발화의 화면 필요성 오류')
        if not isinstance(raw['parts'],list) or not raw['parts']:raise ValueError('원문 인용 누락')
        spans=[]
        for quoted in raw['parts']:
            _shape(quoted,['fragment_id','quote']);q=quoted['quote']
            if not _string(q):raise ValueError('빈 인용')
            # Whitespace between authored quotes may be omitted; their text may not change.
            while position<len(parts) and not (quoted['fragment_id']==parts[position]['fragment_id'] and parts[position]['text'].startswith(q,offset)):
                text=parts[position]['text']
                if offset==len(text):position+=1;offset=0
                elif text[offset].isspace():offset+=1
                else:break
            if position>=len(parts) or quoted['fragment_id']!=parts[position]['fragment_id'] or not parts[position]['text'].startswith(q,offset):
                raise ValueError('원문 인용의 누락/순서/변경 오류')
            part=parts[position];a=part['start_char']+offset;b=a+len(q)
            if spans and spans[-1]['cue_index']==part['cue_index'] and not cues[part['cue_index']]['text'][spans[-1]['end_char']:a].strip():
                spans[-1]['end_char']=b
            else:spans.append(dict(cue_index=part['cue_index'],start_char=a,end_char=b))
            offset+=len(q)
        units.append(dict(unit_id=unit_id(transcript_hash,spans),cue_spans=spans,
                          start=min(cues[s['cue_index']]['t'] for s in spans),end=max(cues[s['cue_index']]['end'] for s in spans),
                          time_precision='cue',classification=raw['classification'],functions=raw['functions'],visual_need=raw['visual_need'],
                          topic_ids=[],reason=raw['reason'],_topic_keys=raw['topic_keys']))
        used.update(raw['topic_keys'])
    skip_space()
    if position!=len(parts):raise ValueError('원문 미배정: 응답이 전사를 누락함')
    if set(declarations)!=used:raise ValueError('사용하지 않은 주제 선언')
    topics={};topic_map={}
    for key,declared in declarations.items():
        if declared['reuse_topic_id']:
            topic=available_topics[declared['reuse_topic_id']]
        else:
            anchor=dict(kind='speech',unit_ids=[u['unit_id'] for u in units if key in u['_topic_keys']],title_text=None,source_ref=None)
            title=declared['title'];ident='tp-'+digest(dict(video_sha256=video_hash,title=title,anchor=anchor))[:20]
            topic=dict(topic_id=ident,title=title,anchor=anchor)
        topic_map[key]=topic['topic_id'];topics[topic['topic_id']]=topic
    for unit in units:unit['topic_ids']=[topic_map[k] for k in unit.pop('_topic_keys')]
    return units,topics


def validate_units(units,topics,cues,indices,transcript_hash):
    """Validate source coverage, timing and references independently of model output."""
    covered=Counter();seen=set();last=(-1,-1)
    for unit in units:
        if unit['unit_id'] in seen or unit_id(transcript_hash,unit['cue_spans'])!=unit['unit_id']:raise ValueError('단위 ID 오류/중복')
        seen.add(unit['unit_id']);starts=[];ends=[]
        for span in unit['cue_spans']:
            i,a,b=span['cue_index'],span['start_char'],span['end_char']
            if type(i) is not int or i not in indices or type(a) is not int or type(b) is not int or not 0<=a<b<=len(cues[i]['text']):
                raise ValueError('원문 범위 오류')
            if (i,a)<last:raise ValueError('원문 시간/범위 순서 오류')
            last=(i,b);starts.append(cues[i]['t']);ends.append(cues[i]['end'])
            covered.update((i,j) for j in range(a,b))
        if unit['start']!=min(starts) or unit['end']!=max(ends) or unit['time_precision']!='cue':raise ValueError('추정된 단어별 시각 오류')
        if not set(unit['topic_ids'])<=topics.keys():raise ValueError('주제 연결 누락')
    for i in indices:
        for j,ch in enumerate(cues[i]['text']):
            if not ch.isspace() and covered[i,j]!=1:raise ValueError('원문 문자 누락/중복')
    for topic in topics.values():
        if not set(topic['anchor']['unit_ids'])<=seen:raise ValueError('주제 근거 단위 누락')
    return sum(not ch.isspace() for i in indices for ch in cues[i]['text'])


def _uncovered(cues,duration):
    end=0.;gaps=[]
    for cue in cues:
        if cue['t']>end:gaps.append([end,cue['t']])
        end=max(end,cue['end'])
    if end<duration:gaps.append([end,duration])
    return gaps


def _usage(response):
    try:env=json.loads(response['stdout'])
    except (ValueError,TypeError):return dict(usage=None,reported_cost_usd=None)
    return dict(usage=env.get('usage'),reported_cost_usd=env.get('total_cost_usd'),model_usage=env.get('modelUsage')) if isinstance(env,dict) else dict(usage=None,reported_cost_usd=None)


def _fallback(batch,transcript_hash):
    result=[]
    for f in batch['active_fragments']:
        spans=[{k:f[k] for k in ('cue_index','start_char','end_char')}]
        result.append(dict(unit_id=unit_id(transcript_hash,spans),cue_spans=spans,start=f['start'],end=f['end'],time_precision='cue',
                           classification='uncertain',functions=['other'],visual_need='uncertain',topic_ids=[],
                           reason='분류 응답 실패/무결성 오류로 판단 보류. 정보가 없는 구간으로 확정하지 않음.'))
    return result


def segment_speech(video,srt,out,*,start=0.,end=None,pipeline=ROOT/'config/pipeline.toml',vlm=ROOT/'config/vlm.toml',profile=None,client=None,prepare_only=False):
    import tomllib
    video=Path(video).resolve();srt=Path(srt).resolve();root=Path(out).resolve()
    if root==srt.parent or root in srt.parents or root==video.parent or root in video.parents:
        raise ValueError('출력은 입력 파일 폴더와 분리된 폴더여야 합니다')
    cfg,_=load_models(pipeline,vlm);options={**DEFAULTS,**cfg.get('speech',{})}
    for key in ('active_max_characters','context_max_characters','context_cues_each_side','context_seconds_each_side','max_attempts'):
        if type(options[key]) is not int or options[key]<1:raise ValueError('speech 설정은 양의 정수 필요: '+key)
    if options['active_max_characters']>options['context_max_characters'] or options['context_max_characters']>6000 or options['max_attempts']>2:
        raise ValueError('전사 문맥/재시도 상한 초과')
    if options['context_cues_each_side']>2 or options['context_seconds_each_side']>30:raise ValueError('전사 이웃 문맥 상한 초과')
    profiles=tomllib.loads(Path(vlm).read_text())['profiles'];spec=resolve_profile(profile or options['profile'],profiles)
    if spec.backend not in ('claude','agy'):raise ValueError('문자 분류는 claude/agy 프로필만 지원합니다')
    duration=probe(video);end=duration if end is None else end
    if any(type(x) not in (int,float) or not math.isfinite(x) for x in (start,end)) or not 0<=start<end<=duration:
        raise ValueError('처리 시각 범위 오류')
    raw=srt.read_bytes();transcript_hash=file_hash(srt);cues=read_srt(srt)
    if any(c['end']>duration for c in cues):raise ValueError('자막이 영상 길이를 벗어남')
    indices=[i for i,c in enumerate(cues) if c['t']<end and (c['end']>start or c['t']==c['end']>=start)]
    video_hash=file_hash(video);video_id=video.stem+'-'+video_hash[:8]
    template=(Path(__file__).parent/'prompts/speech.txt').read_text()
    config_hash=digest(dict(options=options,model=spec.as_dict(),policy=POLICY))
    code_hash=file_hash(Path(__file__));schema_hash=file_hash(ROOT/'schemas/relevance-plan-v1.schema.json')
    with output_lock(root):
        marker=root/'speech_stage.json'
        if marker.exists():
            old=json.loads(marker.read_text())
            if old.get('implementation')!=VERSION or old.get('video_id')!=video_id:raise ValueError('다른 입력/단계의 출력 폴더입니다')
        elif any(p.name!='.writer.lock' for p in root.iterdir()):raise ValueError('비어 있지 않은 출력 폴더입니다')
        write_json(marker,dict(implementation=VERSION,video_id=video_id,status='running'))
        checks=dict(stage='speech_units',status='running',visual_selection_status='not_started',relevance_ready_for_review=False,relevance_review_passed=False,
                    ready_for_export=False,model_calls=0,cache_hits=0,errors=[])
        write_json(root/'speech_checks.json',checks)
        original=root/'raw/inputs'/f'{transcript_hash}.srt'
        if original.exists() and file_hash(original)!=transcript_hash:raise ValueError('보존 전사 원문 손상')
        if not original.exists():atomic_text(original,raw.decode('utf-8'))
        atomic_text(root/'speech.ko.supplied.srt',raw.decode('utf-8'))
        plan=dict(schema_version=1,policy_version='speech-visual-relevance-v1',dataset_kind='video_run',video_id=video_id,
                  source=dict(video_sha256=video_hash,transcript_path='speech.ko.supplied.srt',transcript_sha256=transcript_hash,duration=duration,text_basis=TEXT_BASIS),
                  producer=dict(kind='model',name=VERSION,requested_profile=spec.profile,actual_model=None,actual_model_verified=False,prompt_sha256=digest(template),config_sha256=config_hash),
                  policy=dict(POLICY),topics=[],speech_units=[],candidates=[],selections=[])
        if (root/'relevance_plan.json').exists():
            previous=json.loads((root/'relevance_plan.json').read_text());write_json(root/'raw/relevance'/f'{digest(previous)}.json',previous)
        write_json(root/'relevance_plan.json',plan)
        all_units=[];all_topics={};proofs=[];prompts=[];new_usage=[];failures=[];provenance={};client=client or CLIClient(vlm)
        limited_error='';prepared=[]
        try:
            for batch in batches(fragments(cues,indices,options['active_max_characters']),options):
                recent=[]
                for unit in reversed(all_units):
                    for ident in unit['topic_ids']:
                        if ident not in recent:recent.append(ident)
                    if len(recent)>=2:break
                available={ident:all_topics[ident] for ident in recent[:2]}
                payload={**batch,'available_topics':[available[k] for k in available]}
                prompt=template+'\n\n입력 자료:\n'+json.dumps(payload,ensure_ascii=False,separators=(',',':'));prompts.append(digest(prompt))
                descriptor=dict(stage=VERSION,video_sha256=video_hash,transcript_sha256=transcript_hash,prompt_sha256=digest(prompt),
                                config_sha256=config_hash,model=spec.as_dict(),code_sha256=code_hash,schema_sha256=schema_hash)
                if prepare_only:
                    rel=Path('prepared_requests')/(digest(descriptor)+'.json')
                    write_json(root/rel,dict(descriptor=descriptor,prompt=prompt,input=payload))
                    prepared.append(dict(path=str(rel),sha256=file_hash(root/rel)))
                    units=_fallback(batch,transcript_hash)
                    for unit in units:
                        unit['reason']='외부 분류 미실행. 원문 범위와 요청만 준비했으며 의미 판단은 보류.'
                        provenance[unit['unit_id']]=dict(kind='rule',call=None,attempts=[])
                    all_units.extend(units)
                    continue
                key=digest(descriptor);cache=root/'work/speech-cache'/f'{key}.json';result=None;proof=None;attempt_refs=[];error=''
                if cache.exists():
                    try:
                        ref=json.loads(cache.read_text());path=(root/ref['path']).resolve()
                        if not path.is_relative_to(root) or file_hash(path)!=ref['sha256']:raise ValueError('호출 근거 손상')
                        call=json.loads(path.read_text())
                        if call['descriptor']!=descriptor or call['response']['ok'] is not True:raise ValueError('호출 근거 불일치')
                        result=interpret(call['response']['text'],batch,cues,transcript_hash,video_hash,available)
                        proof=ref;checks['cache_hits']+=1
                    except (ValueError,OSError,KeyError,TypeError):result=None
                if result is None:
                    error=limited_error
                    for attempt in range(0 if limited_error else options['max_attempts']):
                        checks['model_calls']+=1
                        try:response=asdict(client.ask_text(spec,prompt))
                        except Exception as exc:response=dict(ok=False,text='',stdout='',stderr='',error=f'{type(exc).__name__}: {exc}',seconds=0,actual_model=None,identity_source='none')
                        call=dict(descriptor=descriptor,prompt=prompt,response=response)
                        rel=Path('raw/speech_calls')/(uuid.uuid4().hex+'.json');write_json(root/rel,call)
                        ref=dict(path=str(rel),sha256=file_hash(root/rel));attempt_refs.append(ref);new_usage.append(_usage(response))
                        try:
                            if response['ok'] is not True:raise ValueError(response['error'] or '분류 호출 실패')
                            result=interpret(response['text'],batch,cues,transcript_hash,video_hash,available)
                            proof=ref;write_json(cache,ref);break
                        except (ValueError,KeyError,TypeError) as exc:
                            error=str(exc)
                            if LIMIT.search(error):limited_error=error;break
                if result is None:
                    units=_fallback(batch,transcript_hash);topics={};failures.append(dict(active_fragment_ids=[f['fragment_id'] for f in batch['active_fragments']],error=error,attempts=attempt_refs))
                else:units,topics=result
                for unit in units:provenance[unit['unit_id']]=dict(kind='model' if result is not None else 'rule',call=proof,attempts=attempt_refs)
                if proof:proofs.append(proof)
                all_units.extend(units);all_topics.update(topics)
                write_json(root/'speech_checks.json',{**checks,'completed_batches':len(proofs)+len(failures)})
            count=validate_units(all_units,all_topics,cues,indices,transcript_hash)
            if srt.read_bytes()!=raw:raise ValueError('실행 중 입력 전사가 변경됐습니다')
            if file_hash(root/'speech.ko.supplied.srt')!=transcript_hash:raise ValueError('전사 복사 해시 불일치')
            identities=[]
            for proof in proofs:
                response=json.loads((root/proof['path']).read_text())['response'];actual=response.get('actual_model')
                identities.append(actual.get('reported_name',actual.get('model')) if isinstance(actual,dict) else None)
            known=bool(identities and all(identities) and len(set(identities))==1 and not failures)
            plan['producer'].update(actual_model=identities[0] if known else None,actual_model_verified=known,prompt_sha256=digest(prompts))
            if prepare_only:plan['producer']['kind']='rule'
            plan.update(topics=list(all_topics.values()),speech_units=all_units)
            write_json(root/'raw/relevance'/f'{digest(plan)}.json',plan);write_json(root/'relevance_plan.json',plan)
            write_json(root/'speech_unit_provenance.json',provenance)
            text=['# STT 의미 단위','', '화면 미확인 단계입니다. 분류는 모델 판단이며 영상 관련성/최종 검수 완료가 아닙니다.','']
            for unit in all_units:
                quote=' '.join(cues[s['cue_index']]['text'][s['start_char']:s['end_char']] for s in unit['cue_spans'])
                text.extend([f"## {unit['start']:.3f}–{unit['end']:.3f}초 · {unit['classification']} · 화면 필요성 {unit['visual_need']}",
                             '',f"원문: {json.dumps(quote,ensure_ascii=False)}",'',unit['reason'],'',f"ID: {unit['unit_id']}",''])
            atomic_text(root/'speech_units.md','\n'.join(text))
            status='prepared' if prepare_only else 'partial' if failures or not count else 'complete'
            checks.update(status=status,errors=failures,source_text_empty=not bool(count),
                          units=len(all_units),topics=len(all_topics),classifications=dict(Counter(u['classification'] for u in all_units)),
                          visual_need=dict(Counter(u['visual_need'] for u in all_units)),source_characters_preserved=True,covered_non_whitespace_characters=count,
                          full_transcript_processed=len(indices)==len(cues),
                          scope=dict(requested_start=start,requested_end=end,cue_indices=indices,unprocessed_cue_indices=[i for i in range(len(cues)) if i not in indices]),
                          source_gaps=_uncovered(cues,duration),
                          unit_decisions='model_with_rule_defer_on_failure',model_identity_verified=known,
                          speech_ready_for_review=status=='complete',new_request_usage=new_usage,source_transcript_sha256=transcript_hash,
                          plan_sha256=file_hash(root/'relevance_plan.json'),call_proofs=proofs,prepared_requests=prepared)
            write_json(root/'speech_checks.json',checks);write_json(marker,dict(implementation=VERSION,video_id=video_id,status=status))
            return checks
        except BaseException:
            write_json(root/'speech_checks.json',{**checks,'status':'failed','speech_ready_for_review':False})
            write_json(marker,dict(implementation=VERSION,video_id=video_id,status='failed'))
            raise
