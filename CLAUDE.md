# Claude Chatbot - project notes for Claude Code

## What this is
A command-line chatbot built on the Claude API (Python `anthropic` SDK).
Persona: an AI-engineering interview study buddy.

## Layout
- `chatbot/bot.py`  - `Chatbot` class (conversation memory) + backends (`ClaudeBackend`, `MockBackend`)
- `chatbot/cli.py`  - interactive terminal loop
- `tests/`          - pytest tests; they use `MockBackend` and never call the real API

## Rules
- Model: `claude-opus-5-5`. Do not hard-code API keys; the SDK reads credentials from the environment.
- Keep the backend interface (`reply(system, messages) -> (text, assistant_content)`) stable so tests keep working.
- Run `python -m pytest -q` after every change; all tests must pass before committing.
