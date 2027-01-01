"""기업마당이 한꺼번에 마감한 공고인지 원문에서 확인한다(2027-01-02 사용자 결정·팀 검토 전).

2027-01-01 밤 기업마당이 지난해의 마감일 없는 공고 756개를 자동으로 마감했다. 모집 중 공고가 절반 넘게 줄면 멈추는 검증(daily.check_cleaned)에
걸려 수집이 두 번 반영되지 않았다. 검증은 그대로 두고, 아래가 모두 맞을 때만 사라진 공고를 마감으로 인정해 비교에서 뺀다.

- 기업마당이 알려 준 전체 건수만큼 서로 다른 공고를 받았다(수집이 덜 된 것이 아니다)
- 마감일이 없는 공고만 뺀다. 마감일이 남았는데 사라진 공고는 계속 '줄어든 것'으로 센다
- 그중 SAMPLE개를 골라 공고 화면을 열었을 때 읽은 것 모두에 '조기마감 사유'가 적혀 있다. 하나라도 없으면 인정하지 않는다
"""
from __future__ import annotations

import json
import random
import re
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

SAMPLE = 30  # 확인할 공고 수. 1초에 하나씩 연다
MIN_READ = 20  # 이만큼은 읽어야 한다. 사이트가 안 열리면 나중에 다시 한다
PAGE = "https://www.bizinfo.go.kr/"
_MARK = re.compile(r"조기마감\s*사유\s*</span>\s*<div[^>]*>\s*[^\s<]")


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "mle-team2-collector/0.1"})
    with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 — PAGE로 시작하는 주소만 연다
        return r.read().decode("utf-8", "replace")


def closed_on_page(html: str, notice_id: str) -> bool | None:
    """공고 화면에 조기마감 사유가 있으면 True, 없으면 False. 그 공고의 화면이 아니면(오류·점검 화면) None."""
    if notice_id.split(":")[-1] not in html or "사업개요" not in html:
        return None
    return bool(_MARK.search(html))


def vanished(prev: Path, now: Path) -> list[dict]:
    """앞 스냅숏에서 모집 중이고 마감일이 없는데 이번 수집에 없는 기업마당 공고."""
    def rows(p: Path) -> list[dict]:
        return [json.loads(x) for x in p.read_text(encoding="utf-8").split("\n") if x.strip()] if p.exists() else []

    here = {n["notice_id"] for n in rows(now) if n.get("is_open")}
    return [n for n in rows(prev) if n.get("source_system") == "BIZINFO" and n.get("is_open") and not n.get("application_end")
            and n["notice_id"] not in here]


def confirm(gone: list[dict], manifest: dict, seed: str, get: Callable[[str], str] = fetch, wait: float = 1.0) -> dict:
    """사라진 공고(gone)를 마감으로 인정할지. {"closed": 인정한 수, "retry": 나중에 다시 할지, ...}"""
    total, unique = manifest.get("totCnt_reported"), manifest.get("unique_pblancId")
    out = {"closed": 0, "retry": False, "vanished": len(gone), "read": 0, "marked": 0}
    if manifest.get("complete") is not True or not total or not unique or unique < total:
        return {**out, "reason": "받은 공고 수가 기업마당이 알려 준 수와 다르다"}
    picked = random.Random(seed).sample(sorted(gone, key=lambda n: n["notice_id"]), min(SAMPLE, len(gone)))
    need, missing = min(MIN_READ, len(picked)), []
    for i, n in enumerate(picked, 1):
        url, mark = str(n.get("detail_url") or ""), None
        for _ in range(2 if url.startswith(PAGE) else 0):
            try:
                mark = closed_on_page(get(url), n["notice_id"])
            except Exception:  # noqa: BLE001 — 사이트가 잠깐 안 열리는 일이 있다. 못 읽은 것으로 센다
                mark = None
            time.sleep(wait)
            if mark is not None:
                break
        out["read"] += mark is not None
        out["marked"] += mark is True
        if mark is False:
            missing.append(n["notice_id"])
            break  # 하나라도 마감이 아니면 더 볼 것이 없다
        if i - out["read"] > len(picked) - need:
            break  # 남은 것을 다 읽어도 모자란다
    if missing:
        return {**out, "reason": f"사라진 공고에 마감 표시가 없다({missing[0]})"}
    if out["read"] < need:
        return {**out, "retry": True, "reason": "공고 화면을 충분히 읽지 못했다"}
    return {**out, "closed": len(gone)}
