"""전남(구)·광주(구) 묶음의 구성원이 행정안전부 옛 코드(전라남도 46, 광주광역시 29)의 시·군·구와 같은지 본다. 같을 때만 판정에 쓴다."""
import json

import pytest

from tools.graphrag.evaluator import SAT, UNK, UNSAT, Profile, evaluate_condition
from tools.graphrag.regions import REF, RegionGraph

RG = RegionGraph()
OLD = [("REGION_GROUP:GWANGJU_OLD", "REGION:29", 5), ("REGION_GROUP:JEONNAM_OLD", "REGION:46", 22)]


def region(target, prof):
    return evaluate_condition({"cond_id": "r", "attribute": "region", "strength": "soft", "value": {"concept_id": target}}, Profile(region=prof), RG)


@pytest.mark.parametrize("group,prefix,count", OLD)
def test_members_equal_official_old_codes(group, prefix, count):
    old = {i for rid, to in RG.successors.items() if rid.startswith(prefix) and not rid.endswith("00000000") for i in to}
    assert set(RG.groups[group]["members"]) == old and len(old) == count
    assert not RG.is_unreviewed(group)


@pytest.mark.parametrize("group,prefix,count", OLD)
def test_only_members_satisfy(group, prefix, count):
    members = set(RG.groups[group]["members"])
    for rid, n in RG.nodes.items():
        if n["level"] == "SIGUNGU":
            assert region(group, rid).status == (SAT if rid in members else UNSAT), rid
    assert region(group, "REGION:1200000000").status == UNK  # 통합특별시까지만 고르면 어느 쪽인지 모른다


def test_wrong_member_goes_back_to_unknown(tmp_path):
    d = json.loads((REF / "region_groups.json").read_text(encoding="utf-8"))
    d["groups"][0]["members"] = d["groups"][0]["members"][:-1]  # 광산구를 빠뜨리면 전남(구)에 잘못 들어간다
    path = tmp_path / "g.json"
    path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    bad = RegionGraph(groups_path=path)
    assert bad.is_unreviewed("REGION_GROUP:GWANGJU_OLD") and bad.is_unreviewed("REGION_GROUP:JEONNAM_OLD")


def test_region_named_by_one_notice_stays_unreviewed():
    assert RG.is_unreviewed("REGION_GROUP:GYEONGSANG")
    assert region("REGION_GROUP:GYEONGSANG", "REGION:2600000000").status == UNK
