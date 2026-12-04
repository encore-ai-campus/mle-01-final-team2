#!/usr/bin/env python3
"""3값 자격 판정 정책 일관성 검증: 판정기와 따로 만든 오라클을 조건·논리 라벨에서 비교한다.

기본 자료: eval-20의 조건·논리 라벨. 이미 진단에 사용한 자료이며 새 미사용 홀드아웃 점수로 해석하지 않는다.
오라클: 판정 정책(문서: DECISIONS·evaluator 주석의 정책값)을 판정기 코드를 부르지 않고 다시 구현한 계산기.
  같은 정책을 두 번 구현해 구현 오류를 찾는 N-버전 검증이다. 정책 자체가 옳은지(법 해석)는 사람이 본다.
  - 조건: 지역(지역 사전의 상위 관계를 직접 BFS), 업력(±0.5년 경계는 확인 필요), 기업 유형, 인증. 그 밖은 확인 필요.
  - 요건: 클리니(Kleene) 3값 AND/OR/NOT. 제외 조건은 뒤집는다.
  - 최종 판정 불변식: 정답 요건 중 하나라도 충족이 아니면 '가능'이 아니다.
프로필: 공고마다 그 공고 조건의 경계값으로 만든다(충족·불충족·경계·미입력). 공고당 최대 N개 무작위(시드 고정).

  python tools/verdict_oracle_check.py --out data/eval/verdict_oracle_20261203.json

  --mutants: 경계 0.2년·상위 지역 충족·OR→AND 변이를 격리된 CLI 안에서 시험한다.
  --gold-root data/goldsets/conditions/v1.1/20261126/final30 --gold-split development: 개발용 자료.
  종료 코드: 0=검사 통과, 1=불일치/요청한 변이 미탐지, 2=자료·검증 범위 부족(보고서는 남김).
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import hashlib
import itertools
import json
import random
import sys
import unicodedata
from collections import Counter, deque
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from graphrag import gold_bridge  # noqa: E402
from graphrag import evaluator as judge  # noqa: E402
from graphrag.engine import Engine  # noqa: E402
from graphrag.evaluator import Profile, evaluate_notice  # noqa: E402

SAT, UNSAT, UNK = "SATISFIED", "UNSATISFIED", "UNKNOWN"
NOT = {SAT: UNSAT, UNSAT: SAT, UNK: UNK}
SME = "중소기업"
TODAY = date(2026, 12, 3)


def k3_and(xs):
    if not xs:
        return UNK
    return UNSAT if UNSAT in xs else (SAT if all(x == SAT for x in xs) else UNK)


def k3_or(xs):
    if not xs:
        return UNK
    return SAT if SAT in xs else (UNSAT if all(x == UNSAT for x in xs) else UNK)


def tree(node, st):
    if node["node_type"] == "CONDITION_REF":
        return st.get(node["condition_id"], UNK)
    kids = [tree(c, st) for c in node["children"]]
    op = node["operator"]
    if op == "AND":
        return k3_and(kids)
    if op == "OR":
        return k3_or(kids)
    if op == "NOT":
        return NOT[kids[0]] if len(kids) == 1 else UNK
    return UNK


def ancestors(rg, rid):
    """지역 사전의 상위(WITHIN·MEMBER_OF)를 직접 따라간다. 자기 자신 포함."""
    seen, q = {rid}, deque([(rid, 0)])
    while q:
        current, depth = q.popleft()
        if depth >= 3:  # H2 정책: WITHIN/MEMBER_OF 합계 3 hop. SUT의 경로 함수는 사용하지 않는다.
            continue
        for p, _ in rg.parents.get(current, []):
            if p not in seen:
                seen.add(p)
                q.append((p, depth + 1))
    return seen


def key(s):
    return "".join(unicodedata.normalize("NFKC", str(s)).split()).lower()


def oracle_condition(c, p: Profile, rg, notice=None, today=TODAY):
    a, v = c["attribute"], c["value"]
    if v.get("unsupported"):
        s = UNK
    elif a == "region":
        choices = []
        for t in v.get("concept_ids") or []:
            if t == "REGION:NATIONWIDE":
                choices.append(SAT)
            elif p.region is None or p.region not in rg.nodes or t not in rg.nodes:
                choices.append(UNK)
            elif t in ancestors(rg, p.region):
                choices.append(UNK if rg.is_unreviewed(t) else SAT)  # A-6 기본: 미검수 묶음은 확정하지 않음
            elif p.region in ancestors(rg, t):
                choices.append(UNK)  # 사용자가 더 넓은 지역만 입력
            else:
                choices.append(UNSAT)
        if v.get("unresolved"):
            choices.append(UNK)
        s = k3_or(choices) if choices else UNK
        if v.get("exclude"):
            s = NOT[s]
    elif a == "business_age":
        n, op = v.get("value"), v.get("op")
        kind = c.get("reference_date_type") or "UNKNOWN"
        x = p.business_age_years
        raw_day = c.get('reference_date') if kind == 'SPECIFIC_DATE' else (notice or {}).get({
            'PUBLICATION_DATE': 'published_at', 'APPLICATION_START': 'application_start', 'APPLICATION_END': 'deadline'
        }.get(kind, '__missing__'))
        if kind == 'APPLICATION_START' and not raw_day:
            raw_day = (notice or {}).get('start')
        try:
            ref_day = date.fromisoformat(str(raw_day)[:10]) if raw_day else None
        except ValueError:
            ref_day = None
        if (kind != 'UNKNOWN' and ref_day != today) or x is None or n is None:
            # DECISIONS §9의 보수적 숫자 입력 정책. 정책이 바뀌면 참조 계산도 함께 검토한다.
            s = UNK  # 날짜·현재와 같은 특정일·기준일 이동 입력은 이 프로필 생성기의 검증 범위 밖이다.
        elif abs(x - n) < 0.5:
            s = UNK
        else:
            s = SAT if {"LT": x < n, "LTE": x <= n, "GT": x > n, "GTE": x >= n, "EQ": x == n}[op] else UNSAT
    elif a == "business_type":
        labels = v.get("labels") or []
        others = [x for x in labels if x != SME]
        dec = None if p.business_types is None else {x.strip() for x in p.business_types if x and x.strip()}
        if dec is not None and set(others) & dec:
            s = SAT
        elif SME not in labels:
            s = UNSAT if (others and dec is not None) else UNK
        else:
            s = SAT if p.sme_status == "certified" else UNK  # 상세 입력(sme_facts)은 이 검증에서 넣지 않는다
    elif a == "certification":
        labels = v.get("labels") or []
        if p.certifications is None:
            s = UNK
        else:
            s = SAT if {key(x) for x in labels} & {key(h) for h in p.certifications} else UNSAT
    else:
        s = UNK
    return NOT[s] if c.get("negate") else s


def candidate_values(reqs, rg):
    regions, ages, types, certs = {None}, {None}, {None, ()}, {None, ()}
    sido = [r for r, n in rg.nodes.items() if n.get("level") == "SIDO"]
    for r in reqs:
        for c in r["conditions"]:
            a, v = c["attribute"], c["value"]
            if a == "region":
                for t in v.get("concept_ids") or []:
                    regions.add(t)
                    kids = [k for k, ps in rg.parents.items() if any(pp == t for pp, _ in ps)]
                    if kids:
                        regions.add(sorted(kids)[0])
                    ups = [pp for pp, _ in rg.parents.get(t, [])]
                    if ups:
                        regions.add(sorted(ups)[0])
                    unrelated = next((s for s in sorted(sido) if t not in ancestors(rg, s) and s not in ancestors(rg, t)), None)
                    if unrelated is not None:
                        regions.add(unrelated)
            elif a == "business_age" and isinstance(v.get("value"), (int, float)):
                n = v["value"]
                ages |= {max(0, n - 1), max(0, n - 0.3), n + 0.3, n + 1}
            elif a == "business_type":
                for lab in v.get("labels") or []:
                    types.add((lab,))
                types.add(("협동조합",))
            elif a == "certification":
                for lab in v.get("labels") or []:
                    certs.add((lab,))
                certs.add(("벤처기업",))
    return sorted(regions, key=str), sorted(ages, key=lambda x: (x is None, x or 0)), sorted(types, key=str), sorted(certs, key=str)


def mutation(name):
    """CLI의 격리된 프로세스 안에서만 잘못된 판정을 주입한다. 소스·정답·설정 파일은 바꾸지 않는다."""
    if name == 'age_margin_02':
        return patch.object(judge, 'BOUNDARY_YEARS', 0.2)
    if name == 'upper_region_satisfied':
        original = judge.region_match
        def wrong(region, targets, rg):
            status, hit = original(region, targets, rg)
            if status == UNK and any(region in rg.ancestors(t) for t in targets):
                return SAT, targets[0]
            return status, hit
        return patch.object(judge, 'region_match', wrong)
    if name == 'or_as_and':
        original = judge.combine
        return patch.object(judge, 'combine', lambda op, states: original('AND' if op == 'OR' else op, states))
    return nullcontext()


MUTANTS = ('age_margin_02', 'upper_region_satisfied', 'or_as_and')
SUPPORTED = {'region', 'business_age', 'business_type', 'certification'}


def run_check(gold, eng, *, per_notice=300, seed=20261203, today=TODAY, mutants=False):
    if per_notice < 1:
        raise ValueError('per_notice must be positive')
    gold_bridge.detach(eng.notices)
    rng = random.Random(seed)
    stats, cond_mis, req_mis, inv_bad = Counter(), Counter(), [], []
    per_attr, status_dist = Counter(), Counter()
    skipped, cases, exercised = [], [], []
    conditions_total = conditions_supported = 0
    for nid, g in sorted(gold.items()):
        if nid not in eng.by_id:
            skipped.append({'notice_id': nid, 'reason': 'missing_from_snapshot'})
            continue
        if not g['requirements']:
            skipped.append({'notice_id': nid, 'reason': 'no_gold_requirements'})
            continue
        exercised.append(nid)
        unique = {c['cond_id']: c for req in g['requirements'] for c in req['conditions']}
        conditions_total += len(unique)
        conditions_supported += sum(c['attribute'] in SUPPORTED and not c['value'].get('unsupported') for c in unique.values())
        base = dict(eng.by_id[nid])
        n = {**base, "gold_requirements": g["requirements"], "text_requirements": "reviewed"}
        n.pop("review_stale", None)
        regs, ages, types, certs = candidate_values(g["requirements"], eng.rg)
        combos = list(itertools.product(regs, ages, types, certs, (None, "certified")))
        rng.shuffle(combos)
        for reg, age, bt, ce, sme in combos[:per_notice]:
            p = Profile(region=reg, business_age_years=age, business_types=None if bt is None else list(bt),
                        certifications=None if ce is None else list(ce), sme_status=sme)
            r = evaluate_notice(n, p, eng.rg, today=today)
            got = {c.cond_id: c.status for c in r["conditions"]}
            stats["pairs"] += 1
            oracle_requirements = {}
            oracle_conditions = {}
            for req in g["requirements"]:
                exp_st = {}
                for c in req["conditions"]:
                    e = oracle_condition(c, p, eng.rg, n, today)
                    exp_st[c["cond_id"]] = e
                    oracle_conditions[c['cond_id']] = e
                    stats["conditions"] += 1
                    per_attr[(c["attribute"], "total")] += 1
                    status_dist[(c['attribute'], e)] += 1
                    if got.get(c["cond_id"]) != e:
                        per_attr[(c["attribute"], "mismatch")] += 1
                        cond_mis[(nid, c["cond_id"], c["attribute"], e, got.get(c["cond_id"]))] += 1
                exp_req = tree(req["logic_tree"], exp_st)
                # C-5: 본문의 가정한 다중 조건으로 충족을 확정하지 않는다.
                if exp_req == SAT and req.get('logic_basis') == 'assumed' and len(req['conditions']) > 1:
                    exp_req = UNK
                oracle_requirements[req['req_id']] = exp_req
                got_req = next((x["status"] for x in r["requirements"] if x["req_id"] == req["req_id"]), None)
                stats["requirements"] += 1
                if exp_req != got_req:
                    req_mis.append({"notice": nid, "req": req["req_id"], "oracle": exp_req, "judge": got_req, "profile": p.__dict__})
            if r["verdict"] == "ELIGIBLE" and any(s != SAT for s in oracle_requirements.values()):
                inv_bad.append({"notice": nid, "why": "정답 요건이 충족이 아닌데 가능", "profile": p.__dict__})
            stats["verdict:" + r["verdict"]] += 1
            if mutants:
                cases.append((n, p, oracle_conditions, oracle_requirements))
    mutation_results = {}
    for name in MUTANTS if mutants else ():
        changed_conditions = changed_requirements = 0
        with mutation(name):
            for notice, profile, expected_conditions, expected_requirements in cases:
                result = evaluate_notice(notice, profile, eng.rg, today=today)
                got = {c.cond_id: c.status for c in result['conditions']}
                reqs = {q['req_id']: q['status'] for q in result['requirements']}
                changed_conditions += sum(got.get(cid) != value for cid, value in expected_conditions.items())
                changed_requirements += sum(reqs.get(rid) != value for rid, value in expected_requirements.items())
        mutation_results[name] = {'condition_mismatch': changed_conditions, 'requirement_mismatch': changed_requirements,
                                 'detected': bool(changed_conditions or changed_requirements)}
    complete = bool(gold) and not skipped and len(exercised) == len(gold) and bool(stats['pairs'])
    baseline_passed = not cond_mis and not req_mis and not inv_bad
    mutants_passed = all(x['detected'] for x in mutation_results.values()) if mutants else True
    out = {
        "as_of": today.isoformat(), 'seed': seed, 'per_notice': per_notice,
        'requested_notices': len(gold), 'evaluated_notices': len(exercised),
        'skipped_notice_count': len(skipped), 'skipped_notices': skipped, 'coverage_complete': complete,
        'unique_conditions': conditions_total, 'oracle_supported_unique_conditions': conditions_supported,
        'oracle_unsupported_unique_conditions': conditions_total - conditions_supported,
        'coverage_limit': '조건·논리 라벨에 대한 정책 일관성 검사. 사람이 직접 판정한 실제 자격 정확도가 아님. 날짜·정확한 개시일·대표자 연령·근로자 수·매출·상세 SME 사실·인증 만료 입력은 프로필 생성 범위 밖.',
        'verdict_scope': '본문을 전부 검수했다고 가정한 시험 결과. 실제 서비스의 신청 가능 판정이나 완전한 최종 판정 정답 비교가 아님.',
        "pairs": stats["pairs"], "conditions_checked": stats["conditions"], "requirements_checked": stats["requirements"],
        "condition_mismatch": sum(cond_mis.values()), "requirement_mismatch": len(req_mis), "invariant_violations": len(inv_bad),
        "per_attribute": {f"{k[0]}:{k[1]}": v for k, v in sorted(per_attr.items())},
        'oracle_status_distribution': {f'{k[0]}:{k[1]}': v for k, v in sorted(status_dist.items())},
        "verdicts": {k[8:]: v for k, v in stats.items() if k.startswith("verdict:")},
        "condition_mismatch_examples": [{"notice": k[0], "cond": k[1], "attribute": k[2], "oracle": k[3], "judge": k[4], "count": v}
                                        for k, v in cond_mis.most_common(30)],
        "requirement_mismatch_examples": req_mis[:20], "invariant_examples": inv_bad[:10],
        'mutations': mutation_results, 'baseline_passed': baseline_passed,
        'validation_passed': complete and baseline_passed and mutants_passed,
    }
    # 기본 결과에 불일치가 있으면 변이 탐지 수를 성공 근거로 쓰지 않는다.
    if not baseline_passed and mutants:
        out['validation_passed'] = False
        out['mutation_interpretation'] = '기본 판정과 참조 계산이 불일치하므로 변이 탐지 수를 성공 근거로 해석하지 않음'
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--gold-root', type=Path, default=ROOT/'data/eval')
    ap.add_argument('--gold-split', default='eval20_gold_v12')
    ap.add_argument('--as-of', type=date.fromisoformat, default=TODAY)
    ap.add_argument('--per-notice', type=int, default=300)
    ap.add_argument('--seed', type=int, default=20261203)
    ap.add_argument('--mutants', action='store_true', help='격리된 CLI 프로세스에서 잘못된 규칙 3개를 주입해 탐지 여부 확인')
    ap.add_argument('--out', type=Path)
    a = ap.parse_args(argv)
    if a.per_notice < 1:
        ap.error('--per-notice must be positive')
    expected_files = [a.gold_root/a.gold_split/name for name in ['reviewed_condition_gold.jsonl', 'reviewed_logic_gold.jsonl']]
    missing_files = [str(path) for path in expected_files if not path.is_file()]
    source_files = [Path(__file__), ROOT/'tools/graphrag/evaluator.py', ROOT/'tools/graphrag/gold_bridge.py', *expected_files]
    hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in source_files if path.is_file()}
    gold = gold_bridge.load(a.gold_root, (a.gold_split,))
    result = run_check(gold, Engine(as_of=a.as_of), per_notice=a.per_notice, seed=a.seed, today=a.as_of, mutants=a.mutants)
    unchanged = all(path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == hashes[str(path)]
                    for path in source_files if str(path) in hashes)
    result.update(goldset=str(a.gold_root/a.gold_split), missing_source_files=missing_files,
                  source_sha256=hashes, source_unchanged_during_run=unchanged)
    if missing_files:
        result.update(coverage_complete=False, validation_passed=False)
    if not unchanged:
        result['validation_passed'] = False
    out = result
    print(json.dumps({k: v for k, v in out.items() if not k.endswith("examples")}, ensure_ascii=False, indent=1))
    for x in out["condition_mismatch_examples"][:15]:
        print("  조건 불일치", x)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return 2 if not out['coverage_complete'] else 0 if out['validation_passed'] else 1


if __name__ == "__main__":
    raise SystemExit(main())
