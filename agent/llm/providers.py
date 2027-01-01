"""Provider 어댑터. 인터페이스는 generate(messages, schema=None)·stream(messages)·health() 세 가지다(§3).

- OpenAICompatProvider: vLLM(RunPod)·대체 호스트·대역 서버처럼 OpenAI 호환 API(/v1/chat/completions)를 쓰는 서버 전부.
- TemplateProvider: 모델을 부르지 않는다. 라우터가 이것까지 내려오면 '설명 없이 규칙 판정만'(degraded)이다.

재시도는 한 계층에서만 한다(§7.1): SDK 자체 재시도는 끄고(max_retries=0), 구조화 출력 검증 실패만 여기서 1회 다시 묻는다.
연결·시간 초과 같은 장애는 라우터가 다음 provider로 넘긴다.
"""
from __future__ import annotations

import asyncio

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

Message = dict[str, str]  # {"role": "system|user|assistant", "content": "..."}


class LLMError(Exception):
    """모델 호출 실패의 공통 부모."""


class ProviderUnavailable(LLMError):
    """연결 실패·시간 초과·5xx·인증 실패처럼 provider를 바꿔야 하는 오류."""


class HostUnavailable(ProviderUnavailable):
    """호스트(서버) 자체 장애: 연결 실패·시간 초과·게이트웨이 오류(502·503·504). 같은 호스트의 다른 모델도 안 된다고 본다.
    모델 하나만의 오류(404 모델 없음·429·500)는 ProviderUnavailable 그대로 둔다(2026-12-22)."""


HOST_DOWN_STATUS = (502, 503, 504)


def _host_key(base_url: str) -> str:
    """같은 서버를 가리키는 provider를 묶는 열쇠(scheme://host:port). 경로·키는 넣지 않는다."""
    from urllib.parse import urlsplit

    u = urlsplit(base_url)
    return f"{u.scheme}://{u.netloc}".lower()


def _unavailable(name: str, e: Exception, what: str = "") -> ProviderUnavailable:
    import openai

    host_down = isinstance(e, (openai.APIConnectionError, openai.APITimeoutError)) or (
        isinstance(e, openai.APIStatusError) and e.status_code in HOST_DOWN_STATUS)
    return (HostUnavailable if host_down else ProviderUnavailable)(f"{name}: {what}{type(e).__name__}")


class LLMOutputError(LLMError):
    """응답은 왔지만 스키마 검증을 1회 재시도 뒤에도 통과하지 못함(→ 요건은 unparsed로)."""


@dataclass
class Completion:
    text: str
    provider: str
    model: str | None = None
    parsed: BaseModel | None = None
    usage: dict[str, int] = field(default_factory=dict)


class Provider(Protocol):
    name: str
    kind: str          # openai_compat / template
    data_policy: str   # self_hosted / external

    async def generate(self, messages: list[Message], schema: type[BaseModel] | None = None) -> Completion: ...

    def stream(self, messages: list[Message], usage: dict[str, int] | None = None) -> AsyncIterator[str]: ...

    async def health(self) -> bool: ...


_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)
STRUCTURED_MODES = ("json_schema", "guided_json", "off")


def structured_mode(value: Any) -> str:
    """구조화 출력 방식. True·"json_schema" → json_schema, "guided_json" → guided_json, 그 밖(False·None·"off") → off."""
    if value is True:
        return "json_schema"
    v = str(value or "").strip().lower()
    return v if v in ("json_schema", "guided_json") else "off"


def _with_json_instruction(msgs: list[Message], instruction: str) -> list[Message]:
    """JSON 지시를 system 메시지 하나로 합친다. Qwen3.5 등 채팅 템플릿은 system이 맨 앞 하나만 허용해
    system을 따로 앞에 붙이면 HTTP 400(System message must be at the beginning)이 난다(2026-12-11 발견)."""
    if msgs and msgs[0].get("role") == "system":
        return [{**msgs[0], "content": f"{instruction}\n\n{msgs[0]['content']}"}, *msgs[1:]]
    return [{"role": "system", "content": instruction}, *msgs]


def _json_instruction(schema: type[BaseModel]) -> str:
    return ("다음 JSON 스키마에 맞는 JSON 객체 하나만 출력한다. 설명 문장, 코드 블록 표시(```)를 붙이지 않는다.\n"
            + json.dumps(schema.model_json_schema(), ensure_ascii=False))


def _response_format(schema: type[BaseModel]) -> dict[str, Any]:
    return {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}}


def _closed(text: str) -> str:
    """stop_before 앞에서 멈춘 JSON을 닫는다: '{"block": false, ' → '{"block": false}'."""
    i = text.find("{")
    return text if i < 0 or "}" in text[i:] else text[i:].rstrip().rstrip(",") + "}"


def _parse(text: str, schema: type[BaseModel]) -> BaseModel:
    m = _JSON_BLOCK.search(text)
    return schema.model_validate_json(m.group(0) if m else text)


class OpenAICompatProvider:
    kind = "openai_compat"

    def __init__(self, name: str, base_url: str, model: str, api_key: str | None = None, timeout_s: float = 60.0,
                 data_policy: str = "self_hosted", json_schema: bool | str = False, http_client: Any = None,
                 temperature: float | None = 0.2, max_tokens: int = 800, reasoning: bool = False,
                 reasoning_effort: str | None = None, chat_template_kwargs: dict | None = None,
                 max_concurrency: int = 0, frequency_penalty: float | None = None):
        """chat_template_kwargs: vLLM 채팅 템플릿 인자(예: Qwen3.5 생각 모드 끄기 {"enable_thinking": false}). 자체 호스팅 vLLM에만 준다.
        reasoning=True: OpenAI 추론 모델(gpt-6-luna 등) 직접 호출용. temperature를 보내지 않고 max_completion_tokens·
        reasoning_effort를 쓴다(팀 도구들과 같은 방식). 기본값(False)은 vLLM·게이트웨이용 기존 요청 그대로다."""
        from openai import (
            AsyncOpenAI,  # 설치 안 된 환경에서도 패키지 import는 되게 한다
        )

        self.name, self.model, self.data_policy = name, model, data_policy
        self.host = _host_key(base_url)  # 같은 Pod의 provider(vllm_primary·vllm_notice)를 라우터가 함께 건너뛴다
        self.json_schema, self.temperature, self.max_tokens = json_schema, temperature, max_tokens
        self.reasoning, self.reasoning_effort = reasoning, reasoning_effort
        self.chat_template_kwargs = dict(chat_template_kwargs or {})
        self.frequency_penalty = frequency_penalty  # 같은 글자 되풀이 누르기(vllm_example). 비우면 보내지 않는다
        # 동시 요청 상한(0 = 제한 없음, 기본). 공유 RunPod 서버에 평가 부하를 덜 주려고 둔다(2026-12-15, VLLM_MAX_CONCURRENCY).
        # 스트림은 끝날 때까지 자리를 잡는다. 답변 스트림 중에 띄운 문장 점검은 스트림이 끝난 뒤 차례로 돈다(notice_qa는 스트림 중엔 기다리지 않는다).
        self._slots = asyncio.Semaphore(max_concurrency) if max_concurrency > 0 else None
        # vLLM은 --api-key를 주지 않으면 키를 검사하지 않지만 SDK는 값이 필요하다
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key or "EMPTY", timeout=timeout_s, max_retries=0,
                                   http_client=http_client)

    def __repr__(self) -> str:  # 키·주소를 로그에 남기지 않는다
        return f"OpenAICompatProvider(name={self.name!r}, model={self.model!r})"

    async def _create(self, **kw):
        import openai

        if self.reasoning:
            opts: dict[str, Any] = {"max_completion_tokens": self.max_tokens}
            if self.reasoning_effort:
                opts["reasoning_effort"] = self.reasoning_effort
        else:
            opts = {"temperature": self.temperature, "max_tokens": self.max_tokens}
            if self.frequency_penalty is not None:
                opts["frequency_penalty"] = self.frequency_penalty
        if self.chat_template_kwargs:  # guided_json 등 다른 extra_body와 합친다
            kw["extra_body"] = {**kw.get("extra_body", {}), "chat_template_kwargs": self.chat_template_kwargs}
        try:
            if self._slots is not None and not kw.get("stream"):
                async with self._slots:
                    return await self._client.chat.completions.create(model=self.model, **{**opts, **kw})
            return await self._client.chat.completions.create(model=self.model, **{**opts, **kw})
        except (openai.APIConnectionError, openai.APITimeoutError, openai.AuthenticationError,
                openai.PermissionDeniedError, openai.NotFoundError, openai.RateLimitError, openai.InternalServerError) as e:
            raise _unavailable(self.name, e) from e
        except openai.APIStatusError as e:  # 그 밖의 4xx(요청 형식 오류·길이 초과). 라우터는 다음 provider로 넘기되 차단기에는 세지 않는다
            if e.status_code in HOST_DOWN_STATUS:
                raise _unavailable(self.name, e) from e
            raise LLMError(f"{self.name}: HTTP {e.status_code}") from e

    async def generate(
        self,
        messages: list[Message],
        schema: type[BaseModel] | None = None,
    ) -> Completion:
        msgs = list(messages)
        kw: dict[str, Any] = {}
        mode = "off"

        if schema is not None:
            mode = structured_mode(self.json_schema)

            if mode == "json_schema":
                kw["response_format"] = _response_format(schema)

            elif mode == "guided_json":
                kw["extra_body"] = {
                    "guided_json": schema.model_json_schema(),
                }

            else:
                msgs = _with_json_instruction(msgs, _json_instruction(schema))

        first = list(msgs)
        last_err: Exception | None = None
        usage: dict[str, int] = {}
        max_attempts = 2 if schema is not None else 1
        # 스키마가 stop_before를 적어 두면 그 칸부터는 쓰지 않게 한다. 앞 칸까지는 요청이 같아 판단이 바뀌지 않는다(2027-01-01)
        cut = getattr(schema, "stop_before", None) if mode == "off" and self.data_policy == "self_hosted" else None

        # 스키마가 steady를 적어 두면 무작위 없이 답하게 한다. 같은 질문에 같은 판단을 하도록(2027-01-01)
        if getattr(schema, "steady", False) and self.data_policy == "self_hosted" and not self.reasoning:
            kw["temperature"] = 0

        for attempt in range(max_attempts):
            # 2027-01-01: 9B는 찾은 것이 있을 때 닫는 괄호를 빠뜨리거나 목록만 답하는 일이 있다. 틀린 답을 보여 주고 다시 물으면
            # 같은 실수를 되풀이해, 우리 모델 서버에는 두 번째부터 형식을 강제해 처음 질문을 다시 묻는다
            if attempt and mode == "off" and self.data_policy == "self_hosted":
                try:
                    r = await self._create(messages=first, response_format=_response_format(schema), **kw)
                except ProviderUnavailable:
                    raise
                except LLMError:  # 형식 강제를 모르는 서버: 예전처럼 말로 다시 부탁한다
                    r = await self._create(messages=msgs, **kw)
            else:
                r = await self._create(messages=msgs, **kw, **({"stop": [f'"{cut}"']} if cut and not attempt else {}))

            text = (r.choices[0].message.content or "") if r.choices else ""

            # 구조화 출력 재시도 비용까지 누적한다.
            if r.usage is not None:
                for key in ("prompt_tokens", "completion_tokens"):
                    value = getattr(r.usage, key, None)

                    if isinstance(value, int):
                        usage[key] = usage.get(key, 0) + value

            if schema is None:
                return Completion(
                    text=text,
                    provider=self.name,
                    model=r.model,
                    usage=usage,
                )

            try:
                parsed = _parse(_closed(text) if cut and not attempt else text, schema)

            except (ValidationError, ValueError) as e:
                last_err = e

                # 다음 호출이 있을 때만 재시도 메시지를 만든다.
                if attempt + 1 < max_attempts:
                    msgs = [
                        *msgs,
                        {
                            "role": "assistant",
                            "content": text,
                        },
                        {
                            "role": "user",
                            "content": (
                                "출력이 스키마 검증을 통과하지 못했다. "
                                "스키마에 맞는 JSON 객체만 다시 출력한다."
                            ),
                        },
                    ]

                continue

            return Completion(
                text=text,
                provider=self.name,
                model=r.model,
                parsed=parsed,
                usage=usage,
            )

        raise LLMOutputError(
            f"{self.name}: 스키마 검증 실패"
        ) from last_err

    async def stream(
        self,
        messages: list[Message],
        usage: dict[str, int] | None = None,
    ) -> AsyncIterator[str]:
        """설명 텍스트를 스트리밍하고 사용량을 기록한다.

        정상 종료·예외·중도 종료 시 스트림 연결을 정리한다.
        """
        import httpx
        import openai

        if self._slots is not None:
            await self._slots.acquire()
        try:
            s = await self._create(
                messages=messages,
                stream=True,
                stream_options={"include_usage": True},
            )
        except BaseException:
            if self._slots is not None:
                self._slots.release()
            raise

        try:
            async for chunk in s:
                if chunk.usage is not None and usage is not None:
                    usage.update(
                        prompt_tokens=chunk.usage.prompt_tokens,
                        completion_tokens=chunk.usage.completion_tokens,
                    )

                if not chunk.choices:
                    continue

                delta = chunk.choices[0].delta

                if delta and delta.content:
                    yield delta.content

        except (
            openai.APIConnectionError,
            openai.APITimeoutError,
            openai.AuthenticationError,
            openai.PermissionDeniedError,
            openai.NotFoundError,
            openai.RateLimitError,
            openai.InternalServerError,
        ) as e:
            raise _unavailable(self.name, e, "스트림 중단 ") from e

        except openai.APIStatusError as e:
            if e.status_code in HOST_DOWN_STATUS:
                raise _unavailable(self.name, e, "스트림 중단 ") from e
            raise LLMError(
                f"{self.name}: 스트림 HTTP {e.status_code}"
            ) from e

        except openai.APIError as e:
            raise LLMError(
                f"{self.name}: 스트림 오류 {type(e).__name__}"
            ) from e

        except httpx.TransportError as e:
            # 받던 중 끊김·읽기 시간 초과(httpx.RemoteProtocolError·ReadTimeout 등)는 openai SDK가 감싸지 않고 그대로 올라온다.
            # LLMError로 바꾸지 않으면 에이전트의 장애 처리(except LLMError)를 지나 하위 에이전트 전체가 실패로 끝난다
            # (장애 주입 시험 M05·M06, 2026-12-17).
            raise HostUnavailable(
                f"{self.name}: 스트림 중단 {type(e).__name__}"
            ) from e

        finally:
            try:
                await s.close()
            finally:
                if self._slots is not None:
                    self._slots.release()

    async def health(self) -> bool:
        try:
            await self._client.models.list()
            return True
        except Exception:  # noqa: BLE001 - 상태 확인 실패 시 비가용으로 처리
            return False

    async def responds(self, timeout_s: float) -> bool:
        """서버가 살아 있는가(짧은 확인). 오류 코드라도 서버가 답을 돌려주면 살아 있는 것으로 본다."""
        import openai

        try:
            await asyncio.wait_for(self._client.with_options(timeout=timeout_s).models.list(), timeout_s)
        except openai.APIStatusError as e:
            return e.status_code not in HOST_DOWN_STATUS
        except (openai.APIConnectionError, TimeoutError):  # APITimeoutError는 APIConnectionError에 든다
            return False
        except Exception:  # noqa: BLE001 - 응답을 읽지 못했을 뿐 서버는 답했다
            return True
        return True


class TemplateProvider:
    """모델 없이 끝내는 마지막 단계. 텍스트를 만들지 않는다(설명은 에이전트의 고정 템플릿이 대신한다)."""

    kind = "template"

    host = None

    def __init__(self, name: str = "rule_template"):
        self.name, self.data_policy = name, "self_hosted"

    async def generate(self, messages, schema=None) -> Completion:
        return Completion(text="", provider=self.name)

    async def stream(self, messages, usage=None):
        return
        yield  # 비동기 제너레이터로 만들기 위한 줄

    async def health(self) -> bool:
        return True
