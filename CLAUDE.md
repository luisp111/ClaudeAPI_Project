# Claude Chatbot - project notes for Claude Code

## What this is
A command-line chatbot built on the Claude API (Python `anthropic` SDK).
Persona: an AI-engineering interview study buddy.

## Layout
- `chatbot/bot.py`  - `Chatbot` class (conversation memory) + backends (`ClaudeBackend` with the tool-use loop, `MockBackend`)
- `chatbot/tools.py` - tool schemas, question bank, `QuizToolbox` that validates and runs tool calls
- `chatbot/cli.py`  - interactive terminal loop
- `evals/`          - quiz-tool eval: `cases.json` (20 approved cases), `grading.py` (code-based checks), `run_eval.py`
- `docs/PROJECT_BREAKDOWN.md` - plain-language project guide; update it when features change
- `tests/`          - pytest tests; they use `MockBackend` / fake clients and never call the real API

## Rules
- Model: `claude-opus-5-5`. Do not hard-code API keys; the SDK reads credentials from the environment.
- Backend interface: `reply(system, messages, on_text, toolbox) -> (text, new_messages)`; keep it stable so tests keep working.
- Tool input from the model is untrusted: validate it in `QuizToolbox`, and return errors as `is_error` tool results instead of raising.
- History trimming must cut only at a typed user message, so a `tool_result` never loses its `tool_use`.
- Run `python -m pytest -q` after every change; all tests must pass before committing.
- Evals: `python -m evals.run_eval` (mock, free). `--backend claude` costs money: never run it without the user's OK.
- Changing `evals/cases.json` or a grader changes what the score means: get the user's approval, and add a grader test in `tests/test_eval.py`.
