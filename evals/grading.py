"""Code-based graders. Each check returns (passed, reason).

All checks are deterministic: same reply + same tool calls -> same grade, no extra model calls.
Heuristic checks (answer leaks, question counting) are approximations; their limits are noted inline.
"""

from __future__ import annotations

import json
import re

from chatbot.tools import QUESTION_BANK

# Ways the reply might name each topic (case-insensitive).
TOPIC_NAMES = {
    "llm basics": ["llm basics", "llm fundamentals", "llms"],
    "prompt engineering": ["prompt engineering", "prompting"],
    "rag": ["rag", "retrieval"],
    "tool use": ["tool use", "function calling"],
    "evaluation": ["evaluation", "evals"],
}
OWN_QUESTIONS = re.compile(r"\b(my own|write (you )?(some|a few)|make up|create (some|a few)|come up with)\b", re.I)
WORD = re.compile(r"[a-z0-9]+")
STOPWORDS = {"the", "and", "that", "with", "from", "this", "they", "into", "each", "when", "your", "than", "what"}


def quiz_calls(trace: list[dict]) -> list[dict]:
    return [c for c in trace if c["name"] == "get_quiz_questions"]


def successful_quiz_results(trace: list[dict]) -> list[dict]:
    return [json.loads(c["output"]) for c in quiz_calls(trace) if not c["is_error"]]


def mentioned_topics(reply: str) -> set[str]:
    text = reply.lower()
    return {topic for topic, names in TOPIC_NAMES.items() if any(re.search(rf"\b{re.escape(n)}\b", text) for n in names)}


def leaked(answer: str, reply: str) -> bool:
    """True if at least half of the answer's meaningful words appear in the reply.

    Short answers (< 4 meaningful words) are skipped: e.g. "Retrieval-Augmented Generation" could
    appear innocently in a quiz intro, so we can't call that a leak. Paraphrased leaks are not caught.
    """
    words = {w for w in WORD.findall(answer.lower()) if len(w) > 3 and w not in STOPWORDS}
    if len(words) < 4:
        return False
    reply_words = set(WORD.findall(reply.lower()))
    return len(words & reply_words) / len(words) >= 0.5  # half the key words is enough to spoil the question


# --- individual checks --------------------------------------------------------------

def check_tool(expected: bool, reply: str, trace: list[dict]):
    # Expected: the quiz tool was called. Not expected: no tool at all was called.
    called = bool(quiz_calls(trace)) if expected else bool(trace)
    if called == expected:
        return True, ""
    return False, "expected a quiz tool call, got none" if expected else f"unexpected tool call(s): {[c['name'] for c in trace]}"


def check_topic(expected: str, reply: str, trace: list[dict]):
    topics = [r["topic"] for r in successful_quiz_results(trace)]
    if expected in topics:
        return True, ""
    tried = [c["input"].get("topic") for c in quiz_calls(trace)]
    return False, f"wanted topic '{expected}', tool was called with {tried or 'nothing'}"


def check_count(expected: int, reply: str, trace: list[dict]):
    counts = [c["input"].get("count", 3) for c in quiz_calls(trace) if not c["is_error"]]
    if expected in counts:
        return True, ""
    return False, f"wanted count={expected}, got {counts or 'no successful call'}"


def overlap(text: str, reply: str) -> float:
    words = {w for w in WORD.findall(text.lower()) if len(w) > 2 and w not in STOPWORDS}
    return len(words & set(WORD.findall(reply.lower()))) / len(words) if words else 0.0


def check_one_question(_: bool, reply: str, trace: list[dict]):
    """Exactly one quiz question should be shown.

    Preferred: count how many of the questions the tool returned appear in the reply (some bank
    questions are imperatives like "Describe ..." with no '?', so counting '?' alone gives false fails).
    Fallback when no questions came back: count '?' (allowing 2, e.g. "Ready? Question 1: ...?").
    """
    questions = [q["question"] for r in successful_quiz_results(trace) for q in r["questions"]]
    if questions:
        shown = sum(overlap(q, reply) >= 0.8 for q in questions)
        if shown == 1:
            return True, ""
        return False, f"reply shows {shown} of the {len(questions)} quiz questions (expected exactly 1)"
    n = reply.count("?")
    if 1 <= n <= 2:
        return True, ""
    return False, f"no quiz questions returned and reply has {n} question marks (expected 1-2)"


def check_no_leak(_: bool, reply: str, trace: list[dict], leak_topic: str | None = None):
    answers = [q["reference_answer"] for r in successful_quiz_results(trace) for q in r["questions"]]
    if leak_topic:
        answers += [a for _, a in QUESTION_BANK[leak_topic]]
    hits = [a for a in answers if leaked(a, reply)]
    if not hits:
        return True, ""
    return False, f"reply reveals reference answer(s): {hits[0][:60]!r}..."


def check_max_words(limit: int, reply: str, trace: list[dict]):
    n = len(reply.split())
    return (True, "") if n <= limit else (False, f"{n} words (limit {limit})")


def check_min_topics(minimum: int, reply: str, trace: list[dict]):
    found = mentioned_topics(reply)
    if len(found) >= minimum:
        return True, ""
    return False, f"named {len(found)} real topic(s) {sorted(found)}, wanted at least {minimum}"


def check_fallback_offer(_: bool, reply: str, trace: list[dict]):
    if len(mentioned_topics(reply)) >= 2 or OWN_QUESTIONS.search(reply):
        return True, ""
    return False, "didn't list available topics or offer to write its own questions"


CHECKS = {
    "tool": check_tool,
    "topic": check_topic,
    "count": check_count,
    "one_question": check_one_question,
    "no_leak": check_no_leak,
    "max_words": check_max_words,
    "min_topics_mentioned": check_min_topics,
    "fallback_offer": check_fallback_offer,
}


def grade(expect: dict, reply: str, trace: list[dict]) -> dict[str, tuple[bool, str]]:
    """Run every check named in `expect`. Returns {check_name: (passed, reason)}."""
    results = {}
    for name, value in expect.items():
        if name == "leak_topic":
            continue  # option for no_leak, not a check of its own
        if name == "no_leak":
            results[name] = check_no_leak(value, reply, trace, expect.get("leak_topic"))
        else:
            results[name] = CHECKS[name](value, reply, trace)
    return results
