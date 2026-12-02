"""Conservative normalization. Unknown context is retained, never guessed into agreement."""
from __future__ import annotations
import re
import unicodedata
from decimal import Decimal
from collections import defaultdict
from .storage import digest

VERSION = 'facts-v8'
LABELS = {'시가':'open','고가':'high','저가':'low','종가':'close',
          '현재가':'current_price','등락률':'change_percent','거래량':'volume','거래대금':'turnover'}
VALUE = re.compile(r'^\s*([+\-▲▼]?)\s*(\d[\d,]*(?:\.\d+)?)(%|천원|억원|만원|원|주)?(?=\s|$|\()')
PAIR = re.compile(r'(시가|고가|저가|종가)\s*[:=]?\s*([+\-▲▼]?\s*\d[\d,]*(?:\.\d+)?(?:천원|원|%)?)')
DATE = re.compile(r'(\d{2,4})[./-](\d{2})[./-](\d{2})')


def text(s):
    return unicodedata.normalize('NFKC',str('' if s is None else s)).replace('−','-').replace('–','-').strip()


def identity(record):
    if 'entity' in record:
        return text(record['entity']) or None
    header=text(record.get('header'))
    if header:
        candidate=re.split(r'\s+[+\-▲▼]?\s*\d',header,maxsplit=1)[0]
        candidate=re.sub(r'\[(?:코스닥|거래소|일반)\]','',candidate).strip(' -')
        if candidate:return candidate
    return None  # Long window titles aren't trustworthy entity identifiers.


def date(s):
    m=DATE.search(text(s))
    if not m:return None
    y,mo,d=m.groups()
    return f'{"20"+y if len(y)==2 else y}-{mo}-{d}'


def numeric(raw):
    s=re.sub(r'(?<=\d)\s+(?=%|천원|억원|만원|원|주)', '', text(raw));m=VALUE.match(s)
    if not m:return None,'unknown',None
    sign,n,unit=m.groups()
    tail=s[m.end():].strip()
    if (tail and not tail.startswith('(')) or (',' in n and not re.fullmatch(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?', n)):
        return None,'unknown',sign or None
    n=format(Decimal(n.replace(',','')).normalize(),'f')
    return ('-' if sign in ('-','▼') else '')+n,unit or 'unknown',sign or None


def leaves(obj,path=''):
    if isinstance(obj,dict):
        for k,v in obj.items():
            if k not in ('t','i','ok'):yield from leaves(v,f'{path}.{k}'.strip('.'))
    elif isinstance(obj,list):
        for i,v in enumerate(obj):yield from leaves(v,f'{path}[{i}]')
    elif isinstance(obj,(str,int,float)) and not isinstance(obj,bool):yield path,str(obj)


def claims_from(snapshot):
    if not snapshot['ok']:return [],[]
    record=snapshot['records'][0]['payload'];entity=identity(record)
    # Only an explicit tooltip date is shared within this record's tooltip region.
    tooltip_dates={date(s) for s in record.get('screen_text',[]) if '툴팁' in str(s) and date(s)}
    for n in record.get('numbers') or []:
        if isinstance(n,dict) and '툴팁' in str(n.get('label')) and any(k in str(n.get('label')) for k in ('일자','날짜')):
            if date(n.get('value')):tooltip_dates.add(date(n['value']))
    tooltip_date=next(iter(tooltip_dates)) if len(tooltip_dates)==1 else None
    evidence=[dict(source_path=p,raw_text=s,origin='ai_explanation' if p.startswith('description') else 'screen_observation')
              for p,s in leaves(record)]
    claims=[]
    def add(path,label,raw,region='unknown',data_time=None,unit=None,origin='screen_observation',subject=...):
        value,parsed_unit,sign=numeric(raw)
        key=next((v for k,v in LABELS.items() if text(label)==k),text(label) or None)
        base=dict(frame_id=snapshot['frame_id'],frame_sha256=snapshot['frame_sha256'],t=snapshot['t'],
                  role=snapshot['role'],model_profile=snapshot['requested_profile'],
                  actual_model=snapshot.get('actual_model'),actual_model_verified=snapshot.get('actual_model_verified',False),
                  attempt_id=snapshot['attempt_id'],source_path=path,entity=entity if subject is ... else subject,
                  region=region,label_raw=label,label_key=key,raw_value=str(raw),raw_unit=unit,
                  raw_sign=sign,value=value,unit_kind=unit or parsed_unit,data_time=data_time,origin=origin,
                  unreadable=raw is None,important=region!='header')
        base['claim_id']='c-'+digest(base)[:20];claims.append(base)
    # Future explicit contract. Still a model claim, not verified truth.
    for i,c in enumerate(record.get('claims') or []):
        add(f'claims[{i}]',c.get('label'),c.get('raw_value'),c.get('region','unknown'),
            c.get('data_time'),c.get('unit_kind'),c.get('origin','screen_observation'),c.get('entity'))
    if 'claims' in record:
        return claims,evidence  # New contract: free text is preserved, not reinterpreted as extra claims.
    for i,n in enumerate(record.get('numbers') or []):
        if not isinstance(n,dict):continue
        label=text(n.get('label'));region='tooltip' if '툴팁' in label else ('header' if label in ('현재가','등락률','전일대비') else 'unknown')
        if any(x in label for x in ('수평선','메모','표시선')):region='annotation'
        normalized=re.sub(r'^툴팁\s*','',label)
        add(f'numbers[{i}]',normalized,n.get('value'),region,tooltip_date if region=='tooltip' else None)
    for i,line in enumerate(record.get('screen_text') or []):
        line=text(line);region='tooltip' if '툴팁' in line else ('header' if '헤더' in line else 'unknown')
        # Labelled values in explicit tooltip sentences; unlabelled lists stay evidence.
        for j,m in enumerate(PAIR.finditer(line)):
            add(f'screen_text[{i}]#pair{j}',m[1],m[2],region,date(line) or (tooltip_date if region=='tooltip' else None))
    return claims,evidence


def reconcile(claims):
    groups=defaultdict(list)
    for c in claims:
        key=tuple(c[k] for k in ('frame_id','entity','region','label_key','data_time','unit_kind','origin'))
        groups[key].append(c)
    facts=[]
    for key,items in groups.items():
        values={c['value'] for c in items if c['value'] is not None}
        roles={c['role'] for c in items}
        complete=all(key[i] is not None for i in (1,3,4)) and key[2]!='unknown' and key[5]!='unknown' and key[6]=='screen_observation'
        actual={digest({k:c['actual_model'].get(k) for k in ('backend','model')}) if isinstance(c['actual_model'],dict) else c['actual_model'] for c in items if c['actual_model_verified'] and c['actual_model']}
        status='unaligned';reason='항목·영역·날짜·단위 또는 실제 모델 근거 불충분'
        if not values and all(c['unreadable'] for c in items):status='unreadable';reason='명시적 판독 불가'
        elif len(values)>1 and key[1] and key[2]!='unknown' and key[3] and key[4]:
            status='conflict';reason='같은 항목의 값 불일치 (단위 불명은 추가 확인 필요)' if key[5]=='unknown' else '같은 항목의 값 불일치'
        elif complete and len(values)==1:
            if len(roles)==1:status='single_source';reason='한 역할만 주장'
            elif len(actual)>=2:status='matched';reason='두 실제 모델의 항목·값 일치, 원본 미확인'
            else:reason='항목·값은 일치하지만 독립된 실제 모델 신원 근거가 부족함'
        fact=dict(fact_id='f-'+digest([key,sorted(c['claim_id'] for c in items)])[:20],
                  frame_id=key[0],entity=key[1],region=key[2],label_key=key[3],data_time=key[4],unit_kind=key[5],
                  status=status,reason=reason,verified=False,value_agreement=complete and len(values)==1 and len(roles)>=2,model_identity_verified=len(actual)>=2,important=any(c['important'] for c in items),
                  claim_ids=[c['claim_id'] for c in items],values=sorted(values))
        # Preserve same-model contradictions; no majority or effort ranking.
        facts.append(fact)
    return facts


def alignment_candidates(claims):
    """Flag ambiguous same-label alternatives without merging regions/dates/units."""
    groups=defaultdict(list)
    for c in claims:
        if c['entity'] and c['label_key'] and c['origin']=='screen_observation':
            groups[(c['frame_id'],c['entity'],c['label_key'])].append(c)
    result=[]
    for key,items in groups.items():
        variants={c['value'] for c in items if c['value'] is not None}
        contexts={(c['region'],c['data_time'],c['unit_kind']) for c in items}
        if len(contexts)>1 and (len(variants)>1 or len({c['unit_kind'] for c in items})>1):
            result.append(dict(candidate_id='a-'+digest([key,sorted(c['claim_id'] for c in items)])[:20],
                               frame_id=key[0],entity=key[1],label_key=key[2],status='unaligned',
                               potential_conflict=True,values=sorted(variants),unit_kinds=sorted({c['unit_kind'] for c in items}),
                               claim_ids=[c['claim_id'] for c in items],
                               reason='다른 영역/날짜/단위일 수 있음; 항목 연결을 확인하기 전 자동 병합 금지'))
    return result
