#!/usr/bin/env python3
"""매일 한 번 도는 데이터 파이프라인(2026-11-30 사용자 결정·팀 검토 전).

수집 → 파싱 → 첨부(새 파일만) → 정리층 → 검증 → 마감 공고 분리 → 지금 데이터 교체(LATEST)
→ 그래프 내보내기 → 요건 검수 큐 → 벡터 색인(바뀐 청크만 임베딩) → Aura 적재 → Supabase → 수집 기록(Supabase) → 실행 보고서

원칙
- 각 단계는 따로 프로세스로 차례대로 돈다(2GB 서버에서 메모리를 나눠 쓴다). 단계마다 걸린 시간·결과를 보고서에 남긴다
- **서비스 데이터는 검증을 통과해야만 바뀐다.** 수집이 불완전하거나, 정리층에 중복·고아 청크가 있거나,
  모집 중 공고가 이전보다 절반 넘게 줄면 멈추고 `data/cleaned/LATEST`는 그대로 둔다(어제 데이터로 계속 서비스).
  기업마당이 마감일 없는 공고를 한꺼번에 마감한 것은 공고 화면에서 확인되면 통과시킨다(tools/pipeline/closed_check.py)
- 마감 공고는 지우지 않고 `data/archive/closed/`로 옮긴다(tools/pipeline/archive.py)
- Aura는 새로·바뀐 것을 쓰고, 바뀐 공고에서 사라진 요건·조건은 지운다(`--prune`, 하루 삭제 상한 DAILY_MAX_DELETE). 사람이 검수한 노드는 도구가 보호한다
- 검수 큐는 검수한 행을 덮어쓰지 않는다(원문이 바뀌면 stale_source). Supabase에서 지우지 않는다
- 첨부는 새 공고 파일만 받아 kordoc으로 읽는다(표는 GFM 표). 이미지·스캔 PDF는 kordoc 내장 OCR(PP-OCRv5)로 읽고
  OCR_LOW_TRUST로 표시한다(검토 전에는 요건 근거로 쓰지 않음). kordoc이 없으면 내장 추출기, OCR은 Tesseract가 있을 때만.
  실패해도 서비스는 API 본문으로 이어 간다(경고)
- 벡터(dense) 색인은 임베딩 설정(EMBED_MODEL·EMBED_BASE_URL)이 있으면 새 스냅숏 청크로 다시 만든다. 내용이 같은 청크는
  다시 임베딩하지 않는다. 설정이 없거나 실패하면 이전 색인을 그대로 두고(경고) 검색은 BM25로 낮춰진다
- 키·주소는 출력하지 않는다. 하위 도구 출력은 실행 폴더의 로그 파일에 남긴다

사용
  python -m tools.pipeline.daily                    # 전체
  python -m tools.pipeline.daily --no-load          # Aura·Supabase에 쓰지 않음(로컬 시험)
  python -m tools.pipeline.daily --skip-collect     # 이미 받은 원본으로 다시 정리·적재
  python -m tools.pipeline.daily --skip-attachments
  python -m tools.pipeline.daily --no-embed         # 벡터 색인을 다시 만들지 않음
  python -m tools.pipeline.daily --cleanup          # 오래된 실행 폴더·마감 공고의 신청 양식 원본 정리(서버 크론이 준다)
  python -m tools.pipeline.daily --retry-pending    # 수집 일시 실패면 알림을 미룬다(pipeline.sh가 30분 뒤 한 번 더 돌린다)
  python -m tools.pipeline.daily --if-changed       # 6시간 간격 수집용: 수집 원본이 앞 실행과 같으면 정리·적재 없이 끝낸다
                                                    # 앞 실행에서 적재만 실패했으면 원본이 같아도 그 단계만 다시 한다(최대 3번, 2026-12-22)
같은 날 두 번째 정리층부터는 스냅숏 이름에 시각을 붙인다(YYYYMMDD_HHMM). 서비스 중인 스냅숏 폴더를 덮어쓰지 않기 위해서다
(2026-12-16 멘토링으로 30분 주기, 2026-12-29부터 6시간 주기. 사용자 결정·팀 검토 전).
끝나면 API를 다시 띄워야 새 데이터가 보인다(deploy/aws/pipeline.sh가 한다).
종료 코드(2026-12-04 사용자 결정, 팀 검토 전)
  0  성공(경고 포함)
  1  실패(데이터 안 바뀜. 검증 실패·예상 못 한 오류)
  2  부분 실패(degraded): 서비스 데이터(LATEST)는 바뀌었지만 그래프 내보내기·Aura·검수 큐·Supabase 쓰기 중 실패가 있다.
     정리층과 그래프·검수 큐가 어긋날 수 있어 사람이 확인해야 한다
  3  원본은 그대로이고 앞 실행에서 실패한 벡터 색인·올리기를 다시 성공했다(--if-changed). API를 다시 띄워야 새 벡터가 보인다
  75 수집 일시 실패(네트워크·수집 불완전, 데이터 안 바뀜). pipeline.sh가 한 번 다시 돌린다
실패·부분 실패는 관리자 메일(PIPELINE_ALERT_TO, tools/pipeline/notify.py)로 바로 알린다. 설정이 없으면 로그만 남긴다

LATEST를 그래프·검수 큐보다 먼저 바꾸는 이유: 그래프 내보내기(graphrag/build.py)·검수 큐·벡터 색인은 모두 data/cleaned/LATEST가
가리키는 스냅숏을 읽는다. API가 시작할 때 꼭 읽는 것은 정리층 스냅숏(공고·판정 엔진)뿐이고, 그래프는 Aura에서 그때그때 읽어
(실패하면 어제 그래프), 벡터 색인·검수 큐는 앞 것을 그대로 쓴다. 그래서 뒤 단계가 실패해도 새 공고·마감을 서비스하는 편이 낫다고 보고
LATEST는 그대로 두되, 상태를 degraded로 남기고 크게 알린다. Aura 적재는 중간에 실패하면 되돌릴 수 없어 LATEST를 되돌려도 맞춰지지 않는다
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tools.pipeline import archive, closed_check, notify, run_summary

KST = timezone(timedelta(hours=9))
DATA = REPO / "data"
BIZ, KS, CLEANED = DATA / "bizinfo", DATA / "kstartup", DATA / "cleaned"
RUNS = DATA / "pipeline" / "runs"
MIN_OPEN_RATIO = 0.5  # 모집 중 공고가 이전 스냅숏의 이 비율 밑으로 줄면 멈춘다
DAILY_MAX_DELETE = 500  # 하루 Aura 삭제(요건·조건·기관 노드+관계) 상한. 넘으면 그날은 쓰지 않는다(사람이 확인 뒤 수동 실행)
# 매일 지우는 노드 종류. 기관은 기관 이름 정리(ORG-1)로 이름이 바뀌면 옛 노드가 남아 공고가 두 기관에 이어지므로 함께 지운다
# (2026-12-03 Aura에서 옛 기관 노드 237개·공고 654건 이중 연결 확인 뒤 추가). 사용자 결정(2026-12-03, 팀 검토 전)
# 공고도 지운다: 그래프 내보내기는 지금 스냅숏 + 마감 보관소(data/archive/closed, 지우지 않음) 공고를 모두 싣는다.
# 그래서 Aura에만 남는 공고는 어디에도 원문이 없는 고아다(2026-12-03 K-Startup 45건을 보관소에 되살린 뒤 추가, 사용자 결정·팀 검토 전)
DAILY_PRUNE_LABELS = ("Requirement", "Condition", "Organization", "Notice")
# LATEST를 바꾼 뒤 이 단계가 실패하면 degraded(종료 코드 2). 정리층과 그래프·검수 큐·수집 기록이 어긋난다.
# 벡터 색인·첨부는 설계상 앞 것으로 이어 가므로(BM25로 낮춤·API 본문) 경고로 둔다
DEGRADE_STEPS = ("graph_export", "aura_sync", "review_queue_build", "review_queue_supabase", "ingest_runs_supabase")
EXIT_OK, EXIT_FAIL, EXIT_DEGRADED, EXIT_RELOAD, EXIT_TRANSIENT = 0, 1, 2, 3, 75
# 적재 단계 → 그 단계가 실패하면 함께 못 하는 뒤 단계. 원본이 그대로인 6시간 간격 수집이 실패한 것만 다시 한다(2026-12-22)
LOAD_STEPS = {"graph_export": "aura_sync", "aura_sync": None, "review_queue_build": "review_queue_supabase",
              "review_queue_supabase": None, "ingest_runs_supabase": None, "dense_index": "vector_push", "vector_push": None}
MAX_LOAD_RETRIES = 3
AURA_SAFETY_STOP = 3  # sync_graph_neo4j.py: 삭제 상한 등에 걸려 아무것도 쓰지 않음. 사람이 볼 일이라 자동으로 다시 하지 않는다


def write_latest(path: Path, value: str) -> None:
    """포인터 파일(LATEST)을 원자적으로 바꾼다. 같은 폴더에 임시 파일을 쓰고 os.replace로 바꿔 끼워,
    API나 다른 도구가 반쯤 쓰인(빈) LATEST를 읽지 않게 한다. 권한은 보통 파일과 같다(API 컨테이너가 읽는다)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def aura_sync_args(host: str, run_id: str, report: Path) -> list[str]:
    """매일 Aura 동기화 명령. 바뀐 공고에서 사라진 요건·조건·기관은 지운다(--prune).
    사람이 검수한 노드는 도구가 보호하고, 한꺼번에 많이 지워지는 것을 막으려고 하루 삭제 상한을 둔다(넘으면 아무것도 쓰지 않고 경고).
    실행 폴더 이름을 실행 ID로 넘겨 노드·관계에 first_run·last_run을 남긴다(--rollback-run으로 이 실행분만 되돌린다)."""
    return ["tools/sync_graph_neo4j.py", "--apply", "--prune", "--prune-labels", *DAILY_PRUNE_LABELS,
            "--max-delete", str(DAILY_MAX_DELETE), "--confirm-host", host, "--with-rules", "--run-id", run_id,
            "--report", str(report)]


class Stop(Exception):
    """이 단계에서 멈추고 서비스 데이터는 바꾸지 않는다. transient: 수집(네트워크) 일시 실패라 다시 돌려 볼 만하다."""

    def __init__(self, msg: str, transient: bool = False):
        super().__init__(msg)
        self.transient = transient


class Run:
    def __init__(self, out: Path):
        self.out, self.steps, self.t0 = out, [], time.time()
        out.mkdir(parents=True, exist_ok=True)
        self.log = open(out / "pipeline.log", "a", encoding="utf-8")  # noqa: SIM115 — 실행 내내 열어 둔다

    def say(self, msg: str) -> None:
        line = f"[{datetime.now(KST):%H:%M:%S}] {msg}"
        print(line, flush=True)
        self.log.write(line + "\n")
        self.log.flush()

    def sh(self, name: str, args: list[str], timeout: int = 1800, fatal: bool = True,
           transient: bool = False) -> subprocess.CompletedProcess | None:
        """도구 하나를 돌린다. 출력은 로그에만 남긴다(키·주소가 섞일 수 있는 줄은 도구가 이미 가린다)."""
        t = time.time()
        self.say(f"▶ {name}")
        try:
            r = subprocess.run([sys.executable, *args], cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout, env={**os.environ, "PYTHONIOENCODING": "utf-8"}, check=False)
            ok, rc, tail = r.returncode == 0, r.returncode, (r.stdout + r.stderr)
        except subprocess.TimeoutExpired:
            r, ok, rc, tail = None, False, "timeout", ""
        self.log.write(f"--- {name} (rc={rc}) ---\n{tail[-20000:]}\n")
        self.step(name, "ok" if ok else ("fail" if fatal else "warn"), seconds=round(time.time() - t, 1), rc=rc)
        if not ok and fatal:
            raise Stop(f"{name} 실패(rc={rc})", transient=transient)
        return r if ok else None

    def step(self, name: str, status: str, **info) -> None:
        self.steps.append({"step": name, "status": status, **info})
        self.say(f"  {status.upper()} {name} {json.dumps(info, ensure_ascii=False)}")

    def report(self, **extra) -> dict:
        rep = {"finished_at": datetime.now(KST).isoformat(timespec="seconds"), "seconds": round(time.time() - self.t0, 1),
               "steps": self.steps, **extra}
        (self.out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        return rep


def push_summary(run: Run, key: str, summary: dict) -> None:
    """실행 요약을 이번 실행에 생긴 Supabase 수집 기록(ingest_runs.steps)에 붙인다. 실패해도 파이프라인은 그대로 끝낸다."""
    try:
        from dotenv import dotenv_values

        from api.repositories.supabase_rest import SupabaseRest

        db = SupabaseRest.from_env({**dotenv_values(REPO / ".env"), **os.environ})
        if db is None:
            run.step("summary_supabase", "skip", reason="SUPABASE 설정 없음")
            return
        since = datetime.fromtimestamp(run.t0, timezone.utc).isoformat(timespec="seconds")
        run.step("summary_supabase", "ok", rows=run_summary.attach(db, key, summary, since))
    except Exception as e:  # noqa: BLE001
        run.step("summary_supabase", "warn", error=type(e).__name__)


def dense_batch(env: dict | None = None) -> int:
    """색인 때 한 번에 보내는 청크 수. 서버 CPU 임베딩(2코어)은 첨부 청크 256개를 요청 하나(120초) 안에 못 끝내
    2026-12-16 14:45 수집에서 새 청크 223개가 APITimeoutError로 색인되지 않았다. 기본 16개씩 보낸다(GPU로 다시 만들 때는 DENSE_INDEX_BATCH로 키운다)."""
    env = os.environ if env is None else env
    try:
        n = int(env.get("DENSE_INDEX_BATCH") or 16)
    except ValueError:
        return 16
    return n if n > 0 else 16


def dense_index(run: Run, a) -> None:
    from agent.rag.embedder import config_from_env

    if a.no_embed:
        run.step("dense_index", "skip", reason="--no-embed")
        return
    try:
        cfg = config_from_env()
    except Exception as e:  # noqa: BLE001 — 설정 파일 문제로 파이프라인을 멈추지 않는다
        run.step("dense_index", "warn", reason=f"설정 읽기 실패 {type(e).__name__}")
        return
    if cfg is None:
        run.step("dense_index", "skip", reason="EMBED_MODEL·EMBED_BASE_URL 없음")
        return
    r = run.sh("dense_index", ["-m", "agent.rag.build_index", "--batch", str(dense_batch())], timeout=2400, fatal=False)
    if r is not None:
        try:
            meta = json.loads(r.stdout.strip().splitlines()[-1])
            run.step("dense_index_summary", "ok", **{k: meta.get(k) for k in ("index", "chunks", "embedded_now", "model", "dim")})
        except (ValueError, IndexError):
            pass
        vector_push(run, a)


def vector_push(run: Run, a) -> None:
    """벡터를 Supabase(pgvector)에 맞춘다(바뀐 청크만). API는 VECTOR_STORE=supabase면 다시 뜰 때 여기서 읽는다."""
    if a.no_load:
        run.step("vector_push", "skip", reason="--no-load")
        return
    if not (os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SECRET_KEY")):
        run.step("vector_push", "skip", reason="SUPABASE_URL·SUPABASE_SECRET_KEY 없음")
        return
    p = run.sh("vector_push", ["-m", "agent.rag.vector_store", "push"], timeout=1800, fatal=False)
    if p is not None:
        try:
            out = json.loads(p.stdout.strip().splitlines()[-1])
            run.step("vector_push_summary", "ok", **{k: out.get(k) for k in ("model", "chunks", "uploaded", "deleted")})
        except (ValueError, IndexError):
            pass


def load(run: Run, a, only: set[str] | None = None) -> None:
    """LATEST를 바꾼 뒤의 단계: 그래프·검수 큐(파일) → 벡터 색인 → Aura·Supabase. only를 주면 그 단계만 한다(다시 시도)."""
    def want(step: str) -> bool:
        return only is None or step in only

    graph_ok = queue_ok = True
    if want("graph_export"):
        graph_ok = run.sh("graph_export", ["tools/graphrag/build.py", "export"], timeout=1800, fatal=False) is not None
    if want("review_queue_build"):
        queue_ok = run.sh("review_queue_build", ["tools/requirement_review_queue.py", "build"], timeout=1800, fatal=False) is not None
        if queue_ok:  # 꺼져 있으면 아무것도 하지 않는다. 실패하면 이 회차는 자동 확인 행만 쓴다
            run.sh("auto_close", ["-m", "tools.auto_close", "--draft"], timeout=2400, fatal=False)
            # 네 구분 자동 판정용 표(ADR-0021). 실패하거나 꺼져 있으면 위 auto_close 결과로 판정한다
            run.sh("auto_table", ["-m", "tools.auto_table_run", "--read"], timeout=2400, fatal=False)
            # 챗봇 추천 순서용 신청 범위. 실패하면 업종 이름 규칙으로 순서를 정한다
            run.sh("notice_scope", ["-m", "tools.notice_scope", "--read"], timeout=1200, fatal=False)
    # 벡터 색인(바뀐 청크만 임베딩). API는 다시 뜰 때 새 색인을 읽는다
    if want("dense_index"):
        dense_index(run, a)
    elif want("vector_push"):
        vector_push(run, a)
    # 적재(Aura·Supabase)
    if a.no_load:
        run.step("load", "skip", reason="--no-load")
        return
    if want("aura_sync"):
        host = aura_host()
        if graph_ok and host:
            run.sh("aura_sync", aura_sync_args(host, run.out.name, run.out / "aura_plan.json"), timeout=1800, fatal=False)
        else:
            run.step("aura_sync", "warn", reason="그래프 내보내기 실패" if not graph_ok else "NEO4J_URI 없음")
    if want("review_queue_supabase") and queue_ok:
        run.sh("review_queue_supabase", ["tools/sync_review_queue_supabase.py", "--push", *([] if full_sync_day(a) else ["--changed"])], timeout=1800, fatal=False)
    if want("ingest_runs_supabase"):
        run.sh("ingest_runs_supabase", ["tools/record_ingest_runs.py", "--push"], timeout=600, fatal=False)


def full_sync_day(a) -> bool:
    """검수 큐를 전부 다시 쓰는 실행인가. 공고가 하나만 늘어도 순위가 모두 밀려 날마다 약 5,300행을 다시 썼다(하루 DB 요청의 80%).
    순위는 관리자 화면의 '큐 순위' 정렬에만 쓰므로 월요일 매일 실행에서만 맞춘다(2026-12-29 사용자 결정·팀 검토 전)."""
    return not a.if_changed and datetime.now(KST).weekday() == 0


def pending_path() -> Path:
    """적재에 실패한 단계 기록. API가 읽어 지표로도 낸다(api/core/host_metrics.py)."""
    return DATA / "pipeline" / "pending_load.json"


def failed_loads(steps: list[dict]) -> tuple[list[str], list[str]]:
    """실패한 적재 단계를 (자동으로 다시 할 것, 사람이 봐야 할 것)으로 나눈다. 명령을 돌리지도 못한 설정 문제는 다시 해도 같다."""
    retry, blocked = set(), set()
    for s in steps:
        name = s["step"]
        if name not in LOAD_STEPS or s.get("status") not in ("fail", "warn"):
            continue
        if name == "aura_sync" and s.get("rc") == AURA_SAFETY_STOP:
            blocked.add(name)
        elif s.get("rc") is not None:
            retry |= {name, LOAD_STEPS[name]} - {None}
        elif name in DEGRADE_STEPS and "graph_export" not in {x["step"] for x in steps if x.get("status") == "warn"}:
            blocked.add(name)
    return [s for s in LOAD_STEPS if s in retry], [s for s in LOAD_STEPS if s in blocked - retry]


def save_pending(snapshot: str, run_name: str, retry: list[str], blocked: list[str], attempts: int = 0) -> None:
    p = pending_path()
    if not retry and not blocked:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    write_latest(p, json.dumps({"snapshot": snapshot, "steps": retry, "blocked": blocked, "attempts": attempts, "run": run_name}))


def read_state(path: Path) -> dict | None:
    """상태 파일(JSON 객체)을 읽는다. 없으면 {}, 비었거나 잘려 읽지 못하면 None(디스크 부족·강제 종료). 예외를 내지 않는다."""
    try:
        d = _json(path)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def read_pending(snapshot: str) -> dict | None:
    """지금 서비스 중인 스냅숏의 실패 기록. 다른 스냅숏 것이거나 없으면 {}, 믿을 수 없는 파일이면 None."""
    d = read_state(pending_path())
    if d is None or (d and not isinstance(d.get("snapshot"), str)):
        return None
    if d.get("snapshot") != snapshot:
        return {}
    steps, blocked, n = d.get("steps"), d.get("blocked", []), d.get("attempts")
    if not isinstance(steps, list) or not isinstance(blocked, list) or type(n) is not int or n < 0:
        return None
    return {"steps": [s for s in LOAD_STEPS if s in steps], "blocked": [s for s in LOAD_STEPS if s in blocked], "attempts": n}


def retry_load(run: Run, a, snapshot: str) -> int:
    """원본이 그대로일 때: 앞 실행에서 실패한 적재 단계만 다시 한다. 공고 정리·LATEST는 건드리지 않는다."""
    if a.no_load:
        return EXIT_OK
    pend = read_pending(snapshot)
    if pend is None:
        # 몇 번 다시 했는지, 삭제 상한에 걸려 막힌 단계인지 알 수 없다. 자동으로 적재하지 않고 모두 '사람 확인'으로 남긴다(지표에 보인다).
        # 다음 전체 실행이 기록을 새로 쓴다. 파일을 고쳐 써 두므로 메일은 한 번만 간다
        run.step("pending_load", "warn", reason="남은 적재 기록을 읽지 못함. 자동으로 다시 하지 않는다")
        save_pending(snapshot, run.out.name, [], list(LOAD_STEPS), MAX_LOAD_RETRIES)
        alert(run, "retry_exhausted", {"snapshot": snapshot, "reason": "pending_load.json을 읽지 못함", "blocked": list(LOAD_STEPS)})
        return EXIT_OK
    if not pend or not pend["steps"] or pend["attempts"] >= MAX_LOAD_RETRIES:
        return EXIT_OK
    n = pend["attempts"] + 1
    # 횟수를 먼저 적는다. 도중에 죽어도(메모리 부족 등) 끝없이 되풀이하지 않는다
    save_pending(snapshot, run.out.name, pend["steps"], pend["blocked"], n)
    run.say(f"적재 다시 시도 {n}/{MAX_LOAD_RETRIES}: {', '.join(pend['steps'])}")
    mark = len(run.steps)
    load(run, a, set(pend["steps"]))
    done = run.steps[mark:]
    left, stopped = failed_loads(done)
    blocked = [s for s in LOAD_STEPS if s in {*pend["blocked"], *stopped}]
    save_pending(snapshot, run.out.name, left, blocked, n)
    summary = {"snapshot": snapshot, "attempt": n, "tried": pend["steps"], "left": left, "blocked": blocked}
    if not left and not blocked:
        alert(run, "recovered", summary)
    elif stopped or (left and n >= MAX_LOAD_RETRIES):
        alert(run, "retry_exhausted", summary)
    ok = {s["step"] for s in done if s.get("status") == "ok"}
    if "vector_push" in ok or ("dense_index" in ok and "vector_push" not in left):
        return EXIT_RELOAD
    return EXIT_DEGRADED if any(s in DEGRADE_STEPS for s in [*left, *stopped]) else EXIT_OK


def _read(p: Path) -> str | None:
    return p.read_text(encoding="utf-8").strip() if p.exists() else None


def _json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def still_open(path: Path, today: str) -> dict[str, int] | None:
    """앞 스냅숏에서 오늘도 접수 중이어야 할 공고 수(출처별). 파일이 없으면 None."""
    if not path.exists():
        return None
    out: dict[str, int] = {}
    with path.open(encoding="utf-8") as f:
        for n in (json.loads(line) for line in f if line.strip()):
            end = n.get("application_end")
            if n.get("is_open") and (not end or str(end)[:10] >= today):
                out[n["source_system"]] = out.get(n["source_system"], 0) + 1
    return out


def check_cleaned(rep: dict, prev: dict | None, expected: dict[str, int] | None = None) -> list[str]:
    """정리층 검증. 문제 목록(비면 통과).
    expected(still_open)를 주면 그 수와 견준다. 12-31에 한꺼번에 마감된 것을 수집 오류로 보고 멈춘 일이 있었다(2027-01-01)."""
    v = rep.get("validation") or {}
    bad = [f"{k}={v.get(k)}" for k in ("notice_id_duplicates", "chunk_id_duplicates", "chunks_without_notice") if v.get(k)]
    now_open = v.get("open_by_source") or {}
    before = ((prev or {}).get("validation") or {}).get("open_by_source") or {}
    for src, n0 in before.items():
        n0 = n0 if expected is None else min(n0, expected.get(src, 0))
        if n0 >= 20 and now_open.get(src, 0) < n0 * MIN_OPEN_RATIO:
            bad.append(f"{src} 모집 중 {n0}→{now_open.get(src, 0)}(절반 넘게 줄어듦)")
    if not v.get("notice_count"):
        bad.append("공고 0건")
    return bad


def attachment_dir(root: Path | None = None) -> Path | None:
    """이어받을 첨부 폴더: 공고문 본문(PRINT_BODY)을 가장 많이 받은 날짜 이름 폴더(manual_* 제외).
    manifest의 all 값은 --notice로 보충할 때 덮일 수 있어 보지 않는다."""
    root = root or BIZ / "files"
    best, most = None, 0
    for d in sorted(root.iterdir()) if root.exists() else []:
        m = _json(d / "manifest.json") if d.is_dir() and d.name[:8].isdigit() else {}
        ok = sum(1 for r in m.get("results", []) if r.get("status") == "OK")
        if m.get("role", "PRINT_BODY") == "PRINT_BODY" and ok > most:
            best, most = d, ok
    return best


FORM_FILES = BIZ / "files" / "forms"


def update_forms(run: Run, raw_run: str) -> None:
    """분류(파일 이름) → 새 양식만 받기(이어받기) → 항목 뽑기(새 파일만 kordoc). 실패해도 서비스는 어제 양식으로 이어 간다(경고).
    결과는 data/bizinfo/forms/<raw run>/form_fields.jsonl — API(FormStore)가 다시 뜰 때 읽는다."""
    cand = BIZ / "forms" / raw_run / "form_candidates.jsonl"
    if run.sh("forms_classify", ["tools/classify_form_attachments.py", "--run", raw_run], timeout=600, fatal=False) is None or not cand.exists():
        return
    where = ["--resume", str(FORM_FILES)] if (FORM_FILES / "manifest.json").exists() else ["--out-dir", str(FORM_FILES)]
    if run.sh("forms_download", ["tools/download_bizinfo_attachments.py", "--forms", str(cand), "--all", *where],
              timeout=3600, fatal=False) is None:
        return
    run.sh("forms_extract", ["tools/extract_form_fields.py", "--files", str(FORM_FILES), "--run", raw_run], timeout=3600, fatal=False)


def last_inputs_path() -> Path:
    """마지막으로 서비스 데이터를 바꾼 수집 원본의 지문(--if-changed가 비교)."""
    return DATA / "pipeline" / "last_inputs.json"


def input_fingerprint(parsed_notices: Path, kstartup_dir: Path) -> str:
    """수집 원본 지문. 기업마당은 공고별 content_hash(수집 시각 칸 제외), K-Startup은 원본 줄(시각 칸 없음)을 정렬해 합친다."""
    import hashlib

    h = hashlib.sha256()
    rows = [json.loads(l) for l in parsed_notices.read_text(encoding="utf-8").split("\n") if l.strip()] if parsed_notices.exists() else []
    for nid, ch in sorted((r.get("notice_id", ""), r.get("content_hash", "")) for r in rows):
        h.update(f"B|{nid}|{ch}\n".encode())
    kfile = kstartup_dir / "announcements_all.jsonl"
    if kfile.exists():
        for line in sorted(l for l in kfile.read_text(encoding="utf-8").split("\n") if l.strip()):
            h.update(b"K|" + line.encode() + b"\n")
    return h.hexdigest()


def snapshot_name(today: str, cleaned: Path, now: datetime) -> str:
    """정리층 스냅숏 이름. 그날 첫 실행은 YYYYMMDD, 이미 있으면 YYYYMMDD_HHMM(서비스 중인 폴더를 덮어쓰지 않는다)."""
    base = today.replace("-", "")
    return base if not (cleaned / base).exists() else f"{base}_{now:%H%M}"


RETAIN = {"kstartup/raw": 3, "bizinfo/raw": 14, "bizinfo/parsed": 14, "cleaned": 5, "pipeline/runs": 60}


def cleanup(keep: set[str], retain: dict[str, int] = RETAIN, root: Path | None = None) -> dict[str, int]:
    """오래된 실행 폴더를 지운다(서버 디스크 20GB, K-Startup 원본은 하루 72MB). 폴더마다 최근 N개만 둔다.
    지금·앞 스냅숏(keep), 날짜 이름이 아닌 폴더(예: 00_manual_), 각 폴더의 LATEST가 가리키는 실행은 지우지 않는다.
    수집 기록(ingest_runs)은 이미 Supabase에 있어 원본을 지워도 운영 화면은 그대로다."""
    import shutil

    root = root or DATA  # 부를 때 정한다(시험이 실제 data/를 지우지 않게)
    out = {}
    for rel, n in retain.items():
        d = root / rel
        if not d.exists():
            continue
        pinned = keep | {_read(d / "LATEST") or ""}
        runs = sorted(p for p in d.iterdir() if p.is_dir() and p.name[:8].isdigit())
        old = [p for p in runs[:-n] if p.name not in pinned] if len(runs) > n else []
        for p in old:
            shutil.rmtree(p, ignore_errors=True)
        out[rel] = len(old)
    return out


def aura_host() -> str | None:
    from dotenv import dotenv_values

    uri = os.environ.get("NEO4J_URI") or (dotenv_values(REPO / ".env").get("NEO4J_URI") if (REPO / ".env").exists() else None)
    return urlparse(uri).hostname if uri and "://" in uri else None


def degraded_steps(steps: list[dict]) -> list[str]:
    """LATEST를 바꾼 뒤 실패한 단계 중 정리층과 그래프·검수 큐·Supabase가 어긋나게 하는 것."""
    return [s["step"] for s in steps if s["step"] in DEGRADE_STEPS and s.get("status") in ("fail", "warn")]


REPEAT_ALERT_AT = 2  # 6시간 간격 수집은 이만큼(2026-12-29 전에는 30분 간격, 3번) 연달아 실패했을 때 한 번만 메일을 보낸다


def failure_count() -> int:
    """이번 실패를 포함한 6시간 간격 수집의 연속 실패 횟수. 앞 실행까지의 수는 deploy/aws/lib.sh의 record_task가 남긴다."""
    try:
        return int(_read(DATA / "pipeline" / "status" / "collect_30min.fails") or 0) + 1
    except ValueError:
        return 1


def failure_help(error: str, log: str) -> str:
    """실패 메일 첫머리: 원인(어림)과 할 일. 로그에서는 마지막 예외 한 줄만 옮긴다."""
    last = next((x.strip() for x in reversed(log.splitlines()) if re.match(r"\s*(?:\w+\.)*\w*(?:Error|Exception)\b", x)), "")
    if "No space left" in log or "Errno 28" in log:
        cause, todo = "서버 디스크가 가득 찼다.", "RUNBOOK_장애복구_플랜B 4-9 순서로 디스크를 비운다. 곧 API도 멈출 수 있다."
    elif error.startswith(("collect_", "기업마당 수집", "K-Startup 수집")):
        cause, todo = "공고 사이트에 접속하지 못했거나 응답이 불완전하다.", "기업마당·K-Startup 사이트가 열리는지 본다. 열리는데도 계속 실패하면 응답 모양이 바뀐 것이다."
    else:
        cause, todo = "새 공고를 정리·검증하는 단계에서 멈췄다.", "저절로 낫지 않는 경우가 많다. 아래 로그에서 멈춘 단계를 보고 코드나 데이터를 고친다."
    return f"원인(어림): {cause}\n할 일: {todo}\n지금 서비스: 마지막으로 성공한 데이터로 계속된다. 새 공고와 마감 변경만 늦는다.\n" + (f"마지막 오류: {last[:200]}\n" if last else "")


def alert(run: Run, status: str, summary: dict, head: str = "") -> None:
    """실패·부분 실패를 관리자에게 바로 알린다(notify.send_alert). 보내지 못해도 파이프라인 결과는 그대로다."""
    title = {"fail": "실패(서비스 데이터 그대로)", "degraded": "부분 실패(degraded, 데이터는 바뀜·그래프 등 확인 필요)",
             "recovered": "적재 복구(다시 시도 성공)", "retry_exhausted": "적재 다시 시도 중단(사람 확인 필요)"}.get(status, status)
    body = (f"일일 데이터 파이프라인 {title}\n{head}실행: {run.out.name}\n"
            f"로그: data/pipeline/runs/{run.out.name}/pipeline.log · report.json\n\n"
            + json.dumps(summary, ensure_ascii=False, indent=1))
    try:
        r = notify.send_alert(f"[지원각 파이프라인] {title} {run.out.name}", body)
    except Exception as e:  # noqa: BLE001
        r = f"error:{type(e).__name__}"
    run.step("alert", "ok" if r == "sent" else ("skip" if r == "skip" else "warn"), result=r)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-load", action="store_true", help="Aura·Supabase에 쓰지 않는다")
    ap.add_argument("--skip-collect", action="store_true", help="수집을 건너뛰고 지금 원본으로 정리·적재")
    ap.add_argument("--skip-attachments", action="store_true")
    ap.add_argument("--no-embed", action="store_true", help="벡터 색인을 다시 만들지 않는다")
    ap.add_argument("--cleanup", action="store_true", help="오래된 실행 폴더를 지운다(서버 디스크용. 로컬에서는 주지 않는다)")
    ap.add_argument("--if-changed", action="store_true",
                    help="수집 원본 지문이 마지막 교체 때와 같으면 정리·적재 없이 끝낸다(6시간 간격 수집 크론)")
    ap.add_argument("--retry-pending", action="store_true",
                    help="수집 일시 실패(종료 코드 75)면 알림을 보내지 않는다(pipeline.sh가 다시 돌린다)")
    a = ap.parse_args(argv)
    started = datetime.now(KST)
    run = Run(RUNS / f"{started:%Y%m%d_%H%M%S}")
    prev_latest = _read(CLEANED / "LATEST")
    prev_raw = _read(BIZ / "raw" / "LATEST")
    run.say(f"시작: 지금 서비스 스냅숏 {prev_latest}, 기업마당 원본 {prev_raw}")
    result = {"started_at": started.isoformat(timespec="seconds"), "previous_snapshot": prev_latest, "snapshot": prev_latest,
              "data_changed": False, "load": not a.no_load}
    prev_inputs = read_state(last_inputs_path())
    if prev_inputs is None:  # 원본이 바뀐 것으로 보고 전체를 다시 한다. 그 끝에 파일을 새로 쓴다
        run.step("last_inputs", "warn", reason="앞 실행의 원본 지문을 읽지 못함. 전체를 다시 한다")
        prev_inputs = {}
    try:
        # 1. 수집
        if not a.skip_collect:
            try:
                run.sh("collect_bizinfo", ["tools/collect_bizinfo.py"], timeout=900, transient=True)
                new_raw = _read(BIZ / "raw" / "LATEST")
                m = _json(BIZ / "raw" / new_raw / "manifest.json")
                if m.get("complete") is not True:
                    raise Stop(f"기업마당 수집 불완전(complete={m.get('complete')})", transient=True)
            except Stop:
                if prev_raw:  # 불완전한 수집을 기준으로 삼지 않는다
                    write_latest(BIZ / "raw" / "LATEST", prev_raw)
                raise
            run.sh("collect_kstartup", ["tools/collect_kstartup_full.py"], timeout=1200, transient=True)
            kdir = max(KS.glob("raw/*_full"))
            if _json(kdir / "manifest.json").get("complete") is not True:
                raise Stop(f"K-Startup 수집 불완전({kdir.name})", transient=True)
        raw = _read(BIZ / "raw" / "LATEST")
        today = f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}"
        # 2. 파싱(이전 파싱 결과와 버전 비교)
        prev_parsed = BIZ / "parsed" / (prev_raw or "") / "notices.jsonl"
        run.sh("parse_bizinfo", ["tools/parse_bizinfo.py", *(["--prev", str(prev_parsed)] if prev_raw and prev_raw != raw and prev_parsed.exists() else [])])
        kdirs = sorted(KS.glob("raw/*_full"))
        fingerprint = input_fingerprint(BIZ / "parsed" / raw / "notices.jsonl", kdirs[-1]) if kdirs else None
        if a.if_changed and prev_latest and fingerprint and fingerprint == prev_inputs.get("fingerprint"):
            run.step("no_change", "ok", reason="수집 원본이 마지막 교체 때와 같다")
            if a.cleanup:  # 수집마다 쌓이는 원본 폴더를 여기서도 정리한다
                run.step("cleanup", "ok", removed=cleanup(keep={prev_latest}))
            rc = retry_load(run, a, prev_latest)
            run.say(f"끝: 변경 없음, 스냅숏 {prev_latest} 그대로")
            run.report(status="degraded" if rc == EXIT_DEGRADED else "ok", no_change=True, **result)
            return rc
        # 3. 첨부: 새 공고 파일만 받고 새 파일만 읽는다(kordoc·OCR). 실패해도 계속
        fdir = None if a.skip_attachments else attachment_dir()
        if fdir:
            role = _json(fdir / "manifest.json").get("role") or "PRINT_BODY"
            run.say(f"  첨부 폴더 {fdir.name}(이어받기)")
            if run.sh("attachments_download", ["tools/download_bizinfo_attachments.py", "--all", "--role", role, "--resume", str(fdir)],
                      timeout=3600, fatal=False) is not None:
                run.sh("attachments_extract", ["tools/extract_attachment_text.py", "--files", str(fdir), "--incremental", "--ocr"],
                       timeout=3600, fatal=False)
        else:
            run.step("attachments", "skip", reason="--skip-attachments" if a.skip_attachments else "첨부 폴더 없음")
        # 3-1. K-Startup 첨부: 사람이 공고 화면에서 받아 inbox에 넣은 파일만 읽는다(robots.txt가 첨부 자동 수집을 금지). 사이트에는 접속하지 않는다
        inbox = KS / "documents" / "attachments" / "manual_inbox"
        if not a.skip_attachments and inbox.exists() and any(p.is_file() for p in inbox.rglob("*")):
            run.sh("kstartup_manual_attachments", ["tools/import_kstartup_attachments.py"], timeout=3600, fatal=False)
        else:
            run.step("kstartup_manual_attachments", "skip", reason="--skip-attachments" if a.skip_attachments else "inbox에 파일 없음")
        # 3-2. 신청 양식(신청서 초안·원본 양식으로 받기): 첨부 이름으로 양식을 고르고 새 양식 파일만 받아 항목을 뽑는다(2026-12-08 사용자 결정)
        if a.skip_attachments:
            run.step("forms", "skip", reason="--skip-attachments")
        else:
            update_forms(run, raw)
        # 3-3. 중소벤처24: 새 공고를 규칙으로 판단해 확실한 것만 더한다(2026-12-23 사용자 결정, 팀 검토 전). 하루 한 번.
        # 실패해도 어제까지 넣은 공고로 이어 가고 기업마당·K-Startup에는 영향이 없다(경고)
        if os.environ.get("SMES24_ENABLED") != "1":
            run.step("smes24_auto", "skip", reason="SMES24_ENABLED=1이 아님")
        elif a.skip_collect or a.if_changed or not os.environ.get("SMES24_API_KEY", "").strip():
            run.step("smes24_auto", "skip", reason="매일 전체 수집 때만" if a.skip_collect or a.if_changed else "SMES24_API_KEY 없음")
        else:
            run.sh("smes24_auto", ["tools/smes24_auto.py"], timeout=300, fatal=False)
        # 4. 정리층(LATEST는 아직 안 바꾼다)
        snap = CLEANED / snapshot_name(today, CLEANED, started)
        run.sh("preprocess", ["tools/preprocess_notices.py", "--no-latest", "--out-name", snap.name], timeout=1800)
        rep = _json(snap / "cleaning_report.json")
        prev_rep = _json(CLEANED / prev_latest / "cleaning_report.json") if prev_latest else None
        expected = still_open(CLEANED / prev_latest / "notices.jsonl", today) if prev_latest else None
        problems = check_cleaned(rep, prev_rep, expected)
        if expected and any(p.startswith("BIZINFO 모집 중") for p in problems):
            gone = closed_check.vanished(CLEANED / prev_latest / "notices.jsonl", snap / "notices.jsonl")
            seen = closed_check.confirm(gone, _json(BIZ / "raw" / raw / "manifest.json"), seed=raw)
            run.step("mass_close", "ok" if seen["closed"] else "warn", **seen)
            if seen["closed"]:
                problems = check_cleaned(rep, prev_rep, {**expected, "BIZINFO": expected.get("BIZINFO", 0) - seen["closed"]})
            elif seen["retry"]:
                raise Stop("기업마당 수집 확인 실패: 사라진 공고의 화면을 읽지 못함", transient=True)
        if problems:
            run.step("validate", "fail", problems=problems)
            raise Stop("정리층 검증 실패: " + "; ".join(problems))
        run.step("validate", "ok", notices=rep["validation"]["notice_count"], open=rep["validation"].get("open_by_source"))
        # 4-1. 내용이 바뀐 공고의 예전 판을 남긴다(운영자 화면 '공고 변경'). 마감 분리와 교체보다 먼저여야 예전 판을 읽을 수 있다. 실패해도 계속
        if prev_latest and prev_latest != snap.name:
            run.sh("notice_changes", ["tools/pipeline/notice_changes.py", "--old", prev_latest, "--new", snap.name, "--today", today],
                   timeout=600, fatal=False)
        # 5. 마감 공고 분리 → 지금 데이터 교체
        split = archive.split(snap, today)
        run.step("archive_closed", "ok", **{k: split[k] for k in ("open", "newly_archived", "reopened", "archive_total", "by_reason")})
        write_latest(CLEANED / "LATEST", snap.name)
        result.update(snapshot=snap.name, data_changed=True, archive=split,
                      validation={k: rep["validation"].get(k) for k in ("notice_count", "chunk_count", "open_by_source", "notices_by_source")})
        run.step("swap_latest", "ok", previous=prev_latest, now=snap.name)
        # 적재 도중에 프로세스가 죽어도(메모리 부족 등) 다음 수집이 이어서 하게 먼저 모두 적어 둔다.
        # 지문보다 먼저 쓴다(지문만 남고 죽으면 '변경 없음'이 되어 적재가 빠진다)
        if not a.no_load:
            save_pending(snap.name, run.out.name, list(LOAD_STEPS), [])
        if fingerprint:
            last_inputs_path().parent.mkdir(parents=True, exist_ok=True)
            write_latest(last_inputs_path(), json.dumps({"fingerprint": fingerprint, "snapshot": snap.name}))
        # 6·7. 그래프·검수 큐·벡터 색인·적재
        load(run, a)
        # 7-2. 공고 속 숨은 지시 미리 점검(2026-12-23, 팀 검토 전). 어제 스냅숏에 없던 글만 GUARD_SCAN_LIMIT개까지 본다.
        # 9B를 쓰므로 기본은 꺼 둔다. 이미 있던 공고와 실패·초과한 조각은 질문 때 예전 방식으로 점검한다
        if os.environ.get("GUARD_SCAN_ENABLED") != "1":
            run.step("guard_scan", "skip", reason="GUARD_SCAN_ENABLED=1이 아님")
        elif not prev_latest or not (CLEANED / prev_latest / "chunks.jsonl").exists():
            run.step("guard_scan", "skip", reason="앞 스냅숏이 없어 새 글을 가릴 수 없음")
        else:
            # 제출 서류 구역(documents.jsonl)은 앞 스냅숏에도 있을 때만 본다. 처음 생긴 날 전부를 새 글로 보면 몇 시간이 걸린다
            names = ["chunks.jsonl"] + (["documents.jsonl"] if all((d / "documents.jsonl").exists() for d in (snap, CLEANED / prev_latest)) else [])
            run.sh("guard_scan", ["tools/scan_notice_orders.py", "--chunks", *(str(snap / n) for n in names), "--notices", str(snap / "notices.jsonl"),
                                  "--previous", *(str(CLEANED / prev_latest / n) for n in names),
                                  "--limit", os.environ.get("GUARD_SCAN_LIMIT") or "1500"], timeout=5400, fatal=False)
        if a.cleanup:
            run.step("cleanup", "ok", removed=cleanup(keep={snap.name, prev_latest or ""}))
            # 마감 공고의 신청 양식 원본('원본 양식으로 받기'용)을 지운다(2026-12-08 사용자 결정, 팀 검토 전)
            try:
                from tools.prune_form_files import prune

                r = prune(apply=True, today=today)
                run.step("form_files_prune", "ok", **{k: r[k] for k in ("closed_notices_with_forms", "removed", "bytes")})
            except Exception as e:  # noqa: BLE001 — 지우기 실패는 서비스에 영향이 없다
                run.step("form_files_prune", "warn", error=type(e).__name__)
        degraded = degraded_steps(run.steps)
        if not a.no_load:
            save_pending(snap.name, run.out.name, *failed_loads(run.steps))
        status = "degraded" if degraded else ("ok" if all(s["status"] in ("ok", "skip") for s in run.steps) else "warn")
        summary = run_summary.pipeline_summary(run.steps, status, prev_latest, snap.name,
                                               _json(run.out / "aura_plan.json") or None, DAILY_MAX_DELETE, degraded=degraded)
        if not a.no_load:
            push_summary(run, "pipeline", summary)
        run.say("요약 " + json.dumps(summary, ensure_ascii=False))
        if degraded:
            run.say(f"!! DEGRADED: 서비스 데이터는 {snap.name}로 바뀌었지만 실패한 단계가 있다: {', '.join(degraded)}. "
                    "정리층과 그래프·검수 큐·Supabase가 어긋날 수 있다(사람 확인 필요)")
            alert(run, "degraded", summary)
        run.say(f"끝: {status}, 스냅숏 {prev_latest} → {snap.name}")
        run.report(status=status, degraded_steps=degraded, **result)
        return EXIT_DEGRADED if degraded else EXIT_OK
    except Exception as e:  # noqa: BLE001 — 어떤 실패든 서비스 데이터를 어제 것으로 두고 보고서를 남긴다
        if not isinstance(e, Stop):
            run.step("unexpected", "fail", error=f"{type(e).__name__}: {str(e)[:300]}")
        transient = isinstance(e, Stop) and e.transient
        run.say(f"멈춤: {e}. 서비스 데이터는 {prev_latest} 그대로")
        if _read(CLEANED / "LATEST") != prev_latest and prev_latest:
            write_latest(CLEANED / "LATEST", prev_latest)
            # 지문도 되돌린다. 새 지문이 남으면 다음 수집이 '변경 없음'으로 끝나 새 공고가 다음 매일 실행까지 빠진다.
            # 같은 오류가 되풀이되면 MAX_LOAD_RETRIES번까지만 되돌린다(수집마다 전체를 다시 돌리지 않게)
            failed = prev_inputs.get("failed")
            failed = failed + 1 if type(failed) is int else 1
            if failed <= MAX_LOAD_RETRIES:
                write_latest(last_inputs_path(), json.dumps({**prev_inputs, "failed": failed}))
        if a.cleanup:  # 실패해도 치운다. 안 그러면 수집마다 쓰지 않는 스냅숏이 쌓여 디스크가 찬다(2026-12-26 운영 API 중단)
            try:
                run.step("cleanup", "ok", removed=cleanup(keep={prev_latest or ""}))
            except Exception as ce:  # noqa: BLE001 — 원래 실패의 보고를 막지 않는다
                run.step("cleanup", "warn", error=type(ce).__name__)
        summary = {"status": "fail", "error": str(e)[:300], "transient": transient,
                   "snapshot": {"previous": prev_latest, "now": prev_latest},
                   "warn_steps": [s["step"] for s in run.steps if s.get("status") in ("fail", "warn")]}
        if not a.no_load:
            push_summary(run, "pipeline", summary)
        run.say("요약 " + json.dumps(summary, ensure_ascii=False))
        if transient and a.retry_pending:
            run.say("수집 일시 실패: 알림은 미루고 pipeline.sh가 한 번 다시 돌린다")
        elif a.if_changed and (n := failure_count()) != REPEAT_ALERT_AT:
            run.step("alert", "skip", reason=f"6시간 간격 수집 연속 실패 {n}번째. {REPEAT_ALERT_AT}번째에 한 번, 그 뒤로는 매일 실행이 알린다")
        else:
            head = f"6시간마다 도는 수집이 {REPEAT_ALERT_AT}번 연달아 실패했다.\n" if a.if_changed else ""
            alert(run, "fail", summary, head + failure_help(str(e), _read(run.out / "pipeline.log") or ""))
        run.report(status="fail", error=str(e), transient=transient, **result)
        return EXIT_TRANSIENT if transient else EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
