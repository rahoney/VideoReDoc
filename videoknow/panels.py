"""Conservative geometric completion of an already selected dark information card."""
from pathlib import Path
from .storage import digest


def dark_panels(path):
    import cv2
    image=cv2.imread(str(path),cv2.IMREAD_GRAYSCALE)
    if image is None:raise ValueError('카드 경계 이미지 읽기 실패')
    image=cv2.resize(image,(384,216));h,w=image.shape
    raw=(image<70).astype('uint8')*255
    mask=cv2.morphologyEx(raw,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,(5,5)))
    _,_,raw_stats,_=cv2.connectedComponentsWithStats(raw,8)
    _,_,closed_stats,_=cv2.connectedComponentsWithStats(mask,8)
    import numpy as np
    stats=np.concatenate((raw_stats[:1],raw_stats[1:],closed_stats[1:]))
    result=[]
    for x,y,rw,rh,area in stats[1:]:
        if .15*w<=rw<=.85*w and .10*h<=rh<=.8*h and .02*w*h<=rw*rh<=.6*w*h and area/(rw*rh)>=.8 and y<.65*h:
            x0=max(0,x/w-.01);y0=max(0,y/h-.01);x1=min(1,(x+rw)/w+.01);y1=min(1,(y+rh)/h+.01)
            result.append([float(x0),float(y0),float(x1-x0),float(y1-y0)])
    return result


def panel_overrides(root,plan,empty_document):
    by_id={c['candidate_id']:c for c in plan['candidates']};changes=[];cache={}
    from .relevance import apply_region_overrides
    def append_checked(change):
        candidate=dict(schema_version=1,base_selections_sha256=digest(plan['selections']),reviewer='roi-completion-v1',reviewer_kind='rule',changes=changes+[change])
        try:apply_region_overrides(plan['selections'],candidate,plan['policy'])
        except ValueError:return False
        changes.append(change);return True
    for s in plan['selections']:
        if s['decision']!='include':continue
        ident=s['candidate_id']
        x,y,w,h=s['roi'];area=w*h;cx=x+w/2;cy=y+h/2
        if w>=.6 and .9<=y+h<1:
            if append_checked(dict(selection_id=s['selection_id'],roi=[x,y,w,1-y],reason='material-footer-v1: 화면 하단 가까이 있는 넓은 자료의 조건·기간·통계 주석이 잘리지 않도록 아래 경계까지 포함. targets 유지.')):continue
        if w>=.85 and area>=.65 and .92<=x+w<1:
            if append_checked(dict(selection_id=s['selection_id'],roi=[x,y,1-x,h],reason='wide-slide-edge-v1: 넓은 슬라이드의 오른쪽 끝 제목/조건 문구 잘림을 피하도록 화면 경계까지 포함. targets 유지.')):continue
        if ident not in cache:cache[ident]=dark_panels(Path(root)/by_id[ident]['image'])
        for p in cache[ident]:
            px,py,pw,ph=p
            overlap=max(0,min(x+w,px+pw)-max(x,px))*max(0,min(y+h,py+ph)-max(y,py))
            if area<pw*ph*.95 and pw*ph<=area*6 and overlap/area>=.65 and px<=cx<=px+pw and py<=cy<=py+ph:
                left=min(x,px);top=min(y,py);right=max(x+w,px+pw);bottom=max(y+h,py+ph)
                change=dict(selection_id=s['selection_id'],roi=[left,top,min(1,right)-left,min(1,bottom)-top],
                            reason='dark-panel-snap-v1: 선택한 카드와 크게 겹치는 연속 사각형의 전체 테두리까지 확장. targets와 발화 연결은 유지.')
                if not append_checked(change):continue
                break
    if not changes:return empty_document
    return dict(schema_version=1,base_selections_sha256=digest(plan['selections']),reviewer='roi-completion-v1',reviewer_kind='rule',changes=changes)
