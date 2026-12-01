"""vLLM 구조화 출력(#8) 시험: 측정 도구(tools/sft_eval_model.py)와 서빙 경로(agent/llm)의 요청 본문을 가짜 호출로 확인한다.

실행: python -m unittest tools.test_sft_structured_output -v   (네트워크·GPU 없이 돈다)
"""
import asyncio
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import build_sft_dataset as b  # noqa: E402
import sft_eval_model as s  # noqa: E402

GOLD = ROOT / json.loads(b.CONFIG.read_text(encoding="utf-8"))["gold_dir"]
HAS_AGENT = all(importlib.util.find_spec(m) for m in ("openai", "httpx", "yaml", "pydantic"))
ANSWER = json.dumps({"conditions": [{"condition_type": "ELIGIBILITY", "category": "BUSINESS_AGE", "field": "BUSINESS_AGE",
                                     "operator": "LTE", "value": 7, "unit": "YEAR", "raw_text": "업력 7년 이내"}]}, ensure_ascii=False)


class _Resp:
    def __init__(self, text):
        self.text = text

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps({"choices": [{"message": {"content": self.text}}]}).encode()


def sent_bodies(client, messages, schema=None):
    """urlopen을 가짜로 바꿔 보낸 요청 본문(dict)을 돌려준다."""
    seen = []

    def fake_urlopen(req, timeout=None):
        seen.append(json.loads(req.data.decode("utf-8")))
        return _Resp(ANSWER)

    with mock.patch.object(s.urllib.request, "urlopen", fake_urlopen):
        out = client.complete(messages, schema) if schema is not None else client.complete(messages)
    return out, seen


class SchemaTests(unittest.TestCase):
    def test_schema_shape_and_enums(self):
        sch = s.condition_output_schema(closed_fields=True)
        item = sch["properties"]["conditions"]["items"]
        self.assertEqual(sch["required"], ["conditions"])
        self.assertEqual(set(item["required"]), {"condition_type", "category", "field", "operator", "value", "unit", "raw_text"})
        self.assertFalse(item["additionalProperties"])
        fields = [f for f in item["properties"]["field"]["enum"] if f]
        self.assertEqual(len(fields), 18)
        self.assertEqual(fields, list(json.loads(s.ra.FIELD_MAP.read_text(encoding="utf-8"))["fields"]))
        self.assertIn(None, item["properties"]["operator"]["enum"])
        self.assertEqual(item["properties"]["condition_type"]["enum"], ["ELIGIBILITY", "EXCLUSION", "PREFERENCE", "UNCLASSIFIED"])
        open_item = s.condition_output_schema(closed_fields=False)["properties"]["conditions"]["items"]
        self.assertNotIn("enum", open_item["properties"]["field"])

    def test_training_answers_fit_schema(self):
        if not importlib.util.find_spec("jsonschema"):
            self.skipTest("jsonschema가 없다")
        import jsonschema

        for ver, closed in (("conditions_v2", True), ("conditions_v1", False)):
            path = ROOT / "data" / "sft" / ver / "train_all.jsonl"
            if not path.exists():
                continue
            ex = s.ev.read_jsonl(path)
            self.assertEqual(s.closed_fields_in(ex), closed, ver)
            v = jsonschema.Draft202012Validator(s.condition_output_schema(closed))
            bad = [e["metadata"]["notice_id"] for e in ex if list(v.iter_errors(json.loads(e["messages"][2]["content"])))]
            self.assertEqual(bad, [], f"{ver} 학습 답이 스키마에 안 맞는다")


class ClientBodyTests(unittest.TestCase):
    MSGS = [{"role": "user", "content": "업력 7년 이내"}]

    def test_off_sends_plain_body(self):
        c = s.OpenAICompatClient("http://fake/v1", "m", structured="off")
        out, seen = sent_bodies(c, self.MSGS)
        self.assertEqual(out, ANSWER)
        self.assertEqual(set(seen[0]), {"model", "messages", "temperature", "max_tokens"})

    def test_json_schema_uses_response_format(self):
        c = s.OpenAICompatClient("http://fake/v1", "m", structured="json_schema")
        sch = s.condition_output_schema(False)
        _, seen = sent_bodies(c, self.MSGS, sch)
        rf = seen[0]["response_format"]
        self.assertEqual(rf["type"], "json_schema")
        self.assertEqual(rf["json_schema"]["name"], "condition_list")
        self.assertTrue(rf["json_schema"]["strict"])
        self.assertEqual(rf["json_schema"]["schema"], sch)
        self.assertNotIn("guided_json", seen[0])

    def test_guided_json_is_top_level_field(self):
        c = s.OpenAICompatClient("http://fake/v1", "m", structured="guided_json")
        _, seen = sent_bodies(c, self.MSGS)  # 스키마를 안 주면 닫힌 목록 스키마
        self.assertEqual(seen[0]["guided_json"], s.condition_output_schema(True))
        self.assertNotIn("response_format", seen[0])

    def test_unknown_mode_stops(self):
        with self.assertRaises(ValueError):
            s.OpenAICompatClient("http://fake/v1", "m", structured="xml")
        self.assertNotIn("fake", repr(s.OpenAICompatClient("http://fake/v1", "m")))


class RunPassesSchemaTests(unittest.TestCase):
    def test_run_records_mode_and_passes_schema(self):
        class Fake:
            model, structured = "fake", "json_schema"

            def __init__(self):
                self.schemas = []

            def complete(self, messages, schema=None):
                self.schemas.append(schema)
                return '{"conditions": []}'

        with tempfile.TemporaryDirectory() as d:
            b.build(GOLD, Path(d))
            fake = Fake()
            r = s.run("test", fake, sft_dir=Path(d), with_fields=True, limit=2)
            self.assertEqual(r["sft"]["structured"], "json_schema")
            self.assertEqual(r["sft"]["schema_fields"], "closed")
            self.assertTrue(fake.schemas and all(x == s.condition_output_schema(True) for x in fake.schemas))
            plain = s.run("test", type("P", (), {"model": "p", "complete": lambda self, m: '{"conditions": []}'})(),
                          sft_dir=Path(d), limit=1)
            self.assertEqual((plain["sft"]["structured"], plain["sft"]["schema_fields"]), ("off", None))


@unittest.skipUnless(HAS_AGENT, "openai·httpx·pyyaml이 필요하다")
class ServingPathTests(unittest.TestCase):
    """서빙 경로(agent/llm): 같은 방식을 vLLM 경로에서만 켠다."""

    def _provider(self, mode, seen):
        import httpx

        from agent.llm import OpenAICompatProvider

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                                             "choices": [{"index": 0, "finish_reason": "stop",
                                                          "message": {"role": "assistant", "content": '{"value": 7}'}}]})

        http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://fake")
        return OpenAICompatProvider("vllm_primary", base_url="http://fake/v1", model="m", json_schema=mode, http_client=http)

    def _generate(self, mode):
        from pydantic import BaseModel

        class Out(BaseModel):
            value: int

        seen = []
        c = asyncio.run(self._provider(mode, seen).generate([{"role": "user", "content": "업력"}], schema=Out))
        self.assertEqual(c.parsed.value, 7)
        return seen[0]

    def test_provider_request_bodies(self):
        g = self._generate("guided_json")
        self.assertEqual(g["guided_json"]["properties"]["value"]["type"], "integer")
        self.assertNotIn("response_format", g)
        j = self._generate("json_schema")
        self.assertEqual(j["response_format"]["type"], "json_schema")
        self.assertNotIn("guided_json", j)
        self.assertEqual(self._generate(True)["response_format"]["type"], "json_schema")  # 예전 bool 설정도 그대로
        off = self._generate(False)
        self.assertNotIn("response_format", off)
        self.assertNotIn("guided_json", off)
        self.assertIn("JSON", off["messages"][0]["content"])  # 프롬프트 지시 방식

    def test_router_env_only_on_vllm_route(self):
        from agent.llm import load_router

        base = {"VLLM_BASE_URL": "http://localhost:8001/v1", "VLLM_MODEL": "m"}
        r = load_router(env=base, env_file=None)
        self.assertFalse(r.providers["vllm_primary"].json_schema)  # 기본 off(측정 전)
        r = load_router(env=base | {"VLLM_STRUCTURED_OUTPUT": "guided_json"}, env_file=None)
        self.assertEqual(r.providers["vllm_primary"].json_schema, "guided_json")
        r = load_router(env=base | {"VLLM_STRUCTURED_OUTPUT": "json_schema", "VLLM_DATA_POLICY": "external"}, env_file=None)
        self.assertFalse(r.providers["vllm_primary"].json_schema)  # 게이트웨이(OpenAI 경로)에서는 켜지 않는다
        r = load_router(env=base | {"VLLM_STRUCTURED_OUTPUT": "off"}, env_file=None)
        self.assertFalse(r.providers["vllm_primary"].json_schema)
        with self.assertRaises(ValueError):
            load_router(env=base | {"VLLM_STRUCTURED_OUTPUT": "yaml"}, env_file=None)


if __name__ == "__main__":
    unittest.main()
