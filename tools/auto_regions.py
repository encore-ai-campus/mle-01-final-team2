"""세 번 읽은 초안의 지역 조건을 공고 제목과 맞춰 고쳐 읽는다. 모델을 부르지 않는다. 로컬 실험, 운영에서 부르지 않는다.

1. '도내 본사', '시흥시 대야동'처럼 지역 이름 뒤에 시설·관내·동 이름만 붙은 값은 앞의 지역으로 읽는다. 다른 말이 남으면 그대로 둔다.
2. '도내'·'관내'와 이름이 겹치는 시·군·구('서구')는 공고 제목의 지역으로 푼다.
3. 두 초안이 같은 지역을 필수로 읽었고 제목의 지역과도 맞는데, 나머지 하나가 지역이나 논리를 빠뜨렸으면 채운다.
"""
from __future__ import annotations

import re

from tools import auto_close as ac
from tools import auto_close_vote as av
from tools import auto_review as ar

# 지역 이름 뒤에 남아도 지역이 달라지지 않는 말
REST = re.compile(r"^(?:\s|[,·ㆍ/()]|내|관내|지역|소재지?|소재한|에|의|본사|본점|주사무소|공장|연구소|지사|지점|사업장|사무소|사업자등록|기업|업체"
                  r"|또는|및|등|[가-힣]{1,4}[동읍면리](?=\s|$|,)|자유무역지역|산업단지|농공단지)*$")
KEEP = re.compile(r"제외|외\s*지역|이외|않|아닌|^타\s")
IN_SIDO = re.compile(r"^도\s*내")
IN_CITY = re.compile(r"^(?:관|시|군|구)\s*내")
NO_LIMIT = re.compile(r"(?:소재지?|지역)\s*제한\s*(?:이\s*)?없")


def title_regions(row: dict) -> tuple[str | None, str | None]:
    """제목 '[경기] 수원시 …'의 (시·도, 시·군·구). 하나로 정해지지 않으면 None."""
    title = ((row.get("notice_meta") or {}).get("title") or row.get("title") or "").strip()
    m = re.match(r"\[([^\]]+)\]\s*(.*)", title)
    head, rest = (m.group(1).strip(), m.group(2)) if m else ("", title)
    sido = head if head and ar._region(head) else None
    first = (rest.split() or [""])[0]
    if not re.fullmatch(r"[가-힣]{1,5}[시군구]", first):
        return sido, None
    name = f"{sido} {first}" if sido else first
    return sido, name if ar._region(name) else None


def place(value: object, row: dict) -> object:
    """지역 값 하나를 행정구역 이름으로 바꾼다. 풀 수 없으면 받은 값 그대로."""
    s = str(value).strip()
    if s.startswith("REGION:") or ar._region(s):
        return s
    if KEEP.search(s):
        return value
    sido, city = title_regions(row)
    if IN_SIDO.match(s) and sido and REST.match(IN_SIDO.sub("", s)):
        return sido
    if IN_CITY.match(s) and REST.match(IN_CITY.sub("", s)):
        return city or value
    words = s.split()
    for n in range(len(words), 0, -1):
        head = " ".join(words[:n])
        if not REST.match(" ".join(words[n:])):
            continue
        for name in dict.fromkeys((head, re.sub(r"(?:지역|관내|내)$", "", head).strip())):
            if name and ar._region(name):
                return name
            if name and sido and ar._region(f"{sido} {name}"):
                return f"{sido} {name}"
    return value


def _fix(c: dict, row: dict) -> dict:
    x, v = ac.as_candidate(c) if "field" in c else c, c.get("value")
    if ar.group(x) != "LOCATION" or c.get("condition_type") != "ELIGIBILITY" or c.get("operator") not in ("IN", "EQ") or v in (None, "") or isinstance(v, dict):
        return c
    new = list(dict.fromkeys(place(i, row) for i in v)) if isinstance(v, list) else place(v, row)
    return c if new == v else {**c, "value": new}


def _is_region(c: dict) -> bool:
    return c["field"] == "BUSINESS_LOCATION" and c["condition_type"] == "ELIGIBILITY"


def _codes(c: dict) -> tuple | None:
    return ar.canon_values(ac.as_candidate(c)) if _is_region(c) and c.get("operator") in ("IN", "EQ") else None


def _required_regions(draft: dict) -> dict[tuple, dict]:
    keys: dict[str, set] = {}
    for c in draft["gold_conditions"]:
        keys.setdefault(c["gold_condition_id"], set()).update({av.key(c)} - {None})
    must = set().union(*(av.required(t, keys) for t in draft["gold_logic_roots"]), set())
    return {av.key(c): c for c in draft["gold_conditions"] if _is_region(c) and c.get("operator") in ("IN", "EQ") and av.key(c) in must}


def _fill(d: dict, a: dict, b: dict, own: dict, here: tuple) -> dict:
    """다른 두 초안(a, b)이 똑같이 필수로 읽은 지역을 이 초안이 빠뜨렸으면 채운다."""
    same = [k for k in a if k in b and here and av.inside(k[3], here)]
    if len(same) != 1 or same[0] in own:
        return d
    c, mine = a[same[0]], [q for q in d["gold_conditions"] if _is_region(q)]
    hit = [q for q in mine if av.key(q) == same[0]]
    if not mine:  # 지역을 아예 빠뜨렸다
        if any(q["gold_condition_id"] == c["gold_condition_id"] for q in d["gold_conditions"]):
            return d
        ref = {"node_type": "CONDITION_REF", "condition_id": c["gold_condition_id"]}
        return {**d, "gold_conditions": d["gold_conditions"] + [c], "gold_logic_roots": d["gold_logic_roots"] + [ref]}
    if hit and not d["gold_logic_roots"]:  # 지역은 읽고 논리만 적지 않았다
        return {**d, "gold_logic_roots": [{"node_type": "CONDITION_REF", "condition_id": hit[0]["gold_condition_id"]}]}
    if len(mine) == 1 and av.key(mine[0]) is None and ar.overlaps(ar.span(mine[0]), ar.span(c)):  # 같은 자리를 읽었지만 이름이 풀리지 않는다
        return {**d, "gold_conditions": [{**q, "operator": c["operator"], "value": c["value"]} if q is mine[0] else q for q in d["gold_conditions"]]}
    return d


def prepare(row: dict, recs: list[dict | None]) -> tuple[dict, list[dict | None]]:
    """지역을 고쳐 읽은 (공고, 초안들). 받은 값은 바꾸지 않는다."""
    recs = [{**r, "row": {**r["row"], "gold_conditions": [_fix(c, row) for c in r["row"]["gold_conditions"]]}} if r and r.get("row") else r for r in recs]
    cands, seen = [_fix(c, row) for c in row.get("prefill_candidates") or []], set()
    here = {ar._region(x) for x in title_regions(row) if x}
    good = [r for r in recs if r and r.get("row")]
    for r in good:  # 제목의 지역과 같은 값은 규칙이 찾은 것과 같은 근거로 친다
        for c in r["row"]["gold_conditions"]:
            x = _codes(c)
            if x and len(x) == 1 and x[0] in here and x not in seen:
                seen.add(x)
                cands.append({**ac.as_candidate(c), "extraction_method": "title"})
    if len(good) == 3:
        need = [_required_regions(r["row"]) for r in good]
        for k, r in enumerate(good):
            a, b = [need[j] for j in range(3) if j != k]
            r["row"] = _fill(r["row"], a, b, need[k], tuple(here))
    return {**row, "prefill_candidates": cands}, recs


def unread_region(row: dict, recs: list[dict | None]) -> str | None:
    """원문이 제목 지역의 소재지를 따지는데 지역을 읽은 초안이 둘이 안 되면 그 지역 코드. 그 밖의 기업을 통과시키지 않으려고 쓴다."""
    sido, city = title_regions(row)
    name, text = city or sido, row["source_text"]
    if not name or NO_LIMIT.search(text):
        return None
    said = re.escape(name.split()[-1]) + r"\s*(?:관내|내\s|소재|에\s*(?:소재|사업장|공장|본사))|(?<![가-힣])(?:관내|도내)(?![가-힣]{3})"
    read = sum(any(_codes(c) for c in r["row"]["gold_conditions"]) for r in recs if r and r.get("row"))
    return ar._region(name) if read < 2 and re.search(said, text) else None
