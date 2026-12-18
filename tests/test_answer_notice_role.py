"""공고 질의 답변 역할(answer_notice, 2026-12-18 팀장 결정 선택지 A) 시험."""
from __future__ import annotations

from agent.llm.router import external_answer_roles, load_router

ENV = {"VLLM_BASE_URL": "http://vllm.test/v1", "VLLM_MODEL": "qwen35-v3-r16", "VLLM_API_KEY": "k", "OPENAI_API_KEY": "k"}


def _names(router, role):
    return [(p.name, getattr(p, "model", None)) for p in router.chain(role)]


def test_notice_answer_uses_base_model_first_then_lora():
    r = load_router(env=ENV, env_file=None)
    chain = _names(r, "answer_notice")
    assert chain[0] == ("vllm_notice", "Qwen/Qwen3.5-9B")
    assert chain[1] == ("vllm_primary", "qwen35-v3-r16")  # 기본 모델 실패 시 지금 답변 경로
    assert _names(r, "answer")[0] == ("vllm_primary", "qwen35-v3-r16")  # 판정 설명·정의는 그대로


def test_notice_model_env_overrides_for_rollback():
    r = load_router(env={**ENV, "VLLM_NOTICE_MODEL": "qwen35-v3-r16"}, env_file=None)
    assert _names(r, "answer_notice")[0] == ("vllm_notice", "qwen35-v3-r16")


def test_no_vllm_means_no_notice_provider():
    r = load_router(env={"OPENAI_API_KEY": "k"}, env_file=None)
    assert all(n != "vllm_notice" for n, _ in _names(r, "answer_notice"))


def test_external_policy_follows_answer():
    cfg = {"allow_external_roles": ["answer"]}
    assert "answer_notice" in external_answer_roles(cfg, {})
    assert "answer_notice" not in external_answer_roles(cfg, {"LLM_DENY_EXTERNAL_ANSWER": "1"})
    assert "answer_notice" not in external_answer_roles({"allow_external_roles": []}, {})
