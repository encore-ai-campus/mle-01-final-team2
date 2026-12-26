"""AWS 자동 배포 파일(워크플로·IAM 정책·배포 스크립트) 점검. AWS나 GitHub에 접속하지 않는다.

실행: python -m unittest tools.test_deploy_aws_files
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows/deploy-aws.yml"
IAM = ROOT / "deploy/aws/iam"


class DeployWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.wf = yaml.safe_load(WF.read_text(encoding="utf-8"))

    def test_no_stored_aws_keys(self):
        text = WF.read_text(encoding="utf-8")
        self.assertNotRegex(text, r"AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|(AKIA|ASIA)[0-9A-Z]{16}")
        self.assertNotRegex(text, r"ssh-action|ssh-agent|SSH_KEY|ssh -i")

    def test_oidc_jobs_use_trusted_environment(self):
        # 이미지(ECR 올리기)·배포 둘 다 OIDC를 쓰고, 둘 다 신뢰 정책이 허락한 환경에서만 돈다
        jobs = self.wf["jobs"]
        self.assertEqual(self.wf["permissions"], {"contents": "read"})
        trust = json.loads((IAM / "github-oidc-trust.json").read_text(encoding="utf-8"))
        subs = trust["Statement"][0]["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"]
        subs = subs if isinstance(subs, list) else [subs]
        self.assertTrue(all(s.startswith("repo:encore-ai-campus") and "mle-01-final-team2" in s for s in subs))
        for name in ("image", "deploy"):
            self.assertEqual(jobs[name]["permissions"].get("id-token"), "write")
            env = jobs[name]["environment"]
            self.assertTrue(all(s.endswith(f":environment:{env}") for s in subs), name)
        self.assertNotIn("packages", jobs["image"]["permissions"])  # GHCR을 더 쓰지 않는다

    def test_only_main_and_not_cancelled_midway(self):
        self.assertIn("refs/heads/main", self.wf["jobs"]["image"]["if"])
        self.assertFalse(self.wf["concurrency"]["cancel-in-progress"])


class IamPolicyTests(unittest.TestCase):
    def test_deploy_policy_is_narrow(self):
        pol = json.loads((IAM / "github-deploy-policy.json").read_text(encoding="utf-8"))
        actions = set()
        for st in pol["Statement"]:
            a = st["Action"]
            actions |= set(a if isinstance(a, list) else [a])
            self.assertEqual(st["Effect"], "Allow")
        self.assertEqual(actions, {"ssm:SendCommand", "ssm:GetCommandInvocation", "ssm:ListCommandInvocations"})
        send = [s for s in pol["Statement"] if s["Action"] == "ssm:SendCommand"]
        self.assertTrue(any(s["Resource"].endswith("document/AWS-RunShellScript") for s in send))
        inst = [s for s in send if ":instance/" in s["Resource"]]
        self.assertEqual(inst[0]["Condition"]["StringEquals"], {"ssm:resourceTag/Project": "jiwongak"})

    def test_ecr_policies_only_touch_api_repo(self):
        for f, must in (("github-ecr-push-policy.json", "ecr:PutImage"), ("ec2-ecr-pull-policy.json", "ecr:BatchGetImage")):
            pol = json.loads((IAM / f).read_text(encoding="utf-8"))
            acts = set()
            for st in pol["Statement"]:
                a = st["Action"] if isinstance(st["Action"], list) else [st["Action"]]
                acts |= set(a)
                if a != ["ecr:GetAuthorizationToken"]:
                    self.assertTrue(st["Resource"].endswith(":repository/jiwongak/api"), f)
            self.assertIn(must, acts)
            self.assertFalse(any(x.endswith("*") for x in acts), f)
        pull = (IAM / "ec2-ecr-pull-policy.json").read_text(encoding="utf-8")
        self.assertNotIn("PutImage", pull)

    def test_templates_have_no_real_account_id(self):
        for f in IAM.glob("*.json"):
            self.assertIsNone(re.search(r"\b\d{12}\b", f.read_text(encoding="utf-8")), f.name)


class DeployScriptTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("bash") and os.name != "nt", "리눅스 bash에서만(CI)")
    def test_bash_syntax(self):
        r = subprocess.run(["bash", "-n", str(ROOT / "deploy/aws/deploy.sh")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_rolls_back_and_records_image(self):
        s = (ROOT / "deploy/aws/deploy.sh").read_text(encoding="utf-8")
        self.assertIn(".deploy_image", s)
        self.assertIn('up "$PREV"', s)
        self.assertIn("--env-file .env", s)


if __name__ == "__main__":
    unittest.main()


class PipelineTests(unittest.TestCase):
    def test_pipeline_service_is_opt_in_and_writes_data(self):
        comp = yaml.safe_load((ROOT / "deploy/aws/docker-compose.yml").read_text(encoding="utf-8"))
        p = comp["services"]["pipeline"]
        self.assertEqual(p["profiles"], ["pipeline"])  # 상주하지 않는다(pipeline.sh가 run --rm)
        self.assertIn("../../data:/app/data", p["volumes"])  # 쓰기(ro 아님)
        self.assertEqual(p["user"], "1000:1000")
        self.assertNotIn("ports", p)
        self.assertIn("../../data:/app/data:ro", comp["services"]["api"]["volumes"])  # API는 그대로 읽기 전용
        sh = (ROOT / "deploy/aws/pipeline.sh").read_text(encoding="utf-8")
        self.assertIn("flock", sh)
        self.assertIn("--profile pipeline run --rm pipeline", sh)
        self.assertIn("--retry-pending", sh)  # 수집 일시 실패(75)만 한 번 다시(2026-12-04)
        self.assertIn("PIPELINE_RETRY_DELAY", sh)
        self.assertIn("tools.pipeline.notify", sh)  # API 확인 실패 알림
        docker = (ROOT / "api/Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY tools/ tools/", docker)
        self.assertIn("requirements-pipeline.txt", docker)
        self.assertIn("tools/kordoc/package-lock.json", docker)  # kordoc 버전 고정(npm ci)
        self.assertIn("KORDOC_MODEL_CACHE=/opt/kordoc/models", docker)  # OCR 모델은 빌드 때 받아 둔다
        pkg = json.loads((ROOT / "tools/kordoc/package.json").read_text(encoding="utf-8"))
        from tools import kordoc_extract
        self.assertEqual(pkg["dependencies"]["kordoc"], kordoc_extract.VERSION)

    def test_send_alerts_script(self):
        """알림 메일(2026-12-02): 기본은 건수만, --send일 때만 보낸다. 같은 이미지·같은 .env, boto3 설치."""
        sh = (ROOT / "deploy/aws/send_alerts.sh").read_text(encoding="utf-8")
        if shutil.which("bash") and os.name != "nt":  # 문법 검사는 리눅스 bash에서만(CI)
            r = subprocess.run(["bash", "-n", str(ROOT / "deploy/aws/send_alerts.sh")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('MODE="--dry-run"', sh)
        self.assertIn("--profile pipeline run --rm", sh)
        self.assertIn("jiwongak-alerts", sh)
        self.assertIn(".deploy_image", sh)  # 떠 있는 이미지로 돈다(옛 latest 아님)
        self.assertIn("boto3", (ROOT / "requirements-pipeline.txt").read_text(encoding="utf-8"))
        pol = json.loads((ROOT / "deploy/aws/iam/ec2-ses-send-policy.json").read_text(encoding="utf-8"))
        self.assertEqual(pol["Statement"][0]["Action"], ["ses:SendEmail"])  # 보내기만, 와일드카드 없음


class MonitoringTests(unittest.TestCase):
    def test_alloy_is_optional_and_has_no_secrets(self):
        comp = yaml.safe_load((ROOT / "deploy/aws/docker-compose.yml").read_text(encoding="utf-8"))
        alloy = comp["services"]["alloy"]
        self.assertEqual(alloy["profiles"], ["monitoring"])  # 계정이 없을 때 배포를 막지 않는다
        self.assertNotIn("ports", alloy)
        self.assertNotIn("env_file", alloy)  # Supabase·Neo4j 비밀 값을 수집기에 주지 않는다
        for v in alloy["environment"].values():
            self.assertRegex(v, r"^\$\{[A-Z_]+:-\}$")  # :? 검사는 꺼진 프로필도 막는다
        cfg = (ROOT / "deploy/aws/alloy/config.alloy").read_text(encoding="utf-8")
        self.assertIn('sys.env("GRAFANA_PROM_TOKEN")', cfg)
        self.assertNotRegex(cfg, r"glc_|grafana\.net")

    def test_grafana_dashboard_and_alerts_use_our_metrics(self):
        import json
        dash = json.loads((ROOT / "deploy/aws/grafana/dashboard.json").read_text(encoding="utf-8"))
        self.assertEqual(dash["uid"], "jiwongak-api")
        for p in dash["panels"]:
            self.assertEqual(p["datasource"]["uid"], "${DS_PROM}")  # 가져올 때 스택의 Prometheus를 고른다
            for t in p["targets"]:
                self.assertRegex(t["expr"], r"jiwongak_")
        rules = json.loads((ROOT / "deploy/aws/grafana/alert-rules.json").read_text(encoding="utf-8"))["rules"]
        self.assertEqual({r["uid"] for r in rules}, {"jiwongak-data-stale", "jiwongak-5xx", "jiwongak-scrape-down",
                                                    "jiwongak-chat-degraded", "jiwongak-chat-refused", "jiwongak-verdict-eligible",
                                                    "jiwongak-llm-external-fallback", "jiwongak-search-bm25-fallback", "jiwongak-dense-not-ready",
                                                    "jiwongak-dependency-down", "jiwongak-not-ready", "jiwongak-disk-low", "jiwongak-memory-low",
                                                    "jiwongak-task-stale", "jiwongak-load-pending", "jiwongak-collect-failing"})
        for r in rules:  # 모델 알림은 트래픽 하한이 있어야 한두 건으로 울리지 않는다
            if r["labels"].get("kind") == "model":
                self.assertRegex(r["data"][0]["model"]["expr"], r"and on\(\) \(sum\(increase\(jiwongak_\w+\[\w+\]\)\) >= \d+\)")
        stale = next(r for r in rules if r["uid"] == "jiwongak-data-stale")
        self.assertIn("jiwongak_data_age_hours", stale["data"][0]["model"]["expr"])
        self.assertEqual(stale["data"][2]["model"]["conditions"][0]["evaluator"]["params"], [48])  # X-3 한도
        text = (ROOT / "deploy/aws/grafana/alert-rules.json").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"glc_|@|grafana\.net")

