"""공고마다 '누구만 받는가'를 미리 읽어 챗봇 추천 순서에만 쓴다(tools/notice_scope.py)."""
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.test_chat_rank import ev
from tools import notice_scope as ns
from tools.graphrag import industries, label_eval
from tools.graphrag.engine import Engine
from tools.graphrag.evaluator import Profile

DEFENSE = {"scope": "special", "names": ["방위산업진흥회 회원사", "방산"], "quote": "한국방위산업진흥회 회원사"}
ON = {"notice_scope": {"enabled": True}}


def rank(scopes, hits, q="내 조건에 맞는 수출 공고 알려줘", judged=None, **kw):
    titles = ["수출 멘토링 참여기업 모집", "수출 바우처", "안전 교육"]
    e = Engine.__new__(Engine)
    e.rg, e.scopes, e._live = label_eval.rg(), scopes, True
    e.by_id = {f"N{i}": {"notice_id": f"N{i}", "source": "BIZINFO", "title": t} for i, t in enumerate(titles)}
    words = [(s, {"notice_id": f"N{i}"}) for i, s in hits]
    with patch.object(Engine, "evaluate_all", return_value=judged or [ev(i) for i in range(3)]):
        return [r["notice_id"] for r in e.query(Profile(), q, 5, search=lambda *a, **k: words, **{"fit_first": True, **kw})["results"]]


def test_members_only_notice_goes_behind_open_notice():
    """규칙으로는 모르는 '회원사만' 공고가 뒤로 간다. 빼지는 않고, 공고 찾기 화면 순서는 그대로다."""
    hits = [(0, .032), (1, .022)]
    assert rank({}, hits)[0] == "N0"
    assert rank({"N0": DEFENSE}, hits) == ["N1", "N0"]
    assert rank({"N0": DEFENSE}, hits, q="방산 수출 공고 알려줘")[0] == "N0"  # 질문에 적으면 그대로
    assert rank({"N0": DEFENSE}, hits, fit_first=False)[0] == "N0"


def test_open_but_unrelated_notice_does_not_jump_ahead():
    assert rank({"N0": DEFENSE}, [(0, .032), (2, .010)])[0] == "N0"


def test_met_notice_is_not_pushed_back():
    assert rank({"N0": DEFENSE}, [(0, .032), (1, .031)], judged=[ev(0, verdict="ELIGIBLE"), ev(1), ev(2)])[0] == "N0"


@pytest.mark.parametrize("scope, q, out", [
    ({"scope": "open", "names": [], "quote": "식품 기업 우대"}, "수출 공고", False),
    ({"scope": "industry", "names": ["농식품"], "quote": "농식품 수출기업"}, "수출 공고", True),
    ({"scope": "industry", "names": ["농식품"], "quote": "농식품 수출기업"}, "식품 회사 수출 공고", False),
    ({"scope": "special", "names": ["사회적 기업"], "quote": ""}, "사회적기업 지원 공고", False),
    ({"scope": "special", "names": [], "quote": ""}, "수출 공고", True)])
def test_shut_out(scope, q, out):
    assert ns.shut_out(scope, q, industries.named(q)) is out


def test_switches():
    assert ns.enabled(ON, {}) and not ns.enabled(ON, {"NOTICE_SCOPE": "off"}) and not ns.enabled({}, {})


def row(nid, text="지원 대상: 중소기업 010-1234-5678"):
    return {"notice_id": nid, "title": "수출 문의 02-1234-5678", "text": text, "key": ns.key_of("수출", text)}


@pytest.mark.parametrize("bad", [{"scope": "unknown"}, {"names": [42]}, {"names": None}, {"quote": None}, {"scope": "엉뚱"}])
def test_unknown_or_broken_row_falls_back_to_rules(bad):
    assert ns.usable(DEFENSE) and not ns.usable({**DEFENSE, **bad})


class Fake:
    def __init__(self, bad=()):
        self.seen, self.bad = [], bad

    def complete(self, text):
        self.seen.append(text)
        if any(b in text for b in self.bad):
            raise RuntimeError("HTTP 500")
        return json.dumps({"scope": "open", "names": [], "quote": ""}), {}


def test_read_once_masks_contacts_and_survives_errors(tmp_path):
    cache, out, c = tmp_path / "read.jsonl", tmp_path / "s" / ns.FILE, Fake(bad=("고장",))
    rows = [row("A"), row("B", "고장 난 공고")]
    assert ns.read(rows, cache, c, 10)["ok"] == 1
    assert not any("1234-5678" in t for t in c.seen)
    for _ in range(5):
        ns.read(rows, cache, c, 10)
    assert len(c.seen) == 1 + ns.MAX_ERRORS  # 읽은 것은 다시 안 부르고, 실패는 정해진 만큼만
    assert ns.write(rows, cache, out)["written"] == 1
    assert ns.write([row("A", "바뀐 원문")], cache, out)["written"] == 0  # 원문이 바뀌면 옛 결과를 쓰지 않는다


def test_attach_uses_only_current_text(tmp_path):
    text = "지원 대상은 한국방위산업진흥회 회원사입니다."
    e = SimpleNamespace(by_id={"A": {"title": "수출"}, "B": {"title": "수출"}},
                        chunks=[{"notice_id": n, "chunk_id": n, "section": "target", "text": text} for n in "AB"])
    from tools.requirement_review_queue import compose_source
    key = ns.key_of("수출", compose_source([e.chunks[0]])[0])
    p = tmp_path / ns.FILE
    p.write_text("".join(json.dumps({"notice_id": n, "key": k, **DEFENSE}, ensure_ascii=False) + "\n" for n, k in (("A", key), ("B", "old"), ("Z", key))), encoding="utf-8")
    with patch.object(ns, "enabled", return_value=True):
        assert ns.attach(e, p) == 1 and set(e.scopes) == {"A"}
        assert ns.attach(e, tmp_path / "none") == 0 and e.scopes == {}
        p.write_text("{깨진 줄", encoding="utf-8")
        assert ns.attach(e, p) == 0  # 파일이 깨져도 서비스는 계속된다
