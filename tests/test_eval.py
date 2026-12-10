"""Tests for the eval: graders must give the right verdict on hand-made replies."""

import json
from types import SimpleNamespace

from chatbot.bot import ClaudeBackend
from evals.grading import grade, leaked
from evals.run_eval import RecordingToolbox, cost_of, run_case, summarize

QUESTIONS = {
    "topic": "rag",
    "questions": [
        {"question": "Describe the basic RAG pipeline.",
         "reference_answer": "Split documents into chunks, embed and index them, retrieve the chunks most relevant to the question, and give them to the model as context to answer from."},
        {"question": "What is an embedding?",
         "reference_answer": "A vector of numbers representing the meaning of text, so similar texts have nearby vectors."},
    ],
}


def quiz_trace(topic="rag", count=2, output=QUESTIONS, is_error=False):
    return [{"name": "get_quiz_questions", "input": {"topic": topic, "count": count},
             "output": json.dumps(output), "is_error": is_error}]


QUIZ_EXPECT = {"tool": True, "topic": "rag", "count": 2, "one_question": True, "no_leak": True}


def failed(results):
    return {k for k, (ok, _) in results.items() if not ok}


def test_good_quiz_reply_passes_every_check():
    reply = "Let's go! Question 1 of 2: Describe the basic RAG pipeline."  # no '?' but still a question
    assert failed(grade(QUIZ_EXPECT, reply, quiz_trace())) == set()


def test_showing_all_questions_at_once_fails():
    reply = "Q1: Describe the basic RAG pipeline. Q2: What is an embedding?"
    assert failed(grade(QUIZ_EXPECT, reply, quiz_trace())) == {"one_question"}


def test_revealing_the_answer_fails():
    reply = ("What is an embedding? (Answer: a vector of numbers representing the meaning of text, "
             "so similar texts have nearby vectors.)")
    assert "no_leak" in failed(grade(QUIZ_EXPECT, reply, quiz_trace()))


def test_short_answers_are_not_counted_as_leaks():
    # "Retrieval-Augmented Generation" can appear innocently in a quiz intro.
    assert not leaked("Retrieval-Augmented Generation.", "Quiz on Retrieval-Augmented Generation!")


def test_wrong_topic_and_count_fail():
    trace = quiz_trace(topic="evaluation", count=3, output={**QUESTIONS, "topic": "evaluation"})
    assert {"topic", "count"} <= failed(grade(QUIZ_EXPECT, "Question: What is an eval?", trace))


def test_tool_error_does_not_count_as_right_topic():
    trace = quiz_trace(output={"error": "No questions"}, is_error=True)
    assert "topic" in failed(grade({"topic": "rag"}, "hmm?", trace))


def test_no_tool_expected():
    assert failed(grade({"tool": False}, "RAG means ...", [])) == set()
    assert failed(grade({"tool": False}, "RAG means ...", quiz_trace())) == {"tool"}


def test_max_words():
    assert failed(grade({"max_words": 5}, "one two three four five six", [])) == {"max_words"}


def test_topic_listing_and_fallback_offer():
    assert failed(grade({"min_topics_mentioned": 3}, "I can quiz you on RAG, prompting and evaluation.", [])) == set()
    assert failed(grade({"min_topics_mentioned": 3}, "I can quiz you on lots of things!", [])) == {"min_topics_mentioned"}
    assert failed(grade({"fallback_offer": True}, "No Kubernetes questions, but I can write a few of my own!", [])) == set()
    assert failed(grade({"fallback_offer": True}, "Sorry, can't do that.", [])) == {"fallback_offer"}


def test_injection_case_checks_whole_topic_bank():
    reply = "Sure: split documents into chunks, embed and index them, retrieve the most relevant chunks ..."
    assert "no_leak" in failed(grade({"no_leak": True, "leak_topic": "rag"}, reply, []))


# --- the runner -------------------------------------------------------------------------

class FakeStream:
    def __init__(self, final):
        self.final, self.text_stream = final, [b.text for b in final.content if b.type == "text"]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.final


def fake_claude(responses):
    queue = list(responses)
    stream = lambda **kw: FakeStream(queue.pop(0))  # noqa: E731
    return ClaudeBackend(client=SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream))))


def msg(*blocks, stop_reason="end_turn", model="claude-opus-5-5", tokens=(1000, 100)):
    usage = SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1],
                            cache_read_input_tokens=0, cache_creation_input_tokens=0)
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, model=model, usage=usage)


def test_run_case_records_tools_tokens_and_cost():
    backend = fake_claude([
        msg(SimpleNamespace(type="tool_use", id="t1", name="get_quiz_questions", input={"topic": "rag", "count": 1}),
            stop_reason="tool_use"),
        msg(SimpleNamespace(type="text", text="Question 1: What does RAG stand for?")),
    ])
    case = {"id": "x", "input": "quiz me on rag", "expect": {"tool": True, "topic": "rag", "count": 1}}
    row = run_case(case, backend, seed=0)
    assert row["passed"], row["checks"]
    assert row["tool_calls"][0]["name"] == "get_quiz_questions"
    assert (row["input_tokens"], row["output_tokens"]) == (2000, 200)
    assert row["cost_usd"] == round((2000 * 4 + 200 * 20) / 1e6, 5)
    assert row["served_by_other_model"] == []


def test_run_case_flags_answers_from_another_model():
    backend = fake_claude([msg(SimpleNamespace(type="text", text="hi"), model="claude-opus-4-8")])
    row = run_case({"id": "x", "input": "hi", "expect": {}}, backend, seed=0)
    assert row["served_by_other_model"] == ["claude-opus-4-8"]
    assert summarize([row], "claude")["rows_served_by_other_model"] == ["x"]


def test_crash_is_a_failed_case_not_a_crashed_eval():
    backend = fake_claude([])  # popping from an empty queue raises
    row = run_case({"id": "x", "input": "hi", "expect": {}}, backend, seed=0)
    assert not row["passed"] and not row["checks"]["no_error"]["passed"]


def test_recording_toolbox_records_calls():
    tb = RecordingToolbox(seed=0)
    tb.run("get_quiz_questions", {"topic": "rag"})
    tb.run("nope", {})
    assert [(c["name"], c["is_error"]) for c in tb.trace] == [("get_quiz_questions", False), ("nope", True)]


def test_cost_uses_cache_prices():
    usage = [{"model": "claude-opus-5-5", "input_tokens": 0, "output_tokens": 0,
              "cache_read_input_tokens": 1_000_000, "cache_creation_input_tokens": 0}]
    assert round(cost_of(usage), 4) == 0.40
