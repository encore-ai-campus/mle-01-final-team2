"""조건 정답 v1.3 초안: v1.2에 '같은 조건의 다른 언급'(alternate_evidence)과 팀 검토 메모(review_note)만 더한다.

- 조건을 새로 넣거나 값을 바꾸지 않는다. v1.2의 조건 ID·값·근거는 그대로다
- alternate_evidence: 공고 안에서 같은 조건을 다시 말한 곳. 예측이 그 자리를 근거로 내도 같은 조건으로 볼지는 팀이 정한다(정책 1.3.0 후보)
- review_note: 정답 표기가 의심스러운 조건(`condition_miss_analysis_v4.LABEL_DOUBTS`). 고치지 않고 이유만 적는다
- 상태: 초안, 사용자 결정(2026-11-29, 팀 검토 전). 공식 채점(정책 1.2.0)은 v1.2를 쓴다

사용: python tools/build_gold_v13.py [--check]
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_miss_analysis_v4 as ma  # noqa: E402
import evaluate_conditions_v12 as v12  # noqa: E402

SRC = v12.GOLD_DIR
OUT = ROOT / "data/goldsets/conditions/v1.3/20261129/final30/development"

# (공고, 필드, 정답 근거 앞부분) → 다른 언급 문구(원문에서 처음 나오는 자리)
ALTERNATES = {
    ("KSTARTUP:177447", "APPLICANT_ADDRESS", "주민등록등본상"): "서울시 거주",
    ("KSTARTUP:177447", "APPLICANT_AGE", "대표자 및 팀원이"): "만 19~39세",
}
OPEN_QUESTIONS = [
    {"notice_id": "KSTARTUP:176387", "text": "딥테크 분야",
     "question": "이미 정성 요건('피지컬ai 관련 … 딥테크 분야의 혁신적인 기술력을 보유한 …')에 들어 있는 업종 낱말을 업종(INDUSTRY) 조건으로 따로 달지. "
                 "지금은 달지 않는다(규칙 v4가 낸 것은 거짓 양성으로 남는다)"},
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build(src: Path = SRC, out: Path = OUT, write: bool = True) -> dict:
    gold = v12.ev.read_jsonl(src / "reviewed_condition_gold.jsonl")
    rows = copy.deepcopy(gold)
    added, notes, used = [], [], set()
    for r in rows:
        text = r["source_text"]
        for c in r["gold_conditions"]:
            for key, alt in ALTERNATES.items():
                nid, field, head = key
                if r["notice_id"] == nid and c["field"] == field and c["raw_text"].startswith(head):
                    s = text.index(alt)
                    c["alternate_evidence"] = [{"source_field": c["source_field"], "evidence_reference": {"start_char": s, "end_char": s + len(alt)},
                                                "raw_text": alt}]
                    added.append({"notice_id": nid, "gold_condition_id": c["gold_condition_id"], "alternate": alt})
                    used.add(key)
            why = ma.doubt(r["notice_id"], c["raw_text"])
            if why:
                c["review_note"] = why
                notes.append({"notice_id": r["notice_id"], "gold_condition_id": c["gold_condition_id"], "raw_text": c["raw_text"][:60], "note": why})
    missing = set(ALTERNATES) - used
    if missing:
        raise ValueError(f"다른 언급을 붙일 정답 조건이 없다: {sorted(missing)}")
    manifest = {"version": "1.3-draft", "created_at": date.today().isoformat(),
                "status": "초안, 사용자 결정(2026-11-29, 팀 검토 전). 조건·값은 v1.2와 같고 alternate_evidence·review_note만 더했다. 공식 채점은 v1.2",
                "source": {"dir": src.relative_to(ROOT).as_posix(), "reviewed_condition_gold.jsonl": sha(src / "reviewed_condition_gold.jsonl"),
                           "reviewed_logic_gold.jsonl": sha(src / "reviewed_logic_gold.jsonl")},
                "notices": len(rows), "conditions": sum(len(r["gold_conditions"]) for r in rows),
                "alternate_evidence": added, "review_notes": notes, "open_questions": OPEN_QUESTIONS,
                "decisions_doc": "docs/evaluation/REPORT_조건추출_v4놓친조건분석_v0.1.md"}
    if write:
        out.mkdir(parents=True, exist_ok=True)
        (out / "reviewed_condition_gold.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
        (out / "reviewed_logic_gold.jsonl").write_bytes((src / "reviewed_logic_gold.jsonl").read_bytes())
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return manifest


def use_alternates(preds: list[dict], gold_dir: Path = OUT) -> list[dict]:
    """정책 1.3.0 후보(진단용): 예측 근거가 정답의 다른 언급과 같고 필드도 같으면 근거를 정답 근거로 옮긴다."""
    gold = v12.ev.read_jsonl(gold_dir / "reviewed_condition_gold.jsonl")
    alt = {}
    for r in gold:
        for c in r["gold_conditions"]:
            for a in c.get("alternate_evidence", []):
                ref = a["evidence_reference"]
                alt[(r["notice_id"], c["field"], ref["start_char"], ref["end_char"])] = c
    out = []
    for p in copy.deepcopy(preds):
        loc = (p.get("source") or {}).get("location") or {}
        c = alt.get((p["notice_id"], p.get("field"), loc.get("start_char"), loc.get("end_char")))
        if c:
            ref = c["evidence_reference"]
            p["source"] = {**p["source"], "location": {**loc, "start_char": ref["start_char"], "end_char": ref["end_char"]},
                           "evidence_text": c["raw_text"]}
            p["raw_text"] = c["raw_text"]
        out.append(p)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="다시 만들어 저장된 파일과 같은지 본다")
    a = ap.parse_args(argv)
    if a.check:
        m = build(write=False)
        saved = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
        same = {k: m[k] for k in ("source", "alternate_evidence", "review_notes")} == {k: saved[k] for k in ("source", "alternate_evidence", "review_notes")}
        print("same" if same else "DIFFERENT")
        return 0 if same else 1
    m = build()
    print(json.dumps({k: m[k] for k in ("notices", "conditions")} | {"alternates": len(m["alternate_evidence"]), "notes": len(m["review_notes"])},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
