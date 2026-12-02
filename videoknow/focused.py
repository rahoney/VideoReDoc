"""Speech → visual-region selection → independent cropped observations. No implicit final approval."""
from __future__ import annotations
from dataclasses import asdict
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
import re
import hashlib
import io
from pathlib import Path
import shutil
import tomllib
import uuid

from .config import ROOT,load_models,resolve_profile
from .media import focused_candidates as candidates,prepare_frames,probe
from .schema import Frame,timestamp
from .speech import validate_units
from .assemble import read_srt
from .storage import atomic_text,atomic_bytes,digest,file_hash,write_json,output_lock
from .vlm import CLIClient,LIMIT,execution_settings
from .relevance import selection_batches,parse_selections,pending_selection,parse_details,detail_batches,detail_input,apply_region_overrides

VERSION='focused-video-v1'


def checked_file(root,rel,sha=None):
    path=(root/rel).resolve()
    if not path.is_relative_to(root) or not path.is_file():raise ValueError('근거 파일 경로/존재 오류: '+str(rel))
    if sha is not None and file_hash(path)!=sha:raise ValueError('근거 파일 해시 오류: '+str(rel))
    return path


def read_call(root,ref):
    call=json.loads(checked_file(root,ref['path'],ref['sha256']).read_text())
    for item in call['descriptor']['images']:checked_file(root,item['path'],item['sha256'])
    if digest(call['prompt'])!=call['descriptor']['prompt_sha256']:raise ValueError('호출 프롬프트 해시 오류')
    return call


def selector_producer(root,judgements,selector,options,policy):
    identities=[];prompts=[]
    for judgement in judgements:
        ref=judgement['call']
        if ref:
            call=read_call(root,ref);actual=call['response'].get('actual_model')
            identities.append(actual.get('reported_name',actual.get('model')) if isinstance(actual,dict) else None)
            prompts.append(call['descriptor']['prompt_sha256'])
        else:
            identities.append(None);prompts.append(digest(judgement['batch']['input']))
    known=bool(identities and all(identities) and len(set(identities))==1)
    return dict(kind='rule' if all(j['error']=='prepared' for j in judgements) else 'model',name='focused-selector-v1',requested_profile=selector.profile,
                actual_model=identities[0] if known else None,actual_model_verified=known,prompt_sha256=digest(prompts),
                config_sha256=digest(dict(options=options,model=selector.as_dict(),policy=policy)))


def validate_speech_evidence(root,plan,checks,cues):
    from .speech import interpret
    from .vlm import parse_json
    expected={u['unit_id']:u for u in plan['speech_units']};covered=set()
    for ref in checks.get('call_proofs',[]):
        call=json.loads(checked_file(root,ref['path'],ref['sha256']).read_text());descriptor=call['descriptor']
        if descriptor['transcript_sha256']!=plan['source']['transcript_sha256'] or descriptor['video_sha256']!=plan['source']['video_sha256'] or digest(call['prompt'])!=descriptor['prompt_sha256'] or call['response']['ok'] is not True:
            raise ValueError('STT 분류 호출과 입력 근거 불일치')
        payload=parse_json(call['prompt'].split('\n\n입력 자료:\n',1)[1])
        for fragment in payload['active_fragments']:
            cue=cues[fragment['cue_index']]
            if cue['text'][fragment['start_char']:fragment['end_char']]!=fragment['text']:raise ValueError('STT 요청의 원문 조각 불일치')
        units,_=interpret(call['response']['text'],payload,cues,plan['source']['transcript_sha256'],plan['source']['video_sha256'],{t['topic_id']:t for t in payload['available_topics']})
        for unit in units:
            if expected.get(unit['unit_id'])!=unit:raise ValueError('STT 원문 응답과 의미 단위 불일치')
            covered.add(unit['unit_id'])
    for ident in set(expected)-covered:
        unit=expected[ident]
        if checks['status']=='complete' or unit['classification']!='uncertain' or unit['visual_need']!='uncertain' or unit['topic_ids']:
            raise ValueError('호출 근거 없는 STT 분류 결과')


class Calls:
    def __init__(self,root,client):
        self.root=root;self.client=client;self.new=Counter();self.hits=Counter();self.usage=[];self.limited=set();self.recovered=Counter()

    def run(self,stage,role,spec,prompt,images,binding,parser,prepare=False):
        descriptor=dict(stage=stage,role=role,model=spec.as_dict(),prompt_sha256=digest(prompt),binding=binding,
            images=[dict(path=str(Path(p).relative_to(self.root)),sha256=file_hash(p)) for p in images],
            code_sha256={n:file_hash(Path(__file__).parent/n) for n in ('focused.py','relevance.py')},
            execution=execution_settings(spec,getattr(self.client,'lean',False)))
        def request_signature(value):
            # Raw model I/O is reusable after local decoder/wrapper changes. Always reparse it.
            result={k:v for k,v in value.items() if k!='code_sha256'}
            result['images']=[dict(sha256=i['sha256']) for i in value['images']]
            return result
        key=digest(request_signature(descriptor));cache=self.root/'work/focused-cache'/f'{key}.json';error='';attempts=[]
        if prepare:
            rel=Path('prepared_requests')/(key+'.json');write_json(self.root/rel,dict(descriptor=descriptor,prompt=prompt))
            return None,None,'prepared',[dict(path=str(rel),sha256=file_hash(self.root/rel))]
        indexes=[(cache,False)]+[(p,False) for p in (self.root/'work/focused-cache').glob('*.json') if p!=cache]
        indexes += [(p,True) for p in sorted((self.root/'raw/focused_calls').glob('*.json'),key=lambda p:p.stat().st_mtime_ns,reverse=True)]
        for index,is_raw in indexes:
            try:
                ref=dict(path=str(index.relative_to(self.root)),sha256=file_hash(index)) if is_raw else json.loads(index.read_text())
                raw=checked_file(self.root,ref['path'],ref['sha256']);call=json.loads(raw.read_text())
                if request_signature(call['descriptor'])!=request_signature(descriptor) or call['response']['ok'] is not True:continue
                call=read_call(self.root,ref)
                result=parser(call['response']['text']);self.hits[stage+':'+role]+=1
                if is_raw:self.recovered[stage+':'+role]+=1
                write_json(cache,ref)
                return result,ref,'',[]
            except (ValueError,TypeError,KeyError,OSError):pass
        for _ in range(0 if spec.profile in self.limited else 2):
            self.new[stage+':'+role]+=1
            try:response=asdict(self.client.ask(spec,prompt,images))
            except Exception as exc:response=dict(ok=False,text='',stdout='',stderr='',error=f'{type(exc).__name__}: {exc}',seconds=0,actual_model=None,identity_source='none')
            rel=Path('raw/focused_calls')/(uuid.uuid4().hex+'.json')
            write_json(self.root/rel,dict(descriptor=descriptor,prompt=prompt,response=response))
            ref=dict(path=str(rel),sha256=file_hash(self.root/rel));attempts.append(ref)
            try:
                env=json.loads(response['stdout']);self.usage.append(dict(stage=stage,role=role,usage=env.get('usage'),model_usage=env.get('modelUsage'),reported_cost_usd=env.get('total_cost_usd')))
            except (ValueError,TypeError,AttributeError):self.usage.append(dict(stage=stage,role=role,usage=None,reported_cost_usd=None))
            try:
                if response['ok'] is not True:raise ValueError(response.get('error') or '호출 실패')
                result=parser(response['text']);write_json(cache,ref);return result,ref,'',attempts
            except (ValueError,TypeError,KeyError) as exc:
                error=str(exc)
                if LIMIT.search(error):self.limited.add(spec.profile);break
        return None,None,error or '사용량 한도로 남은 호출 생략',attempts


def store_image(root,folder,prefix,image,format,**options):
    buf=io.BytesIO();image.save(buf,format,**options);body=buf.getvalue();sha=hashlib.sha256(body).hexdigest()
    rel=Path(folder)/(prefix+'-'+sha[:12]+('.png' if format=='PNG' else '.webp'))
    if (root/rel).exists():
        if file_hash(root/rel)!=sha:raise ValueError('내용 해시 이미지의 손상/이름 충돌')
    else:atomic_bytes(root/rel,body)
    return dict(path=str(rel),sha256=sha)


def crop_image(root,candidate,selection,max_width=1280):
    from PIL import Image
    source=checked_file(root,candidate['image'],candidate['frame_sha256'])
    with Image.open(source) as image:
        w,h=image.size;x,y,rw,rh=selection['roi']
        box=[math.floor(x*w),math.floor(y*h),min(w,math.ceil((x+rw)*w)),min(h,math.ceil((y+rh)*h))]
        if box[2]<=box[0] or box[3]<=box[1]:raise ValueError('픽셀 ROI가 비어 있음')
        crop=image.crop(tuple(box)).convert('RGB')
        if crop.width>max_width:crop=crop.resize((max_width,max(1,round(crop.height*max_width/crop.width))),Image.Resampling.LANCZOS)
        stored=store_image(root,'crops',selection['selection_id'],crop,'PNG')
    return dict(**stored,pixel_box=box,source_size=[w,h],max_width=max_width,output_size=list(crop.size),
                source_image=candidate['image'],source_sha256=candidate['frame_sha256'])


def validate_crop(root,job,candidate):
    from PIL import Image
    crop=job['crop'];source=checked_file(root,candidate['image'],candidate['frame_sha256']);path=checked_file(root,crop['path'],crop['sha256'])
    if crop['source_image']!=candidate['image'] or crop['source_sha256']!=candidate['frame_sha256']:raise ValueError('crop 원본 연결 불일치')
    with Image.open(source) as image,Image.open(path) as actual:
        w,h=image.size;x,y,rw,rh=job['roi'];box=[math.floor(x*w),math.floor(y*h),min(w,math.ceil((x+rw)*w)),min(h,math.ceil((y+rh)*h))]
        expected=image.crop(tuple(box)).convert('RGB')
        limit=crop['max_width']
        if type(limit) is not int or limit<1:raise ValueError('crop 해상도 상한 오류')
        if expected.width>limit:expected=expected.resize((limit,max(1,round(expected.height*limit/expected.width))),Image.Resampling.LANCZOS)
        if [w,h]!=crop['source_size'] or box!=crop['pixel_box'] or crop['output_size']!=list(expected.size) or expected.size!=actual.size or expected.tobytes()!=actual.convert('RGB').tobytes():raise ValueError('crop 내용/좌표 대응 오류')


def _source(speech,video):
    speech=Path(speech).resolve()
    with output_lock(speech):
        checks=json.loads(checked_file(speech,'speech_checks.json').read_text())
        if checks['status'] not in ('complete','partial') or not checks.get('source_characters_preserved'):raise ValueError('STT 단계가 미완료/미실행 상태입니다')
        plan=json.loads(checked_file(speech,'relevance_plan.json',checks['plan_sha256']).read_text())
        if plan['dataset_kind']!='video_run' or plan['source']['video_sha256']!=file_hash(video):raise ValueError('실제 영상/STT 계획 대응 오류')
        raw=checked_file(speech,plan['source']['transcript_path'],plan['source']['transcript_sha256']).read_bytes()
        cues=read_srt(speech/plan['source']['transcript_path'])
        validate_units(plan['speech_units'],{t['topic_id']:t for t in plan['topics']},cues,checks['scope']['cue_indices'],plan['source']['transcript_sha256'])
        validate_speech_evidence(speech,plan,checks,cues)
        provenance_path=checked_file(speech,'speech_unit_provenance.json');provenance=json.loads(provenance_path.read_text())
        refs=list(checks.get('call_proofs',[]))
        for value in provenance.values():refs.extend(value.get('attempts',[]))
        for error in checks.get('errors',[]):refs.extend(error.get('attempts',[]))
        artifacts={ref['path']:checked_file(speech,ref['path'],ref['sha256']).read_bytes() for ref in refs}
        artifacts['speech_unit_provenance.json']=provenance_path.read_bytes()
        return plan,checks,raw,cues,artifacts


def run_focused(video,speech,out,*,times=None,pipeline=ROOT/'config/pipeline.toml',vlm=ROOT/'config/vlm.toml',client=None,prepare_only=False,select_only=False,selection_overrides=None):
    from .focused_build import assemble_focused
    video=Path(video).resolve();root=Path(out).resolve();speech=Path(speech).resolve()
    if root==speech or root in speech.parents or speech in root.parents:raise ValueError('출력은 STT 단계 폴더와 분리해야 합니다')
    seed,speech_checks,raw,cues,speech_artifacts=_source(speech,video);duration=probe(video)
    if duration!=seed['source']['duration']:raise ValueError('영상 길이 불일치')
    cfg,models=load_models(pipeline,vlm);opt={**dict(selector='claude_sonnet:medium',overview_batch_size=4,source_width=1920,overview_width=960),**cfg.get('relevance',{})}
    for key in ('overview_batch_size','source_width','overview_width'):
        if type(opt[key]) is not int or opt[key]<1:raise ValueError('relevance 설정 오류: '+key)
    if opt['overview_width']>opt['source_width'] or opt['overview_batch_size']>8:raise ValueError('선별 이미지/배치 상한 오류')
    selector=resolve_profile(opt['selector'],tomllib.loads(Path(vlm).read_text())['profiles'])
    start=speech_checks['scope']['requested_start'];end=speech_checks['scope']['requested_end']
    if not 0<=start<end<=duration:raise ValueError('STT 처리 범위 오류')
    with output_lock(root):
        meta=root/'meta.toml'
        if meta.exists():
            old=tomllib.loads(meta.read_text())
            if old.get('implementation')!=VERSION or old.get('video_id')!=seed['video_id']:raise ValueError('다른 입력/실행기의 폴더입니다')
        elif any(p.name!='.writer.lock' for p in root.iterdir()):raise ValueError('비어 있지 않은 출력 폴더입니다')
        def state(status):
            atomic_text(meta,'\n'.join(['schema_version = 1',f'implementation = "{VERSION}"',f'video_id = {json.dumps(seed["video_id"],ensure_ascii=False)}',f'status = "{status}"',f'input_digest = "{digest(seed)}"'])+'\n')
            write_json(root/'checks.json',dict(status=status,ready_for_review=False,ready_for_export=False,final_review_passed=False))
            write_json(root/'final_review.json',dict(final_review_passed=False,ready_for_export=False,original_deletion_authorized=False))
        state('running')
        try:
            atomic_text(root/'speech.ko.supplied.srt',raw.decode('utf-8'))
            for rel,body in speech_artifacts.items():atomic_text(root/rel,body.decode('utf-8'))
            write_json(root/'raw/speech_source_plan.json',seed);write_json(root/'raw/speech_source_checks.json',speech_checks)
            plan=json.loads(json.dumps(seed));plan['source']['transcript_path']='speech.ko.supplied.srt'
            scope=dict(start=start,end=end,explicit_times=times is not None)
            media=root/'work/media'/digest(dict(video=seed['source']['video_sha256'],scope=scope,width=opt['source_width'],media_code=file_hash(Path(__file__).parent/'media.py'),candidate_schema=2))
            if times is None:
                cache=media/'candidate_times.json'
                if cache.exists():independent=json.loads(cache.read_text())
                else:
                    independent=candidates(video,duration,start=start,end=end);write_json(cache,independent)
                    if getattr(independent,'audit',None):write_json(media/'candidate_grouping.json',independent.audit)
                grouping=json.loads((media/'candidate_grouping.json').read_text()) if (media/'candidate_grouping.json').exists() else {}
                safety_times=set(grouping.get('safety_times',[]))
                selected=list(independent)
                for unit in seed['speech_units']:
                    if unit['classification']=='informational' and unit['visual_need']!='unlikely' and unit['end']>start and unit['start']<end and not any(max(start,unit['start'])<=t<=min(end,unit['end']) for t in selected):
                        selected.append(round((max(start,unit['start'])+min(end,unit['end']))/2,1))
                selected=sorted(set(t for t in selected if start<=t<end))
            else:selected=sorted({timestamp(t) for t in times})
            if not selected or any(not start<=t<end for t in selected):raise ValueError('화면 후보가 STT 처리 범위를 벗어남/없음')
            prepare_frames(video,media/'frames',selected,opt['source_width'],cfg['detail']['quality'])
            plan['candidates']=[];plan['selections']=[];topics={t['topic_id']:t for t in plan['topics']}
            from PIL import Image
            overviews={}
            for t in selected:
                frame=Frame.from_dir(t,media/'frames');rel=Path('frames')/(frame.frame_id+'.webp');(root/rel).parent.mkdir(exist_ok=True);shutil.copyfile(frame.path,root/rel)
                signals=[]
                if times is not None:signals=['lookaround']
                elif t in independent:signals=['periodic_safety' if t in safety_times else 'lookaround' if t in (min(independent),max(independent)) else 'visual_change']
                if any(u['classification']=='informational' and u['visual_need']!='unlikely' and u['start']<=t<=u['end'] for u in seed['speech_units']):signals.append('speech_hint')
                ident='vc-'+digest(dict(video_sha256=seed['source']['video_sha256'],frame_id=frame.frame_id,t=t))[:20]
                with Image.open(root/rel) as image:
                    image.thumbnail((opt['overview_width'],opt['overview_width']*2));overviews[ident]=store_image(root,'overviews',ident,image,'WEBP',quality=85)
                plan['candidates'].append(dict(candidate_id=ident,frame_id=frame.frame_id,frame_sha256=frame.sha256,image=str(rel),t=t,signals=signals,observation_state='unreadable'))
            write_json(root/'raw/selection_seed.json',plan)
            grouping_path=media/'candidate_grouping.json'
            if grouping_path.exists():write_json(root/'candidate_grouping.json',json.loads(grouping_path.read_text()))
            write_json(root/'focused_run.json',dict(scope=scope,video_sha256=seed['source']['video_sha256'],speech_plan_sha256=digest(seed),configuration=opt,detail_width=cfg['detail']['width'],overviews=overviews,source_speech_status=speech_checks['status'],candidate_algorithm=grouping.get('algorithm','automatic') if times is None else 'explicit'))
            client=client or CLIClient(vlm,experimental_lean=True);calls=Calls(root,client);judgements=[];selection_template=(Path(__file__).parent/'prompts/select.txt').read_text()
            workers=cfg['detail'].get('workers',1)
            if type(workers) is not int or not 1<=workers<=8:raise ValueError('작업자 수는1~8 필요')
            def select_batch(batch,strict=False):
                prompt=selection_template+'\n입력:\n'+json.dumps(batch['input'],ensure_ascii=False,separators=(',',':'))
                if strict:
                    guidance='단일 프레임 재검증입니다. allowed_unit_ids 안의 실제 정보성 발화만 연결하세요. 서로 다른 topic_id의 발화를 한 직접 연결에 섞지 마세요. 여러 주제의 요약 카드에는 relation=topic_supplement를 사용할 수 있습니다. 새 화면 제목을 선언할 때는 반드시 topic_id=null, visual_topic_title=실제화면제목, speech_unit_ids=[]의 조합으로 쓰세요. 기존 topic_id를 쓸 때는 반드시 visual_topic_title=null입니다. 두 형식을 섞지 마세요.'
                    prompt=selection_template+'\n'+guidance+'\n입력:\n'+json.dumps(batch['input'],ensure_ascii=False,separators=(',',':'))
                images=[root/overviews[item['candidate']['candidate_id']]['path'] for item in batch['items']]
                return batch,calls.run('selection','selector',selector,prompt,images,dict(seed_sha256=digest(seed),policy_sha256=digest(plan['policy'])),lambda body:parse_selections(body,batch,plan,allow_partial=not strict),prepare_only)
            batches=list(selection_batches(plan['candidates'],plan,cues,opt['overview_batch_size']))
            with ThreadPoolExecutor(max_workers=workers) as pool:selected_batches=list(pool.map(select_batch,batches))
            repair_work=[]
            for n,(batch,(result,ref,error,attempts)) in enumerate(selected_batches):
                if result:
                    for ident in result.get('errors',{}):
                        candidate=next(i['candidate'] for i in batch['items'] if i['candidate']['candidate_id']==ident)
                        repair_work.append((n,ident,next(selection_batches([candidate],plan,cues,1))))
            with ThreadPoolExecutor(max_workers=workers) as pool:repaired=list(pool.map(lambda work:select_batch(work[2],strict=True),repair_work))
            superseded={}
            for (n,ident,_),repair in zip(repair_work,repaired):
                superseded.setdefault(n,[]).append(ident);selected_batches.append(repair)
            unresolved_selection=[]
            for n,(batch,(result,ref,error,attempts)) in enumerate(selected_batches):
                replaced=superseded.get(n,[])
                judgements.append(dict(batch=batch,call=ref,error=error,attempts=attempts,superseded_candidate_ids=replaced))
                if result is None:
                    plan['selections'].extend(pending_selection(item,plan['policy'],'전송 예정 요청만 준비' if prepare_only else '선별 실패: '+error) for item in batch['items'])
                else:
                    plan['selections'].extend(s for s in result['selections'] if s['candidate_id'] not in replaced);topics.update({t['topic_id']:t for t in result['topics']})
                    unresolved_selection.extend(ident for ident in result.get('errors',{}) if ident not in replaced)
                    for candidate in plan['candidates']:
                        if candidate['candidate_id'] in result['states']:candidate['observation_state']=result['states'][candidate['candidate_id']]
            plan['topics']=list(topics.values());plan['producer']=selector_producer(root,judgements,selector,opt,plan['policy'])
            override_path=Path(selection_overrides) if selection_overrides is not None else root/'selection_overrides.json'
            if override_path.exists():overrides=json.loads(override_path.read_text())
            elif selection_overrides is not None:raise ValueError('영역 보정 파일이 없습니다')
            else:overrides=dict(schema_version=1,base_selections_sha256=digest(plan['selections']),reviewer='영역 보정 없음',reviewer_kind='agent',changes=[])
            if selection_overrides is None and (not overrides['changes'] or overrides['reviewer_kind']=='rule' and overrides['reviewer'] in ('dark-panel-snap-v1','roi-completion-v1')):
                overrides=dict(schema_version=1,base_selections_sha256=digest(plan['selections']),reviewer='영역 보정 없음',reviewer_kind='agent',changes=[])
                from .panels import panel_overrides
                overrides=panel_overrides(root,plan,overrides)
            plan['selections']=apply_region_overrides(plan['selections'],overrides,plan['policy'])
            if overrides['changes']:
                plan['producer'].update(kind=overrides['reviewer_kind'],name='focused-selector-reviewed-v1',actual_model=None,actual_model_verified=False)
            write_json(root/'selection_overrides.json',overrides);write_json(root/'raw/region_overrides'/f'{digest(overrides)}.json',overrides)
            write_json(root/'relevance_plan.json',plan);write_json(root/'selection_judgements.json',judgements)
            write_json(root/'raw/relevance'/f'{digest(plan)}.json',plan)
            by_candidate={c['candidate_id']:c for c in plan['candidates']};jobs=[]
            for selection in plan['selections']:
                if selection['decision']=='include':
                    candidate=by_candidate[selection['candidate_id']]
                    jobs.append({**selection,'t':candidate['t'],'crop':crop_image(root,candidate,selection,cfg['detail']['width'])})
            write_json(root/'focused_jobs.json',jobs)
            detail_template=(Path(__file__).parent/'prompts/focused_detail.txt').read_text();records=[]
            detail_work=[(role,spec,batch) for role,spec in models.items() for batch in detail_batches(jobs,plan,cues,cfg['detail']['batch_size'])]
            def read_batch(work):
                role,spec,batch=work;request=detail_input(batch,plan,cues)
                prompt=detail_template+'\n입력:\n'+json.dumps(request,ensure_ascii=False,separators=(',',':'))
                return role,batch,calls.run('detail',role,spec,prompt,[root/j['crop']['path'] for j in batch],
                        dict(selection_ids=[j['selection_id'] for j in batch],plan_sha256=digest(plan)),lambda body:parse_details(body,batch),prepare_only or select_only)
            with ThreadPoolExecutor(max_workers=workers) as pool:detail_results=list(pool.map(read_batch,detail_work))
            for role,batch,(result,ref,error,attempts) in detail_results:
                for i,job in enumerate(batch):records.append(dict(selection_id=job['selection_id'],role=role,ok=result is not None,call=ref,error=error,attempts=attempts,region_index=i,
                                                                  payload=result[i] if result is not None else None))
            write_json(root/'focused_records.json',records)
            selection_ready=all(j['call'] is not None for j in judgements) and not unresolved_selection
            extraction=dict(status='prepared' if prepare_only or (select_only and selection_ready) else 'partial' if speech_checks['status']!='complete' or any(not r['ok'] for r in records) or not selection_ready else 'complete',
                model_calls=sum(calls.new.values()),new_calls_by_stage=dict(calls.new),cache_hits=sum(calls.hits.values()),cache_by_stage=dict(calls.hits),recovered_raw_responses=dict(calls.recovered),usage=calls.usage,
                candidates=len(plan['candidates']),decisions=dict(Counter(s['decision'] for s in plan['selections'])),selected_regions=len(jobs),
                expected_detail_results=len(jobs)*len(models),successful_detail_results=sum(r['ok'] for r in records),selection_validation_errors=unresolved_selection,visual_selection_status='prepared' if prepare_only else 'complete' if selection_ready else 'partial',detail_status='prepared' if prepare_only or select_only else 'executed')
            write_json(root/'raw/focused_runs'/f'{digest(extraction)}.json',extraction)
            write_json(root/'focused_extraction_checks.json',extraction);state('prepared' if prepare_only else extraction['status'])
            result=assemble_focused(root,pipeline)
            return {**result,'model_calls':extraction['model_calls'],'cache_hits':extraction['cache_hits']}
        except BaseException:
            state('interrupted_or_failed');raise


def finish_focused(folder,*,pipeline=ROOT/'config/pipeline.toml',vlm=ROOT/'config/vlm.toml',client=None):
    """Read the already proven selection; do not rescan/reselect on detail resume."""
    from .focused_build import assemble_focused
    root=Path(folder).resolve();cfg,models=load_models(pipeline,vlm)
    with output_lock(root):
        assemble_focused(root,pipeline)
        plan=json.loads((root/'relevance_plan.json').read_text());jobs=json.loads((root/'focused_jobs.json').read_text())
        cues=read_srt(root/'speech.ko.supplied.srt');previous=json.loads((root/'focused_extraction_checks.json').read_text())
        calls=Calls(root,client or CLIClient(vlm,experimental_lean=True));template=(Path(__file__).parent/'prompts/focused_detail.txt').read_text()
        work=[(role,spec,batch) for role,spec in models.items() for batch in detail_batches(jobs,plan,cues,cfg['detail']['batch_size'])]
        def read(work):
            role,spec,batch=work;prompt=template+'\n입력:\n'+json.dumps(detail_input(batch,plan,cues),ensure_ascii=False,separators=(',',':'))
            return role,batch,calls.run('detail',role,spec,prompt,[root/j['crop']['path'] for j in batch],
                                       dict(selection_ids=[j['selection_id'] for j in batch],plan_sha256=digest(plan)),lambda body:parse_details(body,batch))
        with ThreadPoolExecutor(max_workers=cfg['detail'].get('workers',1)) as pool:results=list(pool.map(read,work))
        records=[]
        for role,batch,(result,ref,error,attempts) in results:
            for i,job in enumerate(batch):records.append(dict(selection_id=job['selection_id'],role=role,ok=result is not None,call=ref,error=error,attempts=attempts,region_index=i,payload=result[i] if result is not None else None))
        old_records=json.loads((root/'focused_records.json').read_text())
        write_json(root/'raw/detail_history'/f'{digest([old_records,previous])}.json',dict(records=old_records,checks=previous))
        write_json(root/'focused_records.json',records)
        judgements=json.loads((root/'selection_judgements.json').read_text());speech=json.loads((root/'raw/speech_source_checks.json').read_text())
        complete=all(r['ok'] for r in records) and all(j['call'] is not None for j in judgements) and not previous.get('selection_validation_errors') and speech['status']=='complete'
        extraction={**previous,'status':'complete' if complete else 'partial','visual_selection_status':'complete' if all(j['call'] is not None for j in judgements) and not previous.get('selection_validation_errors') else 'partial','model_calls':sum(calls.new.values()),'new_calls_by_stage':dict(calls.new),
                    'cache_hits':sum(calls.hits.values()),'cache_by_stage':dict(calls.hits),'usage':calls.usage,'detail_status':'executed',
                    'successful_detail_results':sum(r['ok'] for r in records),'recovered_raw_responses':dict(calls.recovered)}
        write_json(root/'focused_extraction_checks.json',extraction);write_json(root/'raw/focused_runs'/f'{digest(extraction)}.json',extraction)
        atomic_text(root/'meta.toml',re.sub(r'^status = .*$', 'status = "'+extraction['status']+'"',(root/'meta.toml').read_text(),flags=re.M))
        result=assemble_focused(root,pipeline)
        return {**result,'model_calls':extraction['model_calls'],'cache_hits':extraction['cache_hits']}
