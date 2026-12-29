"""배포 복구·자동 재시작·예약 작업 기록 스크립트를 가짜 docker로 실제로 돌려 본다(2026-12-22). 진짜 docker·서버에는 닿지 않는다.

실행: python -m unittest tools.test_resilience_deploy
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
AWS = ROOT / "deploy" / "aws"
BASH = shutil.which("bash")
SECRET = "fake-secret-value"

# state/: up이 띄운 이미지·.env, 컨테이너 상태. 준비 확인(exec)은 띄운 .env에 GOOD이 있고 이미지가 bad가 아니면 통과한다
DOCKER = r'''#!/usr/bin/env bash
S="$FAKE_STATE"
echo "$*" >> "$S/calls"
case "$1" in
  ps) cat "$S/cid" 2>/dev/null; exit 0 ;;
  inspect) cat "$S/health" 2>/dev/null; exit 0 ;;
  restart) echo "$2" >> "$S/restarted"; exit 0 ;;
  images|rmi) exit 0 ;;
  image) grep -qx "$3" "$S/local_images" 2>/dev/null; exit $? ;;
esac
case " $* " in
  *" config --quiet "*) if grep -q BROKEN .env; then cat .env >&2; exit 1; fi; exit 0 ;;
  *" config --services "*) printf 'api\ncaddy\n' ;;
  *" pull api "*) [ ! -f "$S/registry_down" ] ;;
  *" up -d "*) printf '%s' "$API_IMAGE" > "$S/up_image"; cat .env > "$S/up_env" ;;
  *" logs "*) echo "ValidationError input_value='$FAKE_SECRET', input_type=str" ;;
  *" tools.pipeline.notify "*) echo "$*" >> "$S/mails" ;;
  *" tools.pipeline.daily "*) [ -f "$S/new_latest" ] && cat "$S/new_latest" > data/cleaned/LATEST
    n=$(( $(cat "$S/runs" 2>/dev/null || echo 0) + 1 )); echo $n > "$S/runs"; R="data/pipeline/runs/20261202_00000$n"
    mkdir -p "$R"; [ -f "$S/reported" ] && printf '{\n "status": "fail"\n}' > "$R/report.json"
    exit "$(cat "$S/daily_rc")" ;;
  *" tools/send_alerts.py "*) exit "$(cat "$S/alerts_rc")" ;;
  *" restart api "*) echo api >> "$S/restarted" ;;
  *" exec -T api python - "*) cat > /dev/null; grep -q GOOD "$S/up_env" && ! grep -q bad "$S/up_image" ;;
  *" exec -T api python -c "*) echo "chunks=1 indexed=1 dense=True" ;;
esac
'''
FLOCK = '#!/usr/bin/env bash\n[ -f "$FAKE_STATE/lock_busy" ] && exit 1\nexit 0\n'


@unittest.skipUnless(BASH, "bash 없음")
class ScriptCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo, self.state, self.bin = self.tmp / "repo", self.tmp / "state", self.tmp / "bin"
        for d in (self.repo / "deploy" / "aws", self.repo / "data" / "cleaned", self.state, self.bin):
            d.mkdir(parents=True)
        for f in [*AWS.glob("*.sh"), AWS / "ready_check.py"]:
            self.write(self.repo / "deploy" / "aws" / f.name, f.read_text(encoding="utf-8"))
        for name, text in (("docker", DOCKER), ("flock", FLOCK)):
            self.write(self.bin / name, text)
            (self.bin / name).chmod(0o755)
        self.env_file("GOOD=1")
        self.write(self.repo / "data" / "cleaned" / "LATEST", "20261201\n")

    @staticmethod
    def write(p: Path, text: str):
        p.write_text(text, encoding="utf-8", newline="\n")

    def env_file(self, line: str):
        self.write(self.repo / ".env", f"{line}\nKEY={SECRET}\n")

    def sh(self, script: str, *args, **env):
        path = self.bin.as_posix() + os.pathsep + os.environ.get("PATH", "")
        locks = {k: (self.tmp / k).as_posix() for k in ("DEPLOY_LOCK", "PIPELINE_LOCK", "ALERTS_LOCK", "WATCHDOG_LOCK")}
        r = subprocess.run([BASH, f"deploy/aws/{script}", *args], cwd=self.repo, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120, check=False,
                           env={**os.environ, "PATH": path, "FAKE_STATE": self.state.as_posix(), "FAKE_SECRET": SECRET,
                                "HEALTH_WAIT": "0", "HEALTH_POLL": "0", "PIPELINE_RETRY_DELAY": "0", "DISK_MIN_PCT": "0", **locks, **env})
        self.assertNotIn(SECRET, r.stdout + r.stderr)  # 어떤 경우에도 .env 값이 로그에 나오지 않는다
        return r

    def st(self, name: str) -> str:
        p = self.state / name
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def record(self, name: str) -> list[str]:
        p = self.repo / "data" / "pipeline" / "status" / name
        return p.read_text(encoding="utf-8").split() if p.exists() else []


class DeployTests(ScriptCase):
    def deploy(self, image, **env):
        return self.sh("deploy.sh", image, **env)

    def image(self):
        return (self.repo / ".deploy_image").read_text(encoding="utf-8").strip()

    def test_success_keeps_good_env_copy(self):
        r = self.deploy("api:one")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.image(), "api:one")
        ok = self.repo / ".deploy_env_ok"
        self.assertEqual(ok.read_text(encoding="utf-8"), (self.repo / ".env").read_text(encoding="utf-8"))
        if os.name != "nt":
            self.assertEqual(ok.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.repo.glob(".deploy_env_try*")), [])

    def test_env_only_failure_restores_env(self):
        """예전에는 이미지가 같으면 되돌리지 않아 .env 실수가 그대로 장애가 됐다."""
        self.deploy("api:one")
        good = (self.repo / ".env").read_text(encoding="utf-8")
        self.env_file("WRONG=1")
        r = self.deploy("api:one")
        self.assertEqual(r.returncode, 1)
        self.assertIn("되돌림 OK(앞 .env)", r.stdout)
        self.assertEqual((self.repo / ".env").read_text(encoding="utf-8"), good)
        self.assertIn("WRONG", (self.repo / ".env.failed").read_text(encoding="utf-8"))
        self.assertIn("GOOD", self.st("up_env"))

    def test_env_is_swapped_in_one_step(self):
        """디스크가 차도 되돌리는 도중에 .env가 비지 않게 임시 파일을 채운 뒤 바꿔 끼운다."""
        self.deploy("api:one")
        good = (self.repo / ".env").read_text(encoding="utf-8")
        self.env_file("WRONG=1")
        bad = (self.repo / ".env").read_text(encoding="utf-8")
        (self.repo / ".deploy_env_new").mkdir()  # 임시 파일을 쓸 수 없다
        self.assertEqual(self.deploy("api:one").returncode, 1)
        self.assertEqual((self.repo / ".env").read_text(encoding="utf-8"), bad)
        shutil.rmtree(self.repo / ".deploy_env_new")
        self.deploy("api:one")
        self.assertEqual((self.repo / ".env").read_text(encoding="utf-8"), good)

    def test_bad_image_rolls_back_image_only(self):
        self.deploy("api:one")
        self.env_file("GOOD=2")
        r = self.deploy("api:bad")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.st("up_image"), "api:one")
        self.assertEqual(self.image(), "api:one")
        self.assertIn("GOOD=2", (self.repo / ".env").read_text(encoding="utf-8"))
        self.assertFalse((self.repo / ".env.failed").exists())

    def test_bad_image_and_bad_env_restores_both(self):
        self.deploy("api:one")
        self.env_file("WRONG=1")
        self.assertEqual(self.deploy("api:bad").returncode, 1)
        self.assertEqual(self.st("up_image"), "api:one")
        self.assertIn("GOOD", self.st("up_env"))

    def test_unreadable_env_changes_nothing(self):
        self.deploy("api:one")
        self.env_file("BROKEN")
        (self.state / "calls").unlink()
        r = self.deploy("api:two")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("up -d", self.st("calls"))
        self.assertIn("BROKEN", (self.repo / ".env").read_text(encoding="utf-8"))

    def test_no_good_copy_points_to_manual_steps(self):
        self.env_file("WRONG=1")
        r = self.deploy("api:one")
        self.assertEqual(r.returncode, 1)
        self.assertIn("수동 절차", r.stdout)
        self.assertFalse((self.repo / ".deploy_image").exists())

    def test_rollback_uses_local_image_when_registry_is_down(self):
        self.deploy("api:one")
        self.write(self.state / "registry_down", "")
        self.write(self.state / "local_images", "api:one\n")
        r = self.deploy("api:two")
        self.assertEqual(r.returncode, 1)
        self.assertIn("되돌림 OK(앞 이미지", r.stdout)

    def test_same_env_failure_is_not_blamed_on_env(self):
        self.deploy("api:one")
        r = self.deploy("api:bad-one", HEALTH_WAIT="0")
        self.assertEqual(r.returncode, 1)
        self.write(self.repo / ".deploy_image", "api:bad-one\n")
        r = self.deploy("api:bad-one")
        self.assertIn("마지막 성공 때와 같다", r.stdout)
        self.assertFalse((self.repo / ".env.failed").exists())


class WatchdogTests(ScriptCase):
    def setUp(self):
        super().setUp()
        self.write(self.state / "cid", "abc123\n")
        self.write(self.state / "health", "unhealthy\n")

    def restarts(self):
        return len(self.st("restarted").split())

    def mails(self):
        return len(self.st("mails").splitlines())

    def test_restart_is_capped_and_mails_twice_at_most(self):
        for _ in range(6):
            self.sh("watchdog.sh")
        self.assertEqual(self.restarts(), 3)
        self.assertEqual(self.mails(), 2)  # 첫 재시작 1통, 중단 1통
        self.write(self.state / "health", "healthy\n")
        self.sh("watchdog.sh")
        self.assertFalse((self.repo / "data/pipeline/watchdog/gave_up").exists())

    def test_low_disk_mails_once_a_day(self):
        self.write(self.state / "health", "healthy\n")
        self.sh("watchdog.sh", DISK_MIN_PCT="0")
        self.assertEqual(self.mails(), 0)
        for _ in range(2):
            self.sh("watchdog.sh", DISK_MIN_PCT="101")  # 어떤 디스크든 모자라게
        self.assertEqual(self.mails(), 1)

    def test_daily_cap(self):
        now = int(time.time())
        d = self.repo / "data" / "pipeline" / "watchdog"
        d.mkdir(parents=True)
        self.write(d / "restarts", "".join(f"{now - 7200 * i}\n" for i in range(1, 7)))
        self.sh("watchdog.sh")
        self.assertEqual(self.restarts(), 0)

    def test_leaves_other_states_alone(self):
        for h in ("healthy", "starting", ""):
            self.write(self.state / "health", h + "\n")
            self.sh("watchdog.sh")
        self.write(self.state / "health", "unhealthy\n")
        self.write(self.state / "cid", "")  # 사람이 멈춘 컨테이너는 docker ps에 나오지 않는다
        self.sh("watchdog.sh")
        self.assertEqual(self.restarts(), 0)

    def test_skips_while_locked(self):
        self.write(self.state / "lock_busy", "")
        self.assertEqual(self.sh("watchdog.sh").returncode, 0)
        self.assertEqual(self.restarts(), 0)


class PipelineScriptTests(ScriptCase):
    def setUp(self):
        super().setUp()
        self.write(self.state / "up_env", "GOOD")
        self.write(self.state / "up_image", "api:one")

    def pipe(self, rc, *args, new=None):
        self.write(self.state / "daily_rc", str(rc))
        if new:
            self.write(self.state / "new_latest", new)
        return self.sh("pipeline.sh", *args)

    def test_no_change_does_not_restart(self):
        r = self.pipe(0, "--", "--if-changed")
        self.assertEqual((r.returncode, self.st("restarted")), (0, ""), r.stdout + r.stderr)
        self.assertEqual(self.record("collect_30min.last")[0], "0")
        self.assertTrue(self.record("collect_30min.ok"))

    def test_retry_failed_does_not_restart(self):
        r = self.pipe(2, "--", "--if-changed")
        self.assertEqual((r.returncode, self.st("restarted")), (2, ""))

    def test_vector_retry_restarts_api(self):
        r = self.pipe(3, "--", "--if-changed")
        self.assertEqual((r.returncode, self.st("restarted").split()), (0, ["api"]), r.stdout + r.stderr)

    def test_new_data_restarts_and_records_daily(self):
        r = self.pipe(0, new="20261202")
        self.assertEqual((r.returncode, self.st("restarted").split()), (0, ["api"]), r.stdout + r.stderr)
        self.assertTrue(self.record("daily.ok"))

    def test_new_data_failing_check_goes_back(self):
        self.write(self.state / "up_env", "WRONG")
        r = self.pipe(0, new="20261202")
        self.assertEqual(r.returncode, 1)
        self.assertEqual((self.repo / "data/cleaned/LATEST").read_text(encoding="utf-8").strip(), "20261201")
        self.assertEqual(self.record("daily.ok"), [])

    def test_killed_container_is_reported(self):
        r = self.pipe(137)
        self.assertEqual((r.returncode, self.st("restarted")), (137, ""))
        self.assertIn("비정상 종료(rc=137)", self.st("mails"))

    def test_killed_after_swap_still_serves_new_data(self):
        r = self.pipe(137, new="20261202")
        self.assertEqual((r.returncode, self.st("restarted").split()), (2, ["api"]), r.stdout)

    def test_reported_failure_is_not_mailed_twice(self):
        self.write(self.state / "reported", "")
        self.assertEqual(self.pipe(1).returncode, 1)
        self.assertEqual(self.pipe(75).returncode, 75)
        self.assertEqual(self.st("mails"), "")

    def test_failure_without_report_is_mailed(self):
        """daily.py가 알림을 보내기 전에 죽으면 종료 코드가 1이라 예전에는 조용히 넘어갔다."""
        old = self.repo / "data/pipeline/runs/20261201_000000"
        old.mkdir(parents=True)
        self.write(old / "report.json", '{\n "status": "fail"\n}')  # 앞 실행의 보고서에 속지 않는다
        self.assertEqual(self.pipe(1).returncode, 1)
        self.assertEqual(len(self.st("mails").splitlines()), 1)
        self.assertEqual(self.st("restarted"), "")

    def test_missing_env_is_recorded(self):
        (self.repo / ".env").unlink()
        self.assertEqual(self.sh("pipeline.sh").returncode, 1)
        self.assertEqual(self.record("daily.last")[0], "1")
        self.assertEqual(self.record("daily.ok"), [])

    def test_lock_failure_mails_only_for_daily(self):
        self.write(self.state / "lock_busy", "")
        self.assertEqual(self.sh("pipeline.sh", "--", "--if-changed").returncode, 1)
        self.assertEqual(self.st("mails"), "")
        self.assertEqual(self.sh("pipeline.sh").returncode, 1)
        self.assertIn("잠금", self.st("mails"))

    def test_send_alerts_failure_is_recorded_and_mailed(self):
        self.write(self.state / "alerts_rc", "1")
        self.assertEqual(self.sh("send_alerts.sh", "--send", ALERT_SKIP_FRESHNESS_CHECK="1").returncode, 1)
        self.assertEqual(self.record("send_alerts.last")[0], "1")
        self.assertEqual(len(self.st("mails").splitlines()), 1)
        self.assertEqual(self.sh("send_alerts.sh", "--send").returncode, 2)  # 오늘 데이터가 아님
        self.write(self.state / "alerts_rc", "0")
        self.assertEqual(self.sh("send_alerts.sh", "--send", ALERT_SKIP_FRESHNESS_CHECK="1").returncode, 0)
        self.assertTrue(self.record("send_alerts.ok"))

    def test_send_alerts_retries_only_after_failure(self):
        run = lambda *a: self.sh("send_alerts.sh", *a, ALERT_SKIP_FRESHNESS_CHECK="1").returncode  # noqa: E731
        sends = lambda: [c for c in self.st("calls").splitlines() if "tools/send_alerts.py" in c]  # noqa: E731
        self.write(self.state / "alerts_rc", "1")
        self.assertEqual((run("--send"), run("--retry")), (1, 1))
        self.assertIn("--send --resend", sends()[-1])
        self.assertEqual(len(self.st("mails").splitlines()), 1)  # 다음 시도가 남은 실패는 메일을 또 보내지 않는다
        self.assertEqual(self.record("send_alerts.fails"), ["1"])
        self.assertEqual(run("--retry", "last"), 1)
        self.assertEqual(len(self.st("mails").splitlines()), 2)
        self.write(self.state / "alerts_rc", "0")
        self.assertEqual(run("--retry"), 0)
        self.assertEqual((self.record("send_alerts.last")[0], self.record("send_alerts.fails")), ("0", ["0"]))
        self.assertIn("성공", self.st("mails"))
        n = len(sends())
        self.assertEqual((run("--retry"), run("--retry", "last")), (0, 0))  # 오늘 성공했으면 아무 일도 하지 않는다
        self.assertEqual(len(sends()), n)
        self.write(self.repo / "data/pipeline/status/send_alerts.last", "0 1000\n")  # 09:00 실행이 빠진 날
        self.assertEqual(run("--retry"), 0)
        self.assertEqual(len(sends()), n + 1)

    def test_pipeline_cron_replaces_only_its_own_changed_line(self):
        self.write(self.bin / "crontab", '#!/usr/bin/env bash\nif [ "$1" = -l ]; then cat "$FAKE_STATE/cron" 2>/dev/null; else cat > "$FAKE_STATE/cron.new"; mv "$FAKE_STATE/cron.new" "$FAKE_STATE/cron"; fi\n')
        (self.bin / "crontab").chmod(0o755)
        self.write(self.state / "cron", "0 0 * * * alerts  # jiwongak-alerts (KST 09:00)\n15,45 * * * * old  # jiwongak-30min\n")
        for _ in range(2):
            self.assertEqual(self.sh("pipeline.sh", "--install-cron").returncode, 0)
        lines = self.st("cron").splitlines()
        self.assertEqual([x.split(" cd ")[0] for x in lines], ["0 0 * * * alerts  # jiwongak-alerts (KST 09:00)", "30 20 * * *", "30 2,8,14 * * *"])

    def test_send_alerts_installs_cron_once(self):
        self.write(self.bin / "crontab", '#!/usr/bin/env bash\nif [ "$1" = -l ]; then cat "$FAKE_STATE/cron" 2>/dev/null; else cat > "$FAKE_STATE/cron.new"; mv "$FAKE_STATE/cron.new" "$FAKE_STATE/cron"; fi\n')
        (self.bin / "crontab").chmod(0o755)
        self.write(self.state / "cron", "0 0 * * * old --send  # jiwongak-alerts (UTC 00:00 = KST 09:00)\n")
        for _ in range(2):
            self.assertEqual(self.sh("send_alerts.sh", "--install-cron").returncode, 0)
        lines = self.st("cron").splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("0 0 * * * old"))
        self.assertEqual([x[:14] for x in lines[1:]], ["30 0,1,3 * * *", "30 5 * * * cd "])

    def test_consecutive_failures_are_counted(self):
        for _ in range(2):
            self.pipe(1, "--", "--if-changed")
        self.assertEqual(self.record("collect_30min.fails"), ["2"])
        self.write(self.state / "lock_busy", "")  # 겹쳐서 건너뛴 실행은 실패가 아니다
        self.sh("pipeline.sh", "--", "--if-changed")
        self.assertEqual(self.record("collect_30min.fails"), ["2"])
        (self.state / "lock_busy").unlink()
        self.assertEqual(len(self.st("mails").splitlines()), 1)  # 보고서 없이 죽은 실행도 12시간에 한 통
        self.pipe(0, "--", "--if-changed")
        self.assertEqual(self.record("collect_30min.fails"), ["0"])

    def test_dry_run_is_not_recorded(self):
        self.write(self.state / "alerts_rc", "1")
        self.assertEqual(self.sh("send_alerts.sh").returncode, 1)
        self.assertEqual((self.record("send_alerts.last"), self.st("mails")), ([], ""))


class FakeApi:
    """/health/* 응답을 정해 둔 작은 서버."""

    def __init__(self, replies: dict[str, tuple[int, str]]):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                code, body = replies.get(self.path, (404, "{}"))
                self.send_response(code)
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *a):
                pass

        self.s = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.s.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.s.shutdown()
        self.s.server_close()


META = (200, '{"versions": {"data": "20261202"}}')


class HealthProbeTests(unittest.TestCase):
    def ready(self, replies, *args):
        code = (AWS / "ready_check.py").read_text(encoding="utf-8")
        with FakeApi(replies) as api:
            return subprocess.run([sys.executable, "-", *args], input=code.replace(":8000", f":{api.port}"), capture_output=True,
                                  text=True, encoding="utf-8", timeout=60, check=False)

    def test_ready_check(self):
        ok = (200, "{}")
        self.assertEqual(self.ready({"/health/ready": ok}).returncode, 0)
        self.assertEqual(self.ready({"/health": ok}).returncode, 0)  # 옛 이미지
        r = self.ready({"/health/ready": (503, '{"reason": "NO_SNAPSHOT"}'), "/health": ok})
        self.assertEqual((r.returncode, r.stdout.strip()), (1, "not ready: NO_SNAPSHOT"))
        self.assertEqual(self.ready({"/health/ready": ok, "/api/meta": META}, "20261202").returncode, 0)
        self.assertEqual(self.ready({"/health/ready": ok, "/api/meta": META}, "20261201").returncode, 1)
        self.assertEqual(self.ready({}).returncode, 1)

    def test_compose_healthcheck(self):
        svc = yaml.safe_load((AWS / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
        self.assertTrue(svc["pipeline"]["healthcheck"]["disable"])
        test = svc["api"]["healthcheck"]["test"]
        self.assertEqual(test[:3], ["CMD", "python", "-c"])
        for replies, rc in (({"/health/live": (200, "{}")}, 0), ({"/health": (200, "{}")}, 0),
                            ({"/health/live": (500, "{}"), "/health": (200, "{}")}, 1), ({}, 1)):
            with FakeApi(replies) as api:
                r = subprocess.run([sys.executable, "-c", test[3].replace(":8000", f":{api.port}")], capture_output=True, timeout=60, check=False)
            self.assertEqual(r.returncode, rc, replies)


class UptimeTests(unittest.TestCase):
    def run_main(self, answers, days=60.0, **env):
        from tools import uptime_check as U

        out = io.StringIO()
        with mock.patch.dict(os.environ, {"API_DOMAIN": "api.invalid", "WEB_URL": "https://web.invalid", **env}), \
                mock.patch.object(U, "status", side_effect=lambda url: answers.get(url, 200)), \
                mock.patch.object(U, "cert_days", return_value=days), mock.patch.object(U.time, "sleep"), \
                contextlib.redirect_stdout(out):
            return U.main(), out.getvalue()

    def test_results(self):
        self.assertEqual(self.run_main({})[0], 0)
        self.assertEqual(self.run_main({"https://api.invalid/health/ready": 404})[0], 0)
        self.assertEqual(self.run_main({"https://api.invalid/health/ready": 503})[0], 1)
        self.assertEqual(self.run_main({"https://api.invalid/health": "TimeoutError"})[0], 1)
        self.assertEqual(self.run_main({"https://web.invalid": 500})[0], 1)
        self.assertEqual(self.run_main({}, days=5)[0], 1)
        self.assertEqual(self.run_main({}, API_DOMAIN="", WEB_URL="")[0], 0)

    def test_status_never_raises(self):
        from tools import uptime_check as U

        with FakeApi({"/health": (503, "{}")}) as api:
            self.assertEqual(U.status(f"http://127.0.0.1:{api.port}/health"), 503)
        self.assertIsInstance(U.status(f"http://127.0.0.1:{api.port}/health"), str)

    def test_workflow_has_no_secrets(self):
        s = (ROOT / ".github/workflows/uptime-check.yml").read_text(encoding="utf-8")
        self.assertNotIn("secrets.", s)
        self.assertEqual(yaml.safe_load(s)["permissions"], {"contents": "read"})


class FileTests(unittest.TestCase):
    def test_env_copies_never_leave_the_server(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
        self.assertIn(".deploy_env_*", lines)
        self.assertIn(".env.failed", lines)
        self.assertIn(".deploy_env_*", (ROOT / ".dockerignore").read_text(encoding="utf-8").split())

    @unittest.skipUnless(BASH, "bash 없음")
    def test_bash_syntax(self):
        for f in AWS.glob("*.sh"):
            r = subprocess.run([BASH, "-n"], input=f.read_text(encoding="utf-8").encode(), capture_output=True, check=False)
            self.assertEqual(r.returncode, 0, f"{f.name}: {r.stderr!r}")


del ScriptCase  # 공통 부모는 시험으로 모으지 않는다


if __name__ == "__main__":
    unittest.main()
