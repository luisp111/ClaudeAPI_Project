import json

from chatbot.tools import QUESTION_BANK, QuizToolbox, find_topic


def run(tb, name, args):
    output, is_error = tb.run(name, args)
    return json.loads(output), is_error


def test_get_questions_for_known_topic():
    data, err = run(QuizToolbox(seed=1), "get_quiz_questions", {"topic": "RAG", "count": 2})
    assert not err
    assert data["topic"] == "rag"
    assert len(data["questions"]) == 2
    assert {"question", "reference_answer"} <= set(data["questions"][0])


def test_topic_matching_is_forgiving():
    assert find_topic("tool use / function calling") == "tool use"
    assert find_topic("Evaluation") == "evaluation"
    assert find_topic("cooking") is None


def test_unknown_topic_lists_available_topics():
    data, err = run(QuizToolbox(), "get_quiz_questions", {"topic": "cooking"})
    assert err
    assert all(t in data["error"] for t in QUESTION_BANK)


def test_invalid_inputs_become_errors_not_crashes():
    tb = QuizToolbox()
    assert tb.run("get_quiz_questions", {"topic": "rag", "count": 99})[1]
    assert tb.run("get_quiz_questions", {"topic": "rag", "count": True})[1]
    assert tb.run("get_quiz_questions", {})[1]
    assert tb.run("get_quiz_questions", {"topic": "rag", "extra": 1})[1]
    assert tb.run("get_quiz_questions", "not a dict")[1]
    assert tb.run("delete_everything", {})[1]
    assert tb.run("record_quiz_score", {"topic": "rag", "correct": 5, "total": 3})[1]


def test_record_score_and_summary():
    tb = QuizToolbox()
    assert tb.summary().startswith("No quizzes")
    data, err = run(tb, "record_quiz_score", {"topic": "rag", "correct": 2, "total": 3})
    assert not err and data["saved"]
    run(tb, "record_quiz_score", {"topic": "evaluation", "correct": 3, "total": 3})
    summary = tb.summary()
    assert "rag: 2/3" in summary
    assert "Overall: 5/6 (83%)" in summary
