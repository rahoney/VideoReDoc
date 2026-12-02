"""Original-review ledger and a final gate. No model calls or implicit approval."""
from __future__ import annotations
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import uuid

from .facts import numeric, date as parse_date
from .storage import atomic_text, digest, output_lock, file_hash

VERSION = 'original-review-v1'
DECISIONS = {'verify', 'acknowledge', 'exception', 'defer', 'revoke'}


def chosen_value(chosen):
    kind=chosen.get('value_type','number')
    if kind in ('text','code','formula','relationship','procedure'):
        value=chosen.get('raw_value')
        numeric_literal=kind=='text' and isinstance(value,str) and bool(re.fullmatch(r'[+\-−]?\d[\d.,~～·/\s]*',value.strip()))
        if not isinstance(value,str) or not value.strip() or chosen.get('unit_kind')!='not_shown' and not numeric_literal:raise ValueError('문자/코드 확인 값/단위 오류')
        return value
    if kind=='date':
        if chosen.get('unit_kind')!='not_shown':
            raise ValueError('날짜 확인의 항목/단위/표기 오류')
        from .relevance import normalize_value
        return normalize_value(chosen.get('raw_value'),'date','not_shown')
    if kind=='number_list':
        parts=chosen.get('raw_value','').split(' / ')
        parsed=[numeric(p) for p in parts]
        if len(parts)<2 or any(v is None or (u!='unknown' and u!=chosen.get('unit_kind')) for v,u,_ in parsed):
            raise ValueError('복수 숫자 확인 형식 오류')
        return [v for v,_,_ in parsed]
    if kind!='number':raise ValueError('지원하지 않는 확인 값 종류')
    from .relevance import normalize_value
    return normalize_value(chosen.get('raw_value'),'number',chosen.get('unit_kind'))


def target(kind, ident, data, images=None):
    item = dict(target_type=kind, target_id=ident, data=data, evidence_images=images or {})
    item['target_sha256'] = digest(item)
    return item


def review_targets(facts, candidates, screens, chapters, speech, meta, plan):
    by_frame = {s['frame_id']: s for s in screens}
    image = lambda fid: {fid: by_frame[fid]['frame_sha256']}
    items = [target('fact', f['fact_id'], dict(f), image(f['frame_id'])) for f in facts]
    items += [target('candidate', a['candidate_id'], dict(a), image(a['frame_id'])) for a in candidates]
    for s in screens:
        roles = [role for role, obs in s['roles'].items() if obs['partial']]
        if roles:
            items.append(target('issue', 'i-partial-' + s['frame_id'],
                                dict(kind='partial', frame_id=s['frame_id'], t=s['t'], roles=roles), image(s['frame_id'])))
    for ch in chapters:
        if ch['status'] != 'stable':
            images = {o['frame_id']: by_frame[o['frame_id']]['frame_sha256'] for o in ch['observations']}
            items.append(target('issue', 'i-chapter-' + ch['chapter_id'], dict(kind='chapter', **ch), images))
    end = 0.
    gaps = []
    for row in speech:
        if row['t'] - end >= 30:
            gaps.append([end, row['t']])
        end = max(end, row['end'])
    duration = plan.get('duration') if plan else None
    if type(duration) in (int, float) and math.isfinite(duration) and duration - end >= 30:
        gaps.append([end, duration])
    for i, (start, end) in enumerate(gaps):
        items.append(target('issue', f'i-speech-gap-{i}', dict(kind='speech_gap', start=start, end=end)))
    if meta['implementation'] != 'live-video-v1' or not plan or plan.get('selection') != 'phash_boundaries_transients_motion_safety':
        items.append(target('issue', 'i-coverage', dict(kind='coverage',
                            reason='전체 영상 후보 선택 근거 없음/명시 시각 시험. 보존한 프레임의 처리는 영상 전체 커버리지 증명이 아님.',
                            plan=plan, input_digest=meta['input_digest'])))
    return items


def read_ledger(path):
    entries, errors = [], []
    if not path.exists():
        return entries, errors
    ids = set()
    for n, line in enumerate(path.read_text().splitlines(), 1):
        try:
            entry = json.loads(line)
            validate_entry(entry)
            if entry['record_id'] in ids:
                raise ValueError('기록 ID 중복')
            ids.add(entry['record_id'])
            entries.append(entry)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            errors.append(f'resolutions.jsonl:{n}: {exc}')
    return entries, errors


def additional_sources(root):
    root=Path(root).resolve()
    sources={}
    entries,_=read_ledger(root/'resolutions.jsonl')
    for entry in entries:
        sources.update(check_additional_evidence(root,entry.get('chosen')))
    return sources


def check_additional_evidence(root, chosen):
    sources={}
    for proof in (chosen or {}).get('additional_evidence',[]):
        rel=proof['path'];path=(root/rel).resolve()
        if Path(rel).is_absolute() or not path.is_relative_to(root) or not path.is_file() or file_hash(path)!=proof['sha256']:
            raise ValueError('추가 원본 확인 근거 해시/경로 불일치')
        sources[rel]=proof['sha256']
    return sources


def validate_entry(entry):
    if not isinstance(entry, dict) or type(entry.get('schema_version')) is not int or entry['schema_version'] != 1:
        raise ValueError('확인 기록 스키마 오류')
    for key in ('record_id', 'target_id', 'target_sha256', 'reviewer', 'reason', 'reviewed_at'):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            raise ValueError(f'확인 기록 {key} 누락')
    if not re.fullmatch(r'[0-9a-f]{64}', entry['target_sha256']):
        raise ValueError('확인 대상 해시 오류')
    if entry.get('reviewer_kind') not in ('human', 'agent'):
        raise ValueError('확인자 종류 오류')
    when = datetime.fromisoformat(entry['reviewed_at'])
    if when.tzinfo is None:
        raise ValueError('확인 시각에 시간대 필요')
    kind, decision = entry.get('target_type'), entry.get('decision')
    if kind == 'final':
        if (decision not in ('approve', 'revoke') or entry['reviewer_kind'] != 'human'
                or entry['target_id'] != 'final' or entry.get('evidence_images') != {}):
            raise ValueError('최종 승인은 human 확인 기록 필요')
    elif kind not in ('fact', 'candidate', 'issue') or decision not in DECISIONS:
        raise ValueError('확인 대상/결정 오류')
    images = entry.get('evidence_images')
    if not isinstance(images,dict) or any(not isinstance(k,str) or not isinstance(v,str) or not re.fullmatch(r'[0-9a-f]{64}',v) for k,v in images.items()):
        raise ValueError('확인한 이미지 해시 형식 오류')
    if kind in ('fact','candidate') and len(images)!=1:
        raise ValueError('항목 확인에는 해당 프레임 이미지 해시 필요')
    if decision == 'verify' and kind != 'fact':
        raise ValueError('verify는 사실 항목에만 사용')
    if decision == 'acknowledge' and kind == 'fact':
        raise ValueError('사실은 verify/exception/defer/revoke로 기록')
    if decision == 'verify':
        value = entry.get('chosen')
        if not isinstance(value, dict):
            raise ValueError('선택한 사실 누락')
        for key in ('entity', 'region', 'label_key', 'unit_kind', 'data_time', 'raw_value'):
            if not isinstance(value.get(key), str) or not value[key].strip() or value[key] in ('unknown', 'None'):
                raise ValueError(f'확인한 사실 {key} 필요')
        if value['region'] not in ('header', 'tooltip', 'chart_axis', 'annotation', 'table_cell', 'other'):
            raise ValueError('확인한 영역 오류')
        parsed=chosen_value(value)
        unit=numeric(value['raw_value'])[1] if value.get('value_type','number')=='number' else 'unknown'
        if parsed is None or (unit != 'unknown' and unit != value['unit_kind']):
            raise ValueError('확인한 숫자/단위 오류')
        if value.get('value') != parsed:
            raise ValueError('확인한 숫자 정규화 오류')
        if value.get('data_time_precision') is not None:
            from .relevance import normalize_data_time
            canonical,precision=normalize_data_time(value['data_time'])
            raw_time=value.get('data_time_raw',value['data_time'])
            if canonical!=value['data_time'] or precision!=value['data_time_precision'] or normalize_data_time(raw_time)!=(canonical,precision):
                raise ValueError('데이터 시점 정밀도/원문 불일치')
        elif value['data_time'] != 'frame':
            from datetime import date
            date.fromisoformat(value['data_time'])
        if value['region'] == 'tooltip' and value['label_key'] in ('open', 'high', 'low', 'close') and value['data_time'] == 'frame':
            raise ValueError('툴팁 OHLC의 데이터 날짜 필요')
    elif entry.get('chosen') is not None:
        raise ValueError('값 선택은 verify에만 사용')
    proofs=(entry.get('chosen') or {}).get('additional_evidence',[])
    if not isinstance(proofs,list):raise ValueError('추가 확인 근거는 목록 필요')
    for proof in proofs:
        if not isinstance(proof,dict) or not isinstance(proof.get('path'),str) or not re.fullmatch(r'[0-9a-f]{64}',proof.get('sha256','')):
            raise ValueError('추가 확인 근거 형식 오류')


def assess(root, items, base_digest, machine_errors):
    entries, errors = read_ledger(root / 'resolutions.jsonl')
    targets = {t['target_id']: t for t in items}
    latest = {}
    stale = []
    for entry in entries:
        if entry['target_type'] == 'final':
            continue
        current = targets.get(entry['target_id'])
        valid = bool(current and entry['target_type'] == current['target_type']
                     and entry['target_sha256'] == current['target_sha256']
                     and entry.get('evidence_images') == current['evidence_images'])
        latest[entry['target_id']] = (entry, valid)
    for ident, (entry, valid) in latest.items():
        if not valid and entry['decision'] != 'revoke':
            stale.append(entry['record_id'])
    pending, exceptions, verified = [], [], []
    for item in items:
        pair = latest.get(item['target_id'])
        entry = pair[0] if pair and pair[1] and not errors else None
        item['resolution'] = entry
        item['review_state'] = entry['decision'] if entry else 'unreviewed'
        data = item['data']
        required = (item['target_type'] != 'fact' or
                    ((data['important'] or data.get('unit_conflict') or data.get('geometry_warning') or data.get('numeric_unparsed') or data['status'] == 'conflict' or data['unit_kind'] in ('원', '천원', '만원', '억원'))
                     and data['status'] != 'matched'))
        if item['target_type']=='fact' and data.get('knowledge_excluded') is True:required=False
        item['review_required'] = required
        closed = bool(entry and entry['decision'] in ('verify', 'acknowledge', 'exception'))
        item['review_pending'] = required and not closed
        if item['review_pending']:
            pending.append(item['target_id'])
        if entry and entry['decision'] == 'exception':
            exceptions.append(item['target_id'])
        if entry and entry['decision'] == 'verify':
            verified.append(item['target_id'])
    # Final-only entries cannot change this fingerprint or approve themselves.
    snapshot = digest(dict(base=base_digest, targets=[t['target_sha256'] for t in items],
                           decisions=[e for e in entries if e['target_type'] != 'final'], errors=errors))
    finals = [e for e in entries if e['target_type'] == 'final']
    final = finals[-1] if finals else None
    approval_current = bool(not errors and final and final['decision'] == 'approve' and final['target_sha256'] == snapshot)
    prerequisites = not machine_errors and not errors and not stale and not pending
    passed = prerequisites and approval_current
    return dict(version=VERSION, ready_for_review=not machine_errors and not errors,
                final_review_passed=passed, ready_for_export=passed, original_deletion_authorized=False,
                machine_errors=machine_errors, resolution_errors=errors, stale_resolution_ids=stale,
                pending_review_ids=pending, pending_review_count=len(pending), verified_count=len(verified),
                exception_count=len(exceptions), final_prerequisites_passed=prerequisites,
                review_snapshot=snapshot, final_approval_current=approval_current,
                final_approval=final, items=items)


def mechanical_errors(meta, plan, screens, speech, chapters):
    errors = []
    if meta['status'] != 'complete':
        errors.append('추출/가져오기 단계 미완료')
    if any(not s['roles'].get(role, {}).get('ok') for s in screens for role in ('primary', 'secondary')):
        errors.append('역할별 화면 결과 누락/실패')
    if not speech:
        errors.append('자막 없음')
    if meta['implementation'] == 'live-video-v1':
        if not plan:
            errors.append('영상 실행 계획 없음')
        else:
            duration, times = plan.get('duration'), plan.get('times')
            valid = type(duration) in (int, float) and math.isfinite(duration) and duration > 0
            if not valid:
                errors.append('영상 길이 오류')
            if not isinstance(times, list) or any(type(t) not in (int, float) or not math.isfinite(t) for t in times):
                errors.append('선택 시각 목록 오류')
            elif times != sorted(times) or len(set(times)) != len(times) or set(times) != {s['t'] for s in screens}:
                errors.append('기대 프레임과 보존 프레임 불일치')
            elif valid and plan.get('selection')=='phash_boundaries_transients_motion_safety':
                safety=set(range(0,int(duration),30))
                if not times or not safety.issubset(set(times)) or duration-times[-1]>1.1:
                    errors.append('전체 영상의 주기적 안전망/마지막 화면 근거 누락')
            if valid and (any(not math.isfinite(s['t']) or s['t'] < 0 or s['t'] >= duration for s in screens)
                          or any(row['end'] > duration + 1 for row in speech)):
                errors.append('화면/자막 시각이 영상 범위 밖임')
            if plan.get('video_sha256') != meta.get('video_sha256'):
                errors.append('영상 해시와 실행 계획 불일치')
    frames = [o['frame_id'] for c in chapters for o in c['observations']]
    if sorted(frames) != sorted(s['frame_id'] for s in screens):
        errors.append('챕터 소속 화면 누락/중복')
    return errors


def record(folder, target_id, decision, reviewer, reason, *, reviewer_kind='human', chosen=None, pipeline=None):
    """Append one explicit operator decision and rebuild under the same writer lock."""
    from .assemble import _build
    from .config import ROOT
    root = Path(folder).resolve()
    with output_lock(root):
        _build(root, pipeline or ROOT / 'config/pipeline.toml')
        gate = json.loads((root / 'final_review.json').read_text())
        items = {t['target_id']: t for t in map(json.loads, (root / 'review_items.jsonl').read_text().splitlines())}
        if target_id == 'final':
            if decision == 'approve' and not gate['final_prerequisites_passed']:
                raise ValueError(f"최종 승인 불가: 미해결 {gate['pending_review_count']}개, 기계/기록 오류 또는 오래된 확인 기록을 확인하세요")
            current = dict(target_type='final', target_id='final', target_sha256=gate['review_snapshot'], evidence_images={})
        else:
            if target_id not in items:
                history, _ = read_ledger(root / 'resolutions.jsonl')
                previous = [e for e in history if e['target_id'] == target_id]
                if decision != 'revoke' or not previous:
                    raise ValueError('현재 확인 대상 ID가 없습니다')
                current = previous[-1]
            else:
                current = items[target_id]
        if decision == 'verify':
            values = {k: current['data'].get(k) for k in ('entity', 'region', 'label_key', 'unit_kind', 'data_time')}
            if current['data'].get('value_type'):values['value_type']=current['data']['value_type']
            if current['data'].get('data_time_precision'):
                values.update({k:current['data'][k] for k in ('data_time_precision','data_time_raw')})
            values.update(chosen or {})
            if values.get('data_time_precision') and chosen and 'data_time' in chosen:
                from .relevance import normalize_data_time
                canonical,precision=normalize_data_time(chosen['data_time'])
                values.update(data_time=canonical,data_time_precision=precision,data_time_raw=chosen['data_time'])
            values['value'] = chosen_value(values)
            chosen = values
        entry = {k: current[k] for k in ('target_type', 'target_id', 'target_sha256', 'evidence_images')}
        entry.update(schema_version=1, record_id='r-' + uuid.uuid4().hex, decision=decision,
                     reviewer=reviewer, reviewer_kind=reviewer_kind, reason=reason, chosen=chosen,
                     reviewed_at=datetime.now(timezone.utc).isoformat())
        validate_entry(entry)
        check_additional_evidence(root,chosen)
        path = root / 'resolutions.jsonl'
        prior = path.read_bytes().decode('utf-8') if path.exists() else ''
        atomic_text(path, prior + ('\n' if prior and not prior.endswith('\n') else '') + json.dumps(entry, ensure_ascii=False) + '\n')
        return _build(root, pipeline or ROOT / 'config/pipeline.toml')
