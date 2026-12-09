"""Tools the model can call, plus the code that runs them.

How tool use works:
  1. We send Claude the tool *schemas* (name, description, input JSON schema).
  2. Claude decides whether to call one and replies with a `tool_use` block (name + input).
  3. OUR code runs the tool and sends the output back as a `tool_result` block.
  4. Claude reads the result and continues (maybe calling more tools).
The model never runs code itself: it only asks, and we decide what actually happens.
"""

from __future__ import annotations

import json
import random

# A small built-in question bank. Each entry: (question, reference answer).
QUESTION_BANK: dict[str, list[tuple[str, str]]] = {
    "llm basics": [
        ("What is a token?", "A chunk of text (often part of a word) that the model reads and writes; usage and limits are counted in tokens."),
        ("What is a context window?", "The maximum amount of text (in tokens) the model can consider at once: prompt, history and output."),
        ("Why is the Claude Messages API called stateless?", "It keeps no memory between calls; the app must resend the conversation history each time."),
        ("What does a system prompt do?", "Gives the model standing instructions (role, tone, rules) that apply to the whole conversation."),
        ("What is streaming and why use it?", "Receiving the reply token by token as it is generated, so users see output immediately and long requests don't time out."),
    ],
    "prompt engineering": [
        ("Name two ways to make a prompt clearer.", "Be specific about the task and format, give context or examples, and break complex tasks into steps."),
        ("What is few-shot prompting?", "Including a few input/output examples in the prompt so the model follows the demonstrated pattern."),
        ("How can you get reliable JSON output from a model?", "Use structured outputs (a JSON schema the API enforces) or a tool with a strict input schema, and validate the result."),
        ("Why put instructions in a system prompt rather than the user message?", "They persist across turns, set the role consistently, and are separated from untrusted user input."),
    ],
    "rag": [
        ("What does RAG stand for?", "Retrieval-Augmented Generation."),
        ("Describe the basic RAG pipeline.", "Split documents into chunks, embed and index them, retrieve the chunks most relevant to the question, and give them to the model as context to answer from."),
        ("What is an embedding?", "A vector of numbers representing the meaning of text, so similar texts have nearby vectors."),
        ("Name one way to reduce hallucinations in RAG.", "Instruct the model to answer only from the retrieved context and cite it; say 'I don't know' when context lacks the answer; improve retrieval quality."),
    ],
    "tool use": [
        ("What is tool use (function calling)?", "Letting the model request that your code run a function with structured arguments, then feeding the result back to it."),
        ("Who actually executes a tool call?", "Your application code; the model only produces the tool name and input."),
        ("What is an agent loop?", "Repeatedly calling the model, running any tools it requests, and sending results back until it gives a final answer."),
        ("Why cap the number of tool rounds?", "To prevent runaway loops that waste time and money if the model keeps calling tools."),
    ],
    "evaluation": [
        ("What is an eval?", "A set of test inputs plus a way to grade outputs, used to measure an LLM app's quality and catch regressions."),
        ("Name two ways to grade model outputs.", "Exact/code-based checks, human review, or an LLM-as-judge with a rubric."),
        ("Why keep a held-out test set when tuning prompts?", "So you measure real improvement instead of overfitting the prompt to the examples you tuned on."),
    ],
}

TOOL_SCHEMAS = [
    {
        "name": "get_quiz_questions",
        "description": (
            "Get interview-practice quiz questions, with reference answers, from the built-in question bank. "
            "Use this whenever the user asks to be quizzed or tested on a topic. Ask the questions ONE at a time "
            "and use the reference answers only to grade; don't reveal them before the user answers. "
            "If the topic isn't in the bank, the result lists the available topics."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "Topic to quiz on, e.g. 'rag' or 'prompt engineering'."},
                "count": {"type": "integer", "minimum": 1, "maximum": 5, "description": "How many questions (1-5). Default 3."},
            },
            "required": ["topic"],
            "additionalProperties": False,
        },
        "eager_input_streaming": True,
    },
    {
        "name": "record_quiz_score",
        "description": (
            "Save the result of a finished quiz so progress can be tracked. Call it once, after the user has "
            "answered every question of a quiz, with how many answers were correct."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "The quiz topic."},
                "correct": {"type": "integer", "minimum": 0, "description": "Number of correct answers."},
                "total": {"type": "integer", "minimum": 1, "description": "Number of questions asked."},
            },
            "required": ["topic", "correct", "total"],
            "additionalProperties": False,
        },
        "eager_input_streaming": True,
    },
]


class ToolError(Exception):
    """A problem with a tool call. Its message goes back to the model as an error result."""


def find_topic(topic: str) -> str | None:
    t = topic.strip().lower()
    if t in QUESTION_BANK:
        return t
    for key in QUESTION_BANK:
        if key in t or t in key:
            return key
    return None


class QuizToolbox:
    """Runs the quiz tools and remembers scores for this session."""

    schemas = TOOL_SCHEMAS

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.scores: list[dict] = []

    def run(self, name: str, args: object) -> tuple[str, bool]:
        """Run a tool. Returns (result_text, is_error). Never raises for bad model input."""
        try:
            if not isinstance(args, dict):
                raise ToolError("Tool input must be a JSON object.")
            if name == "get_quiz_questions":
                result = self.get_quiz_questions(**self._check(args, {"topic": str}, {"count": int}))
            elif name == "record_quiz_score":
                result = self.record_quiz_score(**self._check(args, {"topic": str, "correct": int, "total": int}))
            else:
                raise ToolError(f"Unknown tool: {name}")
        except ToolError as e:
            return json.dumps({"error": str(e)}), True
        return json.dumps(result), False

    @staticmethod
    def _check(args: dict, required: dict, optional: dict | None = None) -> dict:
        """Validate model-supplied input: the model's output is untrusted until checked."""
        optional = optional or {}
        unknown = set(args) - set(required) - set(optional)
        if unknown:
            raise ToolError(f"Unexpected fields: {sorted(unknown)}")
        for field, typ in {**required, **optional}.items():
            if field not in args:
                if field in required:
                    raise ToolError(f"Missing field: {field}")
                continue
            value = args[field]
            if not isinstance(value, typ) or isinstance(value, bool):
                raise ToolError(f"Field '{field}' must be of type {typ.__name__}")
        return args

    def get_quiz_questions(self, topic: str, count: int = 3) -> dict:
        if not 1 <= count <= 5:
            raise ToolError("count must be between 1 and 5")
        key = find_topic(topic)
        if key is None:
            raise ToolError(f"No questions for '{topic}'. Available topics: {', '.join(QUESTION_BANK)}")
        picked = self.rng.sample(QUESTION_BANK[key], min(count, len(QUESTION_BANK[key])))
        return {"topic": key, "questions": [{"question": q, "reference_answer": a} for q, a in picked]}

    def record_quiz_score(self, topic: str, correct: int, total: int) -> dict:
        if total < 1 or not 0 <= correct <= total:
            raise ToolError("Need total >= 1 and 0 <= correct <= total")
        self.scores.append({"topic": topic, "correct": correct, "total": total})
        return {"saved": True, "quizzes_taken": len(self.scores)}

    def summary(self) -> str:
        if not self.scores:
            return "No quizzes recorded yet. Try: quiz me on rag"
        lines = [f"- {s['topic']}: {s['correct']}/{s['total']}" for s in self.scores]
        right = sum(s["correct"] for s in self.scores)
        total = sum(s["total"] for s in self.scores)
        return "\n".join(lines + [f"Overall: {right}/{total} ({100 * right // total}%)"])
