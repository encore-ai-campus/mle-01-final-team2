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

    def test_oidc_only_in_deploy_job_and_environment_matches_trust(self):
        jobs = self.wf["jobs"]
        self.assertEqual(self.wf["permissions"], {"contents": "read"})
        self.assertEqual(jobs["deploy"]["permissions"].get("id-token"), "write")
        self.assertNotIn("id-token", jobs["image"]["permissions"])
        trust = json.loads((IAM / "github-oidc-trust.json").read_text(encoding="utf-8"))
        sub = trust["Statement"][0]["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"]
        self.assertEqual(sub, f"repo:encore-ai-campus/mle-01-final-team2:environment:{jobs['deploy']['environment']}")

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
