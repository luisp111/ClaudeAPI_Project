"""Core chatbot logic.

Key idea: the Claude API is *stateless*. It does not remember earlier messages,
so the app keeps the conversation history and sends all of it on every request.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Protocol

from .tools import QuizToolbox

MODEL = "claude-opus-5-5"
MAX_TOOL_ROUNDS = 5  # safety cap: stop if the model keeps calling tools

SYSTEM_PROMPT = """You are "Prep", a friendly study buddy helping someone prepare for an \
AI engineer job interview. Explain concepts simply, use short examples, and when it \
helps, end with one quick practice question for the user. Keep answers concise \
(under ~200 words) unless the user asks for more detail.

Quizzes: when the user asks to be quizzed, call get_quiz_questions, then ask the \
questions one at a time and wait for each answer. Grade each answer fairly against the \
reference answer (partial credit is fine to mention; count it correct if the key idea is \
there) and briefly explain what was missing. When all questions are answered, give the \
score and call record_quiz_score. If the topic isn't in the question bank, mention the \
available topics and offer to write a few questions of your own instead."""

OnText = Callable[[str], None]


class Backend(Protocol):
    """Anything that can turn a conversation into the assistant's next reply."""

    def reply(
        self, system: str, messages: list[dict], on_text: OnText | None = None, toolbox: QuizToolbox | None = None
    ) -> tuple[str, list[dict]]:
        """Return (reply_text, new_messages_to_append_to_history).

        new_messages can be more than one message when tools are used:
        assistant(tool_use) -> user(tool_result) -> ... -> assistant(final text).
        """
        ...


class ClaudeBackend:
    """Talks to the real Claude API, streaming the answer and running any tools it asks for."""

    def __init__(self, client=None, model: str = MODEL):
        import anthropic

        self.client = client or anthropic.Anthropic()  # reads credentials from the environment
        self.model = model
        self.usage_log: list[dict] = []  # one entry per API call: which model served it and tokens used

    def _call(self, system, messages, on_text, toolbox):
        params = dict(
            model=self.model,
            max_tokens=64000,
            system=system,
            messages=messages,
            output_config={"effort": "low"},  # chat doesn't need deep reasoning: faster + cheaper
            # If a safety classifier declines, the API retries on a suitable fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if toolbox:
            params["tools"] = toolbox.schemas
        with self.client.beta.messages.stream(**params) as stream:
            for text in stream.text_stream:
                if on_text:
                    on_text(text)
            final = stream.get_final_message()
        self._log_usage(final)
        return final

    def _log_usage(self, final) -> None:
        usage = getattr(final, "usage", None)
        self.usage_log.append({
            "model": getattr(final, "model", self.model),
            "input_tokens": getattr(usage, "input_tokens", 0) or 0,
            "output_tokens": getattr(usage, "output_tokens", 0) or 0,
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
            "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
        })

    def reply(self, system, messages, on_text=None, toolbox=None):
        convo = list(messages)  # working copy: the request sent each round
        new: list[dict] = []  # what gets added to the real history
        texts: list[str] = []
        json_retries = 0

        def add(msg):
            convo.append(msg)
            new.append(msg)

        for _ in range(MAX_TOOL_ROUNDS + 1):
            try:
                final = self._call(system, convo, on_text, toolbox)
            except ValueError:
                # The SDK couldn't parse a tool's input JSON at all; re-ask (bounded).
                # API errors are not ValueError, so they still propagate.
                json_retries += 1
                if json_retries > 2:
                    raise
                continue

            if final.stop_reason == "refusal":
                text = "Sorry, I can't help with that one. Let's try a different question."
                add({"role": "assistant", "content": text})
                return "".join(texts) + text, new

            texts += [b.text for b in final.content if b.type == "text"]
            # Store the full content blocks (not just text): tool_use and thinking blocks must be passed back unchanged.
            add({"role": "assistant", "content": final.content})

            tool_uses = [b for b in final.content if b.type == "tool_use"]
            if not tool_uses:
                return "".join(texts), new  # normal end: Claude answered in text
            if final.stop_reason == "max_tokens":
                raise RuntimeError("Reply was cut off in the middle of a tool call.")

            # Run every requested tool and send ALL results back in ONE user message.
            results = []
            for block in tool_uses:
                output, is_error = toolbox.run(block.name, block.input) if toolbox else ('{"error": "no tools"}', True)
                result = {"type": "tool_result", "tool_use_id": block.id, "content": output}
                if is_error:
                    result["is_error"] = True
                results.append(result)
            add({"role": "user", "content": results})

        text = "\n(Stopped: too many tool calls in one reply.)"
        if on_text:
            on_text(text)
        add({"role": "assistant", "content": text})
        return "".join(texts) + text, new


class MockBackend:
    """Offline stand-in for Claude: lets you run the app and tests with no API key."""

    def reply(self, system, messages, on_text=None, toolbox=None):
        user_texts = [m["content"] for m in messages if is_user_turn(m)]
        last = user_texts[-1]

        name = None
        for t in user_texts:
            match = re.search(r"my name is (\w+)", t, re.IGNORECASE)
            if match:
                name = match.group(1).capitalize()

        quiz = re.search(r"quiz me(?: on)? (.+)", last, re.IGNORECASE)
        if quiz and toolbox:
            # Mimic what Claude would do: call the tool, then ask the first question.
            import json

            output, is_error = toolbox.run("get_quiz_questions", {"topic": quiz.group(1).strip(" ?.!"), "count": 3})
            data = json.loads(output)
            if is_error:
                text = f"[mock] {data['error']}"
            else:
                text = f"[mock] Quiz on {data['topic']}! Question 1: {data['questions'][0]['question']}"
        elif re.search(r"what('s| is) my name", last, re.IGNORECASE):
            text = f"Your name is {name}." if name else "You haven't told me your name yet."
        elif name and re.search(r"my name is", last, re.IGNORECASE):
            text = f"Nice to meet you, {name}! (mock mode: add an API key for real answers)"
        else:
            text = f"[mock reply #{len(user_texts)}] You said: {last!r}. Add an API key to get real answers from Claude."

        if on_text:
            on_text(text)
        return text, [{"role": "assistant", "content": text}]


def is_user_turn(message: dict) -> bool:
    """A message the person typed (not a tool_result message, which also has role 'user')."""
    return message["role"] == "user" and isinstance(message["content"], str)


def has_credentials() -> bool:
    """True if the SDK will find credentials (API key, auth token, or an `ant auth login` profile)."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    return (Path.home() / ".config" / "anthropic").exists()


def make_backend(force_mock: bool = False) -> Backend:
    if force_mock or os.environ.get("CHATBOT_MOCK") == "1" or not has_credentials():
        return MockBackend()
    return ClaudeBackend()


class Chatbot:
    """Holds the conversation history and asks a backend for each reply."""

    def __init__(self, backend: Backend, system: str = SYSTEM_PROMPT, max_turns: int = 50, toolbox: QuizToolbox | None = None):
        self.backend = backend
        self.system = system
        self.max_turns = max_turns  # simple guard so history (and cost) can't grow forever
        self.toolbox = toolbox or QuizToolbox()
        self.messages: list[dict] = []

    def send(self, user_message: str, on_text: OnText | None = None) -> str:
        user_message = user_message.strip()
        if not user_message:
            raise ValueError("Message is empty.")

        request = self.messages + [{"role": "user", "content": user_message}]
        text, new_messages = self.backend.reply(self.system, request, on_text, self.toolbox)
        # Only commit to history once the whole reply succeeded, so a failure can't leave it half-written.
        self.messages = request + new_messages
        self._trim()
        return text

    def _trim(self) -> None:
        """Drop the oldest turns. Always cut at a typed user message, so a tool_result is never orphaned."""
        while self.turns > self.max_turns:
            next_turn = next(i for i in range(1, len(self.messages)) if is_user_turn(self.messages[i]))
            del self.messages[:next_turn]

    def reset(self) -> None:
        self.messages.clear()

    @property
    def turns(self) -> int:
        return sum(1 for m in self.messages if is_user_turn(m))
