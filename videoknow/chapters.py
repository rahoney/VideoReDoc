from __future__ import annotations


def build_chapters(screens, stable_observations=2, window=30):
    chapters=[]
    for screen in sorted(screens,key=lambda s:s['t']):
        candidates=sorted(set(screen['entities']))
        subject=candidates[0] if len(candidates)==1 else None
        state='conflict' if len(candidates)>1 else 'provisional'
        if not chapters or chapters[-1]['identity']!=subject or state=='conflict':
            chapters.append(dict(chapter_id=f'ch{len(chapters)+1:04}',identity=subject,
                                 title=subject or f'구간{len(chapters)+1}',status=state,
                                 start=screen['t'],end=screen['t'],observations=[],candidates=candidates))
        ch=chapters[-1];ch['end']=screen['t'];ch['observations'].append(dict(t=screen['t'],frame_id=screen['frame_id']))
        recent=[o for o in ch['observations'] if screen['t']-o['t']<=window]
        if subject and len(recent)>=stable_observations:ch['status']='stable'
        screen['chapter_id']=ch['chapter_id']
    return chapters
