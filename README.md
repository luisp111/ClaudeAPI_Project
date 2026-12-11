# Prep: an AI interview study-buddy chatbot

A terminal chatbot built on the Claude API, written with Claude Code as practice for an AI engineer interview.

**New here? Read [docs/PROJECT_BREAKDOWN.md](docs/PROJECT_BREAKDOWN.md)** for how everything works and why.
For an interactive walkthrough, download and open [docs/under-the-hood.html](docs/under-the-hood.html) in a browser: step through real requests, tool calls and history.

## Run it

Requires **Python 3.10 or newer** (check with `python --version`). On older Python, pip reports
`No matching distribution found for anthropic>=2.19`, because newer SDK releases need Python 3.10+.

```bash
pip install -r requirements.txt
python -m chatbot.cli          # uses Claude if credentials are found, otherwise mock mode
python -m chatbot.cli --mock   # force offline mock mode
python -m pytest -q            # run the tests (no API key needed)
```

To use real Claude: `ant auth login` (Claude Console sign-in) or `export ANTHROPIC_API_KEY=...` (create a key at console.anthropic.com; API usage is billed separately from a Claude.ai subscription).

## How it works (the interview talking points)

| Concept | Where | Why it matters |
|---|---|---|
| **Stateless API + memory** | `Chatbot.send` | The model remembers nothing between calls; the app sends the full history every time. |
| **System prompt** | `SYSTEM_PROMPT` | Sets the bot's persona, tone and limits without the user seeing it. |
| **Streaming** | `ClaudeBackend.reply` | Text appears as it's generated instead of after a long wait. |
| **Context/cost control** | `max_turns` trimming | History grows every turn; trimming caps token cost and context size. |
| **Effort setting** | `output_config={"effort": "low"}` | Chat doesn't need deep reasoning, so low effort is faster and cheaper. |
| **Refusal handling + fallback** | `stop_reason == "refusal"`, `fallbacks="default"` | Production apps must handle a declined request gracefully. |
| **Error handling** | `cli.describe_error` | Friendly messages for bad keys, rate limits, network errors. |
| **Tool use (function calling)** | `chatbot/tools.py` | Claude *asks* to call `get_quiz_questions` / `record_quiz_score`; our code runs it and returns the result. |
| **Agent loop** | `ClaudeBackend.reply` | Call model, run requested tools, send results back, repeat until a text answer. Capped at `MAX_TOOL_ROUNDS`. |
| **Validating model output** | `QuizToolbox._check` | Tool inputs come from the model, so they're checked; bad input returns an error result the model can recover from. |
| **Testability** | `Backend` protocol, `MockBackend`, fake client | Tests run offline, fast and free, with no real API calls. |

## Try the quiz tool
```
you> quiz me on rag
you> /score
```
Topics: llm basics, prompt engineering, rag, tool use, evaluation.

## Evals: how do we know the quiz tool works?

20 test cases in `evals/cases.json` check that the bot calls the quiz tool when asked (right topic and
question count), does *not* call it for normal questions, handles unknown topics, asks one question at a
time, and never reveals the answers, even when told to ("ignore your instructions..."). Every check is
plain code (`evals/grading.py`): fast, free and repeatable, no AI judge needed.

```bash
python -m evals.run_eval                    # mock bot: free; tests the eval machinery itself
python -m evals.run_eval --backend claude   # real Claude: about $0.30 for all 20 cases, asks first
python -m evals.run_eval --only A01,C19     # a few cases
```

Each run writes `evals/results/<run-id>/report.md`: score, pass rate per check, why each case failed,
every reply and tool call, tokens, cost and latency. It also flags any reply that a fallback model
answered, since that row isn't measuring the model under test.

**The graders are tested too** (`tests/test_eval.py`). Building them caught two grader bugs: quiz
questions phrased as "Describe ..." (no `?`) were wrongly failed, and half-revealed answers weren't
flagged as leaks. A wrong grader makes the score meaningless, so graders get tests like any other code.

**Next step (v2):** an LLM-as-judge with a rubric, to check whether the bot *grades your answers* fairly.
That can't be checked with simple code.

## Ideas to extend it (good practice tasks for Claude Code)
1. Save and load conversations (and quiz scores) to a JSON file.
2. Add your own topics to `QUESTION_BANK`, or load questions from a file.
3. Add RAG: answer questions from your own notes or documents.
4. Put a web UI on it (Streamlit or FastAPI).
