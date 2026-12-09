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
        def reply(self, system, messages, on_text=None, toolbox=None):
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

def text_block(text):
    return SimpleNamespace(type="text", text=text)


def tool_block(id, name, input):
    return SimpleNamespace(type="tool_use", id=id, name=name, input=input)


def response(*blocks, stop_reason=None):
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(stop_reason=stop_reason, content=list(blocks))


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


def fake_client(responses, calls):
    """A stand-in for anthropic.Anthropic() that replays canned responses in order."""
    queue = list(responses)

    def stream(**kwargs):
        calls.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot what was sent
        return FakeStream(queue.pop(0) if len(queue) > 1 else queue[0])

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))


def test_claude_backend_sends_full_history_and_system_prompt():
    calls = []
    bot = Chatbot(ClaudeBackend(client=fake_client([response(text_block("Hi there"))], calls)), system="be nice")

    assert bot.send("first") == "Hi there"
    bot.send("second")

    sent = calls[-1]
    assert sent["model"] == "claude-opus-5-5"
    assert sent["system"] == "be nice"
    assert [t["name"] for t in sent["tools"]] == ["get_quiz_questions", "record_quiz_score"]
    assert [m["role"] for m in sent["messages"]] == ["user", "assistant", "user"]


def test_claude_backend_handles_refusal():
    reply = Chatbot(ClaudeBackend(client=fake_client([response(stop_reason="refusal")], []))).send("something")
    assert "can't help" in reply


def test_tool_loop_runs_tool_and_sends_result_back():
    calls = []
    client = fake_client(
        [
            response(text_block("Let me grab some questions."), tool_block("t1", "get_quiz_questions", {"topic": "rag", "count": 2})),
            response(text_block("Question 1: What does RAG stand for?")),
        ],
        calls,
    )
    bot = Chatbot(ClaudeBackend(client=client))
    reply = bot.send("quiz me on rag")

    assert "Question 1" in reply
    assert len(calls) == 2  # model called twice: before and after the tool ran

    # Second request must carry the tool result, linked to the tool_use id.
    tool_msg = calls[1]["messages"][-1]
    assert tool_msg["role"] == "user"
    result = tool_msg["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "t1"
    assert '"topic": "rag"' in result["content"] and "is_error" not in result

    assert [m["role"] for m in bot.messages] == ["user", "assistant", "user", "assistant"]
    assert bot.turns == 1  # tool_result messages are not counted as user turns


def test_tool_loop_reports_bad_tool_input_as_error():
    calls = []
    client = fake_client(
        [response(tool_block("t1", "get_quiz_questions", {"topic": 42})), response(text_block("Oops, retrying."))],
        calls,
    )
    Chatbot(ClaudeBackend(client=client)).send("quiz me")
    result = calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True


def test_parallel_tool_calls_return_all_results_in_one_message():
    calls = []
    client = fake_client(
        [
            response(
                tool_block("a", "get_quiz_questions", {"topic": "rag"}),
                tool_block("b", "get_quiz_questions", {"topic": "evaluation"}),
            ),
            response(text_block("done")),
        ],
        calls,
    )
    Chatbot(ClaudeBackend(client=client)).send("quiz me on two things")
    results = calls[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b"]


def test_tool_loop_stops_after_max_rounds():
    calls = []
    looping = response(tool_block("t", "get_quiz_questions", {"topic": "rag"}))
    bot = Chatbot(ClaudeBackend(client=fake_client([looping], calls)))
    reply = bot.send("quiz me forever")

    assert "too many tool calls" in reply
    assert len(calls) == 6  # MAX_TOOL_ROUNDS + 1
    assert bot.messages[-1]["role"] == "assistant"


def test_trimming_never_orphans_tool_results():
    looped = [
        response(tool_block("t1", "get_quiz_questions", {"topic": "rag"})),
        response(text_block("Q1?")),
    ]
    bot = Chatbot(ClaudeBackend(client=fake_client(looped, [])), max_turns=1)
    bot.send("quiz me on rag")
    bot.send("my answer")  # forces the first (tool-using) turn to be trimmed
    assert bot.turns == 1
    assert bot.messages[0] == {"role": "user", "content": "my answer"}


def test_mock_backend_uses_quiz_tool():
    reply = Chatbot(MockBackend()).send("quiz me on RAG")
    assert "Quiz on rag" in reply and "Question 1" in reply
