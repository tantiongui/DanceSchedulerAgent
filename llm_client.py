import json
import re
import time
from typing import Any
from openai import OpenAI
from config import LLM_BASE_URL, LLM_API_KEY, LLM_TIMEOUT, PRIMARY_MODEL
_client = OpenAI(
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY,
    timeout=LLM_TIMEOUT,
    max_retries=0,
)
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
FENCE_RE = re.compile(r"```(?:json)?\s*([\{\[].*?[\}\]])\s*```", re.DOTALL)
def strip_thinking(text: str) -> str:
    return THINK_RE.sub("", text or "").strip()
def extract_json(text: str) -> tuple[Any, str | None]:
    """嘗試將模型輸出解析為 JSON，回傳 (obj, error_msg)。"""
    cleaned = strip_thinking(text)
    try:
        return json.loads(cleaned), None
    except json.JSONDecodeError as e:
        err = f"JSONDecodeError: {e}"
    # Fallback 1: 提取 ```json ... ```
    m = FENCE_RE.search(cleaned)
    if m:
        try:
            return json.loads(m.group(1)), None
        except json.JSONDecodeError as e2:
            err += f" | fence error: {e2}"
    # Fallback 2: 提取第一個 { ... } 或 [ ... ]
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        try:
            return json.loads(cleaned[first_brace : last_brace + 1]), None
        except json.JSONDecodeError as e3:
            err += f" | brace slice error: {e3}"
    return None, err
def call_llm(
    messages: list[dict[str, str]],
    model: str = PRIMARY_MODEL,
    max_tokens: int = 1500,
    temperature: float = 0.0,
    enable_thinking: bool = False,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if model.startswith("qwen3") and not enable_thinking:
        kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
    t0 = time.perf_counter()
    try:
        resp = _client.chat.completions.create(**kwargs)
        elapsed = time.perf_counter() - t0
        raw = resp.choices[0].message.content or ""
        return {
            "api_ok": True,
            "api_error": None,
            "model": model,
            "raw_response": raw,
            "clean_text": strip_thinking(raw),
            "elapsed_seconds": round(elapsed, 3),
            "finish_reason": resp.choices[0].finish_reason,
            "usage": resp.usage.model_dump() if resp.usage else None,
        }
    except Exception as exc:
        return {
            "api_ok": False,
            "api_error": f"{type(exc).__name__}: {exc}",
            "model": model,
            "raw_response": None,
            "clean_text": None,
            "elapsed_seconds": None,
            "finish_reason": None,
            "usage": None,
        }
if __name__ == "__main__":
    res = call_llm(
        messages=[
            {"role": "system", "content": "Output ONLY valid JSON."},
            {"role": "user", "content": 'Return {"status": "ready", "count": 54}'},
        ]
    )
    print("API OK:", res["api_ok"], "| Elapsed:", res["elapsed_seconds"], "s")
    print("Raw:", repr(res["raw_response"]))
    obj, err = extract_json(res["raw_response"])
    print("Parsed JSON:", obj, "| Error:", err)
