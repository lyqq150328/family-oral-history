"""OpenAI 兼容 Chat Completions 客户端（纯标准库 urllib，不引入额外依赖）。

调用 POST {base_url}/chat/completions：
  - 请求头 Authorization: Bearer <api_key>（api_key 为空时不带）
  - 请求体 {"model", "messages": [{"role", "content"}], "stream": false, ...}
  - 读取 choices[0].message.content 作为模型输出
  任何 HTTP 错误、网络错误、超时、非 JSON / 空内容都抛 LlmError(code, message)，
  由调用方打印后端日志并把原始错误信息反馈给页面。
"""

from __future__ import annotations

import json
import logging
import socket
import time
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger("family_history.llm")

DEFAULT_TIMEOUT = 180.0
MAX_ERROR_CHARS = 800


class LlmError(Exception):
    """大语言模型调用失败：code 为机器可读错误码，message 为服务端原始描述。"""

    def __init__(self, code: str, message: str, http_status: int | None = None):
        super().__init__(message)
        self.code = str(code)
        self.message = str(message)
        self.http_status = http_status


def resolve_endpoint(base_url: str) -> str:
    """把配置的 base_url 归一化为实际请求地址。

    - 已是完整地址（以 /chat/completions 结尾）→ 原样使用
    - 直接指向 OpenAI 兼容入口（以 /openai 结尾，如 https://text.pollinations.ai/openai）→ 原样使用
    - 其余（如 https://api.openai.com/v1）→ 追加 /chat/completions
    """
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise LlmError("LLM_NOT_CONFIGURED", "未配置大语言模型 base_url")
    if base.endswith("/chat/completions") or base.endswith("/openai"):
        return base
    return f"{base}/chat/completions"


def _extract_error_message(body: str, fallback: str) -> str:
    """从服务端错误响应里尽量取出原始 message（兼容 OpenAI 风格与纯文本）。"""
    text = (body or "").strip()
    if not text:
        return fallback
    try:
        data = json.loads(text)
    except ValueError:
        return text[:MAX_ERROR_CHARS]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            message = err.get("message")
            if message:
                return str(message)[:MAX_ERROR_CHARS]
        if isinstance(err, str) and err.strip():
            return err.strip()[:MAX_ERROR_CHARS]
        for key in ("message", "detail"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:MAX_ERROR_CHARS]
    return text[:MAX_ERROR_CHARS]


def _extract_content(message: Any) -> str:
    """兼容 content 为字符串或分片列表（[{"type":"text","text":"..."}]）两种形态。"""
    if isinstance(message, str):
        return message
    if isinstance(message, dict):
        content = message.get("content")
    else:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "".join(parts)
    return ""


def chat_completion(
    config: dict[str, Any],
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.3,
    max_tokens: int | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """调用 OpenAI 兼容 Chat Completions 接口，返回 {"content", "model", "usage", ...}。"""
    endpoint = resolve_endpoint(str(config.get("base_url") or ""))
    model = str(config.get("model") or "").strip()
    if not model:
        raise LlmError("LLM_NOT_CONFIGURED", "未配置大语言模型 model")

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "temperature": temperature,
    }
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "family-oral-history-mvp/0.1",
    }
    api_key = str(config.get("api_key") or "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    started = time.perf_counter()
    input_chars = sum(len(str(item.get("content") or "")) for item in messages)
    logger.info(
        "[AI叙事] 请求模型 endpoint=%s model=%s 输入字符=%d 超时=%.0fs",
        endpoint,
        model,
        input_chars,
        timeout,
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        error_body = ""
        try:
            error_body = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 读取错误体失败不影响主错误
            error_body = ""
        message = _extract_error_message(error_body, str(exc.reason or "请求失败"))
        code = f"HTTP_{exc.code}"
        logger.error("[AI叙事] 模型返回错误 code=%s message=%s", code, message)
        raise LlmError(code, message, exc.code) from None
    except (socket.timeout, TimeoutError):
        logger.error("[AI叙事] 模型请求超时（%.0fs）endpoint=%s", timeout, endpoint)
        raise LlmError("TIMEOUT", f"模型接口超时（>{timeout:.0f}s）") from None
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            logger.error("[AI叙事] 模型请求超时（%.0fs）endpoint=%s", timeout, endpoint)
            raise LlmError("TIMEOUT", f"模型接口超时（>{timeout:.0f}s）") from None
        logger.error("[AI叙事] 无法连接模型接口 endpoint=%s reason=%s", endpoint, reason)
        raise LlmError("NETWORK", f"无法连接模型接口 {endpoint}：{reason}") from None
    except OSError as exc:
        logger.error("[AI叙事] 模型请求异常 endpoint=%s error=%s", endpoint, exc)
        raise LlmError("NETWORK", f"模型请求异常：{exc}") from None

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    text_body = raw.decode("utf-8", errors="replace")
    try:
        data = json.loads(text_body)
    except ValueError:
        snippet = text_body.strip()[:MAX_ERROR_CHARS]
        logger.error("[AI叙事] 模型返回非 JSON 内容：%s", snippet)
        raise LlmError("BAD_RESPONSE", f"模型接口未返回 JSON：{snippet}") from None

    if not isinstance(data, dict):
        raise LlmError("BAD_RESPONSE", "模型接口返回结构异常（不是 JSON 对象）")

    if data.get("error"):
        message = _extract_error_message(text_body, "模型接口返回错误")
        logger.error("[AI叙事] 模型返回错误体 message=%s", message)
        raise LlmError("MODEL_ERROR", message)

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LlmError("BAD_RESPONSE", "模型接口响应缺少 choices")

    first = choices[0] if isinstance(choices[0], dict) else {}
    content = _extract_content(first.get("message")).strip()
    if not content:
        finish_reason = first.get("finish_reason")
        logger.error("[AI叙事] 模型返回空内容 finish_reason=%s", finish_reason)
        raise LlmError("EMPTY_CONTENT", f"模型返回空内容（finish_reason={finish_reason}）")

    resolved_model = str(data.get("model") or model)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
    logger.info(
        "[AI叙事] 模型响应成功 model=%s 耗时=%.2fs 输出字符=%d usage=%s",
        resolved_model,
        elapsed_ms / 1000.0,
        len(content),
        json.dumps(usage, ensure_ascii=False) if usage else "-",
    )
    return {
        "content": content,
        "model": resolved_model,
        "usage": usage,
        "elapsed_ms": elapsed_ms,
        "endpoint": endpoint,
        "response_id": data.get("id"),
    }
