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

The app always answers from the real database, using the agent in `agent.py` and the tools in
`tools.py`. It needs two settings; if either is missing, the app shows which one and stops.

## Connect to the database

Put these in a `.env` file (in the repo folder or any folder above it), then restart:

```
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/postgres   # Supabase connection string
GEMINI_API_KEY=...                                           # Google AI Studio key
GEMINI_MODEL=...                                             # optional, tried first
```

You can also set them in the terminal instead (PowerShell: `$env:DATABASE_URL="..."`).

## How it connects to the agent

`backend.py` sends every question to `run_agent` in `agent.py` (repo root), which returns:

```python
def run_agent(question: str, history: list[dict], on_step) -> dict:
    # calls on_step(tool_name, args_dict, short_summary) each time a tool runs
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

All keys are optional. The sidebar schema comes from `get_database_schema()` in `tools.py`.

## Files

- `app.py` - the Streamlit interface
- `backend.py` - sends questions to `agent.py`, loads the schema, holds the example questions
- `.streamlit/config.toml` - theme
