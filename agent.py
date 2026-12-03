"""Tool-calling agent: Gemini + every function in tools.py (tools.ALL_TOOLS).

The Streamlit UI (ui/backend.py) sends every question to run_agent(question, history, on_step).
The return format is described in ui/README.md.

Setup:  pip install google-genai "psycopg[binary]" python-dotenv
.env:   DATABASE_URL=...      Postgres connection string (used by tools.py)
        GEMINI_API_KEY=...    from https://aistudio.google.com/apikey
        GEMINI_MODEL=...      optional; tried before the default models below

Try it without the UI:   python agent.py "How many companies are in the database?"
"""
from __future__ import annotations

import json
import os
import re
import sys
from functools import wraps
from pathlib import Path
from typing import Callable, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types

import tools

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parent
MAX_TOOL_CALLS = 15  # per question, stops runaway loops
MODELS = ["gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]  # same fallbacks as main.py

# Error codes from AGENT_CONTEXT.md; ui/app.py shows a friendly message for each one.
ERROR_CODES = ("INSTRUCTION_OVERRIDE", "PROHIBITED_OPERATION", "INVALID_INPUT", "OUT_OF_SCOPE",
               "CONTRADICTORY_INPUT", "SCHEMA_MISMATCH", "AMBIGUOUS_INPUT", "QUERY_GENERATION_FAILED")
ERROR_RE = re.compile(r"^\s*ERROR:\s*([A-Z_]+)\s*:\s*(.*)$", re.S)

# The whole system prompt (role, tools, database description, rules, error codes, examples)
# lives in AGENT_CONTEXT.md so the team can edit it without touching Python.
SYSTEM_PROMPT = (REPO_ROOT / "AGENT_CONTEXT.md").read_text(encoding="utf-8")


class _Run:
    """What the tools produced while answering one question (handed back to the UI)."""

    def __init__(self):
        self.sql: Optional[str] = None
        self.rows: list = []
        self.verification: Optional[dict] = None
        self.provenance: list = []
        self.tool_calls = 0


def _summary(name: str, result) -> str:
    """One short line for the UI's 'Agent steps' list."""
    if not isinstance(result, dict):
        return ""
    if result.get("ok") is False or "error" in result:
        return "error: " + (str(result.get("error", "")).splitlines() or [""])[0][:100]
    if name == "get_database_schema":
        return f"{len(result.get('tables', {}))} tables"
    if name in ("search_metadata", "find_dataset"):
        return f"{len(result.get('matches', []))} matches"
    if name == "execute_sql":
        return (f"{result['row_count']} rows in {result['elapsed_ms'] / 1000:.2f}s"
                + (" (truncated)" if result.get("truncated") else ""))
    if name == "verify_result":
        return "passed" if result.get("passed") else "issues found"
    if name == "get_provenance":
        return "source: " + str(result.get("source", {}).get("name", ""))
    return ""


def _instrument(fn: Callable, run: _Run, on_step: Callable) -> Callable:
    """Wrap a tool so each call is reported to the UI and its output is recorded.

    functools.wraps keeps the name, docstring and signature, which the Gemini SDK reads
    to build the tool schema. Exceptions are returned as errors so the model can react
    instead of the whole question failing.
    """

    @wraps(fn)
    def wrapper(**kwargs):
        run.tool_calls += 1
        try:
            result = fn(**kwargs)
        except Exception as e:
            result = {"ok": False, "error": f"{type(e).__name__}: {e}"}

        name = fn.__name__
        failed = not isinstance(result, dict) or result.get("ok") is False or "error" in result
        if not failed:
            if name == "execute_sql":
                run.sql, run.rows = kwargs.get("query"), result["rows"]
            elif name == "verify_result":
                run.verification = result
            elif name == "get_provenance":
                run.provenance.append(result)
        on_step(name, kwargs, _summary(name, result))
        return result

    return wrapper


def _to_contents(history: list) -> list:
    """UI history [{'role': 'user'|'assistant', 'content': str}] -> Gemini contents."""
    contents = []
    for m in history or []:
        text = (m.get("content") or "").strip()
        if text:
            role = "model" if m.get("role") == "assistant" else "user"
            contents.append(types.Content(role=role, parts=[types.Part(text=text)]))
    return contents


def run_agent(question: str, history: list, on_step: Optional[Callable] = None) -> dict:
    """Answer one question with the tools in tools.py. Returns the dict ui/backend.py expects."""
    on_step = on_step or (lambda *a: None)
    run = _Run()
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=[_instrument(f, run, on_step) for f in tools.ALL_TOOLS],
        temperature=0.1,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(
            maximum_remote_calls=MAX_TOOL_CALLS),
    )
    contents = _to_contents(history) + [types.Content(role="user", parts=[types.Part(text=question)])]

    models = ([os.environ["GEMINI_MODEL"]] if os.environ.get("GEMINI_MODEL") else []) + MODELS
    client = genai.Client()  # reads GEMINI_API_KEY (or GOOGLE_API_KEY) from the environment
    response, last_err = None, None
    for model in models:
        try:
            response = client.models.generate_content(model=model, contents=contents, config=config)
            break
        except Exception as e:
            last_err = e
            if run.tool_calls:  # failed partway: don't rerun the tools on another model
                break
            on_step("model", {"name": model}, f"unavailable ({getattr(e, 'code', '') or type(e).__name__})")
    if response is None:
        return {"error_code": "APP_ERROR", "error_message": f"Gemini request failed: {str(last_err)[:300]}",
                "sql": run.sql, "rows": run.rows}

    text = (response.text or "").strip()
    result = {"sql": run.sql, "rows": run.rows, "verification": run.verification,
              "provenance": run.provenance or None}

    m = ERROR_RE.match(text)
    if m and m.group(1) in ERROR_CODES:
        return {**result, "error_code": m.group(1), "error_message": m.group(2).strip()}
    if not text:
        msg = (f"Stopped after {MAX_TOOL_CALLS} tool calls without an answer."
               if run.tool_calls >= MAX_TOOL_CALLS else "The model returned no answer.")
        return {**result, "error_code": "QUERY_GENERATION_FAILED", "error_message": msg}
    return {**result, "answer": text}


if __name__ == "__main__":
    q = " ".join(sys.argv[1:]) or input("Question: ")
    out = run_agent(q, [], lambda tool, args, summary: print(f"  [{tool}] {summary}"))
    print()
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=2, default=str))
    print(f"rows: {len(out.get('rows') or [])}")
