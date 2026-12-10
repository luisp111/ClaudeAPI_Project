# Prep: an AI interview study-buddy chatbot

A terminal chatbot built on the Claude API, written with Claude Code as practice for an AI engineer interview.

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

## Ideas to extend it (good practice tasks for Claude Code)
1. Save and load conversations (and quiz scores) to a JSON file.
2. Add your own topics to `QUESTION_BANK`, or load questions from a file.
3. Add RAG: answer questions from your own notes or documents.
4. Put a web UI on it (Streamlit or FastAPI).
