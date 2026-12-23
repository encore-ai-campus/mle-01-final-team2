"""두 사람이 따로 푸는 빈 검수표를 만들고, 다 채운 표 두 개로 일치도(κ)를 낸다(2026-12-23).

처음 잰 47건(κ 0.43)은 조정 결과를 이미 본 문항이라 다시 쓰면 독립 검수가 아니다. 새 공고로 만들고, 모델이나 규칙의 판정은 넣지 않는다.

  python tools/review_packet.py make --notices <검수 행 JSON> --out <폴더> [--count 20]
  python tools/review_packet.py score --a 검수표_A.xlsx --b 검수표_B.xlsx --out <결과.json>
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]
from tools.eval_review_agreement import pair_report

LABELS = {"신청 가능": "ELIGIBLE", "신청 불가": "NOT_ELIGIBLE", "확인 필요": "NEEDS_CHECK"}
HEAD = ["번호", "공고", "신청 자격 원문", "회사 정보", "판정", "판정 이유(원문 문구를 옮겨 적기)"]
SEEN = {  # 처음 검수한 20공고. 새 검수표에 넣지 않는다
    "121288", "120964", "126184", "119131", "117269", "119491", "120246", "117995", "117630", "127851",
    "177844", "179796", "179896", "179783", "179748", "177493", "179850", "178803", "178990", "178445"}
RULES = [
    "두 사람은 따로 풉니다. 다 끝날 때까지 서로의 답과 지원각 화면을 보지 않습니다.",
    "표에 적힌 원문과 회사 정보만 보고 정합니다. 적히지 않은 것은 '모른다'로 봅니다.",
    "1. 회사 정보로 확실히 어긋나는 조건이 하나라도 있으면 '신청 불가'입니다. 다른 조건을 몰라도 그렇습니다.",
    "2. 어긋나는 조건이 없고, 필수 조건을 모두 채웠으면 '신청 가능'입니다.",
    "3. 어긋나는 조건은 없지만 모르는 필수 조건이 남으면 '확인 필요'입니다.",
    "4. 승계 의사, 채용 계획, 출시 준비처럼 회사가 스스로 밝혀야 아는 조건이 필수이면 '확인 필요'입니다.",
    "5. '둘 중 하나'인 조건은 하나만 맞아도 채운 것으로 봅니다.",
    "6. 우대, 가점, 제출 서류, 선정된 뒤에 지킬 의무는 신청 자격이 아닙니다. 판정에 쓰지 않습니다.",
    "7. 원문이 '붙임 참조'라고만 하고 내용이 없으면 모르는 조건입니다.",
]
COMPANIES = [
    {"유형": "중소기업(법인)", "업종": "소프트웨어 개발", "업력": "2년", "직원 수": "6명", "대표자 나이": "34세", "인증": "없음"},
    {"유형": "소상공인(개인사업자)", "업종": "음식점", "업력": "5년", "직원 수": "2명", "대표자 나이": "47세", "인증": "없음"},
    {"유형": "중소기업(법인)", "업종": "금속 가공 제조", "업력": "12년", "직원 수": "38명", "대표자 나이": "56세", "인증": "벤처기업"},
    {"유형": "예비창업자", "업종": "식품 제조 준비", "업력": "사업자등록 전", "직원 수": "0명", "대표자 나이": "29세", "인증": "없음"},
]
REGIONS = ["서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주"]


def company(i: int, title: str) -> dict:
    """공고 순서로 회사를 정한다. 공고 제목의 지역과 같은 회사, 다른 회사를 번갈아 준다. 정답을 보고 고르지 않는다."""
    c = dict(COMPANIES[i % len(COMPANIES)])
    home = next((r for r in REGIONS if r in title[:12]), "경기")
    c["소재지"] = home if i % 3 else next(r for r in ("서울", "부산") if r != home)
    return c


def pick(rows: list[dict], count: int, seed: int) -> list[dict]:
    ok = [r for r in rows if re.sub(r"\D", "", r["notice_id"].split(":")[-1]).lstrip("0")[-6:] not in SEEN and 150 <= len(r["source_text"]) <= 6000]
    ok.sort(key=lambda r: r["notice_id"])
    if len(ok) < count:
        raise SystemExit(f"쓸 수 있는 공고가 {len(ok)}개뿐입니다(필요 {count}개)")
    return random.Random(seed).sample(ok, count)


def cases(rows: list[dict], count: int = 20, seed: int = 20261223) -> list[dict]:
    out = []
    for n, r in enumerate(pick(rows, count, seed)):
        for k in range(2):  # 공고마다 회사 두 곳
            c = company(n + k * 2 + n // 4, r["title"])
            out.append({"id": f"R{n + 1:02d}-{'AB'[k]}", "title": r["title"], "url": r.get("detail_url") or "",
                        "text": r["source_text"], "company": "\n".join(f"{a}: {b}" for a, b in c.items())})
    return out


def write(path: Path, items: list[dict]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = Workbook()
    ws = wb.active
    ws.title = "안내"
    for t in ["신청 자격 검수표", *RULES, "판정 칸은 목록에서 고릅니다. 이름은 적지 않습니다."]:
        ws.append([t])
    ws["A1"].font = Font(bold=True, size=14)
    ws.column_dimensions["A"].width = 110
    sh = wb.create_sheet("검수")
    sh.append(HEAD)
    for it in items:
        # 엑셀 한 칸은 32,767자까지다. pick이 6,000자로 막는다. '='로 시작하는 원문이 수식이 되지 않게 글자로 적는다
        sh.append([it["id"], it["title"], it["text"], it["company"], None, None])
        for cell in sh[sh.max_row]:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if isinstance(cell.value, str):
                cell.data_type = "s"
        if it["url"].startswith("http"):
            sh.cell(sh.max_row, 2).hyperlink = it["url"]
    for col, w in zip("ABCDEF", (9, 32, 90, 30, 14, 45), strict=True):
        sh.column_dimensions[col].width = w
    for cell in sh[1]:
        cell.font = Font(bold=True)
    dv = DataValidation(type="list", formula1='"' + ",".join(LABELS) + '"', allow_blank=True)
    sh.add_data_validation(dv)
    dv.add(f"E2:E{sh.max_row}")
    sh.freeze_panes = "A2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def read(path: Path) -> dict[str, str]:
    from openpyxl import load_workbook
    out = {}
    wb = load_workbook(path)
    for row in wb["검수"].iter_rows(min_row=2, values_only=True):
        if row and row[0]:
            v = str(row[4] or "").strip()
            if v and v not in LABELS:
                raise SystemExit(f"{path.name} {row[0]}: 판정 '{v}'을 읽을 수 없습니다")
            out[row[0]] = LABELS.get(v, "")
    return out


def score(a: dict[str, str], b: dict[str, str]) -> dict:
    if set(a) != set(b):
        raise SystemExit("두 검수표의 문항이 다릅니다")
    empty = sorted(k for k in a if not a[k] or not b[k])
    if empty:  # 빈 칸을 빼고 재면 어려운 문항이 빠져 일치도가 높게 나온다
        raise SystemExit(f"판정이 빈 문항이 {len(empty)}개 있습니다: {', '.join(empty[:10])}")
    ids = sorted(a)
    rep = pair_report([a[i] for i in ids], [b[i] for i in ids], list(LABELS.values()), reps=2000, seed=20261216)
    return {"n": len(ids), "before": {"n": 47, "kappa": 0.4307}, "report": rep,
            "disagreements": [{"id": i, "A": a[i], "B": b[i]} for i in ids if a[i] != b[i]]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="두 사람 독립 검수표")
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make")
    m.add_argument("--notices", type=Path, required=True)
    m.add_argument("--out", type=Path, required=True)
    m.add_argument("--count", type=int, default=20)
    s = sub.add_parser("score")
    s.add_argument("--a", type=Path, required=True)
    s.add_argument("--b", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    x = ap.parse_args(argv)
    if x.cmd == "make":
        items = cases(json.loads(x.notices.read_text(encoding="utf-8")), x.count)
        for who in "AB":
            path = x.out / f"검수표_{who}.xlsx"
            if path.exists():
                raise SystemExit(f"{path}가 이미 있습니다. 채운 답을 덮어쓰지 않습니다")
            write(path, items)
        print(f"공고 {x.count}개, 문항 {len(items)}개: {x.out}")
        return 0
    res = score(read(x.a), read(x.b))
    x.out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"n": res["n"], "report": res["report"], "disagreements": len(res["disagreements"])}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
