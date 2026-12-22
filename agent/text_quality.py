"""모델 설명 문장의 형식 점검: 사람이 읽을 수 없는 깨진 문장을 화면에 내보내지 않는다(2026-12-22, 장애 정답표 M07).

판정·정의 설명의 출력 가드(agent/guards.sentence_guard)는 금지 표현·지어낸 근거 번호·모순만 보고, 글이 읽을 수 있는
문장인지는 보지 않았다. 그래서 모델이 기호 덩어리를 내면 그대로 나가고 outcome도 answered였다.

깨진 문장으로 보는 것(셋 중 하나):
1. 제어 문자(줄바꿈·탭 제외)나 그것을 글자로 적은 이스케이프(\\u0000, \\x00)가 있다.
2. 같은 괄호 기호가 세 번 이상 이어진 덩어리({{{, ]]], <<< 등)가 두 곳 이상 있다.
3. 공백을 뺀 글자가 8자 이상인데, 한글·영문·숫자가 그 절반이 안 된다(표 구분선 |---| 같은 서식 줄은 뺀다).

정상 답에서 잘못 막지 않는지는 저장된 실제 답변(공고 질의 평가 실행 기록)으로 쟀다(문서: docs/EVAL_LLM장애전환_20261222.md).
근거 번호 [KSTARTUP:1#age] 같은 표기는 셈에서 뺀다.
"""
from __future__ import annotations

import re
import unicodedata

GARBLED = "GARBLED_TEXT"

_CITE = re.compile(r"\[[^\[\]\s]{1,80}\]")
_ESCAPE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2})")
_BRACKET_RUN = re.compile(r"([{}\[\]<>])\1{2,}")
_MARKDOWN_ONLY = re.compile(r"[|:\-*#=_>+`~\s]+")  # 표 구분선·가로줄·목록 기호만 있는 줄은 서식이다
_WORD = re.compile(r"[0-9A-Za-z\uac00-\ud7a3\u3131-\u318e]")
MIN_CHARS = 8
MIN_WORD_RATIO = 0.5


def garbled(text: str) -> bool:
    """사람이 읽을 수 없는 깨진 문장이면 True."""
    if not text or not text.strip():
        return False
    if any(unicodedata.category(c) == "Cc" and c not in "\n\r\t" for c in text):
        return True
    if _ESCAPE.search(text):
        return True
    if len(_BRACKET_RUN.findall(text)) >= 2:
        return True
    body = "".join(_CITE.sub("", text).split())
    if len(body) < MIN_CHARS or _MARKDOWN_ONLY.fullmatch(body):
        return False
    return len(_WORD.findall(body)) / len(body) < MIN_WORD_RATIO


def sentence_check(guard):
    """출력 가드(문장 → 위반 유형 또는 None) 앞에 형식 점검을 붙인다."""
    def check(sentence: str):
        return GARBLED if garbled(sentence) else guard(sentence)
    return check
