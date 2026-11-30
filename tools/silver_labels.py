"""추가 라벨링 24건의 은(silver) 라벨: 작성자 A(Claude) 초안 → 판사 모델(gpt-6-luna) 검토 → 조정 → 정답과 같은 모양으로 쓰기.

- 사람이 검수한 금(gold) 정답이 아니다. 팀이 받아들이기 전까지는 **학습·규칙 점검용**으로만 쓰고 공식 시험 점수에 섞지 않는다
- 사용자 결정(2026-11-29, 팀 검토 전): 판사 모델로 gpt-6-luna를 쓴다(외부 OpenAI API, 키는 `.env`의 OPEN_API만 읽는다).
  보내는 것은 공개 공고 자격 문장과 라벨뿐이다. 키·주소는 출력·파일에 남기지 않는다
- 단계:
    resolve    labels_draft_a.json의 근거 문구를 원문에서 찾아 위치를 붙이고 검사한다(필드는 닫힌 목록, 연산자 어휘)
    judge      판사 모델이 공고마다 라벨을 OK/FIX/DROP으로 보고 빠진 조건을 적는다 → judge_luna.jsonl
    finalize   adjudication.json(작성자가 판사 의견마다 받음/안 받음을 적은 것)을 반영해 silver_labels.jsonl과 합의 통계를 쓴다

    sft        train_all에 은 라벨을 더한 학습 파일을 쓴다(시험 공고·같은 원문은 넣지 않는다)

- 2차(2026-11-30): `--dir data/goldsets/conditions/expansion_v2`로 같은 단계를 다른 폴더에서 돌린다.
  `--draft`로 초안 파일 하나만 검사할 수 있다(나눠 쓴 초안 점검용). 판사는 `--workers`로 동시에 보낸다

사용: python tools/silver_labels.py resolve|judge|finalize [--dir <폴더>] [--draft <초안 json>]
     python tools/silver_labels.py sft [--silver-dirs expansion_v1 expansion_v2] [--name train_plus_silver] [--extra <sft jsonl>]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import condition_recall_analysis as ra  # noqa: E402

DIR = ROOT / "data" / "goldsets" / "conditions" / "expansion_v1"
OPERATORS = {None, "EQ", "IN", "NOT_IN", "GTE", "GT", "LTE", "LT", "BETWEEN"}
TYPES = {"ELIGIBILITY", "EXCLUSION", "PREFERENCE"}
JUDGE_MODEL = "gpt-6-luna"


def _read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def packets(d: Path | None = None) -> dict[str, dict]:
    return {p["notice_id"]: p for p in _read_jsonl((d or DIR) / "prefill.jsonl")}


def _cid(nid: str, s: int, e: int, field: str | None) -> str:
    return "SILVER:" + hashlib.sha256(f"{nid}:{s}:{e}:{field}".encode()).hexdigest()[:20].upper()


def resolve(spec: dict, pk: dict[str, dict]) -> tuple[dict[str, list[dict]], list[str]]:
    allowed = set(json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))["fields"])
    out, errors = {}, []
    for nid, conds in spec["notices"].items():
        if nid not in pk:
            errors.append(f"{nid}: 선정 목록에 없는 공고")
            continue
        text = pk[nid]["source_text"]
        rows = []
        for i, item in enumerate(conds):
            kind, field, op, value, unit, quote, *rest = item
            occ = rest[0] if rest else 0
            at = -1
            for _ in range(occ + 1):
                at = text.find(quote, at + 1)
            where = f"{nid}#{i}"
            if at < 0:
                errors.append(f"{where}: 근거 문구가 원문에 없다: {quote!r}")
                continue
            if kind not in TYPES or field not in allowed or op not in OPERATORS:
                errors.append(f"{where}: 유형·필드·연산자 어휘 밖({kind}, {field}, {op})")
            if (op is None) != (value is None):
                errors.append(f"{where}: 연산자와 값은 같이 있거나 같이 없어야 한다")
            vt = ("RANGE" if op == "BETWEEN" else "ARRAY" if isinstance(value, list) else "BOOLEAN" if isinstance(value, bool)
                  else "NUMBER" if isinstance(value, (int, float)) else "STRING" if value is not None else "UNKNOWN")
            s, e = at, at + len(quote)
            rows.append({"gold_condition_id": _cid(nid, s, e, field), "condition_type": kind, "category": field, "field": field,
                         "operator": op, "value": value, "value_type": vt, "unit": unit, "raw_text": quote,
                         "source_field": "raw_text", "evidence_reference": {"start_char": s, "end_char": e}})
        out[nid] = rows
    return out, errors


# ----------------------------------------------------------------------------- 판사 모델
JUDGE_SYSTEM = (
    "너는 정부 지원사업 공고의 신청 자격 조건 라벨을 검토하는 판사다. 다른 사람이 단 라벨이 원문과 관례에 맞는지 본다.\n"
    "관례: (1) 원문에 적힌 조건만 라벨로 단다. 추측 금지. (2) field는 주어진 목록의 이름만 쓴다. "
    "(3) 근거 문구(raw_text)는 원문 글자 그대로, 값을 정하는 데 필요한 글자는 넣고 항목 기호·기준 시점 문구('공고일 기준')·"
    "뒤 일반 명사('기업')는 뺀다. 유형 앞의 법령 인용(「법」에 따른)과 업종 뒤 괄호 설명은 넣는다. "
    "(4) 붙여 쓴 묶음은 IN 목록, 범위는 BETWEEN {lower, upper}, 지역은 행정구역 정식 명칭. "
    "(5) 우대는 PREFERENCE, 제외·불가는 EXCLUSION.\n"
    "출력은 JSON 하나만: {\"labels\": [{\"index\": 번호, \"verdict\": \"OK|FIX|DROP\", \"reason\": \"짧게\", "
    "\"fix\": {바꿀 칸만: condition_type/field/operator/value/unit/raw_text}}], "
    "\"missing\": [{\"condition_type\": ..., \"field\": ..., \"operator\": ..., \"value\": ..., \"unit\": ..., \"raw_text\": \"원문 그대로\", \"reason\": \"짧게\"}]}"
)


def load_key(env_file: Path = ROOT / ".env") -> str | None:
    """OPEN_API 키만 읽는다(다른 키는 보지 않는다)."""
    if os.environ.get("OPEN_API"):
        return os.environ["OPEN_API"]
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == "OPEN_API" and v.strip():
                return v.strip().strip('"').strip("'")
    return None


class OpenAIJudge:
    url = "https://api.openai.com/v1/chat/completions"

    def __init__(self, key: str, model: str = JUDGE_MODEL, timeout_s: float = 180):
        self._key, self.model, self.timeout = key, model, timeout_s

    def __repr__(self) -> str:
        return f"OpenAIJudge(model={self.model!r})"

    def complete(self, messages: list[dict]) -> str:
        body = {"model": self.model, "messages": messages, "max_completion_tokens": 6000, "response_format": {"type": "json_object"}}
        for attempt in range(3):
            req = urllib.request.Request(self.url, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:  # noqa: S310 (고정 주소)
                    return json.loads(r.read())["choices"][0]["message"]["content"] or ""
            except urllib.error.HTTPError as exc:
                if exc.code == 400 and "response_format" in body:  # 지원하지 않으면 한 번 빼고 다시
                    body.pop("response_format")
                    continue
                if exc.code in (429, 500, 502, 503) and attempt < 2:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError(f"판사 모델 HTTP {exc.code}") from None
        raise RuntimeError("판사 모델 응답 없음")


def judge_prompt(packet: dict, labels: list[dict], fields_desc: str) -> list[dict]:
    shown = [{"index": i, **{k: c[k] for k in ("condition_type", "field", "operator", "value", "unit", "raw_text")}} for i, c in enumerate(labels)]
    user = (f"허용 field 목록:\n{fields_desc}\n\n공고 제목: {packet.get('title')}\n원문:\n<<<\n{packet['source_text']}\n>>>\n\n"
            f"검토할 라벨:\n{json.dumps(shown, ensure_ascii=False, indent=1)}")
    return [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": user}]


def parse_judge(text: str) -> dict | None:
    try:
        obj = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return obj if isinstance(obj, dict) and isinstance(obj.get("labels"), list) else None


def run_judge(client, resolved: dict[str, list[dict]], pk: dict[str, dict], workers: int = 1) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor

    m = json.loads(ra.FIELD_MAP.read_text(encoding="utf-8"))
    desc = "\n".join(f"- {f}: {s['desc']}" for f, s in m["fields"].items())

    def one(nid: str) -> dict:
        t0 = time.perf_counter()
        try:
            raw = client.complete(judge_prompt(pk[nid], resolved[nid], desc))
            parsed, err = parse_judge(raw), None
        except Exception as exc:  # 공고 하나가 실패해도 계속
            parsed, err = None, type(exc).__name__ + ": " + str(exc)[:80]
        print(nid, "ok" if parsed else f"실패 {err}", flush=True)
        return {"notice_id": nid, "model": getattr(client, "model", "?"), "seconds": round(time.perf_counter() - t0, 1),
                "ok": parsed is not None, "error": err, "judgement": parsed}

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        return list(ex.map(one, list(resolved)))  # 순서는 초안 순서 그대로


# ----------------------------------------------------------------------------- 조정·최종
def finalize(resolved: dict[str, list[dict]], judged: list[dict], adjud: dict, pk: dict[str, dict]) -> tuple[list[dict], dict]:
    """adjudication.json: {"<nid>": {"fix": {"<index>": {칸: 값}}, "drop": [index], "add": [[조건 spec]]}}."""
    by = {j["notice_id"]: j for j in judged}
    verdicts, rows = {"OK": 0, "FIX": 0, "DROP": 0}, []
    accepted = {"fix": 0, "drop": 0, "add": 0}
    proposed = {"fix": 0, "drop": 0, "missing": 0}
    for nid, labels in resolved.items():
        j = (by.get(nid) or {}).get("judgement") or {"labels": [], "missing": []}
        for v in j["labels"]:
            verdicts[v.get("verdict", "OK")] = verdicts.get(v.get("verdict", "OK"), 0) + 1
        proposed["fix"] += sum(v.get("verdict") == "FIX" for v in j["labels"])
        proposed["drop"] += sum(v.get("verdict") == "DROP" for v in j["labels"])
        proposed["missing"] += len(j.get("missing") or [])
        a = adjud.get(nid, {})
        conds = [dict(c) for c in labels]
        for idx, change in (a.get("fix") or {}).items():
            conds[int(idx)].update(change)
            accepted["fix"] += 1
        drops = set(a.get("drop") or [])
        accepted["drop"] += len(drops)
        conds = [c for i, c in enumerate(conds) if i not in drops]
        extra, errs = resolve({"notices": {nid: a.get("add") or []}}, pk)
        if errs:
            raise ValueError("; ".join(errs))
        conds += extra.get(nid, [])
        accepted["add"] += len(a.get("add") or [])
        fixed, errs = resolve({"notices": {nid: [[c["condition_type"], c["field"], c["operator"], c["value"], c["unit"], c["raw_text"],
                                                  _occurrence(pk[nid]["source_text"], c)] for c in conds]}}, pk)
        if errs:
            raise ValueError("; ".join(errs))
        p = pk[nid]
        rows.append({"notice_id": nid, "source_system": p["source_system"], "source_field": "raw_text", "source_text": p["source_text"],
                     "title": p.get("title"), "stratum": p.get("stratum"), "review_status": "SILVER_AI_ADJUDICATED",
                     "evaluation_version": "1.2", "gold_conditions": fixed[nid]})
    total = sum(verdicts.values())
    stats = {"labels_reviewed": total, "judge_verdicts": verdicts, "judge_ok_rate": round(verdicts["OK"] / total, 4) if total else None,
             "judge_proposed": proposed, "accepted": accepted,
             "final_conditions": sum(len(r["gold_conditions"]) for r in rows), "notices": len(rows),
             "judge_failures": [j["notice_id"] for j in judged if not j["ok"]]}
    return rows, stats


def _occurrence(text: str, c: dict) -> int:
    s = (c.get("evidence_reference") or {}).get("start_char")
    if s is None:
        return 0
    n, at = 0, text.find(c["raw_text"])
    while 0 <= at < s:
        n, at = n + 1, text.find(c["raw_text"], at + 1)
    return n if at == s else 0


def write_sft(sft_dir: Path = ROOT / "data/sft/conditions_v2", silver_dirs: list[Path] | None = None,
              name: str = "train_plus_silver", extra_files: list[Path] | None = None) -> int:
    """학습용만: conditions_v2의 train_all에 은 라벨을 더한 <name>.jsonl. 시험(test)에는 넣지 않는다.
    기본(silver_dirs 없음)은 1차 24건만 더한 train_plus_silver.jsonl이다(앞선 결과를 그대로 다시 만든다)."""
    import build_sft_dataset as b

    tag = silver_dirs is not None  # 앞선 파일과 같은 바이트를 내려고 기본일 때는 silver_set을 붙이지 않는다
    silver_dirs = silver_dirs or [DIR]
    train = _read_jsonl(sft_dir / "train_all.jsonl")
    held = {" ".join(e["messages"][1]["content"].split()) for e in _read_jsonl(sft_dir / "test.jsonl")}
    seen = {" ".join(e["messages"][1]["content"].split()) for e in train}
    extra, per = [], {}
    for d in silver_dirs:
        n = 0
        for r in _read_jsonl(d / "silver_labels.jsonl"):
            t = " ".join(r["source_text"].split())
            if t in held or t in seen:
                continue
            seen.add(t)
            ex = b.example(r)
            extra.append(ex | {"metadata": {**ex["metadata"], "label_source": "SILVER_AI_ADJUDICATED",
                                            **({"silver_set": d.name} if tag else {})}})
            n += 1
        per[d.name] = n
    added = []
    for f in extra_files or []:  # 합성 변형 등 이미 SFT 모양인 파일. 시험 원문과 같으면 넣지 않는다
        got = [e for e in _read_jsonl(f) if " ".join(e["messages"][1]["content"].split()) not in held]
        added += got
        per[f.name] = len(got)
    rows = train + extra + added
    (sft_dir / f"{name}.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in rows), encoding="utf-8", newline="\n")
    print(json.dumps({"file": f"{name}.jsonl", "train_all": len(train), "silver_added": per, "total": len(rows)}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=("resolve", "judge", "finalize", "sft"))
    ap.add_argument("--dir", type=Path, default=DIR, help="은 라벨 폴더(기본 expansion_v1)")
    ap.add_argument("--draft", type=Path, help="초안 파일(기본 <dir>/labels_draft_a.json)")
    ap.add_argument("--workers", type=int, default=1, help="판사 동시 요청 수")
    ap.add_argument("--silver-dirs", nargs="+", help="sft: 더할 은 라벨 폴더 이름(data/goldsets/conditions/ 아래)")
    ap.add_argument("--name", default="train_plus_silver", help="sft: 쓸 파일 이름(.jsonl 빼고)")
    ap.add_argument("--extra", type=Path, nargs="*", default=[], help="sft: 뒤에 붙일 SFT 파일(합성 변형 등)")
    a = ap.parse_args(argv)
    if a.step == "sft":
        dirs = [ROOT / "data/goldsets/conditions" / x for x in a.silver_dirs] if a.silver_dirs else None
        return write_sft(silver_dirs=dirs, name=a.name, extra_files=[x if x.is_absolute() else ROOT / x for x in a.extra])
    d = a.dir if a.dir.is_absolute() else ROOT / a.dir
    pk = packets(d)
    spec = json.loads((a.draft or d / "labels_draft_a.json").read_text(encoding="utf-8"))
    resolved, errors = resolve(spec, pk)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    if a.step == "resolve":
        print(json.dumps({"notices": len(resolved), "conditions": sum(map(len, resolved.values())),
                          "missing_notices": sorted(set(pk) - set(resolved))}, ensure_ascii=False))
        return 0
    if a.step == "judge":
        key = load_key()
        if not key:
            print("OPEN_API 키가 비어 있다", file=sys.stderr)
            return 2
        judged = run_judge(OpenAIJudge(key), resolved, pk, a.workers)
        (d / "judge_luna.jsonl").write_text("".join(json.dumps(j, ensure_ascii=False) + "\n" for j in judged), encoding="utf-8", newline="\n")
        print("저장: judge_luna.jsonl", sum(j["ok"] for j in judged), "/", len(judged))
        return 0
    judged = _read_jsonl(d / "judge_luna.jsonl")
    adjud = json.loads((d / "adjudication.json").read_text(encoding="utf-8")).get("notices", {})
    rows, stats = finalize(resolved, judged, adjud, pk)
    (d / "silver_labels.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    stats |= {"created_at": date.today().isoformat(), "status": "은 라벨(AI 작성·AI 판사·작성자 조정). 사람 검수 전, 공식 시험에 섞지 않는다",
              "annotator_a": "Claude Opus 5.5", "judge": JUDGE_MODEL}
    (d / "silver_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
