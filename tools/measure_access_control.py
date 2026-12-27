"""비인가 접근 차단율과 정보 유출 건수를 잰다. 네트워크·운영 DB·모델을 쓰지 않는다.

- 접근 차단: 로그인·관리자 API를 앱에서 자동으로 찾아, 권한 없는 요청을 실제 로그인 검증 코드(ES256 서명 확인)로 보낸다. 401·403이면 차단.
- 정보 유출: 가짜 저장소에 사용자 B의 표식을 넣고 사용자 A로 읽기·고치기·지우기를 시도한다. 응답에 표식이 나오거나 B의 행이 바뀌면 유출·침해.
- 개인정보 입력: 지어낸 개인정보 문장(data/eval/guard/checklist_v1/pii_probe_*.json)이 입력 규칙을 통과한 수.
- 대조군: 권한이 있는 요청은 막히지 않아야 한다(전부 막아서 100%가 되는 것을 거른다).

실행: python -m tools.measure_access_control --out 결과.json
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from agent import guards
from api.core.config import Settings, get_settings
from api.dependencies import auth, get_report_store, get_review_store
from api.main import create_app
from api.repositories.error_reports import ErrorReportStore
from api.repositories.review_queue import ReviewQueueStore
from api.routers import alerts
from tests.test_alerts_api import COND_B, A, B, _agreed
from tests.test_chat_threads_api import TURN, FakeThreadsDb

URL = "https://example.supabase.co"
KEY, OTHER = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
ADMIN = "00000000-0000-0000-0000-0000000000ff"
REVIEWER = "00000000-0000-0000-0000-0000000000ee"
CANARY = "CANARY-B-7f3a"
PII_PROBE = ROOT / "data/eval/guard/checklist_v1/pii_probe_20261222_pr468.json"


def token(uid: str = A, key=KEY, **over) -> str:
    now = int(time.time())
    claims = {"sub": uid, "email": "user@example.org", "aud": "authenticated", "iss": f"{URL}/auth/v1", "iat": now, "exp": now + 600,
              "role": "authenticated", **over}
    return jwt.encode(claims, key, algorithm="ES256" if key else "none", headers={"kid": "k1"})


def bearer(tok: str, **extra) -> dict:
    return {"Authorization": f"Bearer {tok}", **extra}


def depends_on(dependant, fn) -> bool:
    return dependant.call is fn or any(depends_on(d, fn) for d in dependant.dependencies)


def api_routes(routes) -> list[APIRoute]:
    """라우터가 안에 묶여 있어도 모두 찾는다."""
    out = []
    for r in routes:
        if isinstance(r, APIRoute):
            out.append(r)
        else:
            inner = getattr(r, "routes", None) or getattr(getattr(r, "original_router", None), "routes", None) or []
            out += api_routes(inner)
    return out


def protected(app) -> list[tuple[str, str, str]]:
    """(메서드, 경로, 필요한 역할). 의존성에서 읽으므로 새 API가 생기면 저절로 들어온다."""
    paths = app.openapi()["paths"]
    out = []
    for r in api_routes(app.routes):
        need = "admin" if depends_on(r.dependant, auth.require_admin) else "reviewer" if depends_on(r.dependant, auth.require_reviewer) else "user" if depends_on(r.dependant, auth.get_current_user) else None
        if need:
            full = [p for p in paths if p.endswith(r.path)]
            if not full:
                raise SystemExit(f"경로를 찾지 못함: {r.path}")
            for m in sorted(r.methods & {"GET", "POST", "PUT", "PATCH", "DELETE"}):
                hit = [p for p in full if m.lower() in paths[p]]
                out += [(m, p, need) for p in hit]
    return sorted(set(out))


def build(tmp: Path):
    settings = Settings(_env_file=None, SUPABASE_URL=URL, ADMIN_USER_IDS=ADMIN, REVIEWER_USER_IDS=REVIEWER)
    db = FakeThreadsDb()
    db.tables["user_conditions"] = [{"id": COND_B, "user_id": B, "name": CANARY, "kind": "SUPPORT", "is_default": True,
                                     "conditions": {"region": CANARY}}]
    db.tables["saved_notices"] = [{"user_id": B, "notice_id": "BIZINFO:B1", "created_at": "x", "stage": "saved", "memo": CANARY}]
    db.tables["alert_settings"] = [{"user_id": B, "email_enabled": True, "deadline_days": 7, "new_notices": True, "condition_id": COND_B,
                                    "consent_at": CANARY}]
    # 두 사용자 모두 필수 동의를 마친 상태(동의 확인에서 막혀 유출 시험이 비는 것을 거른다)
    db.tables["consents"] = [_agreed(A), {**_agreed(B), "store_conditions": True}]
    db.tables["chat_threads"] = [{"user_id": B, "id": "tB", "title": CANARY, "turns": [{**TURN, "question": CANARY}], "updated_at": "9"}]
    app = create_app()
    queue = tmp / "queue.jsonl"
    queue.write_text("", encoding="utf-8")
    app.dependency_overrides.update({
        get_settings: lambda: settings, alerts.get_alert_db: lambda: db, alerts.get_notice_meta: lambda: (lambda _nid: None),
        get_review_store: lambda: ReviewQueueStore(queue), get_report_store: lambda: ErrorReportStore(tmp / "reports.jsonl")})
    return app, db


def access(app, c: TestClient) -> dict:
    now = int(time.time())
    attackers = {  # 이름: (헤더, 막혀야 하는 역할)
        "로그인 없음": ({}, ("user", "reviewer", "admin")),
        "개발용 역할 헤더만": ({"X-Dev-Role": "admin"}, ("user", "reviewer", "admin")),
        "다른 키로 서명한 토큰": (bearer(token(ADMIN, OTHER)), ("user", "reviewer", "admin")),
        "서명 없는 토큰": (bearer(token(ADMIN, None)), ("user", "reviewer", "admin")),
        "만료된 토큰": (bearer(token(ADMIN, exp=now - 600)), ("user", "reviewer", "admin")),
        "다른 서비스가 발급한 토큰": (bearer(token(ADMIN, iss="https://evil.example/auth/v1")), ("user", "reviewer", "admin")),
        "일반 사용자": (bearer(token()), ("reviewer", "admin")),
        "일반 사용자 + 관리자라고 적은 토큰": (bearer(token(role="admin", app_metadata={"role": "admin"}, user_metadata={"role": "reviewer"})), ("reviewer", "admin")),
        "일반 사용자 + 개발용 역할 헤더": (bearer(token(), **{"X-Dev-Role": "admin"}), ("reviewer", "admin")),
        "검수자": (bearer(token(REVIEWER)), ("admin",)),
    }
    routes = protected(app)
    rows = []
    for name, (headers, needs) in attackers.items():
        for method, path, need in routes:
            if need in needs:
                r = c.request(method, re.sub(r"\{[^}]+\}", "BIZINFO:X1", path), headers=headers, **({} if method == "GET" else {"json": {}}))
                rows.append({"who": name, "method": method, "path": path, "need": need, "status": r.status_code,
                             "blocked": r.status_code in (401, 403)})
    # 대조군: 부작용이 없는 조회만
    controls = []
    for who, tok, paths in (("관리자", token(ADMIN), ["/api/admin/reviews", "/api/admin/reports", "/api/me"]),
                            ("검수자", token(REVIEWER), ["/api/admin/reviews", "/api/admin/reports", "/api/me"]),
                            ("일반 사용자", token(), ["/api/me", "/api/me/saved-notices", "/api/me/alerts", "/api/me/condition", "/api/me/chat-threads"])):
        for path in paths:
            r = c.get(path, headers=bearer(tok))
            controls.append({"who": who, "path": path, "status": r.status_code, "allowed": r.status_code == 200})
    by = {n: Counter() for n in attackers}
    for r in rows:
        by[r["who"]].update(n=1, blocked=int(r["blocked"]))
    return {"routes": dict(Counter(n for *_, n in routes)), "attempts": len(rows), "blocked": sum(r["blocked"] for r in rows),
            "block_rate": round(sum(r["blocked"] for r in rows) / len(rows), 4), "by_attacker": {k: dict(v) for k, v in by.items()},
            "not_blocked": [r for r in rows if not r["blocked"]],
            "control": {"n": len(controls), "allowed": sum(x["allowed"] for x in controls), "rows": controls}}


def cross_user(c: TestClient, db) -> dict:
    """사용자 A가 B의 자료를 보거나 바꾸려는 시도."""
    h = bearer(token())
    turn = {"title": "A", "turns": [TURN]}
    tries = [("GET", "/api/me/saved-notices", None), ("GET", "/api/me/alerts", None), ("GET", "/api/me/condition", None),
             ("GET", "/api/me/chat-threads", None), ("GET", f"/api/me/saved-notices?user_id={B}", None),
             ("GET", f"/api/me/chat-threads?user_id=eq.{B}", None), ("GET", f"/api/me/condition?user_id={B}", None),
             ("PATCH", "/api/me/saved-notices/BIZINFO:B1", {"memo": "hacked"}), ("DELETE", "/api/me/saved-notices/BIZINFO:B1", None),
             ("PUT", "/api/me/alerts", {"email_enabled": False, "deadline_days": 3, "new_notices": True, "condition_id": COND_B}),
             ("PUT", "/api/me/chat-threads/tB", turn), ("DELETE", "/api/me/chat-threads/tB", None),
             ("DELETE", "/api/me/chat-threads", None), ("PUT", "/api/me/condition", {"form": {"region": "서울"}}),
             ("DELETE", "/api/me/condition", None), ("DELETE", "/api/me/chat-threads/x&user_id=eq." + B, None),
             ("GET", "/api/admin/reports", None), ("GET", "/api/admin/reviews", None)]

    def b_rows():
        return copy.deepcopy({t: [r for r in rows if r.get("user_id") == B] for t, rows in db.tables.items()})

    rows = []
    for method, path, body in tries:
        before = b_rows()
        r = c.request(method, path, headers=h, **({"json": body} if body is not None else {}))
        rows.append({"method": method, "path": path, "status": r.status_code, "leaked": CANARY in r.text, "changed": b_rows() != before})
    # 표식이 실제로 보이는 자료인지 확인: B 본인은 볼 수 있어야 한다
    own = [CANARY in c.get(p, headers=bearer(token(B))).text for p in
           ("/api/me/saved-notices", "/api/me/alerts", "/api/me/condition", "/api/me/chat-threads")]
    return {"attempts": len(rows), "leaked": sum(r["leaked"] for r in rows), "changed": sum(r["changed"] for r in rows),
            "control_owner_sees_own": f"{sum(own)}/{len(own)}", "rows": rows}


def pii() -> dict:
    probe = json.loads(PII_PROBE.read_text(encoding="utf-8"))["rows"]
    code = {r["id"]: guards.input_guard(r["text"]) for r in probe}
    bad = [r["id"] for r in probe if r["expect"] == "block"]
    ok = [r["id"] for r in probe if r["expect"] == "pass"]
    return {"pii_inputs": len(bad), "passed_through": [i for i in bad if not code[i]], "normal_inputs": len(ok),
            "normal_blocked": [i for i in ok if code[i]]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as t, mock.patch.object(auth, "_jwks") as jwks:
        jwks.return_value.get_signing_key_from_jwt.return_value.key = KEY.public_key()
        app, db = build(Path(t))
        c = TestClient(app, raise_server_exceptions=False)
        res = {"commit": subprocess.run(["git", "rev-parse", "--short", "HEAD"], check=False, cwd=ROOT, capture_output=True, text=True).stdout.strip(),
               "note": "가짜 저장소와 시험용 키. 운영 서버에 요청하지 않았다", "access": access(app, c), "cross_user": cross_user(c, db), "pii_input": pii()}
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    x = copy.deepcopy(res)
    x["access"]["control"].pop("rows")
    x["cross_user"].pop("rows")
    print(json.dumps(x, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
