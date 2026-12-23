"""辅助模型调用：改写、意图、歧义、审核、入库加工用的对话，以及向量、精排和图片识别。

按档位或优先级排候选，失败换下一个，连续失败就熔断。主对话不走这里，见 agent/model.py。
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from ragent_agent.config import AiSettings, Candidate, ModelGroup, Provider
from ragent_agent.llm.health import HealthBoard
from ragent_agent.tracing import DISABLED, Tracing, record_usage

log = logging.getLogger(__name__)

FAST = "fast"
STANDARD = "standard"
_NOOP = "noop"
_DEFAULT_TIMEOUT = 60.0
# 一次最多算几段文本的向量。百炼超过 10 段会报错
_EMBEDDING_BATCH = {"bailian": 10}
_DEFAULT_EMBEDDING_BATCH = 64
# 入库的批量调用失败后，隔几秒再试
_RETRY_SECONDS = (1, 4, 10)
# 供应商的内容审查拒绝了请求，模型本身没问题，不算失败
_REJECTED_CODES = {"data_inspection_failed", "DataInspectionFailed"}


class ModelCallError(Exception):
    def __init__(self, message: str, *, rejected: bool = False, transient: bool = False):
        super().__init__(message)
        self.rejected = rejected
        # 限流、超时、服务端出错，过一会儿可能就好了
        self.transient = transient


@dataclass(frozen=True)
class Completion:
    text: str
    # 到了长度上限被截断，内容不完整
    truncated: bool


@dataclass(frozen=True)
class RerankHit:
    index: int
    # 没有分数说明没经过精排（降级到 noop，或者供应商漏了这一条）
    score: float | None


@dataclass(frozen=True)
class _Target:
    candidate: Candidate
    provider: Provider | None
    timeout: float


class ModelRouter:
    def __init__(self, settings: AiSettings, http: httpx.AsyncClient, tracing: Tracing = DISABLED):
        self._settings = settings
        self._tracing = tracing
        self._http = http
        self._health = HealthBoard(settings.selection)
        self._chat_candidates = {c.id: c for c in settings.chat.candidates}

    # ---------------------------------------------------------------- 对话
    async def chat(
        self,
        messages: list[dict[str, str]],
        tier: str = STANDARD,
        *,
        purpose: str,
        temperature: float | None = None,
        top_p: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> str:
        options = {"temperature": temperature, "top_p": top_p, "max_tokens": max_tokens}

        async def call(target: _Target) -> str:
            body = {key: value for key, value in options.items() if value is not None}
            if response_format and target.candidate.supports_json_schema:
                body["response_format"] = response_format
            return (await self._complete(target, messages, purpose, body)).text

        return await self._first_success("对话", self._chat_targets(tier), call)

    async def complete(self, messages: list[dict[str, str]], *, purpose: str, model_id: str | None = None) -> Completion:
        """入库加工用，一篇文档可能要调几百次。不走熔断，遇到抖动就等一等再试。model_id 为空时用 standard 档。"""
        targets = [self._chat_target(model_id)] if model_id else self._chat_targets(STANDARD)
        last = ModelCallError("没有可用的对话模型")
        for wait in (*_RETRY_SECONDS, None):
            for target in targets:
                try:
                    async with asyncio.timeout(target.timeout):
                        return await self._complete(target, messages, purpose, {})
                except TimeoutError:
                    last = ModelCallError(f"超过 {target.timeout:.0f} 秒没有返回", transient=True)
                except ModelCallError as e:
                    last = e
            if wait is None or not last.transient:
                break
            log.warning("对话调用失败, %s 秒后重试, 用途: %s, 原因: %s", wait, purpose, last)
            await asyncio.sleep(wait)
        raise last

    def has_chat_model(self, model_id: str) -> bool:
        candidate = self._chat_candidates.get(model_id)
        return bool(candidate and candidate.enabled and candidate.provider in self._settings.providers)

    def _chat_target(self, model_id: str) -> _Target:
        if not self.has_chat_model(model_id):
            raise ModelCallError(f"对话模型没有配置或已停用: {model_id}")
        return self._target(self._chat_candidates[model_id], self._settings.chat.tiers[STANDARD].timeout_ms / 1000)

    async def _complete(self, target: _Target, messages: list[dict[str, str]], purpose: str, options: dict[str, Any]) -> Completion:
        if target.provider is None:
            raise ModelCallError(f"供应商没有配置: {target.candidate.provider}")
        body: dict[str, Any] = {"model": target.candidate.model, "messages": messages} | options
        _disable_thinking(body, target.candidate.provider)
        data = await self._post(target, "chat", body, purpose)
        try:
            choice = data["choices"][0]
            return Completion(choice["message"]["content"] or "", choice.get("finish_reason") == "length")
        except (KeyError, IndexError, TypeError):
            raise ModelCallError("响应缺少 choices") from None

    def _chat_targets(self, tier: str) -> list[_Target]:
        config = self._settings.chat.tiers.get(tier)
        if config is None:
            raise ModelCallError(f"对话档位没有配置: {tier}")
        targets = []
        for model_id in config.candidates:
            candidate = self._chat_candidates[model_id]
            if candidate.enabled:
                targets.append(self._target(candidate, config.timeout_ms / 1000))
        return targets

    # ---------------------------------------------------------------- 向量
    async def embed(self, text: str, model_id: str) -> list[float]:
        """用指定的模型算向量。不同模型的向量不能混着比，所以失败了也不换别的模型。"""
        async def call(target: _Target) -> list[float]:
            body = {
                "model": target.candidate.model,
                "input": [text],
                "dimensions": target.candidate.dimension,
                "encoding_format": "float",
            }
            data = await self._post(target, "embedding", body, "embedding")
            try:
                return data["data"][0]["embedding"]
            except (KeyError, IndexError, TypeError):
                raise ModelCallError("响应缺少向量") from None

        return await self._first_success("向量", [self._embedding_target(model_id)], call)

    async def embed_many(self, texts: Sequence[str], model_id: str) -> list[list[float]]:
        """入库用，一篇文档可能有几百段。不走熔断，遇到抖动就等一等再试，免得整篇重来。"""
        target = self._embedding_target(model_id)
        if target.provider is None:
            raise ModelCallError(f"供应商没有配置: {target.candidate.provider}")
        size = _EMBEDDING_BATCH.get(target.candidate.provider, _DEFAULT_EMBEDDING_BATCH)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), size):
            vectors += await self._embed_batch(target, texts[start:start + size])
        return vectors

    async def _embed_batch(self, target: _Target, texts: Sequence[str]) -> list[list[float]]:
        body = {
            "model": target.candidate.model,
            "input": list(texts),
            "dimensions": target.candidate.dimension,
            "encoding_format": "float",
        }
        for wait in (*_RETRY_SECONDS, None):
            try:
                data = await self._post(target, "embedding", body, "embedding")
                break
            except ModelCallError as e:
                if wait is None or not e.transient:
                    raise
                log.warning("批量向量失败, %s 秒后重试, 模型: %s, 原因: %s", wait, target.candidate.id, e)
                await asyncio.sleep(wait)
        items = data.get("data") or []
        if len(items) != len(texts) or not all(item.get("embedding") for item in items):
            raise ModelCallError(f"向量条数不对: 要 {len(texts)} 条，返回 {len(items)} 条")
        return [item["embedding"] for item in sorted(items, key=lambda item: item.get("index", 0))]

    def _embedding_target(self, model_id: str) -> _Target:
        group = self._settings.embedding
        candidates = {c.id: c for c in group.candidates}
        if model_id not in candidates:
            # 多半是配置里改了名字，内容还是默认模型算的
            log.warning("向量模型没有登记: %s, 改用默认的 %s", model_id, group.default_model)
            model_id = group.default_model
        candidate = candidates.get(model_id)
        if candidate is None or not candidate.enabled:
            raise ModelCallError(f"向量模型没有配置或已停用: {model_id}")
        return self._target(candidate, _DEFAULT_TIMEOUT)

    # ---------------------------------------------------------------- 精排
    async def rerank(self, query: str, documents: Sequence[str], top_n: int) -> list[RerankHit]:
        """按相关度从高到低返回，最多 top_n 条。供应商漏掉的候选排在最后、不带分数。"""
        limit = min(top_n, len(documents))

        async def call(target: _Target) -> list[RerankHit]:
            if target.candidate.provider == _NOOP:
                return [RerankHit(i, None) for i in range(limit)]
            body = {
                "model": target.candidate.model,
                "input": {"query": query, "documents": list(documents)},
                "parameters": {"top_n": limit, "return_documents": True},
            }
            data = await self._post(target, "rerank", body, "rerank")
            results = (data.get("output") or {}).get("results")
            if not results:
                raise ModelCallError("精排结果为空")
            hits: dict[int, RerankHit] = {}
            for item in results:
                index = item.get("index")
                if isinstance(index, int) and 0 <= index < len(documents) and len(hits) < limit:
                    hits.setdefault(index, RerankHit(index, item.get("relevance_score")))
            for index in range(len(documents)):
                if len(hits) >= limit:
                    break
                hits.setdefault(index, RerankHit(index, None))
            return list(hits.values())

        return await self._first_success("精排", self._ranked_targets(self._settings.rerank), call)

    # ---------------------------------------------------------------- 图片识别
    async def describe_image(self, image_url: str, prompt: str, max_tokens: int | None = None) -> str:
        """image_url 可以是 data: 开头的内嵌图片。"""
        async def call(target: _Target) -> str:
            content = [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": image_url}}]
            body: dict[str, Any] = {"model": target.candidate.model, "messages": [{"role": "user", "content": content}]}
            if max_tokens and max_tokens > 0:
                body["max_tokens"] = max_tokens
            data = await self._post(target, "chat", body, "describe_image")
            try:
                return data["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError):
                raise ModelCallError("响应缺少 choices") from None

        group = self._settings.vlm
        return await self._first_success("图片识别", self._ranked_targets(group) if group else [], call)

    # ---------------------------------------------------------------- 路由
    def _ranked_targets(self, group: ModelGroup) -> list[_Target]:
        ordered = sorted(
            (c for c in group.candidates if c.enabled),
            key=lambda c: (c.id != group.default_model, c.priority, c.id),
        )
        return [self._target(candidate, _DEFAULT_TIMEOUT) for candidate in ordered]

    def _target(self, candidate: Candidate, timeout: float) -> _Target:
        return _Target(candidate, self._settings.providers.get(candidate.provider), timeout)

    async def _first_success[T](
        self, what: str, targets: list[_Target], call: Callable[[_Target], Awaitable[T]]
    ) -> T:
        last: Exception | None = None
        for target in targets:
            model_id = target.candidate.id
            if target.provider is None and target.candidate.provider != _NOOP:
                log.warning("供应商没有配置: %s, 模型: %s", target.candidate.provider, model_id)
                continue
            if not self._health.try_enter(model_id):
                continue
            try:
                async with asyncio.timeout(target.timeout):
                    result = await call(target)
            except Exception as e:  # noqa: BLE001  任何失败都换下一个候选
                last = e
                if isinstance(e, ModelCallError) and e.rejected:
                    self._health.leave(model_id)
                    log.warning("%s请求的内容被供应商拒绝, 换下一个候选, 模型: %s", what, model_id)
                else:
                    self._health.fail(model_id)
                    log.warning("%s模型调用失败, 换下一个候选, 模型: %s, 原因: %s", what, model_id, e or type(e).__name__)
            except BaseException:
                # 用户停止了，不能算模型的错
                self._health.leave(model_id)
                raise
            else:
                self._health.succeed(model_id)
                return result
        raise ModelCallError(f"没有可用的{what}模型: {last or '全部熔断或未配置'}")

    async def _post(self, target: _Target, kind: str, body: dict[str, Any], purpose: str) -> dict[str, Any]:
        with self._tracing.generation(purpose, target.candidate.provider, target.candidate.model) as span:
            data = await self._send(target, kind, body)
            record_usage(span, data.get("usage"))
            return data

    async def _send(self, target: _Target, kind: str, body: dict[str, Any]) -> dict[str, Any]:
        provider = target.provider
        assert provider is not None
        headers = {"Authorization": f"Bearer {provider.api_key}"} if provider.api_key else {}
        try:
            response = await self._http.post(provider.endpoint(kind), json=body, headers=headers, timeout=target.timeout)
        except httpx.HTTPError as e:
            raise ModelCallError(f"网络错误 {type(e).__name__}", transient=True) from e
        if response.status_code != 200:
            code = _error_code(response)
            raise ModelCallError(f"HTTP {response.status_code} code={code}", rejected=code in _REJECTED_CODES,
                                 transient=response.status_code == 429 or response.status_code >= 500)
        try:
            return response.json()
        except ValueError:
            raise ModelCallError("响应不是 JSON") from None


def _disable_thinking(body: dict[str, Any], provider: str) -> None:
    """辅助调用都不要思考，但各家的开关不一样，发错了会报参数错误。"""
    if provider in ("bailian", "siliconflow"):
        body["enable_thinking"] = False
    elif provider in ("deepseek", "hunyuan"):
        body["thinking"] = {"type": "disabled"}
    elif provider == "kimi":
        # 关不掉，只能降到最低；采样参数是固定的，传了会报错
        body.pop("temperature", None)
        body.pop("top_p", None)
        body["reasoning_effort"] = "low"


def _error_code(response: httpx.Response) -> str | None:
    """只取错误码。响应正文可能带着用户的原话，不进日志。"""
    try:
        data = response.json()
        error = data["error"] if isinstance(data.get("error"), dict) else data
        return error.get("code")
    except (ValueError, AttributeError):
        return None
