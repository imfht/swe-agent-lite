import json
import logging
import time
from openai import OpenAI, APIConnectionError, APITimeoutError, InternalServerError

logger = logging.getLogger(__name__)


class LLMClient:
    def __init__(self, base_url: str, model: str, max_tokens: int, temperature: float):
        self.client = OpenAI(base_url=base_url, api_key="unused", timeout=120.0)
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        kwargs = dict(
            model=self.model,
            messages=messages,
            max_tokens=self.max_tokens,
            temperature=self.temperature,
        )
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        # Retry on transient connection errors
        last_error = None
        for attempt in range(5):
            try:
                response = self.client.chat.completions.create(**kwargs)
                break
            except (APIConnectionError, APITimeoutError, InternalServerError) as e:
                last_error = e
                wait = min(2 ** attempt, 30)
                logger.warning(f"LLM request failed (attempt {attempt + 1}/5): {e}. Retrying in {wait}s...")
                time.sleep(wait)
        else:
            raise last_error
        choice = response.choices[0]
        msg = choice.message

        # Extract reasoning_content (Qwen3.5 thinking tokens via llama.cpp)
        reasoning_content = getattr(msg, "reasoning_content", None)
        if reasoning_content is None and hasattr(msg, "model_extra") and msg.model_extra:
            reasoning_content = msg.model_extra.get("reasoning_content")

        # Parse tool calls
        tool_calls = None
        if msg.tool_calls:
            tool_calls = []
            for tc in msg.tool_calls:
                try:
                    arguments = json.loads(tc.function.arguments)
                except (json.JSONDecodeError, TypeError):
                    arguments = {"raw": tc.function.arguments}
                tool_calls.append({
                    "id": tc.id,
                    "name": tc.function.name,
                    "arguments": arguments,
                })

        usage = None
        if response.usage:
            usage = {
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
            }

        return {
            "content": msg.content,
            "reasoning_content": reasoning_content,
            "tool_calls": tool_calls,
            "finish_reason": choice.finish_reason,
            "usage": usage,
        }


def build_assistant_message(response: dict) -> dict:
    msg = {"role": "assistant", "content": response["content"] or ""}
    if response["reasoning_content"]:
        msg["reasoning_content"] = response["reasoning_content"]
    if response["tool_calls"]:
        msg["tool_calls"] = [
            {
                "id": tc["id"],
                "type": "function",
                "function": {
                    "name": tc["name"],
                    "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                },
            }
            for tc in response["tool_calls"]
        ]
    return msg
