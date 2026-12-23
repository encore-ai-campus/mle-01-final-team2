#!/usr/bin/env python3
"""중소벤처24 새 공고를 받아 규칙으로 판단하고, 확실한 것만 자동으로 넣는다(2026-12-23 사용자 결정, 팀 검토 전).

- 넣음: 아래 조건을 모두 통과한 공고. data/smes24/auto.jsonl에 쌓고 정리층(preprocess_notices.clean_smes24)이 읽는다
- 보류: 새 공고 같지만 확실하지 않은 것. 넣지 않고 이유만 data/smes24/auto_report.json에 남긴다
- 뺌: 이미 수집하는 사이트의 글, 마감된 글, 지원사업 모집이 아닌 글
사람 확인이 없으므로 틀리게 넣는 것보다 빠뜨리는 쪽을 고른다. 기준값의 근거는 docs/evaluation/EVAL_중소벤처24_중복비교_20261222.md

사용: python tools/smes24_auto.py              # 최근 14일(키는 환경 변수 SMES24_API_KEY)
      python tools/smes24_auto.py --dry-run    # 파일을 쓰지 않고 결과만 본다
"""
from __future__ import annotations

import argparse
import difflib
import html
import json
import math
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from tools.collect_smes24 import KEEP, fetch_rows  # noqa: E402

DATA = REPO / "data"
SMES = DATA / "smes24"
AUTO, REPORT, CURATED = SMES / "auto.jsonl", SMES / "auto_report.json", SMES / "notices.jsonl"
WINDOW_DAYS = 14
# API의 끝나는 날이 원래 사이트의 접수 마감일과 같았던 사이트(2026-12-23에 37건 확인). 소상공인24·판판대로는 사업기간 끝을 주는 일이 많아 뺐다
TRUSTED_SITES = {"스마트공장": "https://www.smart-factory.kr", "중소기업해외전시포탈": "https://www.smes.go.kr", "SMTECH": "https://www.smtech.go.kr"}
SAME_RATIO, SAME_COVER = 0.80, 0.50  # 제목 유사도 / 제목의 특징 있는 글자가 다른 공고 제목 하나에 들어 있는 비율
MAX_SPAN_DAYS = 183  # 접수 기간이 이보다 길면 사업기간일 수 있다
MIN_TEXT = 100
NOT_SUPPORT = re.compile(r"선정\s*기업\s*대상|설명회|발표\s*자료|신고\s*센터|확인서\s*발급|장기근속|공공임대|특별공급|우선공급|주택|가맹점\s*자격|멘토단")
ALREADY_COLLECTED = re.compile(r"bizinfo\.go\.kr|k-startup\.go\.kr")
_STOP = re.compile(r"공고|모집|안내|신규|참여기업|도입기업|지원사업|지원|사업|추가|신청|년도|20\d\d|(?<!\d)2\d년|년")
_SIDO = {"서울": "서울", "부산": "부산", "대구": "대구", "인천": "인천", "광주": "광주", "대전": "대전", "울산": "울산", "세종": "세종", "경기": "경기",
         "강원": "강원", "충청북도": "충북", "충북": "충북", "충청남도": "충남", "충남": "충남", "전라북도": "전북", "전북": "전북", "전라남도": "전남",
         "전남": "전남", "경상북도": "경북", "경북": "경북", "경상남도": "경남", "경남": "경남", "제주": "제주"}
_NAME = "(?:" + "|".join(sorted(_SIDO, key=len, reverse=True)) + ")"
_UNIT = "(?:특별자치도|특별자치시|광역시|특별시|도)?"
_LOCATED = re.compile(rf"({_NAME}{_UNIT}(?:\s*(?:·|,|/|및|또는|\s)\s*{_NAME}{_UNIT})*)[가-힣,· ]{{0,14}}?(?:소재|지역\s*내|관내)")
_TEXT_END = re.compile(r"(?:접수|신청|모집)\s*기간[^~∼]{0,60}[~∼]\s*(?:['’‘]?(?:20)?([2-9]\d)\s*[.년/-]\s*)?(1[0-2]|0?[1-9])\s*[.월/-]\s*([12]\d|3[01]|0?[1-9])(?!\d)")


def plain(s: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(s or "")))).strip()


def title_key(t: str) -> str:
    """같은 공고인지 볼 제목. 앞의 [지역]·띄어쓰기·흔한 말은 빼되 차수와 연도 숫자는 남긴다(차수가 다르면 다른 공고)."""
    t = re.sub(r"^\s*(\[[^\]]*\]\s*)+", "", plain(t))
    t = re.sub(r"재공고|공고|모집|안내|신규|참여기업|지원계획|시행계획|신청|년도|년", "", t)
    return re.sub(r"[^0-9A-Za-z가-힣]", "", t).lower()


def own_key(t: str) -> str:
    """중소벤처24 안에서 겹치는지 볼 제목. '[LG전자] …'와 '[한솔PNS] …'는 다른 공고라 앞의 [ ]를 남긴다."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", plain(t)).lower()


def years(t: str) -> set[int]:
    """제목의 연도('2026년'·'27년'·"'26년"). 연도가 다르면 비슷한 제목이라도 다른 공고다."""
    return {2000 + int(x) for x in re.findall(r"(?<!\d)20(\d\d)(?!\d)", plain(t))} | {2000 + int(x) for x in re.findall(r"(?<!\d)(2\d)년", plain(t))}


def grams(t: str) -> set[str]:
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", _STOP.sub("", plain(t))).lower()
    return {t[i:i + 2] for i in range(len(t) - 1)}


class Known:
    """이미 있는 공고 제목(기업마당·K-Startup, 마감 포함)."""

    def __init__(self, titles: list[str]):
        self.rows = [(title_key(t), grams(t), plain(t), years(t)) for t in dict.fromkeys(titles) if t]
        self.keys = {r[0] for r in self.rows if r[0]}
        df = Counter(g for r in self.rows for g in r[1])
        n = len(self.rows) or 1
        self.weight = lambda g: max(math.log(n / (1 + df[g])), 0) + 0.1

    def cover(self, a: set[str], b: set[str]) -> float:
        total = sum(map(self.weight, a))
        return sum(map(self.weight, a & b)) / total if total else 0.0

    def similar(self, title: str) -> str | None:
        """같은 공고이거나 상위 공고일 수 있는 제목. 없으면 None."""
        k, g, y = title_key(title), grams(title), years(title)
        sm = difflib.SequenceMatcher(None, "", k)
        for key, gs, t, ty in self.rows:
            if y and ty and not y & ty:
                continue
            if self.cover(g, gs) >= SAME_COVER:
                return t
            if len(gs) >= 6 and self.cover(gs, g) >= 0.9:  # 상위 공고 제목이 통째로 들어 있다
                return t
            sm.set_seq1(key)
            if sm.real_quick_ratio() >= SAME_RATIO and sm.quick_ratio() >= SAME_RATIO and sm.ratio() >= SAME_RATIO:
                return t
        return None


def regions(row: dict) -> list[str]:
    """제목의 시도 이름, 없으면 자격·본문의 '○○ 소재·지역 내'. 못 찾으면 빈 목록(지역 모름: 모든 지역 목록에 보인다)."""
    title = plain(row.get("pblancNm"))
    # '경남형'·'대구지역'은 어디서나, 이름만 있으면 괄호 안이나 맨 앞(연도 뒤)일 때만 지역이다('창업 대전'·'경기 침체'는 지역이 아니다)
    found = re.findall(rf"(?:^|[\s(\[]){_NAME}(?:형|도|지역)|[(\[]{_NAME}(?=[\s)\]])|(?:^|년도?\s){_NAME}(?=\s)(?!\s*(?:침체|회복|부양|활성|둔화|불황))", title)
    names = [re.search(_NAME, x).group(0) for x in found]
    if not names:
        body = " ".join(plain(row.get(k)) for k in ("sportTrget", "policyCnts", "sportCnts", "reqstRcept"))
        m = _LOCATED.search(body)
        if m and not re.search("제외|이외|아닌", body[max(m.start() - 10, 0):m.end() + 10]):  # '서울을 제외한 지역 내'는 서울이 아니다
            names = re.findall(_NAME, re.sub(r"(경기도?\s*)광주", r"\1", m.group(1)))  # 경기도 광주시
    return list(dict.fromkeys(_SIDO[x] for x in names))


def detail_url(row: dict) -> str | None:
    u, base = html.unescape(row.get("pblancDtlUrl") or "").strip(), TRUSTED_SITES.get(row.get("cntcInsttNm") or "")
    if not u or not base:
        return None
    u = base + u if u.startswith("/") else re.sub(r"^http://", "https://", u)
    return u if u.startswith("https://") else None


def _day(s: str | None) -> date | None:
    try:
        return date.fromisoformat((s or "").strip())
    except ValueError:
        return None


def judge(row: dict, known: Known, today: date, *, check_open: bool = True) -> tuple[str, str]:
    """(add | hold | skip, 이유)."""
    title, url = plain(row.get("pblancNm")), html.unescape(row.get("pblancDtlUrl") or "")
    start, end = _day(row.get("pblancBgnDt")), _day(row.get("pblancEndDt"))
    if not title_key(title):
        return "skip", "제목 없음"
    if ALREADY_COLLECTED.search(url) or not (row.get("cntcInsttNm") or "").strip():
        return "skip", "이미 수집하는 사이트의 글이거나 출처 없음"
    if NOT_SUPPORT.search(title):
        return "skip", "새로 신청하는 지원사업이 아님"
    if check_open and end and end < today:
        return "skip", "마감"
    if title_key(title) in known.keys:
        return "skip", "같은 제목이 이미 있음"
    if row["cntcInsttNm"] not in TRUSTED_SITES:
        return "hold", "마감일을 믿기 어려운 사이트"
    if not start or not end:
        return "hold", "접수 날짜 없음"
    if start > end or (end - start).days > MAX_SPAN_DAYS:
        return "hold", "접수 기간이 이상함(사업기간일 수 있음)"
    text = " ".join(plain(row.get(k)) for k in ("policyCnts", "sportTrget", "sportCnts", "reqstRcept"))
    if len(text) < MIN_TEXT:
        return "hold", "본문이 거의 없음"
    for y, m, d in _TEXT_END.findall(text):
        if (int(m), int(d)) != (end.month, end.day) or (y and 2000 + int(y) != end.year):
            return "hold", f"본문의 마감일({int(m)}-{int(d)})이 API와 다름"
    if not detail_url(row):
        return "hold", "원문 주소를 만들 수 없음"
    like = known.similar(title)
    if like:
        return "hold", f"비슷한 공고가 있음: {like[:60]}"
    return "add", ""


def to_record(row: dict, today: date) -> dict:
    return {**{k: row.get(k) for k in KEEP},
            "checked": {"application_start": row["pblancBgnDt"].strip(), "application_end": row["pblancEndDt"].strip(), "close_after": None,
                        "detail_url": detail_url(row), "region": regions(row), "deadline_source": "자동(API 값)"},
            "fetched_at": today.isoformat()}


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").split("\n") if l.strip()] if p.exists() else []


def known_titles(data: Path = DATA) -> list[str]:
    """오늘 받은 기업마당·K-Startup 원본 + 지금 정리층 + 마감 보관소의 제목."""
    out: list[str] = []
    latest = lambda d: (d / "LATEST").read_text(encoding="utf-8").strip() if (d / "LATEST").exists() else None  # noqa: E731
    snap, raw = latest(data / "cleaned"), latest(data / "bizinfo" / "raw")
    files = [data / "archive" / "closed" / "notices.jsonl"]
    files += [data / "cleaned" / snap / "notices.jsonl"] if snap else []
    files += [data / "bizinfo" / "parsed" / raw / "notices.jsonl"] if raw else []
    for p in files:
        out += [r.get("title") for r in _jsonl(p) if r.get("source_system") != "SMES24"]
    kdirs = sorted((data / "kstartup" / "raw").glob("*_full"))
    if kdirs:
        out += [r.get("biz_pbanc_nm") for r in _jsonl(kdirs[-1] / "announcements_all.jsonl")]
    return [t for t in out if t]


def collected_on(data: Path = DATA) -> date | None:
    """비교할 기업마당 원본을 받은 날(raw/LATEST의 앞 8자리)."""
    p = data / "bizinfo" / "raw" / "LATEST"
    try:
        return datetime.strptime(p.read_text(encoding="utf-8").strip()[:8], "%Y%m%d").date()
    except (OSError, ValueError):
        return None


def decide(rows: list[dict], known: Known, before: list[dict], curated: list[dict], today: date) -> tuple[list[dict], dict]:
    """(새 auto.jsonl 내용, 보고서). 앞에 넣은 공고는 이어 가고, 나중에 다른 출처에 같거나 비슷한 제목이 생기면 뺀다."""
    kept = {str(r["pblancSeq"]): r for r in before
            if title_key(r["pblancNm"]) not in known.keys and not known.similar(r["pblancNm"])}
    dropped = len(before) - len(kept)
    mine = {str(r["pblancSeq"]) for r in curated}
    titles = {own_key(r["pblancNm"]) for r in [*curated, *kept.values()]}
    counts, held, added, updated, withdrawn = Counter(), [], [], [], []
    for r in rows:
        sn = str(r["pblancSeq"])
        if sn in mine:
            counts["이미 넣음"] += 1
            continue
        verdict, why = judge(r, known, today)
        if sn in kept and verdict != "add":  # 넣은 뒤 API 값이 바뀌었다. 마감이면 새 마감일로 바꾸고, 확실하지 않게 됐으면 뺀다
            if why == "마감":
                kept[sn] = to_record({**r, "pblancBgnDt": r.get("pblancBgnDt") or kept[sn]["pblancBgnDt"]}, today)
            else:
                del kept[sn]
                withdrawn.append(sn)
        if verdict == "add" and sn not in kept and own_key(r["pblancNm"]) in titles:
            verdict, why = "skip", "목록 안에서 제목이 겹침"
        if verdict == "add":
            rec = to_record(r, today)
            (updated if sn in kept else added).append(sn)
            kept[sn] = rec
            titles.add(own_key(r["pblancNm"]))
        elif verdict == "hold":
            held.append({"공고번호": sn, "공고명": plain(r.get("pblancNm")), "사이트": r.get("cntcInsttNm"), "접수": f"{r.get('pblancBgnDt') or ''}~{r.get('pblancEndDt') or ''}",
                         "이유": why, "주소": html.unescape(r.get("pblancDtlUrl") or "")})
        else:
            counts[why] += 1
    return list(kept.values()), {"received": len(rows), "added": added, "updated": len(updated), "dropped_duplicates": dropped, "withdrawn": withdrawn, "total_auto": len(kept),
                                 "held": held, "skipped": dict(counts)}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=WINDOW_DAYS)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    now = datetime.now(timezone(timedelta(hours=9)))
    today = now.date()
    got = collected_on()
    if not got or (today - got).days > 1:  # 비교할 자료가 오래되면 그 뒤에 올라온 같은 공고를 새 공고로 잘못 본다
        sys.exit(f"비교할 기업마당 자료가 오래됐다({got}). 아무것도 바꾸지 않는다")
    titles = known_titles()
    if len(titles) < 1000:  # 비교할 공고가 없으면 겹치는 글이 모두 새 공고로 보인다
        sys.exit(f"비교할 기존 공고가 너무 적다({len(titles)}건). 아무것도 바꾸지 않는다")
    rows = fetch_rows(f"{today - timedelta(days=a.days):%Y%m%d}", f"{today:%Y%m%d}")
    if not rows:
        sys.exit("중소벤처24 응답이 0건이다. 아무것도 바꾸지 않는다")
    records, rep = decide(rows, Known(titles), _jsonl(AUTO), _jsonl(CURATED), today)
    if not a.dry_run:
        from tools.preprocess_notices import clean_smes24

        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
        check = AUTO.with_name("auto_check.tmp")
        try:  # 정리층에서 읽지 못할 글이 섞이면 전체 수집이 멈춘다. 먼저 바꿔 보고 되면 쓴다
            write(check, text)
            clean_smes24(check, today.isoformat())
        finally:
            check.unlink(missing_ok=True)
        write(AUTO, text)
        write(REPORT, json.dumps({"checked_at": now.isoformat(timespec="seconds"), **rep}, ensure_ascii=False, indent=1))
    print(json.dumps({**{k: rep[k] for k in ("received", "added", "updated", "dropped_duplicates", "withdrawn", "total_auto", "skipped")}, "held": len(rep["held"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
