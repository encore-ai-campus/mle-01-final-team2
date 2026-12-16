"""양식 칸 정리(모델) + 코드 검증·칸 맞추기 — 혼합 방식(2026-12-16 사용자 결정, 팀 검토 전).

왜: 규칙 추출(tools/extract_form_fields.py)은 구역을 통째로 놓치거나(사업계획서 뒷부분), 보기(□)를 일부만 뽑거나,
'○○에서 기재' 같은 글자를 칸으로 잡는다. 반대로 모델은 '무엇이 칸인지'는 잘 보지만 '같은 이름 칸 중 어느 것인지'를 자주 틀린다.
그래서 일을 나눈다.
  ① 입력 만들기(코드, 결정적): kordoc 마크다운 + kordoc이 찾은 라벨 칸 후보 목록. 학습 데이터·추론이 같은 입력을 쓴다
  ② 칸 정리(모델, role=form_fields): 사용자가 채울 칸·이름·종류·보기·묶음·서식 나눔을 JSON으로 낸다
  ③ 검증·칸 맞추기(코드): 후보에 없는 칸은 '직접 채울 곳'으로, 고른 칸에 kordoc이 실제로 쓰지 않으면 같은 이름의 다른 칸을 찾아
     다시 붙이고, 보기는 파일에 '보기□'가 한 곳뿐일 때만 표시 대상으로 둔다. 모델이 지어낸 칸이 파일에 들어가지 않게 한다
결과는 tools/extract_form_fields.py와 같은 모양(row → parts → fields)이라 FormStore가 그대로 읽는다(APP_FORMS_PATH).

모델 바꾸기: config/models.yaml의 roles.form_fields만 바꾼다(지금 OpenAI gpt-6-luna → 팀장님 LoRA 어댑터를 vLLM에 올리면 그 provider).
학습 데이터(SFT)는 build_messages()가 만든 입력과 ③을 거친 정답(to_target)을 쓴다(tools/build_form_fields_llm.py sft).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import form_export as fe

PROMPT_VERSION = "form-fields-v2"  # v2: 칸마다 서식 번호를 꼭 적게 함(협력자금에서 모두 1로 적음)
ROLE = "form_fields"
MAX_DOC_CHARS = 24000   # 마크다운 길이 한도(입력 토큰 약 1.5만). 넘는 부분은 잘린다 — 잘린 파일은 meta.truncated로 남긴다
MAX_CANDIDATES = 400


class LForm(BaseModel):
    form: int = Field(..., description="서식 번호(문서의 '(서식 #n)' 또는 등장 순서, 1부터)")
    title: str = ""
    doc_type: Literal["APPLICATION", "BUSINESS_PLAN", "CONSENT", "OTHER"] = "OTHER"


class LField(BaseModel):
    cell: int = Field(-1, description="후보 칸 번호. 후보에 없는 칸은 -1")
    name: str = Field(..., description="화면에 보일 항목 이름(띄어쓰기만 정리)")
    kind: Literal["short", "narrative", "choice", "manual"]
    options: list[str] = Field(default_factory=list, description="choice일 때 □ 옆 보기 글자 그대로")
    unit: str = ""
    group: str = ""
    section: str = ""
    form: int = 1


class LOut(BaseModel):
    forms: list[LForm] = Field(default_factory=list)
    fields: list[LField] = Field(default_factory=list)


SYSTEM = (
    "너는 한국 지원사업 신청 양식(한글 파일)에서 '신청 기업이 채워야 하는 칸'을 정리하는 도우미다.\n"
    "[문서]는 양식을 마크다운으로 바꾼 것이고, [후보]는 프로그램이 '라벨 칸'으로 찾은 목록이다(번호 | 라벨 | 오른쪽 칸 지금 글자 | 행,열).\n"
    "규칙:\n"
    "1. forms: 문서 안의 서식을 순서대로 적는다. doc_type은 신청서 APPLICATION, 사업계획서 BUSINESS_PLAN, 동의서·서약서·확인서 CONSENT, 그 밖 OTHER.\n"
    "2. fields: 신청 기업이 직접 써야 하는 칸만 고른다. 단위(백만원·명)·합계·작성 예·접수번호·기관 기재란·심사표·제출일·구비서류 목록·동의서 내용은 고르지 않는다.\n"
    "3. 후보의 라벨 칸 오른쪽에 값을 쓰는 칸이면 그 후보 번호를 cell로 준다. 같은 라벨이 여러 번이면 문서 위치(서식·표)에 맞는 번호를 고른다.\n"
    "4. 한두 줄이면 short, 여러 줄 서술이면 narrative. 값 칸에 단위가 붙어 있으면 unit에 적는다(예: 백만원, 명).\n"
    "5. '운전□ / 시설□'처럼 □에 표시하는 칸은 choice로, options에 □ 옆 글자를 문서 그대로 모두 넣는다. cell은 그 칸의 라벨 후보 번호(없으면 -1).\n"
    "6. 표의 열 머리 아래에 행마다 쓰는 칸(연혁·거래처·예산 표 등)은 cell=-1, kind=manual로 표마다 한 번만 적는다.\n"
    "7. group은 누구·무엇의 칸인지(예: 대표자, 과제책임자, 본사), section은 문서의 큰 제목. 문서에 없는 칸을 지어내지 않는다.\n"
    "8. 칸마다 form에 그 칸이 들어 있는 서식 번호를 꼭 적는다('(서식 #2)' 아래의 칸이면 2). 후보 번호는 문서 순서라 서식 순서와 같다.\n"
    "9. 출력은 JSON {\"forms\":[...],\"fields\":[...]} 하나만."
)


# ------------------------------------------------------------------ ① 입력 만들기(결정적)


def doc_markdown(src: Path, tmp: Path) -> str:
    out = tmp / "doc.md"
    fe._run([str(src), "-o", str(out), "--silent"])
    return out.read_text(encoding="utf-8") if out.is_file() else ""


def build_input(src: Path, tmp: Path) -> dict:
    """src: 채울 수 있는 HWP/HWPX(fe.to_fillable 결과). → {cells, markdown, user, truncated}"""
    cells = fe.cell_list(src)[:MAX_CANDIDATES]
    md = doc_markdown(src, tmp)
    truncated = len(md) > MAX_DOC_CHARS
    cand = "\n".join(
        f"{i} | {_one(c.get('label'))} | {_one(c.get('value'))[:30]} | {c.get('row')},{c.get('col')}" for i, c in enumerate(cells))
    user = f"[문서]\n{md[:MAX_DOC_CHARS]}\n\n[후보]\n{cand}"
    return {"cells": cells, "markdown": md, "user": user, "truncated": truncated}


def build_messages(user: str) -> list[dict]:
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def _one(s: Any) -> str:
    return re.sub(r"\s*\n\s*", " ", str(s or "")).strip()


# ------------------------------------------------------------------ ③ 검증·칸 맞추기


def resolve(src: Path, tmp: Path, cells: list[dict], out: LOut) -> list[dict]:
    """모델 칸마다 fill(kordoc이 그 라벨 칸 오른쪽에 쓴다)·tick(보기 □가 한 곳씩)·manual을 정하고, 틀린 칸 번호는 다시 맞춘다.

    → [{..LField, cell(맞춘 번호), label(kordoc 라벨, 채울 때 쓰는 글자), fill, fixed}] (문서 순서)"""
    rows = fe._segments(cells)
    # kordoc은 한 칸을 가장 비슷한 라벨 하나에만 준다. 후보 전부를 물으면 '백만원' 같은 단위 칸이 옆 칸을 가져가므로,
    # 모델이 고른 칸의 라벨과 모델이 적은 이름과 같은 라벨만 묻는다
    wanted = {fe._klabel(f.name) for f in out.fields} | {rows[f.cell][3] for f in out.fields if 0 <= f.cell < len(cells)}
    labels = sorted({c["label"] for c, x in zip(cells, rows) if c.get("label") and x[3] in wanted})
    targets = fe.dry_targets(src, labels, tmp) if labels else []
    side = fe.side_targets(targets, rows)
    occ_of: list[int] = []  # 후보 i가 같은 라벨 중 몇 번째인지
    seen: dict[str, int] = {}
    for x in rows:
        occ_of.append(seen.get(x[3], 0))
        seen[x[3]] = seen.get(x[3], 0) + 1

    def fills(i: int) -> bool:
        if not 0 <= i < len(cells):
            return False
        flags = side.get(cells[i]["label"], [])
        return occ_of[i] < len(flags) and bool(flags[occ_of[i]])

    hwpx = fe._as_hwpx(src, tmp)
    runs = fe._section_runs(hwpx) if hwpx else []
    taken: set[int] = set()
    res: list[dict] = []
    for f in out.fields:
        r = {**f.model_dump(), "label": f.name, "fill": "manual", "fixed": False}
        if f.kind == "choice":
            ok = bool(f.options) and all(fe._hits(runs, o) == 1 for o in f.options)
            r["fill"] = "tick" if ok else "manual"
            if 0 <= f.cell < len(cells):
                r["label"] = cells[f.cell]["label"]
            res.append(r)
            continue
        i = f.cell if 0 <= f.cell < len(cells) else -1
        if i < 0:  # 후보 번호가 없으면 이름이 같은 후보를 찾아 본다
            i = next((j for j, x in enumerate(rows) if x[3] == fe._klabel(f.name) and j not in taken and fills(j)), -1)
            r["fixed"] = i >= 0
        elif i in taken or not fills(i):  # 같은 이름의 다른 칸 중 오른쪽에 쓰는 칸(가까운 순)으로 다시 붙인다
            k = rows[i][3]
            alt = sorted((j for j, x in enumerate(rows) if x[3] == k and j != i and j not in taken and fills(j)), key=lambda j: abs(j - i))
            i = alt[0] if alt else -1
            r["fixed"] = i >= 0
        if i >= 0 and fills(i):
            taken.add(i)
            r.update(cell=i, label=cells[i]["label"], fill="cell", kind="short" if f.kind == "manual" else f.kind)
        else:
            r.update(cell=-1, fill="manual", kind="manual" if f.kind != "narrative" else "narrative")
        res.append(r)
    # 문서 순서: 칸 번호 순, 번호 없는 칸은 앞 칸 뒤에 둔다
    last = -1
    keyed = []
    for n, r in enumerate(res):
        last = r["cell"] if r["cell"] >= 0 else last
        keyed.append(((r["form"], last, 0 if r["cell"] >= 0 else 1, n), r))
    return [r for _, r in sorted(keyed, key=lambda x: x[0])]


def to_parts(forms: list[LForm], resolved: list[dict]) -> list[dict]:
    """tools/extract_form_fields.py와 같은 parts 모양. 동의서(CONSENT)는 항목을 비운다(사용자가 직접 서명)."""
    by_form = {f.form: f for f in forms} or {1: LForm(form=1)}
    parts = []
    for n in sorted(set(by_form) | {r["form"] for r in resolved}):
        meta = by_form.get(n) or LForm(form=n)
        rs = [r for r in resolved if r["form"] == n] if meta.doc_type != "CONSENT" else []
        fields = []
        for k, r in enumerate(rs, 1):
            f = {"id": f"p{n}-f{k:02d}", "label": r["label"] if r["fill"] == "cell" else r["name"], "kind": _kind(r),
                 "group": r.get("group") or None, "section": r.get("section") or None, "unit": r.get("unit") or None,
                 "options": r["options"] if r["kind"] == "choice" else None, "required": False,
                 "display": r["name"], "fill": r["fill"], "source": "llm"}
            fields.append({k2: v for k2, v in f.items() if v not in (None, "", [])})
        parts.append({"part": n, "title": meta.title, "doc_type": meta.doc_type, "fields": fields})
    return parts


def _kind(r: dict) -> str:
    if r["kind"] == "choice":
        return "choice"
    if r["fill"] == "manual" and r["kind"] == "manual":
        return "table"  # 표의 열 머리 아래 칸: 화면에서는 '직접 채울 곳'
    return r["kind"]


def to_target(forms: list[LForm], resolved: list[dict]) -> str:
    """학습 정답(assistant): ③을 거쳐 맞춘 칸 번호·종류로 고친 LOut JSON. 모델이 틀린 칸 번호를 그대로 배우지 않게 한다."""
    fields = [{"cell": r["cell"], "name": r["name"], "kind": r["kind"] if r["fill"] != "manual" or r["kind"] in ("manual", "narrative") else "manual",
               "options": r["options"], "unit": r.get("unit") or "", "group": r.get("group") or "", "section": r.get("section") or "",
               "form": r["form"]} for r in resolved]
    return json.dumps({"forms": [f.model_dump() for f in forms], "fields": fields}, ensure_ascii=False)


async def organize(llm, data: bytes, ext: str, tmp: Path) -> dict:
    """파일 하나: ①→②→③. → {parts, resolved, forms, input(user·truncated), usage}. 모델 실패면 예외를 그대로 올린다."""
    src, rebuilt = fe.to_fillable(data, ext, tmp)
    inp = build_input(src, tmp)
    comp = await llm.generate(ROLE, build_messages(inp["user"]), schema=LOut)
    out = comp.parsed or LOut()
    resolved = resolve(src, tmp, inp["cells"], out)
    drafty = [f for f in out.forms if f.doc_type in ("APPLICATION", "BUSINESS_PLAN")]
    one_form = len(drafty) > 1 and len({r["form"] for r in resolved}) == 1  # 서식이 여럿인데 칸이 모두 한 서식: 나눔 실패
    return {"forms": out.forms, "resolved": resolved, "parts": to_parts(out.forms, resolved), "user": inp["user"],
            "truncated": inp["truncated"], "rebuilt": rebuilt, "usage": getattr(comp, "usage", None),
            "provider": getattr(comp, "provider", None), "form_split_failed": one_form}
