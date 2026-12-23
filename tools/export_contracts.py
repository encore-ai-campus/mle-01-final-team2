"""API 명세를 코드에서 뽑아 docs/api에 쓴다(2026-12-23). 네트워크·비밀값·데이터 없이 돈다.

  python tools/export_contracts.py           # 다시 만든다
  python tools/export_contracts.py --check   # 코드와 다르면 1로 끝난다(tests/test_contracts.py도 같은 것을 본다)

- docs/api/openapi.json    HTTP API 전체(FastAPI가 만든 OpenAPI 3.1)
- docs/api/HTTP_API.md     경로 목록
- docs/api/CHAT_EVENTS.md  채팅 이벤트와 에이전트 사이 데이터(agent/events.py)
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "api"
NOTE = "<!-- 자동으로 만든 파일이다. 고치지 말고 `python tools/export_contracts.py`를 돌린다 -->\n\n"
METHODS = ("get", "post", "put", "patch", "delete")


def openapi() -> dict:
    from api.main import create_app

    log = logging.getLogger("jiwongak")
    old, log.disabled = log.disabled, True
    try:
        spec = create_app().openapi()
    finally:
        log.disabled = old
    spec["info"]["title"] = "지원각 API"  # 환경 변수(APP_NAME)와 상관없이 같은 결과
    for _, _, op in operations(spec):  # 문서용 모델(responses=)을 붙이면 `-> dict`가 만든 일반 객체 표시가 $ref 옆에 남는다. 모델만 남긴다
        for res in op["responses"].values():
            for media in (res.get("content") or {}).values():
                if "$ref" in media.get("schema", {}):
                    media["schema"] = {"$ref": media["schema"]["$ref"]}
    return spec


def _ref(schema: dict | None) -> str:
    return (schema or {}).get("$ref", "").rsplit("/", 1)[-1]


def _returns(response: dict) -> str:
    """응답 하나의 형식: 모델 이름, JSON이 아니면 내용 종류(text/event-stream 등), 모르면 빈 글자."""
    kind, media = next(iter((response.get("content") or {}).items()), ("", {}))
    return _ref(media.get("schema")) or (kind if kind != "application/json" else "")


def operations(spec: dict):
    for path, ops in spec["paths"].items():
        for m in METHODS:
            if m in ops:
                yield m.upper(), path, ops[m]


def shape(spec: dict) -> dict:
    """라이브러리 버전이 달라도 같은 뼈대: 경로·인자·본문·응답 형식과 스키마의 필드 이름."""
    ops = {}
    for m, path, op in operations(spec):
        body = next(iter((op.get("requestBody") or {}).get("content", {}).items()), (None, {}))
        ok = {c: _returns(r) for c, r in op["responses"].items() if c < "400"}
        ops[f"{m} {path}"] = {"params": sorted(f"{p['in']}:{p['name']}:{bool(p.get('required'))}" for p in op.get("parameters", [])),
                              "body": [body[0], _ref(body[1].get("schema"))], "ok": ok}
    models = {k: [sorted(v.get("properties", {})), sorted(v.get("required", []))]
              for k, v in spec.get("components", {}).get("schemas", {}).items() if k not in ("HTTPValidationError", "ValidationError")}
    return {"operations": ops, "schemas": models}


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def http_md(spec: dict) -> str:
    rows = list(operations(spec))
    ops = shape(spec)["operations"]
    missing = [k for k, v in ops.items() if not any(v["ok"].values())]
    out = [NOTE + "# HTTP API 목록\n", (f"경로 {len(rows)}개. 인자와 본문의 자세한 형식은 [openapi.json](openapi.json)에 있다. "
           "채팅 응답은 [CHAT_EVENTS.md](CHAT_EVENTS.md)를 본다.\n"),
           (f"성공 응답 형식을 적은 것은 {len(rows) - len(missing)}개다" + (f"(\"-\" {len(missing)}개는 라우터 코드를 봐야 한다)" if missing else "") + ". "
            "모델 이름은 openapi.json의 `components.schemas`에 있고, JSON이 아니면 내용 종류를 적었다. 라우터에 `response_model`이 있는 경로만 "
            "서버가 나가는 값을 모델로 거르고, 나머지는 문서용이다. 실제 응답과 맞는지는 `tests/test_api_response_docs.py`가 본다.\n")]
    groups: dict[str, list] = {}
    for m, p, op in rows:
        groups.setdefault((op.get("tags") or ["기타"])[0], []).append((m, p, op))
    for tag, items in groups.items():
        out += [f"## {tag}\n", "| 경로 | 하는 일 | 본문 | 응답 |", "|---|---|---|---|"]
        for m, p, op in items:
            sh = shape({"paths": {p: {m.lower(): op}}})["operations"][f"{m} {p}"]
            about = (op.get("description") or op.get("summary") or "").split("\n\n")[0]
            res = next((v for v in sh["ok"].values() if v), "-")
            out.append(f"| `{m} {p}` | {_cell(about)} | {sh['body'][1] or sh['body'][0] or '-'} | {res} |")
        out.append("")
    return "\n".join(out)


def _table(head: str, rows: dict[str, str]) -> list[str]:
    return [f"| {head} | 뜻 |", "|---|---|", *(f"| `{k}` | {_cell(v)} |" for k, v in rows.items()), ""]


def events_md() -> str:
    from agent.events import BANNERS, EVENTS, OUTCOMES, REQUESTS

    out = [NOTE + "# 채팅 이벤트와 에이전트 사이 데이터\n",
           ("`POST /api/chat`은 이벤트를 차례로 흘려보낸다(SSE). 한 이벤트는 `event: <종류>` 줄과 `data: {\"type\": \"<종류>\", ...}` 줄이다. "
           "기준은 [`agent/events.py`](../../agent/events.py)이고 요청 형식은 [openapi.json](openapi.json)의 `ChatRequest`다.\n"),
           "## 순서\n", ("```mermaid\nsequenceDiagram\n  participant W as 웹\n  participant O as 오케스트레이터\n  participant A as 하위 에이전트\n"
           "  W->>O: POST /api/chat\n  O-->>W: route\n  loop 계획의 에이전트마다\n    O-->>W: agent (start)\n    O->>A: 요청\n"
           "    A-->>W: 근거 (verdict · retrieval · definition …)\n    A-->>W: token\n    A->>O: done (단계 결과)\n    O-->>W: agent (end)\n  end\n"
           "  O-->>W: done\n```\n"),
           ("- 하위 에이전트의 `done`은 웹으로 나가지 않는다. 오케스트레이터가 모아 마지막에 한 번만 보낸다.\n"
           "- 입력 가드에 걸리거나 범위 밖이면 하위 에이전트 없이 `token`과 `done`만 나간다(범위 밖은 `route`도 나간다).\n"
           "- 도중에 예외가 나면 `error`로 끝나고 `done`은 오지 않는다.\n"),
           "## 이벤트\n", "| 이벤트 | 보내는 곳 | 뜻 | 웹이 쓰나 |", "|---|---|---|---|",
           *(f"| [`{k}`](#{k}) | {e.sender} | {_cell(e.about)} | {'예' if e.web else '아니요(평가·관측용)'} |" for k, e in EVENTS.items()), ""]
    for k, e in EVENTS.items():
        out += [f"### {k}\n", "| 필드 | 늘 있나 | 뜻 |", "|---|---|---|",
                *(f"| `{f}` | 예 | {_cell(d)} |" for f, d in e.required.items()),
                *(f"| `{f}` | 때에 따라 | {_cell(d)} |" for f, d in e.optional.items()), ""]
    out += ["## 결과 값(`outcome`)\n", *_table("값", OUTCOMES), "## 배너 코드\n", *_table("코드", BANNERS),
            "## 오케스트레이터가 하위 에이전트에 넘기는 값\n",
            "하위 에이전트는 서로 직접 부르지 않는다. 오케스트레이터가 앞 단계 결과에서 공고 범위와 판정을 꺼내 다음 단계에 넘긴다.\n"]
    for name, fields in REQUESTS.items():
        out += [f"### {name}{'' if name == '공통' else ' 요청'}\n", *(_table("필드", fields) if fields else ["공통 값만 받는다.\n"])]
    return "\n".join(out)


def build() -> dict[str, str]:
    spec = openapi()
    return {"openapi.json": json.dumps(spec, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
            "HTTP_API.md": http_md(spec).rstrip() + "\n", "CHAT_EVENTS.md": events_md().rstrip() + "\n"}


def stale() -> list[str]:
    """코드와 어긋난 파일 이름."""
    bad = []
    for name, text in build().items():
        p = OUT / name
        old = p.read_text(encoding="utf-8") if p.exists() else ""
        same = old and shape(json.loads(old)) == shape(json.loads(text)) if name.endswith(".json") else old == text
        if not same:
            bad.append(name)
    return bad


def main() -> int:
    if "--check" in sys.argv[1:]:
        bad = stale()
        print("코드와 다름: " + ", ".join(bad) + "\n고치기: python tools/export_contracts.py" if bad else "명세가 코드와 같다")
        return 1 if bad else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in build().items():
        (OUT / name).write_text(text, encoding="utf-8", newline="\n")
        print("씀", (OUT / name).relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
