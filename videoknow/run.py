"""Real video → independently extracted structured claims → existing assembler."""
from __future__ import annotations
from dataclasses import asdict
from datetime import datetime,timezone
import json
from pathlib import Path
import uuid
import tomllib
from concurrent.futures import ThreadPoolExecutor
from .config import ROOT,load_models
from .schema import BatchTask,BatchResult,Frame,timestamp
from .storage import atomic_text,write_json,digest,file_hash,output_lock
from .engine import BatchRunner
from .media import probe,candidates,prepare_frames
from .vlm import CLIClient,parse_json,LIMIT
from .assemble import read_srt,build

REGIONS={'header','tooltip','chart_axis','annotation','table_cell','other','unknown'}


def validate_response(body,frames):
    obj=parse_json(body)
    arr=obj.get('frames') if isinstance(obj,dict) else None
    if not isinstance(arr,list) or len(arr)!=len(frames):raise ValueError('응답 프레임 개수 불일치')
    for i,p in enumerate(arr,1):
        if not isinstance(p,dict) or type(p.get('i')) is not int or p['i']!=i:raise ValueError('응답 프레임 ID/순서 불일치')
        if not isinstance(p.get('claims'),list) or not isinstance(p.get('screen_text'),list) or any(not isinstance(v,str) for v in p['screen_text']):raise ValueError('주장/화면 글자 형식 오류')
        if p.get('entity') is not None and not isinstance(p['entity'],str):raise ValueError('프레임 대상 형식 오류')
        if type(p.get('partial')) is not bool:raise ValueError('partial 형식 오류')
        for c in p['claims']:
            if not isinstance(c,dict) or c.get('region') not in REGIONS or not isinstance(c.get('label'),str):raise ValueError('영역/항목 오류')
            if c.get('entity') is not None and not isinstance(c['entity'],str):raise ValueError('대상 오류')
            if c.get('raw_value') is not None and not isinstance(c['raw_value'],str):raise ValueError('값은 문자열/null이어야 함')
            if not isinstance(c.get('unit_kind'),str) or not c['unit_kind']:raise ValueError('단위 상태 누락')
            if c.get('origin')!='screen_observation':raise ValueError('주장 출처 오류')
            from .facts import numeric
            _,embedded_unit,_=numeric(c.get('raw_value'))
            if embedded_unit!='unknown' and embedded_unit!=c['unit_kind']:raise ValueError('값에 적힌 단위와 unit_kind 불일치')
            when=c.get('data_time')
            if when is not None:
                if when!='frame':
                    from datetime import date
                    date.fromisoformat(when)
                elif c['region']=='tooltip' and c['label'] in ('시가','고가','저가','종가','open','high','low','close'):raise ValueError('OHLC 툴팁 날짜를 frame으로 대체할 수 없음')
    return arr


def live_meta(root,video_id,state,fingerprint,video_hash):
    q=lambda x:json.dumps(x,ensure_ascii=False)
    atomic_text(root/'meta.toml','\n'.join(['schema_version = 1','implementation = "live-video-v1"',
        f'video_id = {q(video_id)}',f'status = {q(state)}',f'input_digest = {q(fingerprint)}',
        f'video_sha256 = {q(video_hash)}',f'updated_at = {q(datetime.now(timezone.utc).isoformat())}'])+'\n')


def run_video(video,srt,out,*,times=None,pipeline=ROOT/'config/pipeline.toml',vlm=ROOT/'config/vlm.toml',client=None):
    video=Path(video).resolve();srt=Path(srt).resolve();root=Path(out).resolve()
    cfg,models=load_models(pipeline,vlm);length=probe(video);video_hash=file_hash(video)
    speech=read_srt(srt)
    if not speech:raise ValueError('유효한 자막이 필요합니다(새 STT 생성은 아직 연결되지 않음)')
    if any(row['end']>length+1 for row in speech):raise ValueError('자막 시각이 영상 길이를 벗어남')
    template=(Path(__file__).parent/'prompts/detail.txt').read_text()
    video_id=video.stem+'-'+video_hash[:8]
    with output_lock(root):
        if (root/'meta.toml').exists():
            m=tomllib.loads((root/'meta.toml').read_text())
            if m.get('implementation')!='live-video-v1' or m.get('video_id')!=video_id:raise ValueError('다른 입력/실행기의 출력 폴더')
        elif any(p.name!='.writer.lock' for p in root.iterdir()):raise ValueError('비어 있지 않은 출력 폴더')
        media=root/'work/media'/digest(dict(video=video_hash,width=cfg['detail']['width'],quality=cfg['detail']['quality'],media_code=file_hash(Path(__file__).parent/'media.py')))
        plan_path=media/'candidate_times.json'
        if times is None:
            if plan_path.exists():selected=json.loads(plan_path.read_text())
            else:
                selected=candidates(video,length);write_json(plan_path,selected)
        else:selected=sorted({timestamp(t) for t in times})
        if not selected or any(t<0 or t>=length for t in selected):raise ValueError('선택 시각이 영상 범위 밖임')
        prepare_frames(video,media/'frames',selected,cfg['detail']['width'],cfg['detail']['quality'])
        fs=[Frame.from_dir(t,media/'frames') for t in selected]
        contexts={f.frame_id:' / '.join(r['text'] for r in speech if r['end']>=f.t-8 and r['t']<=f.t+8)[:600] for f in fs}
        fingerprint=digest(dict(video=video_hash,srt=file_hash(srt),times=selected,models={k:s.as_dict() for k,s in models.items()},prompt=digest(template)))
        live_meta(root,video_id,'running',fingerprint,video_hash)
        write_json(root/'checks.json',dict(stage='s7_detail',status='running',ready_for_review=False))
        write_json(root/'run_plan.json',dict(video=str(video),video_sha256=video_hash,duration=length,selection='explicit_times' if times is not None else 'phash_boundaries_transients_motion_safety',times=selected,video_type='fullscreen'))
        atomic_text(root/'speech.ko.supplied.srt',srt.read_text(encoding='utf-8-sig'))
        client=client or CLIClient(vlm);before_calls=client.calls;total_hits=total_executed=0;stats={}
        try:
            for role,spec in models.items():
                snapshots=[];limited=False;size=cfg['detail']['batch_size']
                def work_batch(offset):
                    runner=BatchRunner(root/"work/cache");batch_snapshots=[]
                    batch=tuple(fs[offset:offset+size]);context='\n'.join(f'{i}: {f.t:.1f}초 — 말: {contexts[f.frame_id]}' for i,f in enumerate(batch,1))
                    prompt=template.format(context=context,video_type='화면 전체형')
                    task=BatchTask(role,spec.as_dict(),batch,digest([f.sha256 for f in batch]),digest(prompt),digest(context),{k:cfg['detail'][k] for k in ('width','quality','batch_size')},stage='s7_detail',version='live-detail-v1')
                    def execute(task):
                        nonlocal limited
                        if limited:return BatchResult(False,error='usage_limit_role_stopped')
                        attempts=[]
                        for retry in range(2):
                            response=client.ask(spec,prompt,[f.path for f in batch]);call_id=uuid.uuid4().hex
                            archive=dict(call_id=call_id,role=role,requested_model=spec.as_dict(),task_key=task.key,
                                         prompt=prompt,response=asdict(response))
                            path=root/'raw/calls'/f'{call_id}.json';write_json(path,archive);attempts.append(str(path.relative_to(root)))
                            if LIMIT.search(response.error):limited=True;break
                            if not response.ok:continue
                            try:arr=validate_response(response.text,batch)
                            except (ValueError,TypeError) as e:
                                archive['validation_error']=str(e);write_json(path,archive);continue
                            records=[]
                            for f,obj in zip(batch,arr):
                                payload={**obj,'t':f.t,'ok':True}
                                records.append(dict(frame_id=f.frame_id,ok=True,payload=payload,
                                    original_line=json.dumps(payload,ensure_ascii=False),calls=attempts,
                                    actual_model=response.actual_model,identity_source=response.identity_source))
                            return BatchResult(True,records)
                        return BatchResult(False,records=[dict(calls=attempts)],error=response.error or archive.get('validation_error','invalid response'))
                    atomic_text(root/'raw/prompts'/f'{digest(prompt)}.txt',prompt)
                    def validate_cached(result,task):
                        validate_response(json.dumps({"frames":[r["payload"] for r in result.records]},ensure_ascii=False),task.frames)
                        refs=result.records[0].get('calls',[])
                        if not refs:raise ValueError('호출 원문 근거 누락')
                        for ref in refs:
                            path=(root/ref).resolve()
                            if not path.is_relative_to(root) or not path.is_file():raise ValueError('호출 원문 파일 누락')
                        call=json.loads((root/refs[-1]).read_text())
                        if call['task_key']!=task.key or call['role']!=task.role:raise ValueError('호출 원문 배치 불일치')
                        arr=validate_response(call['response']['text'],task.frames)
                        for obj,r in zip(arr,result.records):
                            if {k:v for k,v in obj.items() if k not in ('t','ok')}!={k:v for k,v in r['payload'].items() if k not in ('t','ok')}:raise ValueError('호출 원문과 캐시 내용 불일치')
                    result=runner.run(task,execute,validate=validate_cached)
                    for i,f in enumerate(batch):
                        import shutil
                        image=Path('frames')/f't{f.t:07.1f}-{f.sha256[:12]}.webp';(root/image).parent.mkdir(exist_ok=True)
                        if not (root/image).exists():shutil.copyfile(f.path,root/image)
                        if result.ok:
                            r=result.records[i];record=dict(frame_id=f.frame_id,ok=True,original_line=r['original_line'],payload=r['payload'])
                            bundle=Path('raw/records')/f'{digest(r["original_line"])}.jsonl';atomic_text(root/bundle,r['original_line']+'\n')
                            source=dict(path=str(bundle),sha256=file_hash(root/bundle))
                            actual=r['actual_model'];calls=r['calls'];identity_source=r['identity_source']
                        else:record=None;source=dict(path='run_plan.json',sha256=file_hash(root/'run_plan.json'));actual=None;calls=result.records[0].get('calls',[]) if result.records else [];identity_source='none'
                        batch_snapshots.append(dict(schema_version=1,frame_id=f.frame_id,t=f.t,frame_sha256=f.sha256,image=str(image),role=role,
                            requested_profile=spec.profile,declared_model=spec.as_dict(),actual_model=actual,
                            actual_model_verified=actual is not None,identity_source=identity_source,
                            provenance='live_cli',raw_response_available=bool(calls),prompt_available=True,context_at_extraction_verified=True,
                            source=source,source_line=1 if result.ok else None,calls=calls,attempt_id=runner.last_attempt_id,
                            cache_key=task.key,ok=result.ok,error=result.error,records=[record] if record else []))
                    return batch_snapshots,runner.hits,runner.executed
                workers=cfg['detail'].get('workers',3)
                if type(workers) is not int or not 1<=workers<=8:raise ValueError('workers는 1~8이어야 함')
                with ThreadPoolExecutor(workers) as pool:
                    for records,hits,executed in pool.map(work_batch,range(0,len(fs),size)):
                        snapshots.extend(records);total_hits+=hits;total_executed+=executed
                        atomic_text(root/f'raw/detail_{role}.jsonl',''.join(json.dumps(s,ensure_ascii=False)+'\n' for s in snapshots))
                        print(f'{role}: {len(snapshots)}/{len(fs)} batch_ok={all(s["ok"] for s in records)}',flush=True)
                stats[role]=dict(expected=len(fs),success=sum(s['ok'] for s in snapshots),failed=sum(not s['ok'] for s in snapshots))
            status='partial' if any(s['failed'] for s in stats.values()) else 'complete'
            live_meta(root,video_id,status,fingerprint,video_hash)
            extraction=dict(stage='s7_detail',status=status,roles=stats,model_calls=client.calls-before_calls,cache_hits=total_hits,executed_batches=total_executed,ready_for_review=False)
            write_json(root/'extraction_checks.json',extraction)
        except BaseException:
            live_meta(root,video_id,'interrupted_or_failed',fingerprint,video_hash)
            write_json(root/'checks.json',dict(status='interrupted_or_failed',ready_for_review=False));raise
    assembled=build(root,pipeline)
    return dict(extraction=extraction,assembly=assembled)
