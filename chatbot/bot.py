"""Core chatbot logic.

Key idea: the Claude API is *stateless*. It does not remember earlier messages,
so the app keeps the conversation history and sends all of it on every request.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Protocol

MODEL = "claude-opus-5-5"

SYSTEM_PROMPT = """You are "Prep", a friendly study buddy helping someone prepare for an \
AI engineer job interview. Explain concepts simply, use short examples, and when it \
helps, end with one quick practice question for the user. Keep answers concise \
(under ~200 words) unless the user asks for more detail."""

OnText = Callable[[str], None]


class Backend(Protocol):
    """Anything that can turn a conversation into the assistant's next reply."""

    def reply(self, system: str, messages: list[dict], on_text: OnText | None = None) -> tuple[str, object]:
        """Return (reply_text, assistant_content_to_store_in_history)."""
        ...


class ClaudeBackend:
    """Talks to the real Claude API, streaming the answer token by token."""

    def __init__(self, client=None, model: str = MODEL):
        import anthropic

        self.client = client or anthropic.Anthropic()  # reads credentials from the environment
        self.model = model

    def reply(self, system, messages, on_text=None):
        with self.client.beta.messages.stream(
            model=self.model,
            max_tokens=64000,
            system=system,
            messages=messages,
            output_config={"effort": "low"},  # chat doesn't need deep reasoning: faster + cheaper
            # If a safety classifier declines, the API retries on a suitable fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            for text in stream.text_stream:
                if on_text:
                    on_text(text)
            final = stream.get_final_message()

        if final.stop_reason == "refusal":
            text = "Sorry, I can't help with that one. Let's try a different question."
            return text, text
        text = "".join(b.text for b in final.content if b.type == "text")
        # Store the full content blocks (not just text) so any thinking blocks are passed back unchanged.
        return text, final.content


class MockBackend:
    """Offline stand-in for Claude: lets you run the app and tests with no API key."""

    def reply(self, system, messages, on_text=None):
        user_texts = [m["content"] for m in messages if m["role"] == "user" and isinstance(m["content"], str)]
        last = user_texts[-1]

        name = None
        for t in user_texts:
            match = re.search(r"my name is (\w+)", t, re.IGNORECASE)
            if match:
                name = match.group(1).capitalize()

        if re.search(r"what('s| is) my name", last, re.IGNORECASE):
            text = f"Your name is {name}." if name else "You haven't told me your name yet."
        elif name and re.search(r"my name is", last, re.IGNORECASE):
            text = f"Nice to meet you, {name}! (mock mode: add an API key for real answers)"
        else:
            text = f"[mock reply #{len(user_texts)}] You said: {last!r}. Add an API key to get real answers from Claude."

        if on_text:
            on_text(text)
        return text, text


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

    def __init__(self, backend: Backend, system: str = SYSTEM_PROMPT, max_turns: int = 50):
        self.backend = backend
        self.system = system
        self.max_turns = max_turns  # simple guard so history (and cost) can't grow forever
        self.messages: list[dict] = []

    def send(self, user_message: str, on_text: OnText | None = None) -> str:
        user_message = user_message.strip()
        if not user_message:
            raise ValueError("Message is empty.")

        self.messages.append({"role": "user", "content": user_message})
        try:
            text, content = self.backend.reply(self.system, self.messages, on_text)
        except Exception:
            self.messages.pop()  # keep history valid if the request failed
            raise
        self.messages.append({"role": "assistant", "content": content})

        # Trim the oldest exchange (user + assistant) once over the limit.
        while len(self.messages) > self.max_turns * 2:
            del self.messages[:2]
        return text

    def reset(self) -> None:
        self.messages.clear()

    @property
    def turns(self) -> int:
        return len(self.messages) // 2
