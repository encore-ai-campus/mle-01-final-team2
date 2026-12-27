"""회사명 → 공개된 기업 기본정보(지역·설립일·직원 수·중소기업 여부). 내 기업 조건을 채우는 데만 쓴다. 저장하지 않는다.

출처: 공공데이터포털 '금융위원회_기업기본정보' 기업개요조회(https://www.data.go.kr/data/15043184/openapi.do, 무료).
칸 이름은 그 페이지의 명세(2026-12-27 확인)를 따른다. 키(CORP_INFO_API_KEY)는 활용신청을 해야 쓸 수 있고, 없으면 기능을 끈다.
- 법인만 있다. 개인사업자와 예비창업자는 나오지 않는다.
- 대표자 이름·전화번호·사업자등록번호도 오지만 읽지 않고 버린다(필요 없는 정보는 받지 않는 것처럼 다룬다).
- 값은 최신이 아닐 수 있고 설립일은 사업 개시일과 다를 수 있다. 그래서 사용자가 하나씩 확인한 뒤에만 입력칸에 들어간다.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any
from urllib.parse import unquote

log = logging.getLogger("jiwongak.company")
URL = "https://apis.data.go.kr/1160100/service/GetCorpBasicInfoService_V2/getCorpOutline_V2"
ROWS, LIMIT = 50, 10  # 한 회사가 여러 시점의 행으로 온다: 넉넉히 받아 회사마다 가장 새 행만 남긴다
OLD_SIDO = {"강원도": "강원특별자치도", "전라북도": "전북특별자치도", "제주도": "제주특별자치도", "세종시": "세종특별자치시",
            "광주광역시": "전남광주통합특별시", "광주": "전남광주통합특별시", "전라남도": "전남광주통합특별시", "전남": "전남광주통합특별시"}


class CompanyInfoError(Exception):
    """조회하지 못했다. code만 담는다(키·주소·회사명은 넣지 않는다)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def region_of(address: str | None, rg) -> str | None:
    """주소 앞부분 → 지역 개념 ID. 시·군·구를 하나로 정하지 못하면 시·도까지만, 시·도도 모르면 None."""
    parts = (address or "").split()
    if not parts:
        return None
    name = OLD_SIDO.get(parts[0], parts[0])
    sido = next(iter(rg.find_by_name(name, "SIDO")), None) or rg.sido_abbr.get(name)
    if not sido or sido not in rg.nodes or rg.nodes[sido].get("level") != "SIDO":
        return None
    found, prefix = sido, sido[:len("REGION:") + 2]
    for part, level in zip(parts[1:3], ("SIGUNGU", "GU")):
        hit = [r for r in rg.find_by_name(part, level) if r.startswith(prefix)]
        if len(hit) != 1:
            break
        found, prefix = hit[0], hit[0][:len("REGION:") + 4]
    return found


def _day(v: Any) -> str | None:
    s = re.sub(r"\D", "", str(v or ""))
    try:
        d = date(int(s[:4]), int(s[4:6]), int(s[6:8])) if len(s) == 8 else None
    except ValueError:
        return None
    return d.isoformat() if d and d.year >= 1880 and d <= date.today() else None


def _count(v: Any) -> int | None:
    s = str(v or "").replace(",", "").strip()
    return int(s) if s.isdigit() and int(s) > 0 else None  # 0은 '모름'으로 오는 일이 있어 쓰지 않는다


def _rows(body: Any) -> list[dict]:
    items = ((body.get("response") or body).get("body") or {}).get("items") if isinstance(body, dict) else None
    item = items.get("item") if isinstance(items, dict) else None  # 결과가 없으면 items가 빈 글자로 온다
    return [r for r in (item if isinstance(item, list) else [item]) if isinstance(r, dict)]


def _key(name: str) -> str:
    return re.sub(r"\(주\)|㈜|주식회사|\s", "", name).lower()


def short_address(v: Any) -> str | None:
    """시·군·구까지만 남긴다(도로명·동은 버린다)."""
    parts = str(v or "").split()[:3]
    keep = parts[:1] + [p for p in parts[1:] if p[-1] in "시군구"]
    return " ".join(keep) or None


def to_companies(rows: list[dict], name: str, rg) -> list[dict]:
    """응답 행 → 화면에 보일 후보. 회사(법인등록번호)마다 가장 새 행, 이름이 똑같은 회사 먼저."""
    newest: dict[str, dict] = {}
    for r in rows:
        k = str(r.get("crno") or "").strip() or f"{r.get('corpNm')}|{r.get('enpBsadr')}"
        if r.get("corpNm") and (k not in newest or str(r.get("lastOpegDt") or "") > str(newest[k].get("lastOpegDt") or "")):
            newest[k] = r
    out = []
    for r in newest.values():
        address = short_address(r.get("enpBsadr"))
        rid = region_of(address, rg)
        out.append({"name": str(r["corpNm"]).strip()[:100], "address": address, "region": rid,
                    "established_on": _day(r.get("enpEstbDt")), "employees": _count(r.get("enpEmpeCnt")),
                    "is_sme": {"Y": True, "N": False}.get(str(r.get("smenpYn") or "").strip().upper()),
                    "industry": str(r.get("sicNm") or "").strip()[:100] or None, "as_of": _day(r.get("lastOpegDt"))})
    return sorted(out, key=lambda c: (_key(c["name"]) != _key(name), len(c["name"]), c["name"], c["address"] or ""))[:LIMIT]


def search(name: str, key: str, rg, client: Any = None) -> list[dict]:
    """회사명으로 찾는다. 재시도하지 않는다(사용자가 다시 누른다)."""
    import httpx

    params = {"serviceKey": unquote(key), "pageNo": 1, "numOfRows": ROWS, "resultType": "json", "corpNm": name}
    try:
        r = (client or httpx).get(URL, params=params, timeout=10)
    except httpx.HTTPError as e:
        log.warning("company info: %s", type(e).__name__)  # 예외 글에는 키가 든 주소가 있어 종류만 남긴다
        raise CompanyInfoError("UNAVAILABLE") from None
    try:
        body = r.json()
    except ValueError:
        body = None
    head = (body.get("OpenAPI_ServiceResponse") or {}).get("cmmMsgHeader") if isinstance(body, dict) else None
    code = str((head or {}).get("returnReasonCode") or "")
    if r.status_code != 200 or body is None or head:
        log.warning("company info: HTTP %s code %s", r.status_code, code or "-")
        raise CompanyInfoError("QUOTA" if code in ("22", "23") else "KEY" if code in ("20", "30", "31") else "UNAVAILABLE")
    top = body.get("response") or body
    result = str((top.get("header") or {}).get("resultCode") or "00")
    if result not in ("00", "0", "03"):  # 03 = 자료 없음
        log.warning("company info: result %s", result[:10])
        raise CompanyInfoError("UNAVAILABLE")
    return to_companies(_rows(body), name, rg)
