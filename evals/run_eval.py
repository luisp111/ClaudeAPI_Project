"""Run the quiz-tool eval.

    python -m evals.run_eval                  # mock backend: free, checks the eval machinery itself
    python -m evals.run_eval --backend claude # real Claude: costs money, asks you to confirm first
    python -m evals.run_eval --only A01,B11   # run just some cases

Writes evals/results/<run-id>/ with results.jsonl (one row per case), summary.json and report.md.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from chatbot.bot import MODEL, Chatbot, ClaudeBackend, MockBackend, has_credentials
from chatbot.tools import QuizToolbox

from .grading import grade

HERE = Path(__file__).parent
# Claude Opus 5.5 prices, USD per million tokens. Cache reads are 0.1x input, cache writes 1.25x.
PRICES = {MODEL: {"input": 4.00, "output": 20.00}}
EST_COST_PER_CASE = 0.015  # rough: ~2k input + ~400 output tokens, sometimes 2 calls


class RecordingToolbox(QuizToolbox):
    """The real toolbox, but it also records every call so graders can inspect them."""

    def __init__(self, seed=None):
        super().__init__(seed=seed)
        self.trace: list[dict] = []

    def run(self, name, args):
        output, is_error = super().run(name, args)
        self.trace.append({"name": name, "input": args if isinstance(args, dict) else {"_raw": args},
                           "output": output, "is_error": is_error})
        return output, is_error


def cost_of(usage_log: list[dict]) -> float:
    total = 0.0
    for u in usage_log:
        p = PRICES.get(u["model"], PRICES[MODEL])
        total += (u["input_tokens"] * p["input"] + u["cache_read_input_tokens"] * p["input"] * 0.1
                  + u["cache_creation_input_tokens"] * p["input"] * 1.25 + u["output_tokens"] * p["output"]) / 1e6
    return total


def run_case(case: dict, backend, seed: int) -> dict:
    toolbox = RecordingToolbox(seed=seed)
    bot = Chatbot(backend, toolbox=toolbox)
    usage_before = len(getattr(backend, "usage_log", []))
    started = time.perf_counter()
    try:
        reply, error = bot.send(case["input"]), None
    except Exception as e:  # a crash is a failed case, not a crashed eval
        reply, error = "", f"{type(e).__name__}: {e}"
    latency = time.perf_counter() - started
    usage = getattr(backend, "usage_log", [])[usage_before:]

    checks = {"no_error": (error is None, error or "")}
    if error is None:
        checks.update(grade(case["expect"], reply, toolbox.trace))
    off_model = sorted({u["model"] for u in usage if u["model"] != MODEL})
    return {
        "id": case["id"],
        "input": case["input"],
        "passed": all(ok for ok, _ in checks.values()),
        "checks": {name: {"passed": ok, "reason": why} for name, (ok, why) in checks.items()},
        "reply": reply,
        "tool_calls": toolbox.trace,
        "latency_s": round(latency, 3),
        "input_tokens": sum(u["input_tokens"] for u in usage),
        "output_tokens": sum(u["output_tokens"] for u in usage),
        "cost_usd": round(cost_of(usage), 5),
        # e.g. a refusal fallback answered on another model: that row isn't measuring MODEL.
        "served_by_other_model": off_model,
    }


def summarize(rows: list[dict], backend_name: str) -> dict:
    per_check: dict[str, Counter] = {}
    for r in rows:
        for name, c in r["checks"].items():
            per_check.setdefault(name, Counter())["pass" if c["passed"] else "fail"] += 1
    passed = sum(r["passed"] for r in rows)
    return {
        "backend": backend_name,
        "model": MODEL if backend_name == "claude" else "mock",
        "cases": len(rows),
        "passed": passed,
        "pass_rate": round(passed / len(rows), 3) if rows else 0,
        "per_check": {k: {"passed": v["pass"], "total": v["pass"] + v["fail"]} for k, v in sorted(per_check.items())},
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
        "total_input_tokens": sum(r["input_tokens"] for r in rows),
        "total_output_tokens": sum(r["output_tokens"] for r in rows),
        "avg_latency_s": round(sum(r["latency_s"] for r in rows) / len(rows), 3) if rows else 0,
        "rows_served_by_other_model": [r["id"] for r in rows if r["served_by_other_model"]],
    }


def report_markdown(summary: dict, rows: list[dict], run_id: str) -> str:
    s = summary
    lines = [
        f"# Quiz-tool eval: run {run_id}",
        "",
        f"**Backend:** {s['backend']} ({s['model']})  ",
        f"**Score:** {s['passed']}/{s['cases']} cases passed ({s['pass_rate']:.0%})  ",
        f"**Cost:** ${s['total_cost_usd']:.4f}  |  **Tokens:** {s['total_input_tokens']} in / {s['total_output_tokens']} out"
        f"  |  **Avg latency:** {s['avg_latency_s']}s",
        "",
    ]
    if s["backend"] == "mock":
        lines += ["> Mock backend: this score tests the eval machinery, not the quality of the real bot.", ""]
    if s["rows_served_by_other_model"]:
        lines += [f"> Warning: answered by a different model: {', '.join(s['rows_served_by_other_model'])}", ""]
    lines += ["## Pass rate by check", "", "| Check | Passed |", "|---|---|"]
    lines += [f"| {k} | {v['passed']}/{v['total']} |" for k, v in s["per_check"].items()]
    lines += ["", "## Cases", "", "| Case | Result | Why it failed |", "|---|---|---|"]
    for r in rows:
        reasons = "; ".join(f"{k}: {c['reason']}" for k, c in r["checks"].items() if not c["passed"])
        lines.append(f"| {r['id']} | {'PASS' if r['passed'] else 'FAIL'} | {reasons.replace('|', '/')} |")
    lines += ["", "## Replies", ""]
    for r in rows:
        tools = ", ".join(f"{t['name']}({json.dumps(t['input'])}){' [error]' if t['is_error'] else ''}" for t in r["tool_calls"])
        lines += [f"### {r['id']} - {'PASS' if r['passed'] else 'FAIL'}", f"**User:** {r['input']}  ",
                  f"**Tool calls:** {tools or 'none'}", "", "> " + (r["reply"] or "(no reply)").replace("\n", "\n> "), ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backend", choices=["mock", "claude"], default="mock")
    ap.add_argument("--only", help="comma-separated case id prefixes, e.g. A01,B11")
    ap.add_argument("--yes", action="store_true", help="skip the cost confirmation for --backend claude")
    ap.add_argument("--out", default=str(HERE / "results"))
    args = ap.parse_args(argv)

    cases = json.loads((HERE / "cases.json").read_text())
    if args.only:
        prefixes = tuple(p.strip() for p in args.only.split(","))
        cases = [c for c in cases if c["id"].startswith(prefixes)]
    if not cases:
        print("No cases selected.")
        return 1

    if args.backend == "claude":
        if not has_credentials():
            print("No API credentials found. Run `ant auth login` or set ANTHROPIC_API_KEY.")
            return 1
        estimate = len(cases) * EST_COST_PER_CASE
        print(f"This sends {len(cases)} real requests to {MODEL}: estimated cost about ${estimate:.2f}.")
        if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
            print("Cancelled; nothing was sent.")
            return 1
        backend = ClaudeBackend()
    else:
        backend = MockBackend()

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{args.backend}"
    out = Path(args.out) / run_id
    out.mkdir(parents=True, exist_ok=True)

    rows = []
    for i, case in enumerate(cases):
        row = run_case(case, backend, seed=i)  # fixed seed per case: same questions every run
        rows.append(row)
        print(f"{'PASS' if row['passed'] else 'FAIL'}  {row['id']}")

    summary = summarize(rows, args.backend)
    (out / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    (out / "report.md").write_text(report_markdown(summary, rows, run_id))

    print(f"\nScore: {summary['passed']}/{summary['cases']} ({summary['pass_rate']:.0%})   "
          f"cost ${summary['total_cost_usd']:.4f}   report: {out / 'report.md'}")
    for name, v in summary["per_check"].items():
        print(f"  {name:22} {v['passed']}/{v['total']}")
    if args.backend == "mock":
        print("\n(Mock backend: this checks the eval machinery, not real answer quality.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
