"""운영 이미지에 없는 패키지를 api·agent 코드가 불러오면 막는다.

개발 환경에는 시험·문서 도구가 끌고 온 패키지(예: python-docx의 lxml)가 있어, 이미지에 빠져도 다른 시험은 통과한다.
2026-12-24에 lxml이 빠져 신청서 양식 내려받기가 운영에서 500이던 것을 이렇게 놓쳤다.
"""
import ast
import re
import sys
from importlib.metadata import packages_distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWN = {"api", "agent", "tools"}
OPTIONAL = {"sentence_transformers"}  # agent/rag/rerank.py: 켜지 않은 재순위 실험


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _installed_in_image() -> set[str]:
    names = set()
    for f in ("requirements.lock.txt", "requirements-pipeline.txt"):
        for line in (ROOT / f).read_text(encoding="utf-8").splitlines():
            if m := re.match(r"[A-Za-z0-9][\w.-]*", line.strip()):
                names.add(_norm(m.group()))
    return names


def _imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module.split(".")[0])
    return out


def test_image_has_every_package_the_api_imports():
    have, dists = _installed_in_image(), packages_distributions()
    missing = {}
    for top in ("api", "agent"):
        for p in (ROOT / top).rglob("*.py"):
            for m in _imports(p) - OWN - OPTIONAL - set(sys.stdlib_module_names):
                if not {_norm(d) for d in dists.get(m, [m])} & have:
                    missing.setdefault(m, []).append(p.relative_to(ROOT).as_posix())
    assert not missing, f"requirements.txt와 requirements.lock.txt에 넣을 것: {missing}"
