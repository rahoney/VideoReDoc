"""Keep factual caveats apart from repeated synthesis process notes."""

import re


_SENTENCES = re.compile(r"(?<=[.!?])\s+")
_METHOD = re.compile(
    r"^(?:(?:원본 )?(?:영상과 )?이미지(?: 자체)?(?:가|는|를| 없이)\s*(?:첨부되지|제공되지|제공된|직접 확인하지)"
    r"|영상·이미지를 직접 확인하지|원본 화면을 직접 시각 검증하지"
    r"|제공된 대사와 로컬 OCR만 대조"
    r"|화면 (?:사실|관측|서술)은 제공된 (?:로컬 )?OCR"
    r"|(?:분류와 local_meaning|(?:로컬 |보조 )?(?:분류|의미 분석)).*(?:채택하지 않았다|근거로 (?:사용하지|삼지) 않았다)"
    r"|독립 초안의 .*OCR과 맞지 않는다"
    r"|이를 완료된 실습 단계로 기록하지 않았다"
    r"|구간 밖에서 요청한 일부 근거가 미확인입니다"
    r"|해당 정의나 변경 범위는 확정하지 않았습니다"
    r"|(?:Original )?(?:video and )?images?(?: themselves)? (?:were|are) not (?:attached|provided)"
    r"|Only the provided transcript and local OCR were"
    r"|(?:Local |Auxiliary )?(?:classification|meaning analysis|local_meaning).*not (?:used|adopted) as evidence"
    r"|Some requested out-of-window evidence could not be verified)",
    re.IGNORECASE,
)
_MIXED = re.compile(r"^화면 (?:사실|관측|서술)은 제공된 .*?한정되며,?\s+(.+)$")


def reader_note(text):
    sentences = []
    for sentence in _SENTENCES.split(text.strip()):
        mixed = _MIXED.match(sentence)
        if mixed:
            sentence = mixed[1]
        if sentence and not _METHOD.match(sentence):
            sentences.append(sentence)
    return " ".join(sentences)


def reader_notes(notes):
    return list(dict.fromkeys(note for text in notes if (note := reader_note(text))))
