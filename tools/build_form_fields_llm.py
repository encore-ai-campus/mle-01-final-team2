#!/usr/bin/env python3
"""양식 칸 정리를 모델로(혼합 방식, api/services/form_fields_llm.py) 일괄 실행하고, 학습 데이터·평가를 만든다. 로컬 전용, DB 접근 없음.
2026-12-16 사용자 결정(팀 검토 전): 지금은 OpenAI(gpt-6-luna)로 구조를 만들고, 팀장님 LoRA 어댑터가 나오면 config/models.yaml의
roles.form_fields만 바꿔 같은 입력·같은 평가로 비교한다.

하위 명령
  build  규칙 추출 결과(form_fields.jsonl)의 HWP·HWPX 파일마다 모델 칸 정리를 돌려 같은 모양의 form_fields.jsonl을 새로 쓴다.
         모델이 실패한 파일은 규칙 결과를 그대로 둔다(row.fields_source = "rule"). 모델 입력·출력은 llm_raw.jsonl에 남긴다(학습·감사용).
         앱에서 쓰려면: APP_FORMS_PATH=<out>/form_fields.jsonl
  sft    llm_raw.jsonl → 학습 데이터(messages: system·user·assistant). assistant는 코드로 칸 번호를 고친 정답(to_target).
         --test 에 적은 파일(사람이 정답을 확인한 시험 세트)은 학습에서 빼고 test.jsonl로만 쓴다
  eval   예측(llm_raw.jsonl 또는 규칙 form_fields.jsonl)을 사람 정답(gold.jsonl)과 비교: 칸 재현율·정밀도, 파일에 들어가는 비율, 보기 일치

사용 예
  uv run python tools/build_form_fields_llm.py build --limit 3
  uv run python tools/build_form_fields_llm.py sft --raw data/bizinfo/forms_llm/<run>/llm_raw.jsonl --test data/sft/form_fields/test_files.txt
  uv run python tools/build_form_fields_llm.py eval --gold data/sft/form_fields/gold.jsonl --pred data/bizinfo/forms_llm/<run>/llm_raw.jsonl

gold.jsonl 한 줄: {"file": "<saved_as>", "fields": [{"name": "대표자", "kind": "short|narrative|choice|manual", "options": [..]}]}
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from api.services import form_fields_llm as ffl  # noqa: E402
from api.services.application_draft import default_forms_path  # noqa: E402
from api.services.form_export import form_files_dir  # noqa: E402

OUT_ROOT = ROOT / "data" / "bizinfo" / "forms_llm"


def norm(s: str) -> str:
    return re.sub(r"[\s()（）·:：*①-⑳\[\]]", "", s or "")


# ------------------------------------------------------------------ build


async def cmd_build(a) -> int:
    from api.dependencies import get_llm_router

    src_path = Path(a.forms) if a.forms else default_forms_path()
    rows = [json.loads(x) for x in src_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    out_dir = Path(a.out) if a.out else OUT_ROOT / datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    llm = get_llm_router()
    files = form_files_dir()
    todo = [r for r in rows if (r.get("saved_as") or "").lower().endswith((".hwp", ".hwpx"))
            and (not a.only or any(o in r["saved_as"] for o in a.only))]
    if a.limit:
        todo = todo[: a.limit]
    todo_ids = {id(r) for r in todo}
    out_rows, raws = [], []
    for r in rows:
        if id(r) not in todo_ids:
            out_rows.append({**r, "fields_source": "rule"})
            continue
        src = files / r["saved_as"]
        tmp = Path(tempfile.mkdtemp(prefix="ffl_"))
        t = time.time()
        try:
            res = await ffl.organize(llm, src.read_bytes(), src.suffix[1:].lower(), tmp)
            if res["form_split_failed"]:  # 서식 나눔이 틀리면 신청서·계획서가 한 서식으로 섞인다. 그 파일은 규칙 결과를 쓴다
                raise RuntimeError("서식 나눔 실패(칸이 모두 한 서식)")
            out_rows.append({**r, "parts": res["parts"], "fields_source": "llm", "prompt_version": ffl.PROMPT_VERSION})
            raws.append({"file": r["saved_as"], "notice_id": r.get("notice_id"), "prompt_version": ffl.PROMPT_VERSION,
                         "provider": res["provider"], "usage": res["usage"], "seconds": round(time.time() - t, 1),
                         "truncated": res["truncated"], "user": res["user"], "target": ffl.to_target(res["forms"], res["resolved"]),
                         "resolved": res["resolved"]})
            n = len(res["resolved"])
            c = {k: sum(1 for x in res["resolved"] if x["fill"] == k) for k in ("cell", "tick", "manual")}
            fixed = sum(1 for x in res["resolved"] if x["fixed"])
            print(f"{r['saved_as'][:34]:36} 칸 {n:3} {c} 다시 맞춤 {fixed} {time.time() - t:4.1f}s{' (잘림)' if res['truncated'] else ''}", flush=True)
        except Exception as e:  # noqa: BLE001 — 그 파일은 규칙 결과를 쓴다
            out_rows.append({**r, "fields_source": "rule", "llm_error": type(e).__name__})
            print(f"{r['saved_as'][:34]:36} 실패 {type(e).__name__}: {str(e)[:120]}", flush=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    (out_dir / "form_fields.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in out_rows), encoding="utf-8")
    (out_dir / "llm_raw.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in raws), encoding="utf-8")
    (out_dir / "manifest.json").write_text(json.dumps({
        "source_forms": str(src_path), "prompt_version": ffl.PROMPT_VERSION, "role": ffl.ROLE, "files": len(todo),
        "llm_ok": len(raws), "created": datetime.now().isoformat(timespec="seconds"),
        "usage": {k: sum((x.get("usage") or {}).get(k, 0) for x in raws) for k in ("prompt_tokens", "completion_tokens")},
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"-> {out_dir}  (앱에서 쓰려면 APP_FORMS_PATH={out_dir / 'form_fields.jsonl'})")
    return 0


# ------------------------------------------------------------------ sft


def cmd_sft(a) -> int:
    raws = [json.loads(x) for x in Path(a.raw).read_text(encoding="utf-8").splitlines() if x.strip()]
    test = set()
    if a.test and Path(a.test).is_file():
        test = {x.strip() for x in Path(a.test).read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    train, held = [], []
    for r in raws:
        if r.get("truncated") and not a.keep_truncated:
            continue  # 잘린 입력은 정답이 문서 전체를 다루지 못해 학습에서 뺀다
        ex = {"messages": [*ffl.build_messages(r["user"]), {"role": "assistant", "content": r["target"]}],
              "meta": {"file": r["file"], "prompt_version": r["prompt_version"], "label_source": "silver:" + str(r.get("provider"))}}
        (held if r["file"] in test else train).append(ex)
    (out / "train.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in train), encoding="utf-8")
    (out / "test_inputs.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in held), encoding="utf-8")
    print(f"학습 {len(train)}건, 시험(입력만, 정답은 gold.jsonl) {len(held)}건 -> {out}")
    return 0


# ------------------------------------------------------------------ eval


def _pred_fields(path: Path) -> dict[str, list[dict]]:
    """llm_raw.jsonl(resolved) 또는 규칙 form_fields.jsonl → 파일 → [{name, kind, options, fill}]"""
    out: dict[str, list[dict]] = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        if not ln.strip():
            continue
        r = json.loads(ln)
        if "resolved" in r:
            out[r["file"]] = [{"name": x["name"], "kind": x["kind"], "options": x.get("options") or [], "fill": x["fill"]} for x in r["resolved"]]
        else:
            out[r["saved_as"]] = [{"name": f.get("display") or f["label"], "kind": f.get("kind"), "options": f.get("options") or [],
                                   "fill": f.get("fill")} for p in r.get("parts") or [] for f in p.get("fields") or []]
    return out


def cmd_eval(a) -> int:
    gold = [json.loads(x) for x in Path(a.gold).read_text(encoding="utf-8").splitlines() if x.strip()]
    pred = _pred_fields(Path(a.pred))
    tp = fp = fn = opt_ok = opt_n = fill_ok = 0
    per = []
    for g in gold:
        p = pred.get(g["file"])
        if p is None:
            per.append((g["file"], "예측 없음"))
            fn += len(g["fields"])
            continue
        gn = {norm(x["name"]): x for x in g["fields"]}
        pn = {norm(x["name"]): x for x in p}
        hit = set(gn) & set(pn)
        tp += len(hit)
        fp += len(set(pn) - set(gn))
        fn += len(set(gn) - set(pn))
        fill_ok += sum(1 for k in hit if pn[k].get("fill") in ("cell", "tick"))
        for k in hit:
            if gn[k].get("options"):
                opt_n += 1
                opt_ok += [norm(o) for o in gn[k]["options"]] == [norm(o) for o in pn[k].get("options") or []]
        per.append((g["file"], f"맞음 {len(hit)} 더함 {len(set(pn) - set(gn))} 빠짐 {len(set(gn) - set(pn))}"))
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    res = {"files": len(gold), "precision": round(prec, 3), "recall": round(rec, 3),
           "f1": round(2 * prec * rec / (prec + rec), 3) if prec + rec else 0.0,
           "fillable_of_hits": round(fill_ok / tp, 3) if tp else 0.0, "options_exact": f"{opt_ok}/{opt_n}"}
    for f, s in per:
        print(f"{f[:40]:42} {s}")
    print(json.dumps(res, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--forms", help="규칙 추출 form_fields.jsonl(기본: 앱이 쓰는 최신)")
    b.add_argument("--out", help=f"출력 폴더(기본 {OUT_ROOT.relative_to(ROOT)}/<시각>)")
    b.add_argument("--limit", type=int, default=0)
    b.add_argument("--only", nargs="*", help="saved_as에 이 글자가 든 파일만")
    s = sub.add_parser("sft")
    s.add_argument("--raw", required=True)
    s.add_argument("--test", help="시험 세트 파일 목록(saved_as 한 줄씩)")
    s.add_argument("--out", default=str(ROOT / "data" / "sft" / "form_fields_v1"))
    s.add_argument("--keep-truncated", action="store_true")
    e = sub.add_parser("eval")
    e.add_argument("--gold", required=True)
    e.add_argument("--pred", required=True)
    a = ap.parse_args()
    if a.cmd == "build":
        return asyncio.run(cmd_build(a))
    return {"sft": cmd_sft, "eval": cmd_eval}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
