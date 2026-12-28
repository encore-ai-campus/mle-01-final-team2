"""공고 찾기 결과 위의 '이것 하나만 답하면' 질문 하나를 고른다(2026-12-28).

비어 있는 조건마다 답이 될 값을 실제로 넣어 다시 판정하고, 화면의 '기본 조건 확인 필요'가 몇 건 줄어드는지 센다.
빈칸 수로 어림하지 않는 까닭(운영 자료로 확인): 업력만 비어 있는 공고도 사람이 원문을 봐야 하는 조건이 남아 있으면 업력을 넣어도
정해지지 않는다. 거꾸로 이미 정해졌던 공고가 답 때문에 확인 필요로 돌아가기도 해서, 그만큼을 뺀 순감소로 센다.

- `fewer`: 어떤 답을 골라도 적어도 이만큼 줄어드는 건수(가장 적게 줄어드는 답 기준). 최댓값은 주지 않는다. '창업 전'·'일반인'을 고르면
  화면이 개인 공고만 남겨 목록 자체가 줄기 때문이다
- 소재지가 비어 있으면 늘 소재지를 먼저 묻는다. 거의 모든 공고가 보고 다른 지역 공고를 빼는 기준이라서다. 답의 가짓수가 많아
  줄어드는 건수는 세지 않고 소재지를 보는 공고 수(`notices`)만 준다
- 판정 규칙은 바꾸지 않는다. 읽기만 하고 아무것도 저장하지 않는다
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from tools.graphrag.evaluator import NEEDS_CHECK, basic_conditions_met, missing_inputs

MIN_SHOWN = 3  # 가장 적게 줄어드는 답이 이보다 적으면 묻지 않는다
# 공고가 흔히 쓰는 기준값과 그 사이 값. '7년 이내'에 딱 7년처럼 기준에 걸린 답은 기준일에 따라 갈려 덜 정해지므로 기준값도 넣는다
AGES = (0, 1, 2, 3, 5, 7, 8, 10, 15, 20)
FOUNDER = (18, 25, 32, 37, 39, 42, 47, 55, 62, 70)
STAFF = (0, 2, 4, 7, 9, 20, 45, 80, 150, 250, 400, 1200)
REVENUE = (3e7, 9e7, 2e8, 7e8, 2e9, 7e9, 2e10, 9e10, 3e11)


def _each(field: str, values) -> list[dict]:
    return [{field: v} for v in values]


def answers() -> dict[str, tuple[set[str], list[dict]]]:
    """질문 이름 → (판정기가 '비었다'고 알리는 입력 이름들, 넣어 볼 답들). 고르는 답은 화면 조건 칸(web/lib/profile.ts)과 같은 값이다."""
    return {
        "stage": ({"business_age", "pre_founder"},
                  [{"pre_founder": True}, *({"pre_founder": False, "business_age_years": y} for y in AGES)]),
        "founder_age": ({"founder_age"}, _each("founder_age", FOUNDER)),
        "applicant_type": ({"applicant_type"}, _each("applicant_type", (
            [x] for x in ("일반기업", "1인 창조기업", "일반인", "대학생", "대학", "연구기관", "청소년")))),
        "sme_status": ({"sme_status"}, _each("sme_status", ("certified", "expected"))),
        "business_types": ({"business_type"}, _each("business_types", (
            [], *([x] for x in ("협동조합", "사회적협동조합", "소셜벤처기업", "중견기업", "소상공인"))))),
        "certifications": ({"certification"}, _each("certifications", (
            [], *([x] for x in ("벤처기업", "이노비즈", "메인비즈", "기업부설연구소", "여성기업", "장애인기업", "사회적기업",
                                "예비사회적기업", "마을기업", "예비마을기업", "자활기업"))))),
        "employees": ({"employee_count"}, _each("employees", STAFF)),
        "revenue": ({"revenue"}, _each("revenue_krw", REVENUE)),
    }


def undecided(result: dict) -> bool:
    """화면의 '기본 조건 확인 필요'."""
    return result["verdict"] == NEEDS_CHECK and not basic_conditions_met(result)


def _parts_of(region: str, rg) -> list[dict]:
    """시·도 안의 시·군·구. 시·도 전체를 고른 신청자가 더 자세히 답할 수 있는 값."""
    if not region.endswith("00000000"):
        return []
    return _each("region", sorted(r for r in rg.nodes if r.startswith(region[:-8]) and r != region and len(r) == len(region)))


def pick(shown: list[dict], profile, rg, judge: Callable[[str, object], dict]) -> dict | None:
    """shown: 지금 화면에서 센 공고의 판정. judge(공고 id, 프로필) → 판정. 물을 것이 없으면 None."""
    need = {r["notice_id"]: missing_inputs(r) for r in shown if undecided(r)}
    if not profile.region:
        n = sum("region" in m for m in need.values())
        return {"field": "region", "notices": n, "fewer": None} if n else None
    options = answers()
    if parts := _parts_of(profile.region, rg):
        options["region_detail"] = ({"region_detail"}, parts)

    found = []  # (가장 적게 정해지는 답의 건수, 질문, 비어 있는 공고 수, 답마다 (프로필, 정해지는 건수))
    for name, (fields, values) in options.items():
        ids, gains = [i for i, m in need.items() if m & fields], []
        for v in values:
            p = replace(profile, **v)
            n = sum(not undecided(judge(i, p)) for i in ids) if len(ids) >= MIN_SHOWN else 0
            if n < MIN_SHOWN:  # 이 답이면 거의 정해지지 않는 질문이라 나머지 답은 넣어 보지 않는다
                break
            gains.append((p, n))
        else:
            found.append((min(n for _, n in gains), name, len(ids), gains))

    decided = [r["notice_id"] for r in shown if not undecided(r)]
    best = None
    for least, name, notices, gains in sorted(found, key=lambda x: -x[0]):
        if best and least <= best["fewer"]:
            break  # 되돌아가는 공고를 빼면 더 작아지기만 한다
        # 시·도 전체로 이미 정해진 공고는 그 안의 시·군·구로 좁혀도 그대로여서 다시 보지 않는다(운영 자료로 확인, 답이 수십 가지라 느리다)
        back = [] if name == "region_detail" else decided
        fewer = min(n - sum(undecided(judge(i, p)) for i in back) for p, n in gains)
        if fewer >= MIN_SHOWN and (best is None or fewer > best["fewer"]):
            best = {"field": name, "notices": notices, "fewer": fewer}
    return best
