#!/usr/bin/env python3
"""중소벤처24 공고정보 API를 받고(fetch), 고른 공고만 저장소용 파일로 만든다(select). 표준 라이브러리만 쓴다.

- 중소벤처24 공고는 대부분 기업마당 공고를 다시 실은 것이라 전부 넣지 않는다. 고른 기준은 docs/evaluation/EVAL_중소벤처24_중복비교_20261222.md.
- API의 끝나는 날(pblancEndDt)은 접수 마감일이 아니라 사업기간 끝이거나 2099-12-31인 공고가 있다. 원래 사이트에서 확인한 값은
  고른 목록(selection CSV)에 적고, 정리층은 그 값을 쓴다.
- 약 한 달 구간까지 받아진다. 긴 구간은 HTTP 500이 났다(2026-12-22). 인증키는 환경 변수 SMES24_API_KEY(출력하지 않는다).

사용: python tools/collect_smes24.py fetch 20261215 20261223 --out <폴더>
      python tools/collect_smes24.py select --raw <폴더> --selection data/smes24/selection_20261223.csv --out data/smes24/notices.jsonl \\
          --texts data/smes24/site_texts_20261223.json --fetched-at 2026-12-23
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://portal.smes.go.kr/ione-gw/api/pblanc/list"
KEEP = ("pblancSeq", "pblancNm", "detailBsnsNm", "policyCnts", "sportMg", "sportCnts", "sportTrget", "reqstRcept", "refrnc", "sportInsttNm",
        "cntcInsttNm", "bizType", "sportType", "pblancBgnDt", "pblancEndDt", "pblancDtlUrl", "pblancFileUrl", "pblancFileNm", "creatDt", "updDt")


def fetch_rows(start: str, end: str) -> list[dict]:
    key = os.environ.get("SMES24_API_KEY", "").strip()
    if not key:
        sys.exit("SMES24_API_KEY가 없다")
    url = API + "?" + urllib.parse.urlencode({"token": key, "strDt": start, "endDt": end, "html": "no"})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"}), timeout=60) as r:
            body = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:  # 주소에 인증키가 있어 예외를 그대로 보이지 않는다
        sys.exit(f"중소벤처24 API HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        sys.exit(f"중소벤처24 API 실패({type(e).__name__})")
    return (body.get("result") or {}).get("data") or []


def fetch(start: str, end: str, out: Path) -> int:
    rows = fetch_rows(start, end)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{start}_{end}.json").write_text(json.dumps({"result": {"data": rows}}, ensure_ascii=False), encoding="utf-8")
    return len(rows)


def select(raw: Path, selection: Path, out: Path, fetched_at: str, texts: Path | None = None) -> int:
    """고른 목록의 공고만 API 원문 칸 + 사람이 확인한 값(checked)으로 쓴다. 하나라도 원본에 없으면 멈춘다."""
    rows = {}
    for p in sorted(raw.glob("*.json")):
        for r in (json.loads(p.read_text(encoding="utf-8")).get("result") or {}).get("data") or []:
            sn = str(r["pblancSeq"])
            if sn not in rows or str(r.get("updDt") or "") >= str(rows[sn].get("updDt") or ""):
                rows[sn] = r
    with open(selection, encoding="utf-8-sig", newline="") as f:
        picked = list(csv.DictReader(f))
    missing = [s["공고번호"] for s in picked if s["공고번호"] not in rows]
    if missing:
        sys.exit(f"원본에 없는 공고 {len(missing)}건: {missing[:5]}")
    site = json.loads(texts.read_text(encoding="utf-8")) if texts else {}
    lines = []
    for s in picked:
        r = rows[s["공고번호"]]
        lines.append(json.dumps({
            **{k: r.get(k) for k in KEEP},
            "checked": {"application_start": s["접수 시작일"] or None, "application_end": s["접수 마감일"] or None, "close_after": s["목록에서 내리는 날"] or None,
                        "detail_url": html.unescape(s["원문 주소"]), "region": [x for x in s["지역"].split("·") if x], "deadline_source": s["마감일 확인"],
                        **({"site_texts": site[s["공고번호"]]} if s["공고번호"] in site else {})},
            "fetched_at": fetched_at}, ensure_ascii=False))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("start")
    f.add_argument("end")
    f.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("select")
    s.add_argument("--raw", type=Path, required=True)
    s.add_argument("--selection", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--texts", type=Path, help="원래 사이트에서 사람이 옮긴 글(data/smes24/site_texts_20261223.json)")
    s.add_argument("--fetched-at", required=True, help="API를 받은 날(YYYY-MM-DD)")
    a = ap.parse_args()
    n = fetch(a.start, a.end, a.out) if a.cmd == "fetch" else select(a.raw, a.selection, a.out, a.fetched_at, a.texts)
    print(f"{a.cmd}: {n}건")


if __name__ == "__main__":
    main()
