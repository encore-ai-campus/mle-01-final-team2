#!/usr/bin/env python3
"""발표용 최후 수단: 표본 공고의 응답을 미리 저장해 두고 인터넷·서버 없이 다시 보여 준다.

절차는 docs/guides/RUNBOOK_장애복구_플랜B_v0.1.md 4-8. 라이브와 로컬 Plan B가 모두 안 될 때만 쓴다.

- 저장(build)은 이 PC에서 돌리는 API(127.0.0.1·localhost)만 부른다. 운영 서버는 부르지 않는다.
- 회사 조건은 아래 PROFILE의 가짜 값만 쓴다. 다른 조건을 받는 옵션은 일부러 두지 않았다(실제 기업 정보가 파일에 남지 않게).
- 재생(replay)하는 모든 화면에 "저장된 응답"을 표시한다. 평가 점수에는 쓰지 않는다(파일에도 not_for_evaluation을 남긴다).
- 저장 파일에는 공고 원문 일부가 들어 있어 git에 올리지 않는다(기본 위치 outputs/는 .gitignore 대상).

사용
  python tools/demo_cache.py build  [--api http://127.0.0.1:8000] [--notice KSTARTUP:123] [--out outputs/demo/demo_cache.jsonl]
  python tools/demo_cache.py replay [--file ...] [--id chat]              # 터미널
  python tools/demo_cache.py replay [--file ...] --html outputs/demo/demo.html   # 브라우저로 여는 파일 하나(인터넷 불필요)

종료 코드: 0 성공, 1 실패(응답 오류·파일 손상), 2 사용법 오류
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "outputs" / "demo" / "demo_cache.jsonl"
KST = timezone(timedelta(hours=9))
LABEL = "저장된 응답"
PROFILE = {"region": "REGION:1100000000", "business_age_years": 2.5, "founder_age": 33, "sme_status": "certified",
           "business_types": [], "certifications": []}
PROFILE_TEXT = "가짜 회사: 서울, 업력 2.5년, 대표자 만 33세, 중소기업확인서 있음"
QUERY = "창업 사업화 지원"
STATUS = {"SATISFIED": "충족", "UNSATISFIED": "미충족", "UNKNOWN": "확인 필요",
          "ELIGIBLE": "조건 충족", "NOT_ELIGIBLE": "조건 미충족", "NEEDS_CHECK": "확인 필요"}


class DemoError(Exception):
    pass


def digest(item: dict) -> str:
    body = {k: v for k, v in item.items() if k != "sha256"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def parse_sse(text: str) -> list[dict]:
    """SSE 본문 → 이벤트 목록. 끝까지 오지 않았거나 오류로 끝난 응답은 저장하지 않는다."""
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    if any(e.get("type") == "error" for e in events) or not events or events[-1].get("type") != "done":
        raise DemoError("상담 응답이 정상으로 끝나지 않았습니다.")
    return events


def post(api: str, path: str, body: dict) -> str:
    req = urllib.request.Request(api.rstrip("/") + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise DemoError(f"{path}: HTTP {e.code}") from None
    except OSError as e:
        raise DemoError(f"{path}: 연결 실패({type(e).__name__})") from None


# ------------------------------------------------------------------ 저장
def build(api: str, notice: str | None, call=post) -> list[dict]:
    if urlsplit(api).hostname not in ("127.0.0.1", "localhost"):
        raise DemoError("이 PC에서 돌리는 API(127.0.0.1·localhost)만 부를 수 있습니다.")
    found = json.loads(call(api, "/api/eligibility", {"profile": PROFILE, "question": QUERY, "top": 5}))
    if not found.get("results"):
        raise DemoError("판정 결과가 0건입니다. 데이터(data/)가 붙어 있는지 확인하세요.")
    meta = found.get("meta") or {}
    notice = notice or found["results"][0]["notice_id"]
    one = json.loads(call(api, f"/api/eligibility/{notice}", {"profile": PROFILE}))
    chat = {"question": "이 공고 신청 자격이 뭐야?", "notice_id": notice, "profile": PROFILE}
    term = {"question": "중소기업의 정의가 뭐야?"}
    saved = {"label": LABEL, "not_for_evaluation": True, "saved_at": datetime.now(KST).isoformat(timespec="seconds"),
             "data_as_of": meta.get("data_as_of"), "disclaimer": meta.get("disclaimer") or ""}
    items = [
        {"id": "list", "kind": "eligibility", "title": f"공고 찾기: {QUERY}", "response": found},
        {"id": "notice", "kind": "notice", "title": f"공고 하나 판정: {notice}", "response": one},
        {"id": "chat", "kind": "chat", "title": chat["question"], "events": parse_sse(call(api, "/api/chat", chat))},
        {"id": "term", "kind": "chat", "title": term["question"], "events": parse_sse(call(api, "/api/chat", term))},
    ]
    items = [{**saved, **i} for i in items]
    try:
        for i in items:
            lines(i)
    except (KeyError, TypeError) as e:
        raise DemoError(f"응답 모양이 달라 화면에 보일 수 없습니다({type(e).__name__}: {e}).") from None
    return [{**i, "sha256": digest(i)} for i in items]


def load(path: Path) -> list[dict]:
    try:
        items = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError) as e:
        raise DemoError(f"저장 파일을 읽지 못했습니다({type(e).__name__}): {path}") from None
    if not items:
        raise DemoError("저장 파일이 비어 있습니다.")
    for i in items:
        if i.get("sha256") != digest(i) or i.get("label") != LABEL or i.get("not_for_evaluation") is not True:
            raise DemoError(f"저장 파일이 손상됐거나 이 도구가 만든 것이 아닙니다: {i.get('id')}")
    return items


# ------------------------------------------------------------------ 재생
def verdict_lines(r: dict) -> list[str]:
    out = [f"[{STATUS[r['verdict']]}] {r.get('title') or r['notice_id']}"]
    out += [f"  - {STATUS[c['status']]}: {c['reason']} (근거: {c.get('evidence') or '없음'})" for c in r.get("conditions", [])]
    if r.get("detail_url"):
        out.append(f"  원문: {r['detail_url']}")
    return out


def lines(item: dict) -> list[str]:
    """항목 하나를 화면에 보일 줄로. 터미널과 HTML이 같이 쓴다."""
    if item["kind"] == "eligibility":
        d = item["response"]
        out = [f"판정한 공고 {d['evaluated']}건: " + ", ".join(f"{STATUS.get(k, k)} {v}" for k, v in d["counts"].items())]
        for r in d["results"]:
            out += verdict_lines({**r, "conditions": []})
        return out
    if item["kind"] == "notice":
        return verdict_lines(item["response"]["result"])
    out, answer = [], ""
    for e in item["events"]:
        t = e.get("type")
        if t == "verdict":
            out += verdict_lines(e)
        elif t == "requirement":
            out.append(f"  - {STATUS[e['status']]}: {e['reason']} (근거: {e.get('evidence') or '없음'})")
        elif t == "definition":
            out.append(f"  용어: {e.get('term')} · {e.get('law')} {e.get('article_no') or ''}")
        elif t == "banner":
            out.append(f"  안내: {e.get('text')}")
        elif t == "token":
            answer += e.get("text", "")
    if answer:
        out += ["답변:", *answer.splitlines()]
    done = item["events"][-1]
    provider = done.get("provider")
    out.append(f"답변 모델: {'없음(규칙 문장)' if provider in (None, 'rule_template') else provider}")
    return out


def banner(item: dict) -> str:
    return f"{LABEL} · {item['saved_at'][:16].replace('T', ' ')}에 저장 · 실시간 결과가 아님 · 평가 점수에 쓰지 않음"


def footer(item: dict) -> str:
    dates = ", ".join(f"{k} {str(v)[:10]}" for k, v in (item.get("data_as_of") or {}).items())
    return f"공고 수집일: {dates or '모름'}. {item.get('disclaimer', '')}"


def to_html(items: list[dict]) -> str:
    e = html.escape
    body = "".join(f"<details open><summary>{e(i['title'])}</summary><p class=tag>{e(banner(i))}</p><pre>{e(chr(10).join(lines(i)))}</pre></details>"
                   for i in items)
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{LABEL} · 지원각 데모</title><style>
body{{font:18px/1.6 "Malgun Gothic",sans-serif;margin:0;color:#1a1a1a;background:#fff}}
header{{position:sticky;top:0;background:#b00020;color:#fff;padding:12px 24px;font-weight:700}}
main{{max-width:1100px;margin:0 auto;padding:16px 24px}}
summary{{font-size:22px;font-weight:700;cursor:pointer;padding:8px 0}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;background:#f5f5f5;padding:16px}}
.tag{{color:#b00020;font-weight:700;margin:4px 0}}</style>
<header>{e(banner(items[0]))}</header><main><h1>지원각 데모</h1><p>{e(PROFILE_TEXT)}</p>{body}<p>{e(footer(items[0]))}</p></main></html>"""


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="로컬 API를 불러 응답을 저장한다")
    b.add_argument("--api", default="http://127.0.0.1:8000")
    b.add_argument("--notice", help="상담·판정에 쓸 공고 ID. 비우면 목록의 첫 공고")
    b.add_argument("--out", type=Path, default=DEFAULT)
    r = sub.add_parser("replay", help="저장한 응답을 다시 보여 준다(네트워크 없음)")
    r.add_argument("--file", type=Path, default=DEFAULT)
    r.add_argument("--id", help="하나만 보기: list, notice, chat, term")
    r.add_argument("--html", type=Path, help="터미널 대신 HTML 파일로 쓴다")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "build":
            items = build(a.api, a.notice)
            a.out.parent.mkdir(parents=True, exist_ok=True)
            a.out.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8")
            print(f"저장 {len(items)}건: {a.out}")
            return 0
        items = [i for i in load(a.file) if a.id in (None, i["id"])]
        if not items:
            raise DemoError(f"그런 항목이 없습니다: {a.id}")
        if a.html:
            a.html.write_text(to_html(items), encoding="utf-8")
            print(f"{LABEL} 화면: {a.html}")
        else:
            for i in items:
                print("=" * 72, f"[{banner(i)}]", f"■ {i['title']}", *lines(i), sep="\n")
            print("=" * 72, PROFILE_TEXT, footer(items[0]), sep="\n")
        return 0
    except DemoError as e:
        print(f"실패: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
