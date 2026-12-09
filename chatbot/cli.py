"""Interactive terminal chat. Run with:  python -m chatbot.cli   (add --mock to force offline mode)"""

from __future__ import annotations

import sys

from .bot import Chatbot, MockBackend, make_backend

HELP = "Try: quiz me on rag   |   Commands: /score, /reset (clear memory), /history (turn count), /quit"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    bot = Chatbot(make_backend(force_mock="--mock" in argv))

    mode = "MOCK (no API key found)" if isinstance(bot.backend, MockBackend) else "Claude API"
    print(f"Prep, your interview study buddy - mode: {mode}\n{HELP}\n")

    while True:
        try:
            user = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            return 0

        if not user:
            continue
        if user == "/quit":
            print("Bye!")
            return 0
        if user == "/reset":
            bot.reset()
            print("(memory cleared)\n")
            continue
        if user == "/score":
            print(bot.toolbox.summary() + "\n")
            continue
        if user == "/history":
            print(f"({bot.turns} turns in memory)\n")
            continue

        print("prep> ", end="", flush=True)
        try:
            bot.send(user, on_text=lambda t: print(t, end="", flush=True))
        except Exception as e:  # show a friendly message instead of a stack trace
            print(f"\n[error] {describe_error(e)}")
        print("\n")


def describe_error(e: Exception) -> str:
    try:
        import anthropic
    except ImportError:
        return str(e)
    if isinstance(e, anthropic.AuthenticationError):
        return "Invalid API key. Check ANTHROPIC_API_KEY."
    if isinstance(e, anthropic.RateLimitError):
        return "Rate limited. Wait a moment and try again."
    if isinstance(e, anthropic.APIStatusError):
        return f"API error {e.status_code}: {e.message}"
    if isinstance(e, anthropic.APIConnectionError):
        return "Network error. Check your internet connection."
    return str(e)


if __name__ == "__main__":
    raise SystemExit(main())
