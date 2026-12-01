# FinScope UI (Streamlit)

Author: Conor (UI) - CSE 412 Group 34

Chat interface for the Group 34 financial database. A user asks a question in plain English,
the AI agent picks tools, writes and runs SQL, and the UI shows the answer, the tool steps,
a chart, the result table, the SQL, and verification/provenance info.

## Run it

From the repo root:

```bash
pip install -r ui/requirements.txt
cd ui
streamlit run app.py
```

(Run it from inside `ui/` so the theme in `.streamlit/config.toml` is picked up.)

The browser opens at http://localhost:8501.

With no environment variables set, it runs in **demo mode** with sample (made-up) data, so the UI
works before the backend is finished.

## Connect to the real database

Set these, then restart:

```bash
export DATABASE_URL="postgresql://USER:PASSWORD@HOST:5432/postgres"   # Supabase connection string
export GEMINI_API_KEY="..."                                            # Google AI Studio key
```

(On Windows PowerShell: `$env:DATABASE_URL="..."`.)

The mode is picked automatically and shown in the sidebar:

| Mode | When | What it does |
|---|---|---|
| Demo | No `DATABASE_URL` | Sample responses |
| Live (basic) | `DATABASE_URL` + `GEMINI_API_KEY` | Uses `AGENT_CONTEXT.md` to get SQL from Gemini (like `main.py`), runs it read-only, calls `verify_result` from `tools.py` if present |
| Live | `agent.py` exists in repo root + `DATABASE_URL` | Full tool-calling agent |

Force one with `APP_MODE=demo|basic|agent`.

## For the backend team: how to plug in the agent

Create `agent.py` in the repo root with:

```python
def run_agent(question: str, history: list[dict], on_step) -> dict:
    # call on_step(tool_name, args_dict, short_summary) each time a tool runs
    return {
        "answer": "...",            # plain-language answer
        "sql": "SELECT ...;",       # last query run
        "rows": [{...}, ...],       # result rows (list of dicts)
        "error_code": None,         # e.g. "AMBIGUOUS_INPUT" (codes from AGENT_CONTEXT.md)
        "error_message": None,
        "verification": {...},      # verify_result() output
        "provenance": [{...}],      # get_provenance() outputs
    }
```

All keys are optional. Returning the raw `main.py` text (SQL or `ERROR: CODE: message`) also works.
Full details are at the top of `ui/backend.py`.

## Files

- `app.py` - the Streamlit interface
- `backend.py` - connects the UI to the agent; picks the mode; read-only SQL runner for basic mode
- `demo_data.py` - sample responses for demo mode (not real data)
- `.streamlit/config.toml` - theme
