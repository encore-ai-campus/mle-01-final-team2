"""deploy/aws/prune_images.sh 시험. 가짜 docker 명령으로 어떤 이미지를 지우는지만 본다(실제 docker는 쓰지 않는다)."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy" / "aws" / "prune_images.sh"
BASH = shutil.which("bash")
REPO = "123.dkr.ecr.ap-northeast-2.amazonaws.com/jiwongak/api"
# docker images는 최신순으로 나온다
TAGS = ["new", "cur", "t3", "t4", "t5", "t6", "t7"]

pytestmark = pytest.mark.skipif(BASH is None, reason="bash 없음")


def run(tmp_path, *args, env=None):
    log = tmp_path / "rmi.log"
    stub = tmp_path / "docker"
    lines = "\\n".join(f"{REPO}:{t}" for t in TAGS)
    stub.write_text(
        "#!/usr/bin/env bash\n"
        f'if [ "$1" = images ]; then printf "{lines}\\n"; exit 0; fi\n'
        f'if [ "$1" = rmi ]; then echo "$2" >> "{log.as_posix()}"; exit 0; fi\n'
        "exit 0\n", encoding="utf-8", newline="\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    path = tmp_path.as_posix() + os.pathsep + os.environ.get("PATH", "")
    out = subprocess.run([BASH, SCRIPT.as_posix(), *args], capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PATH": path, **(env or {})}, check=True)
    removed = log.read_text(encoding="utf-8").split() if log.exists() else []
    return [r.rsplit(":", 1)[1] for r in removed], out.stdout


def test_keeps_recent_two_and_given_images(tmp_path):
    removed, out = run(tmp_path, f"{REPO}:new", f"{REPO}:t6")
    # new·t6은 지정이라 남고, 나머지 중 최신 2개(cur·t3)도 남는다
    assert removed == ["t4", "t5", "t7"]
    assert "3개 지움" in out


def test_keep_count_from_env(tmp_path):
    removed, _ = run(tmp_path, f"{REPO}:new", env={"KEEP_IMAGES": "1"})
    assert removed == ["t3", "t4", "t5", "t6", "t7"]


def test_never_removes_given_even_if_old(tmp_path):
    removed, _ = run(tmp_path, f"{REPO}:new", f"{REPO}:t7", env={"KEEP_IMAGES": "0"})
    assert "new" not in removed and "t7" not in removed
    assert removed == ["cur", "t3", "t4", "t5", "t6"]
