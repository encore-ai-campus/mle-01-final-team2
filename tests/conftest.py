"""시험 전체 공통 설정."""
from __future__ import annotations

import sys

import pytest

_SUCCESSOR_MODULE = "tools.run_condition_llm_openai_pilot_r2_norm_v2"


@pytest.fixture(autouse=True)
def _isolate_successor_lock(tmp_path, monkeypatch):
    """R2 후속 실행 잠금 파일을 시험마다 임시 폴더로 돌린다.

    P8Budget·RecoveryBudget 등은 RUN_DIR만 임시로 바꿔도 consume()에서 공용 successor_lock()을 잡아
    data/evaluations/.../.llm_pilot_2_5c3_r2_budget_successor.lock 을 실제 저장소에 만들었다.
    모듈을 불러온 시험에서만 바꾸고, 시험 안에서 LOCK_PATH를 다시 patch하면 그쪽이 이긴다.
    """
    module = sys.modules.get(_SUCCESSOR_MODULE)
    if module is not None:
        monkeypatch.setattr(module, "LOCK_PATH", tmp_path / "successor.lock")
    yield


@pytest.fixture(autouse=True)
def _no_handoff_to_real_store(request, monkeypatch):
    """채팅 시험이 장애를 흉내 낼 때 실제 제보 파일(data/reviews/error_reports.jsonl)에 줄을 남기지 않게 한다."""
    if "test_handoff" not in request.node.nodeid:
        monkeypatch.setenv("CHAT_HANDOFF", "0")
    yield
