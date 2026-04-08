import json
import logging
import time

from openai import BadRequestError

from llm import LLMClient, build_assistant_message
from tools import ALL_TOOLS, dispatch_tool


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        system_prompt: str,
        cwd: str,
        max_steps: int = 40,
        context_token_limit: int = 28000,
        logger: logging.Logger | None = None,
    ):
        self.llm = llm
        self.cwd = cwd
        self.max_steps = max_steps
        self.context_token_limit = context_token_limit
        self.logger = logger or logging.getLogger(__name__)
        self.messages: list[dict] = [{"role": "system", "content": system_prompt}]
        self.step = 0
        self._last_tool_calls: list[str] = []
        self._last_prompt_tokens: int = 0  # real token count from LLM

    def _call_llm_with_retry(self, max_retries: int = 3) -> dict:
        for attempt in range(max_retries):
            try:
                return self.llm.chat(self.messages, ALL_TOOLS)
            except BadRequestError as e:
                if "exceed" in str(e).lower() and "context" in str(e).lower():
                    self.logger.warning(f"Context overflow (attempt {attempt + 1}), trimming...")
                    self._force_trim()
                    if attempt < max_retries - 1:
                        time.sleep(2)
                        continue
                raise
        raise RuntimeError("Failed after max retries")

    def run(self) -> str:
        self.messages.append({
            "role": "user",
            "content": (
                "Please fix the bug described above. "
                "Start by understanding the problem and locating the relevant code."
            ),
        })

        while self.step < self.max_steps:
            self.step += 1
            self.logger.info(f"{'=' * 20} Step {self.step}/{self.max_steps} {'=' * 20}")

            self._trim_messages()

            response = self._call_llm_with_retry()

            # Track real token usage for better trimming decisions
            if response["usage"]:
                self._last_prompt_tokens = response["usage"]["prompt_tokens"]
                self.logger.debug(
                    f"Tokens: prompt={response['usage']['prompt_tokens']}, "
                    f"completion={response['usage']['completion_tokens']}"
                )

            # Log thinking
            if response["reasoning_content"]:
                self.logger.debug(f"Thinking: {response['reasoning_content'][:500]}")

            # Log content
            if response["content"]:
                self.logger.info(f"Assistant: {response['content'][:300]}")

            # Build and append assistant message
            assistant_msg = build_assistant_message(response)
            self.messages.append(assistant_msg)

            # No tool calls = agent is done
            if not response["tool_calls"]:
                self.logger.info("Agent finished (no tool calls)")
                return response["content"] or ""

            # Detect stuck loops
            if self._detect_loop(response["tool_calls"]):
                self.logger.warning("Detected repeated tool calls, injecting nudge")
                self.messages.append({
                    "role": "user",
                    "content": (
                        "You seem to be repeating the same action. "
                        "Try a different approach or verify your fix by running tests."
                    ),
                })
                continue

            # Execute tool calls
            for tc in response["tool_calls"]:
                self.logger.info(f"Tool: {tc['name']}({json.dumps(tc['arguments'], ensure_ascii=False)[:200]})")
                result = dispatch_tool(tc["name"], tc["arguments"], self.cwd)
                self.logger.info(f"Result ({len(result)} chars): {result[:200]}")
                self.messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result,
                })

        self.logger.warning("Max steps reached")
        return "MAX_STEPS_REACHED"

    def _detect_loop(self, tool_calls: list[dict]) -> bool:
        sig = json.dumps(
            [(tc["name"], tc["arguments"]) for tc in tool_calls],
            sort_keys=True,
        )
        self._last_tool_calls.append(sig)
        if len(self._last_tool_calls) > 3:
            self._last_tool_calls.pop(0)
        return (
            len(self._last_tool_calls) == 3
            and self._last_tool_calls[0] == self._last_tool_calls[1] == self._last_tool_calls[2]
        )

    def _estimate_tokens(self) -> int:
        """Use real token count if available, otherwise estimate from char count."""
        if self._last_prompt_tokens > 0:
            return self._last_prompt_tokens
        return sum(
            len(str(m.get("content", ""))) // 4
            + len(str(m.get("reasoning_content", ""))) // 4
            for m in self.messages
        )

    def _trim_messages(self):
        token_count = self._estimate_tokens()
        if token_count < self.context_token_limit:
            return
        self.logger.warning(f"Token count {token_count} exceeds limit {self.context_token_limit}, compressing...")
        self._compress_old_messages()

    def _force_trim(self):
        """Aggressive trim when context overflow error occurs."""
        for m in self.messages[2:]:
            if "reasoning_content" in m:
                del m["reasoning_content"]
        self._compress_old_messages(keep_recent=8)
        # If still too large, hard trim
        if len(self.messages) > 12:
            self.messages = self.messages[:2] + self.messages[-8:]
            self.logger.warning(f"Hard trimmed to {len(self.messages)} messages")

    def _compress_old_messages(self, keep_recent: int = 16):
        """Compress old tool results to one-line summaries instead of deleting them."""
        if len(self.messages) <= keep_recent + 2:
            return

        compress_end = len(self.messages) - keep_recent
        compressed = 0

        for i in range(2, compress_end):
            msg = self.messages[i]

            # Compress tool result messages
            if msg["role"] == "tool" and len(msg.get("content", "")) > 200:
                content = msg["content"]
                # Create a short summary
                first_line = content.split("\n")[0][:150]
                msg["content"] = f"[compressed] {first_line}"
                compressed += 1

            # Strip reasoning_content from old assistant messages
            if msg["role"] == "assistant" and "reasoning_content" in msg:
                del msg["reasoning_content"]
                compressed += 1

        if compressed > 0:
            self.logger.info(f"Compressed {compressed} old messages (keeping last {keep_recent} intact)")
            self._last_prompt_tokens = 0  # reset so next call gets fresh count
