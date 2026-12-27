"""회사명으로 내 기업 조건 채우기(2026-12-27). 공개된 법인 정보를 찾아 후보만 돌려준다. 저장하지 않고, 회사명도 기록에 남기지 않는다.

POST를 쓰는 이유: 회사명이 주소(접속 기록)에 남지 않게 하려고.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..core.config import Settings, get_settings
from ..core.errors import api_error
from ..core.ratelimit import RequestLimiter
from ..dependencies.auth import CurrentUser, get_current_user
from ..services.company_info import CompanyInfoError, search

router = APIRouter(prefix="/api/company-info", tags=["company"])
_limiter = RequestLimiter(per_min=10, per_day=50)  # 개발 계정 한도(하루 10,000번)를 한 사람이 다 쓰지 못하게
_rg = None


class CompanyStatus(BaseModel):
    enabled: bool = Field(description="키(CORP_INFO_API_KEY)가 있어 쓸 수 있는지. 아니면 화면에서 숨긴다")


class CompanySearchIn(BaseModel):
    name: str = Field(min_length=2, max_length=50, description="법인 이름")


class Company(BaseModel):
    name: str
    address: str | None = Field(description="시·군·구까지")
    region: str | None = Field(description="지역 개념 ID. 주소로 정하지 못하면 null")
    established_on: str | None = Field(description="법인 설립일. 사업 개시일과 다를 수 있다")
    employees: int | None
    is_sme: bool | None = Field(description="중소기업 여부. 중소기업확인서가 있다는 뜻은 아니다")
    industry: str | None
    as_of: str | None = Field(description="이 값이 마지막으로 공개된 날")


class CompanySearchOut(BaseModel):
    items: list[Company]


def regions():
    global _rg
    if _rg is None:
        from tools.graphrag.regions import RegionGraph

        _rg = RegionGraph()
    return _rg


@router.get("", response_model=CompanyStatus)
def status(user: CurrentUser = Depends(get_current_user), settings: Settings = Depends(get_settings)) -> dict:
    return {"enabled": settings.corp_info_api_key is not None}


@router.post("/search", response_model=CompanySearchOut)
def search_company(body: CompanySearchIn, user: CurrentUser = Depends(get_current_user), settings: Settings = Depends(get_settings)) -> dict:
    """회사명으로 후보를 찾는다(최대 10곳). 없으면 items=[]."""
    if settings.corp_info_api_key is None:
        raise api_error(503, "COMPANY_INFO_OFF", "회사명으로 찾기는 아직 준비 중입니다. 조건을 직접 넣어 주세요.")
    name = " ".join(body.name.split())
    if len(name) < 2:
        raise api_error(422, "INVALID_NAME", "회사명을 두 글자 이상 넣어 주세요.")
    _limiter.hit(user.user_id)
    try:
        return {"items": search(name, settings.corp_info_api_key.get_secret_value(), regions())}
    except CompanyInfoError as e:
        msg = "오늘 조회할 수 있는 횟수를 넘었습니다." if e.code == "QUOTA" else "회사 정보를 불러오지 못했습니다."
        raise api_error(503, "COMPANY_INFO_UNAVAILABLE", f"{msg} 조건은 직접 넣을 수 있습니다.") from None
