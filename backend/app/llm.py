"""OpenAI 兼容协议的 LLM 客户端（DeepSeek / OpenAI 等）。"""
import httpx

from .config import load_settings


class LLMError(Exception):
    pass


def _endpoint(base_url: str) -> str:
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise LLMError("未配置 LLM 接口地址（设置 → 模型配置）")
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def _headers(api_key: str) -> dict:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


async def chat_completion(messages: list[dict], tools: list[dict] | None = None) -> dict:
    settings = load_settings()
    llm = settings.get("llm") or {}
    api_key = (llm.get("api_key") or "").strip()
    model = (llm.get("model") or "").strip()
    if not api_key:
        raise LLMError("尚未配置 LLM API Key，请先在「设置 → 模型配置」中填写")
    if not model:
        raise LLMError("尚未配置模型名称，请先在「设置 → 模型配置」中填写")

    payload: dict = {
        "model": model,
        "messages": messages,
        "temperature": float(llm.get("temperature", 0.3)),
        "max_tokens": int(llm.get("max_tokens", 1500)),
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=15.0)) as client:
            resp = await client.post(_endpoint(llm.get("base_url", "")), headers=_headers(api_key), json=payload)
    except httpx.TimeoutException:
        raise LLMError("调用模型超时，请稍后重试")
    except httpx.HTTPError as exc:
        raise LLMError(f"无法连接模型服务：{exc}")

    if resp.status_code >= 400:
        snippet = resp.text[:400]
        if resp.status_code == 401:
            raise LLMError("模型服务鉴权失败（401），请检查 API Key 是否正确")
        if resp.status_code == 402:
            raise LLMError("模型账户余额不足（402）")
        if resp.status_code == 429:
            raise LLMError("模型请求过于频繁（429），请稍后重试")
        raise LLMError(f"模型服务返回错误（{resp.status_code}）：{snippet}")
    try:
        data = resp.json()
    except Exception:
        raise LLMError(f"模型返回无法解析：{resp.text[:200]}")
    choices = data.get("choices") or []
    if not choices:
        err = data.get("error") or {}
        raise LLMError(f"模型未返回结果：{err.get('message') or str(data)[:200]}")
    return {"message": choices[0].get("message") or {}, "usage": data.get("usage") or {}, "model": data.get("model") or model}


async def test_connection() -> dict:
    result = await chat_completion(
        [{"role": "user", "content": "请只回复：连接成功"}],
    )
    text = (result["message"].get("content") or "").strip()
    return {"ok": True, "reply": text[:100], "model": result.get("model") or ""}
