# Author: Conor (UI)
# connects the streamlit app to the agent code
# every question goes to agent.py, which answers with the tools in tools.py against the real database
# the format agent.py returns is in the README
from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))  # so agent.py and tools.py can be imported

# read DATABASE_URL / GEMINI_API_KEY from a .env file (this folder or any folder above it)
from dotenv import load_dotenv

load_dotenv()

StepCallback = Callable[[str, dict, str], None]

# example questions shown in the sidebar and on the start page
EXAMPLE_QUESTIONS = [
    "Which 10 companies received the most consumer complaints in 2026?",
    "Which 10 stocks had the biggest percent price increase from January to October 2026?",
    "Show Apple's (AAPL) daily closing price and volume for 2026.",
    "List all of the economic series in the database with their units and frequency.",
    "How many companies are incorporated in each state? Show the top 10.",
    "How many consumer complaints were filed in each state in 2026?",
]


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
    def from_dict(cls, obj: dict) -> "AgentResponse":
        return cls(**{k: obj[k] for k in cls.__dataclass_fields__ if k in obj})


def missing_settings() -> list:
    # settings the app needs before it can answer anything
    missing = []
    if not os.environ.get("DATABASE_URL"):
        missing.append("DATABASE_URL")
    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        missing.append("GEMINI_API_KEY")
    return missing


def run_agent(question: str, history: list, on_step: Optional[StepCallback] = None) -> AgentResponse:
    steps: list[Step] = []

    def _step(tool, args, summary=""):
        steps.append(Step(tool, args or {}, summary))
        if on_step:
            on_step(tool, args or {}, summary)

    t0 = time.perf_counter()
    try:
        from agent import run_agent as live_run
        resp = AgentResponse.from_dict(live_run(question, history, _step))
    except Exception as e:
        # show the error in the app instead of crashing
        resp = AgentResponse(error_code="APP_ERROR", error_message=f"{type(e).__name__}: {e}")
    resp.steps = resp.steps or steps
    resp.elapsed = time.perf_counter() - t0
    return resp


def load_schema() -> dict:
    # tables/columns for the sidebar, from get_database_schema in tools.py: {table: [(column, type), ...]}
    import tools

    result = tools.get_database_schema()
    return {t: [(c["name"], c["type"]) for c in info["columns"]] for t, info in result["tables"].items()}
