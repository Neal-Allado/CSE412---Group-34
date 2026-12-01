"""Agent tools the Gemini model can call:
    get_database_schema, search_metadata, execute_sql   (read-only data access)
    find_dataset, verify_result, get_provenance         (dataset lookup, checks, citations)

Setup:  pip install "psycopg[binary]" python-dotenv
        run meta_schema.sql once (adds data_source, ingestion_run, verification_rule, discrepancy_log)
Use:    config = types.GenerateContentConfig(tools=ALL_TOOLS)

Environment (.env):
    DATABASE_URL   Postgres connection string used by every tool
                   (verify_result writes to discrepancy_log, so it needs INSERT rights;
                   execute_sql stays read-only via its keyword check and a READ ONLY transaction)

The Gemini SDK builds each tool's JSON schema from the function's type hints and
docstring, so keep both accurate.
"""
import json
import math
import os
import re
import time
import uuid
from decimal import Decimal
from typing import Optional

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.rows import dict_row

load_dotenv()

STATEMENT_TIMEOUT = "15s"
MAX_ROWS_HARD_CAP = 200

# ---- Edit these to match what your team actually loaded -----------------------
# Returned by get_database_schema() so the model can state the scope of its answers.
SCOPE_NOTES = [
    "Companies: S&P 500 constituents only (current list, not historical membership).",
    "Complaints: CFPB complaints received from 2021-01-01 onward, matched to S&P 500 "
    "companies by name; unmatched complaint company names are NOT in the database.",
    "Complaints may exclude some product categories (e.g. credit reporting) to fit the "
    "database size limit. Check SELECT DISTINCT product FROM complaint before claiming coverage.",
    "Financial facts come from SEC quarterly Financial Statement Data Sets; companies use "
    "different XBRL tags for the same concept (e.g. revenue).",
]

# Which date column to report coverage for, per table.
DATE_COLUMNS = {
    "filing": "filed_date",
    "price_bar": "trade_date",
    "complaint": "date_received",
    "series_obs": "obs_date",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _db():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


def _clean(x):
    """Make DB values (Decimal, date, ...) JSON-friendly."""
    return json.loads(json.dumps(x, default=lambda v: float(v) if isinstance(v, Decimal) else str(v)))


# ---------------------------------------------------------------------------
# get_database_schema
# ---------------------------------------------------------------------------
def get_database_schema() -> dict:
    """Describe the database: every table with its columns, types, descriptions, primary key,
    foreign keys, exact row count and date coverage, plus notes on what data is in scope.
    Call this FIRST, before writing any SQL. Returns structure only, no data rows."""
    with _db() as conn:
        conn.execute(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'")
        cols = conn.execute("""
            SELECT c.table_name, c.column_name, c.data_type, c.is_nullable,
                   d.description
            FROM information_schema.columns c
            JOIN pg_catalog.pg_class cl ON cl.relname = c.table_name
                 AND cl.relnamespace = 'public'::regnamespace AND cl.relkind = 'r'
            LEFT JOIN pg_catalog.pg_description d
                 ON d.objoid = cl.oid AND d.objsubid = c.ordinal_position
            WHERE c.table_schema = 'public'
            ORDER BY c.table_name, c.ordinal_position
        """).fetchall()
        cons = conn.execute("""
            SELECT conrelid::regclass::text AS tbl, contype,
                   pg_get_constraintdef(oid) AS definition
            FROM pg_constraint
            WHERE connamespace = 'public'::regnamespace AND contype IN ('p', 'f')
        """).fetchall()
        tables: dict = {}
        for r in cols:
            t = tables.setdefault(r["table_name"], {
                "columns": [], "primary_key": None, "foreign_keys": [],
                "row_count": None, "date_coverage": None})
            col = {"name": r["column_name"], "type": r["data_type"]}
            if r["description"]:
                col["description"] = r["description"]
            t["columns"].append(col)
        for r in cons:
            name = r["tbl"].split(".")[-1].strip('"')
            if name not in tables:
                continue
            if r["contype"] == "p":
                tables[name]["primary_key"] = r["definition"]
            else:
                tables[name]["foreign_keys"].append(r["definition"])
        for name in tables:
            # Exact count. If one table is too slow (statement timeout), report null
            # for it instead of failing the whole tool.
            try:
                with conn.transaction():  # savepoint: a failure here doesn't abort later queries
                    tables[name]["row_count"] = conn.execute(
                        sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(name))
                    ).fetchone()["n"]
            except psycopg.Error:
                tables[name]["row_count"] = None
        for tbl, col in DATE_COLUMNS.items():
            if tbl in tables:
                try:
                    with conn.transaction():
                        row = conn.execute(sql.SQL("SELECT min({c}) AS first, max({c}) AS last FROM {t}")
                                           .format(c=sql.Identifier(col), t=sql.Identifier(tbl))).fetchone()
                    tables[tbl]["date_coverage"] = {col: row}
                except psycopg.Error:
                    pass

    return _clean({"ok": True, "tables": tables, "scope_notes": SCOPE_NOTES,
                   "note": "row_count is exact at the time of the call (null means the count timed out)."})


# ---------------------------------------------------------------------------
# search_metadata
# ---------------------------------------------------------------------------
def search_metadata(keywords: str, entity_type: str = "") -> dict:
    """Full-text search over names to map vague terms to exact identifiers before writing SQL.
    Searches XBRL tag labels (entity_type 'tag'), macro series titles ('series') and company
    names ('company'). Use it to turn a word like 'revenue' into the real tag names, or
    'unemployment' into a FRED series_id. Leave entity_type empty to search all three.
    Returns the top matches ranked by relevance."""
    et = (entity_type or "").strip().lower()
    if et not in ("", "tag", "series", "company"):
        return {"ok": False, "error": "entity_type must be '', 'tag', 'series' or 'company'"}
    if not keywords or not keywords.strip():
        return {"ok": False, "error": "keywords is empty"}

    # Every part carries its own aliases: the first part of a UNION names the columns,
    # and any part can be first depending on entity_type.
    parts, params = [], {"kw": keywords.strip()}
    if et in ("", "tag"):
        parts.append("""
            SELECT 'tag' AS entity_type, tag AS id, label AS name,
                   datatype::text AS detail,
                   ts_rank(to_tsvector('english', label), q) AS rank
            FROM (SELECT DISTINCT ON (tag) tag, label, datatype      -- one row per tag:
                  FROM xbrl_tag ORDER BY tag, taxonomy_version DESC) t,  -- latest taxonomy
                 websearch_to_tsquery('english', %(kw)s) q
            WHERE to_tsvector('english', label) @@ q""")
    if et in ("", "series"):
        parts.append("""
            SELECT 'series' AS entity_type, series_id AS id, title AS name,
                   concat_ws(', ', frequency, units, seasonal_adj) AS detail,
                   ts_rank(to_tsvector('english', title), q) AS rank
            FROM macro_series, websearch_to_tsquery('english', %(kw)s) q
            WHERE to_tsvector('english', title) @@ q""")
    if et in ("", "company"):
        parts.append("""
            SELECT 'company' AS entity_type, cik::text AS id, legal_name AS name,
                   sic_code::text AS detail,
                   ts_rank(to_tsvector('english', legal_name), q) AS rank
            FROM company, websearch_to_tsquery('english', %(kw)s) q
            WHERE to_tsvector('english', legal_name) @@ q""")
    query = " UNION ALL ".join(parts) + " ORDER BY rank DESC LIMIT 15"

    with _db() as conn:
        rows = conn.execute(query, params).fetchall()
    for r in rows:
        r["rank"] = round(float(r["rank"]), 4)
    if not rows:
        return {"ok": True, "matches": [],
                "note": "No matches. Try a single simpler word or a synonym (full-text search stems words)."}
    return _clean({"ok": True, "matches": rows})


# ---------------------------------------------------------------------------
# execute_sql
# ---------------------------------------------------------------------------
_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|call|do|"
    r"vacuum|analyze|refresh|reindex|cluster|listen|notify|lock|set|reset|execute|prepare)\b",
    re.IGNORECASE)


def _strip(query: str) -> str:
    """Remove comments and a trailing semicolon."""
    q = re.sub(r"--[^\n]*", " ", query)
    q = re.sub(r"/\*.*?\*/", " ", q, flags=re.S)
    return q.strip().rstrip(";").strip()


def _validate_select(query: str) -> Optional[str]:
    """Second layer of defense (the read-only role is the first). Returns an error or None."""
    q = _strip(query)
    if not q:
        return "Empty query."
    if ";" in q:
        return "Only a single statement is allowed (no semicolons)."
    if not re.match(r"(?is)^\s*(select|with)\b", q):
        return "Only SELECT queries (optionally starting with WITH) are allowed."
    m = _FORBIDDEN.search(q)
    if m:
        return f"Keyword '{m.group(0)}' is not allowed. This tool is read-only."
    return None


def execute_sql(query: str, max_rows: int = 50) -> dict:
    """Run ONE read-only PostgreSQL SELECT (or WITH ... SELECT) and return the rows as JSON.
    This is the only tool that returns real data. Always use get_database_schema first so column
    names are right. Use LIMIT, aggregates and filters rather than pulling raw tables.
    max_rows caps the rows returned (default 50, hard maximum 200). The result includes
    row_count, elapsed_ms and a 'truncated' flag; if truncated is true you saw only part of
    the answer and must say so. On a SQL error the message is returned so you can fix the query."""
    err = _validate_select(query)
    if err:
        return {"ok": False, "error": err}
    limit = max(1, min(int(max_rows), MAX_ROWS_HARD_CAP))
    wrapped = f"SELECT * FROM ({_strip(query)}) AS q LIMIT {limit + 1}"
    t0 = time.time()
    try:
        with _db() as conn:
            with conn.transaction():
                conn.execute("SET TRANSACTION READ ONLY")
                conn.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")
                cur = conn.execute(wrapped)
                rows = cur.fetchall()
                columns = [d.name for d in cur.description]
    except psycopg.Error as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e).strip()[:600]}"}
    truncated = len(rows) > limit
    rows = rows[:limit]
    return {"ok": True, "columns": columns, "rows": _clean(rows), "row_count": len(rows),
            "truncated": truncated, "elapsed_ms": int((time.time() - t0) * 1000)}


# ---------------------------------------------------------------------------
# find_dataset
# ---------------------------------------------------------------------------
def find_dataset(description: str) -> dict:
    """Find which data source and tables hold the data needed for a question.

    Args:
        description: Plain-English description of the data needed,
            e.g. "consumer complaints by company" or "quarterly GDP revisions".

    Returns:
        {"matches": [{"source_id", "name", "access_method", "tables": {table: ["col type", ...]}}]}
        best match first.
    """
    words = {w.strip(".,?!").rstrip("s") for w in description.lower().split()}
    words = {w for w in words if len(w) > 2}
    matches = []
    with _db() as db:
        for s in db.execute("SELECT * FROM data_source").fetchall():
            text = " ".join([s["name"], s["description"], *s["keywords"], *s["tables"]]).lower()
            score = sum(w in text for w in words)
            if score:
                tables = {}
                for t in s["tables"]:
                    cols = db.execute(
                        "SELECT column_name, data_type FROM information_schema.columns "
                        "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position", (t,))
                    tables[t] = [f"{c['column_name']} {c['data_type']}" for c in cols]
                matches.append({"source_id": s["source_id"], "name": s["name"],
                                "access_method": s["access_method"], "tables": tables, "score": score})
    matches.sort(key=lambda m: -m["score"])
    return _clean({"matches": matches})


# ---------------------------------------------------------------------------
# verify_result
# ---------------------------------------------------------------------------
def verify_result(result: list, rule_name: str = None) -> dict:
    """Sanity-check a prior execute_sql result, and optionally re-run a stored comparison.

    Checks that the result is not empty, has no all-NULL columns, and has no NaN or
    absurdly large numbers. With rule_name, also re-runs a stored comparison from the
    verification_rule table: 'balance_sheet_identity' (Assets vs Liabilities + Equity),
    'vintage_revision' (first vs latest value of a macro series), or 'ohlc_consistent'
    (daily price bars). Findings are written to the discrepancy_log table.

    Args:
        result: Rows returned by execute_sql, as a list of dicts.
        rule_name: Optional stored rule name.

    Returns:
        {"passed": bool, "problems": [...], "mismatches": [first 20], "check_id": str}
        Look up details in SQL: SELECT * FROM discrepancy_log WHERE check_id = '<check_id>'
    """
    rows = result.get("rows", []) if isinstance(result, dict) else result
    problems = []
    if not rows:
        problems.append("Result is empty.")
    for col in (rows[0] if rows else {}):
        vals = [r[col] for r in rows if r.get(col) is not None]
        nums = [float(v) for v in vals if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)]
        if not vals:
            problems.append(f"Column '{col}' is all NULL.")
        if any(math.isnan(n) or math.isinf(n) for n in nums):
            problems.append(f"Column '{col}' has NaN or infinity.")
        if any(abs(n) > 1e15 for n in nums):
            problems.append(f"Column '{col}' has implausibly large values (unit error?).")

    mismatches = []
    check_id = str(uuid.uuid4())
    with _db() as db:
        if rule_name:
            rule = db.execute("SELECT * FROM verification_rule WHERE rule_name=%s", (rule_name,)).fetchone()
            if not rule:
                return {"error": f"Unknown rule '{rule_name}'."}
            tol = float(rule["tolerance_rel"])
            filters = {"cik": None, "ticker": None, "series_id": None}
            for r in db.execute(rule["comparison_sql"], filters).fetchall():
                if r["expected"] is None or r["actual"] is None:
                    continue
                if abs(r["actual"] - r["expected"]) > tol * max(abs(r["expected"]), 1e-9):
                    mismatches.append({"record_key": r["record_key"],
                                       "expected": r["expected"], "actual": r["actual"]})

        sql = ("INSERT INTO discrepancy_log (check_id, rule_name, status, record_key, expected, actual, note) "
               "VALUES (%s, %s, %s, %s, %s, %s, %s)")
        for p in problems:
            db.execute(sql, (check_id, "generic_checks", "fail", None, None, None, p))
        for m in mismatches[:100]:
            db.execute(sql, (check_id, rule_name, "fail", m["record_key"], m["expected"], m["actual"], None))
        if not problems and not mismatches:
            db.execute(sql, (check_id, rule_name or "generic_checks", "pass", None, None, None, None))

    return _clean({"passed": not problems and not mismatches, "problems": problems,
                   "mismatches": mismatches[:20], "mismatch_count": len(mismatches), "check_id": check_id})


# ---------------------------------------------------------------------------
# get_provenance
# ---------------------------------------------------------------------------
def get_provenance(table: str, record_id: str) -> dict:
    """Trace a record back to its source: record -> ingestion_run -> data_source.

    Use this for any number you report so it can be cited.

    Args:
        table: Table name, e.g. 'complaint', 'financial_fact', 'series_obs'.
        record_id: Primary key value. For a composite key, join the parts in key order
            with '|', e.g. 'JPM|2024-03-01' for price_bar.

    Returns:
        {"record": {...}, "source": {...}, "ingestion_run": {...}}
        The ingestion run is the latest one logged for the table's source.
    """
    with _db() as db:
        # Only tables registered in data_source are allowed (also keeps the table name safe).
        source = db.execute("SELECT * FROM data_source WHERE %s = ANY(tables)", (table,)).fetchone()
        if not source:
            return {"error": f"Unknown table '{table}'."}
        pk = [r["column_name"] for r in db.execute(
            "SELECT kcu.column_name FROM information_schema.table_constraints tc "
            "JOIN information_schema.key_column_usage kcu USING (constraint_name, table_schema) "
            "WHERE tc.table_schema='public' AND tc.table_name=%s AND tc.constraint_type='PRIMARY KEY' "
            "ORDER BY kcu.ordinal_position", (table,))]
        key = str(record_id).split("|")
        if len(key) != len(pk):
            return {"error": f"'{table}' key is {pk}; give {len(pk)} value(s) joined by '|'."}
        where = " AND ".join(f'"{c}"::text = %s' for c in pk)
        record = db.execute(f'SELECT * FROM public."{table}" WHERE {where}', key).fetchone()
        if not record:
            return {"error": "Record not found."}
        run = db.execute("SELECT * FROM ingestion_run WHERE source_id=%s ORDER BY started_at DESC LIMIT 1",
                         (source["source_id"],)).fetchone()
    return _clean({"record": record,
                   "source": {k: source[k] for k in ("source_id", "name", "access_method", "base_url")},
                   "ingestion_run": run or "No ingestion_run logged for this source yet."})


# The list handed to Gemini. Order does not matter.
ALL_TOOLS = [get_database_schema, search_metadata, execute_sql,
             find_dataset, verify_result, get_provenance]
