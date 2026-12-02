# Author: Conor (UI)
# connects the streamlit app to the agent code
# modes: demo (sample data), basic (gemini sql + run it ourselves), agent (full agent from agent.py)
# the format agent.py needs to return is in the README
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
StepCallback = Callable[[str, dict, str], None]


@dataclass
class Step:
    tool: str
    args: dict
    summary: str


@dataclass
class AgentResponse:
    answer: Optional[str] = None
    sql: Optional[str] = None
    rows: list = field(default_factory=list)
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    verification: Optional[dict] = None
    provenance: Optional[list] = None
    steps: list = field(default_factory=list)
    elapsed: float = 0.0

    @classmethod
    def from_any(cls, obj) -> "AgentResponse":
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, dict):
            known = {k: obj[k] for k in cls.__dataclass_fields__ if k in obj}
            return cls(**known)
        # main.py just returns text (sql or ERROR: ...)
        if isinstance(obj, str):
            return parse_agent_text(obj)
        raise TypeError(f"Unexpected agent return type: {type(obj)!r}")


ERROR_RE = re.compile(r"^\s*ERROR:\s*([A-Z_]+)\s*:\s*(.*)$", re.S)


def parse_agent_text(text: str) -> AgentResponse:
    m = ERROR_RE.match(text or "")
    if m:
        return AgentResponse(error_code=m.group(1), error_message=m.group(2).strip())
    sql = (text or "").strip().removeprefix("```sql").removeprefix("```").removesuffix("```").strip()
    return AgentResponse(sql=sql)


def detect_mode() -> str:
    forced = os.environ.get("APP_MODE", "").strip().lower()
    if forced in {"demo", "agent", "basic"}:
        return forced
    if (REPO_ROOT / "agent.py").exists() and os.environ.get("DATABASE_URL"):
        return "agent"
    if os.environ.get("DATABASE_URL") and (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        return "basic"
    return "demo"


MODE_LABELS = {
    "demo": ("Demo mode", "Sample data, not connected to the database"),
    "agent": ("Live", "Full agent connected to Postgres"),
    "basic": ("Live (basic)", "Gemini SQL + direct read-only query"),
}


def run_agent(question: str, history: list, on_step: Optional[StepCallback] = None,
              mode: Optional[str] = None) -> AgentResponse:
    mode = mode or detect_mode()
    steps: list[Step] = []

    def _step(tool, args, summary=""):
        steps.append(Step(tool, args or {}, summary))
        if on_step:
            on_step(tool, args or {}, summary)

    t0 = time.perf_counter()
    try:
        if mode == "agent":
            import sys
            sys.path.insert(0, str(REPO_ROOT))
            from agent import run_agent as live_run
            resp = AgentResponse.from_any(live_run(question, history, _step))
        elif mode == "basic":
            resp = _run_basic(question, _step)
        else:
            from demo_data import demo_response
            resp = demo_response(question, _step)
    except Exception as e:
        # show the error in the app instead of crashing
        resp = AgentResponse(error_code="APP_ERROR", error_message=str(e))
    resp.steps = resp.steps or steps
    resp.elapsed = time.perf_counter() - t0
    return resp


# basic mode stuff
MAX_ROWS = 500
TIMEOUT_MS = 15000
WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|merge|create|alter|drop|truncate|grant|revoke|copy|call|do)\b", re.I)


def _run_basic(question: str, step: StepCallback) -> AgentResponse:
    from google import genai
    from google.genai import types

    context = (REPO_ROOT / "AGENT_CONTEXT.md").read_text(encoding="utf-8")
    try:
        client = genai.Client(http_options=types.HttpOptions(
            timeout=60000, retry_options=types.HttpRetryOptions(attempts=1)))
    except Exception:
        client = genai.Client()
    # same models as main.py, plus gemini-4-hydrogen in case the older ones dont work with the key
    models = ["gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-4-hydrogen"]
    if os.environ.get("GEMINI_MODEL"):
        models.insert(0, os.environ["GEMINI_MODEL"])
    text, last_err = None, None
    for name in models:
        try:
            r = client.models.generate_content(
                model=name, contents=question,
                config=types.GenerateContentConfig(system_instruction=context))
            text = r.text
            step("generate_sql", {"model": name}, "SQL drafted")
            break
        except Exception as e:
            last_err = e
            code = getattr(e, "code", None) or type(e).__name__
            step("generate_sql", {"model": name}, f"failed ({code}), trying next model")
    if text is None:
        return AgentResponse(error_code="APP_ERROR", error_message=f"All Gemini models failed. Last error: {str(last_err)[:200]}")

    resp = parse_agent_text(text)
    if resp.error_code:
        return resp

    result = execute_sql(resp.sql)
    step("execute_sql", {"query": resp.sql, "max_rows": MAX_ROWS},
         result.get("error") or f"{result['row_count']} rows in {result['elapsed']:.2f}s"
         + (" (truncated)" if result["truncated"] else ""))
    if "error" in result:
        return AgentResponse(sql=resp.sql, error_code="DB_ERROR", error_message=result["error"])
    resp.rows = result["rows"]

    # run verify_result from tools.py if its there
    try:
        import sys
        sys.path.insert(0, str(REPO_ROOT))
        from tools import verify_result
        resp.verification = verify_result(resp.rows)
        step("verify_result", {}, "passed" if resp.verification.get("passed") else "issues found")
    except Exception:
        pass
    return resp


def execute_sql(sql: str, max_rows: int = MAX_ROWS) -> dict:
    # only allow single select statements, read only, with a timeout
    import psycopg
    from psycopg.rows import dict_row

    body = sql.strip().rstrip(";")
    if ";" in body:
        return {"error": "Only one SQL statement is allowed."}
    if not re.match(r"^\s*(select|with)\b", body, re.I) or WRITE_WORDS.search(body):
        return {"error": "Only read-only SELECT queries can run in this app."}

    t0 = time.perf_counter()
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, connect_timeout=10) as conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
                cur.execute(body)
                rows = cur.fetchmany(max_rows + 1)
            conn.rollback()
    except Exception as e:
        return {"error": str(e).strip().splitlines()[0]}
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    return {"rows": rows, "row_count": len(rows), "truncated": truncated,
            "elapsed": time.perf_counter() - t0}


def load_schema(mode: Optional[str] = None) -> dict:
    # gets tables/columns from the db, falls back to the hardcoded list in demo mode
    mode = mode or detect_mode()
    if mode != "demo":
        try:
            import psycopg
            with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as conn:
                rows = conn.execute(
                    "SELECT table_name, column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema='public' ORDER BY table_name, ordinal_position").fetchall()
            schema: dict = {}
            for t, c, d in rows:
                schema.setdefault(t, []).append((c, d))
            if schema:
                return schema
        except Exception:
            pass
    from demo_data import STATIC_SCHEMA
    return STATIC_SCHEMA
