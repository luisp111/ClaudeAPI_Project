from types import SimpleNamespace

import pytest

from chatbot import Chatbot, ClaudeBackend, MockBackend


def test_bot_remembers_earlier_messages():
    bot = Chatbot(MockBackend())
    bot.send("Hi, my name is Luis")
    assert bot.send("What's my name?") == "Your name is Luis."


def test_history_alternates_user_and_assistant():
    bot = Chatbot(MockBackend())
    bot.send("hello")
    bot.send("again")
    assert [m["role"] for m in bot.messages] == ["user", "assistant", "user", "assistant"]
    assert bot.turns == 2


def test_reset_clears_memory():
    bot = Chatbot(MockBackend())
    bot.send("my name is Ana")
    bot.reset()
    assert bot.send("what is my name") == "You haven't told me your name yet."


def test_empty_message_rejected():
    with pytest.raises(ValueError):
        Chatbot(MockBackend()).send("   ")


def test_history_is_trimmed_to_max_turns():
    bot = Chatbot(MockBackend(), max_turns=3)
    for i in range(10):
        bot.send(f"message {i}")
    assert bot.turns == 3
    assert bot.messages[0]["content"] == "message 7"  # oldest kept message


def test_failed_request_does_not_corrupt_history():
    class Broken:
        def reply(self, system, messages, on_text=None):
            raise RuntimeError("network down")

    bot = Chatbot(Broken())
    with pytest.raises(RuntimeError):
        bot.send("hello")
    assert bot.messages == []


def test_streaming_callback_receives_text():
    chunks = []
    Chatbot(MockBackend()).send("hello", on_text=chunks.append)
    assert "hello" in "".join(chunks)


# --- ClaudeBackend with a fake client (no network) ---------------------------------

class FakeStream:
    def __init__(self, final):
        self.final = final
        self.text_stream = [b.text for b in final.content if b.type == "text"]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.final


def fake_client(final, calls):
    def stream(**kwargs):
        calls.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot what was sent
        return FakeStream(final)

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))


def test_claude_backend_sends_full_history_and_system_prompt():
    final = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="Hi there")])
    calls = []
    bot = Chatbot(ClaudeBackend(client=fake_client(final, calls)), system="be nice")

    assert bot.send("first") == "Hi there"
    bot.send("second")

    sent = calls[-1]
    assert sent["model"] == "claude-opus-5-5"
    assert sent["system"] == "be nice"
    assert [m["role"] for m in sent["messages"]] == ["user", "assistant", "user"]


def test_claude_backend_handles_refusal():
    final = SimpleNamespace(stop_reason="refusal", content=[])
    reply = Chatbot(ClaudeBackend(client=fake_client(final, []))).send("something")
    assert "can't help" in reply
