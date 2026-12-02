"""Evidence-bound sample evaluation. Agent judgement is never human approval."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from .storage import digest, file_hash


def ratio(numerator, denominator):
    return dict(numerator=numerator, denominator=denominator,
                rate=numerator / denominator if denominator else None)


def evaluate(root, snapshot, plan, claims, run):
    """Validate every judgement against the exact current evidence and frozen reference.

    The semantic decisions are explicit agent/human annotations, not fuzzy string
    matches. Missing, stale or invalid annotations fail closed without losing output.
    Returned files also enter the final approval fingerprint.
    """
    root = Path(root)
    sources = {}
    result = dict(status='missing', passed=False, scope='sample', model_calls=0,
                  reviewer_kind=None, blockers=['관련성 품질 평가 기록 없음'])
    if not (root / 'quality/audit.json').exists():
        return result, sources

    def read(rel):
        path = (root / rel).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file():
            raise ValueError('품질 근거 파일 경로/존재 오류: ' + rel)
        sources[rel] = file_hash(path)
        return json.loads(path.read_text())

    try:
        audit = read('quality/audit.json')
        reference = read('quality/reference.json')
        freeze = read('quality/freeze.json')
        if sources['quality/reference.json'] != freeze['sha256'] or audit['reference_sha256'] != freeze['sha256']:
            raise ValueError('사전 정답 고정 해시 불일치')
        if freeze['frozen_before_new_extraction'] is not True or reference['model_outputs_seen'] is not False:
            raise ValueError('모델 출력 전 사전 정답 고정 근거 없음')
        if audit['schema_version'] != 1 or audit['reviewer_kind'] not in ('agent', 'human') or not audit['reviewer'].strip():
            raise ValueError('품질 평가 확인자/형식 오류')
        if audit['prediction_snapshot'] != snapshot:
            raise ValueError('품질 평가가 현재 입력/코드/원본 확인 기록보다 오래됨')
        case = next(c for c in reference['cases'] if c['case_id'] == audit['case_id'])
        corrections = {};expected_corrections={}
        if (root / 'quality/reference_errata.json').exists():
            errata = read('quality/reference_errata.json')
            if errata['base_reference_sha256'] != freeze['sha256'] or errata['reviewer_kind'] not in ('agent', 'human') or not errata['reason'].strip():
                raise ValueError('사전 정답 정정 근거 오류')
            for entry in errata.get('entries',[]):
                if entry['case_id'] != case['case_id']: continue
                item = next(i for i in case['reference_images'] if i['t'] == entry['t'])
                if entry['t'] in corrections or entry['from'] != item['expected_selection'] or entry['to'] not in ('include', 'exclude') or entry['image_sha256'] != item['sha256'] or not entry['reason'].strip():
                    raise ValueError('사전 정답 정정의 시각/이미지/이유 오류')
                corrections[entry['t']] = entry['to']
            for entry in errata.get('expected_entries',[]):
                if entry['case_id']!=case['case_id']:continue
                spec=next(e for e in case['expected'] if e['id']==entry['expected_id'])
                if spec['id'] in expected_corrections or entry['from_description']!=spec.get('description','') or not entry['to_description'].strip() or not entry['reason'].strip() or not entry['proofs']:
                    raise ValueError('내용 정답 정정의 대상/이유/원본 근거 오류')
                for proof in entry['proofs']:
                    path=(root/proof['path']).resolve()
                    if not path.is_relative_to(root.resolve()) or file_hash(path)!=proof['sha256']:raise ValueError('내용 정답 정정 원본 해시 오류')
                    sources[proof['path']]=proof['sha256']
                expected_corrections[spec['id']]=entry
        if case['video_sha256'] != plan['source']['video_sha256'] or case['srt_sha256'] != plan['source']['transcript_sha256']:
            raise ValueError('평가 원본 영상/전사 불일치')
        automatic=case.get('candidate_mode')=='automatic'
        if case['scope'] != {k: run['scope'][k] for k in ('start', 'end')}:
            raise ValueError('평가 범위/후보 시점 불일치')
        if automatic:
            if run['scope']['explicit_times'] is not False:raise ValueError('자동 후보 시험에 명시 시각을 사용함')
        elif sorted(case['times']) != sorted(c['t'] for c in plan['candidates']):raise ValueError('평가 범위/후보 시점 불일치')
        proof_map = audit['reference_images']
        for item in case['reference_images']:
            rel = proof_map[item['sha256']]
            path = (root / rel).resolve()
            if not path.is_relative_to(root.resolve()) or file_hash(path) != item['sha256']:
                raise ValueError('독립 원본 이미지 근거 손상')
            sources[rel] = item['sha256']

        by_claim = {c['claim_id']: c for c in claims}
        annotations = audit['observations']
        if len({a['claim_id'] for a in annotations}) != len(annotations) or {a['claim_id'] for a in annotations} != set(by_claim):
            raise ValueError('관측별 정확성/관련성 평가 누락·중복')
        for a in annotations:
            claim = by_claim[a['claim_id']]
            if a['accuracy'] not in ('correct', 'incorrect', 'unreadable', 'unverifiable', 'not_assessed') or a['relevance'] not in ('useful', 'background', 'uncertain'):
                raise ValueError('관측 판정 값 오류')
            if a['accuracy']=='not_assessed' and a['relevance']!='background':raise ValueError('본문에 쓰는 관측은 정확성 평가가 필요함')
            if not a['reason'].strip() or type(a['link_correct']) is not bool:
                raise ValueError('관측 판정 이유/연결 판정 누락')
            if a['accuracy']!='not_assessed' and (claim['value'] is None) != (a['accuracy'] == 'unreadable'):
                raise ValueError('판독 불명과 정확성 분모 불일치')

        expected = {e['id']: e for e in case['expected']}
        matches = audit['expected_matches']
        if len({m['expected_id'] for m in matches}) != len(matches) or {m['expected_id'] for m in matches} != set(expected):
            raise ValueError('사전 정답 항목 평가 누락·중복')
        by_annotation = {a['claim_id']: a for a in annotations}
        covered = set();original_covered=set()
        role_covered = {'primary': set(), 'secondary': set()}
        for m in matches:
            if type(m['present']) is not bool or not m['reason'].strip() or not set(m['claim_ids']) <= set(by_claim):
                raise ValueError('정답 대응 근거/이유 오류')
            good = [i for i in m['claim_ids'] if by_annotation[i]['accuracy'] == 'correct'
                    and by_annotation[i]['relevance'] == 'useful' and by_annotation[i]['link_correct']]
            if m['present'] and not good:
                raise ValueError('화면 관측 근거 없는 정답 포함 판정')
            if not m['present'] and m['claim_ids']:
                raise ValueError('누락 판정에 관측 근거 혼입')
            if m['expected_id'] in expected_corrections and type(m.get('original_present')) is not bool:
                raise ValueError('정답 정정 전 포함 판정 보존 필요')
            if m['present']:
                covered.add(m['expected_id'])
                if m.get('original_present',True):original_covered.add(m['expected_id'])
                for i in good:
                    role_covered[by_claim[i]['role']].add(m['expected_id'])

        qa = audit['qa']
        questions = {q['id']: q for q in case['qa']}
        if len({q['id'] for q in qa}) != len(qa) or {q['id'] for q in qa} != set(questions):
            raise ValueError('QA 항목 누락·중복')
        units = {u['unit_id'] for u in plan['speech_units'] if u['classification'] == 'informational'}
        qa_passed = 0
        for q in qa:
            spec = questions[q['id']]
            if type(q['passed']) is not bool or type(q['abstained']) is not bool or not q['answer'].strip():
                raise ValueError('QA 판정/답변 오류')
            if not set(q['claim_ids']) <= set(by_claim) or not set(q['speech_unit_ids']) <= units:
                raise ValueError('QA 출처 연결 오류')
            if q['passed']:
                if q['abstained'] != spec['expected_abstention'] or not set(spec['required_expected_ids']) <= covered:
                    raise ValueError('근거 누락/응답 보류가 맞지 않는 QA 통과')
                if not q['abstained'] and not (q['claim_ids'] or q['speech_unit_ids']):
                    raise ValueError('출처 없는 QA 통과')
                for match in matches:
                    if match['expected_id'] in spec['required_expected_ids'] and not set(match['claim_ids']).intersection(q['claim_ids']):
                        raise ValueError('QA 답변이 필요한 각 화면 근거를 인용하지 않음')
                qa_passed += 1

        decisions = audit['selection_checks']
        expected_times={i['t'] for i in case['reference_images']} if automatic else set(case['times'])
        if len({d['t'] for d in decisions}) != len(decisions) or {d['t'] for d in decisions} != expected_times:
            raise ValueError('선별 판정 검증 누락·중복')
        by_candidate = {c['candidate_id']: c for c in plan['candidates']}
        grouping=read('candidate_grouping.json').get('groups',[]) if automatic and (root/'candidate_grouping.json').exists() else []
        selection_correct = corrected_selection_correct = 0
        for d in decisions:
            spec = next(i for i in case['reference_images'] if i['t'] == d['t'])
            window=spec.get('window',[d['t'],d['t']]) if automatic else [d['t'],d['t']]
            from .relevance import material_selected
            included = material_selected(plan,window,grouping)
            actual = 'include' if included else 'exclude'
            if d['expected'] != spec['expected_selection'] or d['actual'] != actual or not d['reason'].strip():
                raise ValueError('선별 검증과 실제 결과 불일치')
            selection_correct += actual == spec['expected_selection']
            corrected_selection_correct += actual == corrections.get(d['t'], spec['expected_selection'])

        core = {i for i, e in expected.items() if e['importance'] == 'core'}
        support = set(expected) - core
        answered = [a for a in annotations if a['accuracy'] not in ('unreadable','not_assessed')]
        metrics = dict(core_recall=ratio(len(core & covered), len(core)),
                       supporting_recall=ratio(len(support & covered), len(support)),
                       selected_accuracy=ratio(sum(a['accuracy'] == 'correct' for a in answered), len(answered)),
                       background_contamination=ratio(sum(a['relevance'] == 'background' for a in annotations), len(annotations)),
                       connection_accuracy=ratio(sum(a['link_correct'] for a in annotations), len(annotations)),
                       qa_pass=ratio(qa_passed, len(qa)),
                       selection_accuracy=ratio(selection_correct, len(decisions)),
                       selection_accuracy_after_reference_errata=ratio(corrected_selection_correct, len(decisions)))
        blockers = []
        for name, bound in reference['thresholds'].items():
            rate = metrics[name]['rate']
            if rate is not None and (rate > bound if name == 'background_contamination' else rate < bound):
                blockers.append(name + ' 기준 미달')
        if any(not a['link_correct'] for a in annotations): blockers.append('시점/대상 연결 오류')
        if any(a['relevance'] == 'uncertain' for a in annotations): blockers.append('관련성 미판정 관측')
        if corrected_selection_correct != len(decisions): blockers.append('필요 화면 선별 누락/배경 포함')
        raw_metrics=json.loads(json.dumps(metrics));raw_blockers=list(blockers)
        original_reference_metrics=json.loads(json.dumps(metrics))
        original_reference_metrics['core_recall']=ratio(len(core&original_covered),len(core))
        original_reference_metrics['supporting_recall']=ratio(len(support&original_covered),len(support))
        original_reference_metrics['qa_pass']=ratio(sum(q['passed'] and set(questions[q['id']]['required_expected_ids'])<=original_covered for q in qa),len(qa))
        if expected_corrections:raw_blockers.append('출력 후 내용 정답 정정이 있음; 정정 전 점수 별도 보존')
        apply_exclusions=audit.get('apply_background_exclusions',False)
        apply_unverifiable=audit.get('apply_unverifiable_exclusions',False)
        apply_incorrect=audit.get('apply_incorrect_exclusions',False)
        if any(type(v) is not bool for v in (apply_exclusions,apply_unverifiable,apply_incorrect)):raise ValueError('관측 제외 적용 여부 오류')
        excluded=[a['claim_id'] for a in annotations if (apply_exclusions and a['relevance']=='background') or (apply_unverifiable and a['accuracy']=='unverifiable') or (apply_incorrect and a['accuracy']=='incorrect')]
        excluded_selections=[]
        if apply_exclusions:
            for ident in {c['selection_id'] for c in claims}:
                members=[a for a in annotations if by_claim[a['claim_id']]['selection_id']==ident]
                if members and all(a['relevance']=='background' for a in members):excluded_selections.append(ident)
        if excluded:
            # This is an explicit review correction, not an automatic model score.
            retained=[a for a in annotations if a['claim_id'] not in excluded]
            retained_answers=[a for a in retained if a['accuracy'] not in ('unreadable','not_assessed')]
            metrics['background_contamination']=ratio(sum(a['relevance']=='background' for a in retained),len(retained))
            metrics['selected_accuracy']=ratio(sum(a['accuracy']=='correct' for a in retained_answers),len(retained_answers))
            for name in ('background_contamination','selected_accuracy'):
                if metrics[name]['rate'] is None or metrics[name]['rate']==reference['thresholds'][name]:blockers=[b for b in blockers if b!=name+' 기준 미달']
        evaluation_scope='full_video' if automatic and case['scope']['start']==0 and case['scope']['end']==plan['source']['duration'] else 'automatic_range' if automatic else 'sample'
        result = dict(status='complete', passed=not blockers, scope=evaluation_scope, model_calls=0,
                      case_id=case['case_id'], reviewer=audit['reviewer'], reviewer_kind=audit['reviewer_kind'],
                      prediction_snapshot=snapshot, metrics=metrics,
                      raw_metrics=raw_metrics,automatic_sample_passed=not raw_blockers,raw_blockers=raw_blockers,
                      original_reference_metrics=original_reference_metrics,
                      excluded_claim_ids=excluded,manually_excluded_observations=len(excluded),
                      excluded_selection_ids=sorted(excluded_selections),
                      unreadable=sum(a['accuracy'] == 'unreadable' for a in annotations),
                      unverifiable=sum(a['accuracy'] == 'unverifiable' for a in annotations),
                      background_accuracy_not_assessed=sum(a['accuracy']=='not_assessed' for a in annotations),
                      coverage_by_role={role: dict(core=ratio(len(ids & core), len(core)), supporting=ratio(len(ids & support), len(support))) for role, ids in role_covered.items()},
                      missing_expected_ids=sorted(set(expected) - covered), blockers=blockers,
                      reference_selection_errata_count=len(corrections),
                      reference_expected_errata_count=len(expected_corrections),
                      limitations=reference['limitations'] + [reference['sampling'], '실패 확인과 구현 보완에 사용한 개발 표본이며 별도 보류 검증셋은 아님'] + (['정답 정정은 모델 출력 후 원본 재검토로 작성됨; 원래 점수도 병기'] if corrections or expected_corrections else []))
    except (ValueError, KeyError, TypeError, OSError, StopIteration, AttributeError) as exc:
        result.update(status='invalid', blockers=[str(exc)])
    return result, sources
