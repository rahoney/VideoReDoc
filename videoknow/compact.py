"""Readable, reversible dictionary encoding; no summarizer or frame removal."""
from __future__ import annotations
from collections import Counter
import hashlib
import json
import re

VERSION = 'reading-dictionary-v1'
HEADER = '# 영상 지식 압축 읽기 v1'
EXPLANATION = ('본문의 {{VK번호}}는 사전의 동일 번호 문자열을 그 자리에 넣어 읽습니다. '
               '같은 기록을 재사용해도 각 시각·역할의 관측은 별개입니다. '
               '충돌·미확인 상태를 합의나 원본 검증으로 바꾸지 마세요.')
FACT = re.compile(r'(- `f-[a-f0-9]+` )(.*)\Z')


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def split_line(line):
    match = FACT.fullmatch(line)
    if match:
        return match[1], match[2]
    # Preserve warnings, chapter/role headings and source links inline.
    if line.startswith(('- 화면 기록 · ', '- 설명(AI) · ')):
        return '', line
    return line, ''


def encode(source):
    """Only byte-identical strings share definitions; never normalize values."""
    parts = [split_line(line) for line in source.split('\n')]
    counts = Counter(tail for _, tail in parts if tail)
    prefix = 'VK'
    while '{{' + prefix in source:
        prefix += 'X'
    definitions = {}
    for _, tail in parts:
        if tail in definitions or not tail:
            continue
        number = len(definitions) + 1
        ref = '{{' + prefix + str(number) + '}}'
        # Charge definition and every reference; do not expand short repeats.
        cost = len((ref + '\t' + tail + '\n').encode()) + counts[tail] * len(ref.encode())
        if counts[tail] > 1 and counts[tail] * len(tail.encode()) > cost:
            definitions[tail] = ref
    body = '\n'.join(head + definitions.get(tail, tail) for head, tail in parts)
    metadata = dict(version=VERSION, prefix=prefix, definitions=len(definitions),
                    source_sha256=sha(source))
    dictionary = ''.join(ref + '\t' + tail + '\n' for tail, ref in definitions.items())
    compact = (HEADER + '\n' + json.dumps(metadata, ensure_ascii=False, separators=(',', ':')) + '\n'
               + EXPLANATION.replace('VK번호', prefix + '번호') + '\n\n## 사전\n'
               + dictionary + '\n## 본문\n' + body)
    if decode(compact) != source:
        raise ValueError('압축 읽기 자료의 원문 복원 불일치')
    report = dict(version=VERSION, model_calls=0, roundtrip_exact=True,
                  source_sha256=sha(source), compact_sha256=sha(compact),
                  source_bytes=len(source.encode()), compact_bytes=len(compact.encode()),
                  source_characters=len(source), compact_characters=len(compact),
                  definitions=len(definitions),
                  reference_occurrences=sum(counts[tail] for tail in definitions))
    report['byte_reduction_percent'] = round(100 * (1 - report['compact_bytes'] / max(1, report['source_bytes'])), 2)
    report['token_reduction_measured'] = False
    return compact, report


def decode(compact):
    lines = compact.split('\n')
    if len(lines) < 8 or lines[0] != HEADER:
        raise ValueError('압축 읽기 형식 오류')
    meta = json.loads(lines[1])
    count = meta['definitions']
    prefix = meta['prefix']
    if (meta['version'] != VERSION or type(count) is not int or count < 0
            or not re.fullmatch(r'VKX*', prefix) or lines[4] != '## 사전'):
        raise ValueError('압축 읽기 사전 형식 오류')
    definitions = {}
    for i, line in enumerate(lines[5:5 + count], 1):
        key, value = line.split('\t', 1)
        if key != '{{' + prefix + str(i) + '}}':
            raise ValueError('압축 읽기 사전 순서 오류')
        definitions[key] = value
    if lines[5 + count:7 + count] != ['', '## 본문']:
        raise ValueError('압축 읽기 본문 형식 오류')
    body = '\n'.join(lines[7 + count:])
    pattern = re.compile(r'\{\{' + prefix + r'\d+\}\}')
    try:
        source = pattern.sub(lambda m: definitions[m[0]], body)
    except KeyError as exc:
        raise ValueError('압축 읽기 참조 누락') from exc
    if sha(source) != meta['source_sha256']:
        raise ValueError('압축 읽기 원문 해시 불일치')
    return source
