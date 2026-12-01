# Author: Conor (UI)
# fake responses for demo mode so we can test the ui without the database
# the numbers are randomly generated, not real data
from __future__ import annotations

import random
import time
from datetime import date, timedelta

from backend import AgentResponse

STATIC_SCHEMA = {
    "company": [("cik", "varchar(10)"), ("legal_name", "varchar(200)"), ("sic_code", "int2"),
                ("state_incorp", "char(2)")],
    "filing": [("accession_no", "varchar(20)"), ("cik", "varchar(10)"), ("form_type", "varchar(10)"),
               ("fiscal_year", "int2"), ("fiscal_period", "varchar(2)"), ("filed_date", "date"),
               ("period_end", "date")],
    "xbrl_tag": [("tag", "varchar(256)"), ("taxonomy_version", "varchar(20)"), ("label", "text"),
                 ("datatype", "varchar(30)"), ("balance_type", "char(1)")],
    "financial_fact": [("accession_no", "varchar(20)"), ("tag", "varchar(256)"),
                       ("taxonomy_version", "varchar(20)"), ("unit", "varchar(20)"),
                       ("period_start", "date"), ("period_end", "date"), ("qtrs", "int2"),
                       ("value", "numeric(28,4)")],
    "security": [("ticker", "varchar(6)"), ("cik", "varchar(10)"), ("exchange", "varchar(8)"),
                 ("class_label", "varchar(8)")],
    "price_bar": [("ticker", "varchar(6)"), ("trade_date", "date"), ("open", "float4"),
                  ("high", "float4"), ("low", "float4"), ("close", "float4"), ("volume", "int4")],
    "company_alias": [("alias_id", "int8"), ("alias_text", "text"), ("cik", "varchar(10)"),
                      ("match_method", "text"), ("confidence", "numeric(4,3)")],
    "complaint": [("complaint_id", "int8"), ("alias_id", "int8"), ("date_received", "date"),
                  ("product", "text"), ("issue", "text"), ("state", "text"),
                  ("source_name", "text"), ("loaded_at", "timestamptz")],
    "macro_series": [("series_id", "text"), ("source_id", "text"), ("title", "text"),
                     ("units", "text"), ("seasonal_adj", "text"), ("frequency", "text")],
    "series_obs": [("series_id", "text"), ("obs_date", "date"), ("vintage_date", "date"),
                   ("value", "numeric")],
    "data_source": [("source_id", "text"), ("name", "text"), ("description", "text"),
                    ("keywords", "text[]"), ("tables", "text[]"), ("access_method", "text"),
                    ("base_url", "text")],
    "ingestion_run": [("run_id", ""), ("source_id", "text"), ("started_at", "timestamptz")],
    "verification_rule": [("rule_name", "text"), ("comparison_sql", "text"),
                          ("tolerance_rel", "numeric")],
    "discrepancy_log": [("check_id", "uuid"), ("rule_name", "text"), ("status", "text"),
                        ("record_key", "text"), ("expected", "numeric"), ("actual", "numeric"),
                        ("note", "text")],
}

EXAMPLE_QUESTIONS = [
    "Which 10 companies received the most consumer complaints in 2026?",
    "Which 10 stocks had the biggest percent price increase from January to October 2026?",
    "Show Apple's (AAPL) daily closing price and volume for 2026.",
    "List all of the economic series in the database with their units and frequency.",
    "How many companies are incorporated in each state? Show the top 10.",
    "How many consumer complaints were filed in each state in 2026?",
]

DELAY = 0.45


def _pause():
    time.sleep(DELAY)


def demo_response(question: str, step) -> AgentResponse:
    q = question.lower()
    rnd = random.Random(sum(map(ord, q)))

    if any(w in q for w in ("delete", "drop ", "update ", "insert", "truncate")):
        _pause()
        return AgentResponse(error_code="PROHIBITED_OPERATION",
                             error_message="This application only reads data; it can't change or delete records.")
    if any(w in q for w in ("weather", "recipe", "joke", "poem")):
        _pause()
        return AgentResponse(error_code="OUT_OF_SCOPE",
                             error_message="The request isn't related to the financial database.")
    if "ceo" in q or "executive" in q or "employee" in q:
        _pause()
        return AgentResponse(error_code="SCHEMA_MISMATCH",
                             error_message="The database does not contain information about company executives or employees.")

    if "complaint" in q and "compan" in q:
        return _top_complaint_companies(step, rnd)
    if "complaint" in q and "state" in q:
        return _complaints_by_state(step, rnd)
    if "incorporated" in q:
        return _incorporation_states(step, rnd)
    if "economic series" in q or "series in the database" in q:
        return _series_list(step)
    if "increase" in q or "gain" in q:
        return _top_gainers(step, rnd)
    if "growth above" in q or ("revenue growth" in q):
        return _revenue_growth(step, rnd)
    if "10-k" in q or "10k" in q:
        return _tenk_vs_tenq(step, rnd)
    if "bank" in q and "complaint" in q:
        return _bank_complaints(step, rnd)
    if "gdp" in q and ("estimate" in q or "revision" in q):
        return _gdp_revisions(step, rnd)
    if "gdp" in q and ("stock" in q or "return" in q):
        return _stocks_vs_gdp(step, rnd)
    if "price" in q or "close" in q or "closing" in q:
        return _daily_prices(step, rnd, q)
    if "complaint" in q:
        return _complaints_by_product(step, rnd)

    _pause()
    return AgentResponse(error_code="AMBIGUOUS_INPUT",
                         error_message="It's not clear which company, metric, or time period you mean.")


def _sql_step(step, sql, n):
    _pause()
    step("execute_sql", {"query": sql, "max_rows": 500}, f"{n} rows in 0.{random.randint(10, 90)}s")
    return sql


def _verify(step):
    _pause()
    step("verify_result", {"rule_name": None}, "passed, no empty columns or weird values")
    return {"passed": True, "problems": [], "mismatch_count": 0}


def _revenue_growth(step, rnd):
    _pause(); step("search_metadata", {"keywords": "revenue"}, "best match: xbrl_tag 'Revenues'")
    _pause(); step("get_database_schema", {}, "10 tables, 9 foreign keys")
    sql = """WITH q AS (
  SELECT f.cik, ff.period_end, ff.value,
         LAG(ff.value) OVER (PARTITION BY f.cik ORDER BY ff.period_end) AS prev_value
  FROM financial_fact ff
  JOIN filing f ON f.accession_no = ff.accession_no
  WHERE ff.tag = 'Revenues' AND ff.qtrs = 1 AND ff.unit = 'USD'
)
SELECT c.legal_name, s.ticker, q.prev_value AS prior_qtr_revenue,
       q.value AS last_qtr_revenue,
       ROUND(100 * (q.value - q.prev_value) / NULLIF(q.prev_value, 0), 1) AS growth_pct
FROM q
JOIN company c ON c.cik = q.cik
JOIN security s ON s.cik = c.cik
WHERE q.period_end = (SELECT MAX(period_end) FROM q)
  AND (q.value - q.prev_value) / NULLIF(q.prev_value, 0) > 0.20
ORDER BY growth_pct DESC;"""
    names = [("NVIDIA Corp", "NVDA"), ("Palantir Technologies Inc", "PLTR"), ("Super Micro Computer Inc", "SMCI"),
             ("Broadcom Inc", "AVGO"), ("Vistra Corp", "VST"), ("Axon Enterprise Inc", "AXON"),
             ("Arista Networks Inc", "ANET")]
    rows = []
    for n, t in names:
        prev = rnd.uniform(1.2e9, 30e9)
        g = rnd.uniform(0.205, 0.62)
        rows.append({"legal_name": n, "ticker": t, "prior_qtr_revenue": round(prev),
                     "last_qtr_revenue": round(prev * (1 + g)), "growth_pct": round(100 * g, 1)})
    rows.sort(key=lambda r: -r["growth_pct"])
    _sql_step(step, sql, len(rows))
    return AgentResponse(
        answer=f"{len(rows)} companies grew quarterly revenue by more than 20% versus the prior quarter. "
               f"{rows[0]['legal_name']} led with {rows[0]['growth_pct']}% growth.",
        sql=sql, rows=rows, verification=_verify(step))


def _tenk_vs_tenq(step, rnd):
    _pause(); step("search_metadata", {"keywords": "revenue 10-K 10-Q"}, "xbrl_tag 'Revenues'; filing.form_type")
    sql = """WITH annual AS (
  SELECT f.cik, f.fiscal_year, ff.value AS tenk_revenue
  FROM financial_fact ff JOIN filing f USING (accession_no)
  WHERE f.form_type = '10-K' AND ff.tag = 'Revenues' AND ff.qtrs = 4
), quarterly AS (
  SELECT f.cik, f.fiscal_year, SUM(ff.value) AS sum_10q_revenue, COUNT(*) AS n_qtrs
  FROM financial_fact ff JOIN filing f USING (accession_no)
  WHERE f.form_type = '10-Q' AND ff.tag = 'Revenues' AND ff.qtrs = 1
  GROUP BY f.cik, f.fiscal_year
)
SELECT c.legal_name, a.fiscal_year, a.tenk_revenue, q.sum_10q_revenue,
       a.tenk_revenue - q.sum_10q_revenue AS q4_implied_or_gap
FROM annual a JOIN quarterly q USING (cik, fiscal_year)
JOIN company c USING (cik)
WHERE q.n_qtrs = 3
ORDER BY ABS(a.tenk_revenue - q.sum_10q_revenue) DESC
LIMIT 25;"""
    names = ["General Electric Co", "Boeing Co", "Intel Corp", "Walgreens Boots Alliance", "Paramount Global"]
    rows = []
    for n in names:
        k = rnd.uniform(15e9, 80e9)
        s = k * rnd.uniform(0.70, 0.78)
        rows.append({"legal_name": n, "fiscal_year": 2025, "tenk_revenue": round(k),
                     "sum_10q_revenue": round(s), "q4_implied_or_gap": round(k - s)})
    _sql_step(step, sql, len(rows))
    _pause(); step("verify_result", {"rule_name": "balance_sheet_identity"}, "2 mismatches logged")
    return AgentResponse(
        answer="10-Ks cover four quarters but companies only file three 10-Qs, so the gap is usually the "
               "implied Q4. The rows below have the largest gaps; 2 were flagged in the discrepancy log.",
        sql=sql, rows=rows,
        verification={"passed": False, "problems": [], "mismatch_count": 2,
                      "mismatches": [{"record_key": "0000012927|2025", "expected": 66.5e9, "actual": 64.9e9}]})


def _bank_complaints(step, rnd):
    _pause(); step("find_dataset", {"description": "consumer complaints by bank"}, "CFPB complaints, SEC EDGAR")
    _pause(); step("search_metadata", {"keywords": "deposits"}, "xbrl_tag 'Deposits'")
    sql = """WITH comp AS (
  SELECT ca.cik,
         COUNT(*) FILTER (WHERE date_received >= '2025-01-01') AS recent,
         COUNT(*) FILTER (WHERE date_received <  '2025-01-01') AS earlier
  FROM complaint cp JOIN company_alias ca USING (alias_id)
  GROUP BY ca.cik
), dep AS (
  SELECT f.cik,
         MAX(ff.value) FILTER (WHERE ff.period_end >= '2025-12-31') AS dep_now,
         MAX(ff.value) FILTER (WHERE ff.period_end <  '2025-01-01') AS dep_then
  FROM financial_fact ff JOIN filing f USING (accession_no)
  WHERE ff.tag = 'Deposits'
  GROUP BY f.cik
)
SELECT c.legal_name,
       ROUND(100.0 * (recent - earlier) / NULLIF(earlier, 0), 1) AS complaint_growth_pct,
       ROUND(100.0 * (dep_now - dep_then) / NULLIF(dep_then, 0), 1) AS deposit_growth_pct
FROM comp JOIN dep USING (cik) JOIN company c USING (cik)
WHERE c.sic_code BETWEEN 6020 AND 6029
ORDER BY complaint_growth_pct - deposit_growth_pct DESC;"""
    names = ["Capital One Financial", "Wells Fargo & Co", "Citigroup Inc", "Bank of America Corp",
             "JPMorgan Chase & Co", "U.S. Bancorp", "PNC Financial Services", "Truist Financial"]
    rows = [{"legal_name": n, "complaint_growth_pct": round(rnd.uniform(-5, 45), 1),
             "deposit_growth_pct": round(rnd.uniform(-3, 9), 1)} for n in names]
    rows.sort(key=lambda r: -(r["complaint_growth_pct"] - r["deposit_growth_pct"]))
    _sql_step(step, sql, len(rows))
    faster = [r for r in rows if r["complaint_growth_pct"] > r["deposit_growth_pct"]]
    return AgentResponse(
        answer=f"{len(faster)} of {len(rows)} banks saw complaint volume grow faster than deposits. "
               "Complaint counts measure volume, not customer satisfaction.",
        sql=sql, rows=rows, verification=_verify(step))


def _gdp_revisions(step, rnd):
    _pause(); step("search_metadata", {"keywords": "gdp quarterly", "entity_type": "macro_series"},
                   "macro_series 'GDP' (Billions of Dollars, quarterly, SAAR)")
    sql = """WITH v AS (
  SELECT obs_date, value, vintage_date,
         ROW_NUMBER() OVER (PARTITION BY obs_date ORDER BY vintage_date)      AS first_v,
         ROW_NUMBER() OVER (PARTITION BY obs_date ORDER BY vintage_date DESC) AS last_v
  FROM series_obs WHERE series_id = 'GDP' AND obs_date >= '2021-01-01'
)
SELECT obs_date AS quarter,
       MAX(value) FILTER (WHERE first_v = 1) AS initial_estimate,
       MAX(value) FILTER (WHERE last_v = 1)  AS latest_estimate,
       MAX(value) FILTER (WHERE last_v = 1) - MAX(value) FILTER (WHERE first_v = 1) AS revision
FROM v GROUP BY obs_date ORDER BY obs_date;"""
    rows, level, d = [], 22000.0, date(2021, 1, 1)
    while d <= date(2026, 4, 1):
        level *= 1 + rnd.uniform(0.008, 0.022)
        init = level * (1 - rnd.uniform(-0.006, 0.012))
        rows.append({"quarter": d.isoformat(), "initial_estimate": round(init, 1),
                     "latest_estimate": round(level, 1), "revision": round(level - init, 1)})
        d = date(d.year + (d.month + 2) // 12, (d.month + 2) % 12 + 1, 1)
    _sql_step(step, sql, len(rows))
    avg = sum(abs(r["revision"]) for r in rows) / len(rows)
    _pause(); step("get_provenance", {"table": "series_obs", "record_id": "GDP|2021-01-01|2021-04-29"},
                   "FRED/ALFRED, ingestion run logged")
    return AgentResponse(
        answer=f"Across {len(rows)} quarters, the latest GDP estimate differed from the first estimate "
               f"by about ${avg:,.0f}B on average (seasonally adjusted annual rate).",
        sql=sql, rows=rows, verification=_verify(step),
        provenance=[{"source": {"source_id": "fred", "name": "FRED / ALFRED", "access_method": "API",
                                "base_url": "https://api.stlouisfed.org/fred/"},
                     "record": {"series_id": "GDP", "obs_date": "2021-01-01", "vintage_date": "2021-04-29"}}])


def _stocks_vs_gdp(step, rnd):
    _pause(); step("search_metadata", {"keywords": "gdp growth"}, "macro_series 'A191RL1Q225SBEA'")
    _pause(); step("get_database_schema", {}, "price_bar, series_obs")
    sql = """WITH qp AS (
  SELECT ticker, DATE_TRUNC('quarter', trade_date)::date AS quarter,
         (ARRAY_AGG(close ORDER BY trade_date))[1]      AS first_close,
         (ARRAY_AGG(close ORDER BY trade_date DESC))[1] AS last_close
  FROM price_bar WHERE ticker IN ('AAPL', 'JPM', 'WMT')
  GROUP BY ticker, quarter
), gdp AS (
  SELECT DISTINCT ON (obs_date) obs_date AS quarter, value AS gdp_growth_pct
  FROM series_obs WHERE series_id = 'A191RL1Q225SBEA'
  ORDER BY obs_date, vintage_date DESC
)
SELECT g.quarter, g.gdp_growth_pct,
       ROUND(100 * MAX(last_close / first_close - 1) FILTER (WHERE ticker = 'AAPL')::numeric, 1) AS aapl_return_pct,
       ROUND(100 * MAX(last_close / first_close - 1) FILTER (WHERE ticker = 'JPM')::numeric, 1)  AS jpm_return_pct,
       ROUND(100 * MAX(last_close / first_close - 1) FILTER (WHERE ticker = 'WMT')::numeric, 1)  AS wmt_return_pct
FROM gdp g JOIN qp USING (quarter)
GROUP BY g.quarter, g.gdp_growth_pct ORDER BY g.quarter;"""
    rows, d = [], date(2021, 1, 1)
    while d <= date(2026, 7, 1):
        g = round(rnd.uniform(-1.5, 5.5), 1)
        rows.append({"quarter": d.isoformat(), "gdp_growth_pct": g,
                     "aapl_return_pct": round(g * 1.4 + rnd.uniform(-9, 9), 1),
                     "jpm_return_pct": round(g * 1.6 + rnd.uniform(-8, 8), 1),
                     "wmt_return_pct": round(-g * 0.4 + rnd.uniform(-4, 6), 1)})
        d = date(d.year + (d.month + 2) // 12, (d.month + 2) % 12 + 1, 1)
    _sql_step(step, sql, len(rows))
    return AgentResponse(
        answer="WMT tended to hold up in quarters with weak or negative GDP growth, while AAPL and JPM moved "
               "more closely with the economy. This is correlation, not causation.",
        sql=sql, rows=rows, verification=_verify(step))


def _daily_prices(step, rnd, q):
    ticker = next((t for t in ("AAPL", "MSFT", "JPM", "WMT", "NVDA") if t.lower() in q), "AAPL")
    if "apple" in q:
        ticker = "AAPL"
    _pause(); step("search_metadata", {"keywords": ticker, "entity_type": "security"}, f"security '{ticker}'")
    sql = f"""SELECT trade_date, close, volume
FROM price_bar
WHERE ticker = '{ticker}' AND trade_date >= '2026-01-01'
ORDER BY trade_date;"""
    rows, price, d = [], rnd.uniform(150, 250), date(2026, 1, 2)
    while d <= date(2026, 10, 21):
        if d.weekday() < 5:
            price *= 1 + rnd.gauss(0.0006, 0.015)
            rows.append({"trade_date": d.isoformat(), "close": round(price, 2),
                         "volume": int(rnd.uniform(35e6, 90e6))})
        d += timedelta(days=1)
    _sql_step(step, sql, len(rows))
    chg = 100 * (rows[-1]["close"] / rows[0]["close"] - 1)
    return AgentResponse(
        answer=f"{ticker} closed at ${rows[-1]['close']:.2f} on {rows[-1]['trade_date']}, "
               f"{'up' if chg >= 0 else 'down'} {abs(chg):.1f}% from the first trading day of 2026.",
        sql=sql, rows=rows, verification=_verify(step))


def _complaints_by_product(step, rnd):
    _pause(); step("find_dataset", {"description": "consumer complaints"}, "CFPB complaint database")
    sql = """SELECT product, COUNT(DISTINCT complaint_id) AS complaints
FROM complaint
GROUP BY product
ORDER BY complaints DESC
LIMIT 10;"""
    prods = ["Credit reporting", "Debt collection", "Checking or savings account", "Credit card",
             "Mortgage", "Money transfer", "Vehicle loan or lease", "Student loan"]
    rows = sorted(({"product": p, "complaints": int(rnd.uniform(2e3, 9e4))} for p in prods),
                  key=lambda r: -r["complaints"])
    _sql_step(step, sql, len(rows))
    return AgentResponse(answer=f"{rows[0]['product']} has the most complaints in the database.",
                         sql=sql, rows=rows, verification=_verify(step))


def _top_complaint_companies(step, rnd):
    sql = """SELECT c.legal_name, COUNT(DISTINCT cp.complaint_id) AS complaints
FROM complaint cp
JOIN company_alias ca ON ca.alias_id = cp.alias_id
JOIN company c ON c.cik = ca.cik
WHERE cp.date_received >= '2026-01-01'
GROUP BY c.legal_name
ORDER BY complaints DESC
LIMIT 10;"""
    names = ["Equifax Inc", "TransUnion", "Experian", "Capital One Financial", "JPMorgan Chase & Co",
             "Bank of America Corp", "Wells Fargo & Co", "Citigroup Inc", "Synchrony Financial",
             "American Express Co"]
    rows = sorted(({"legal_name": n, "complaints": int(rnd.uniform(3e3, 6e4))} for n in names),
                  key=lambda r: -r["complaints"])
    _sql_step(step, sql, len(rows))
    return AgentResponse(answer=f"{rows[0]['legal_name']} received the most complaints in 2026.",
                         sql=sql, rows=rows, verification=_verify(step))


def _complaints_by_state(step, rnd):
    sql = """SELECT state, COUNT(DISTINCT complaint_id) AS complaints
FROM complaint
WHERE date_received >= '2026-01-01' AND state IS NOT NULL
GROUP BY state
ORDER BY complaints DESC
LIMIT 15;"""
    states = ["CA", "FL", "TX", "GA", "NY", "IL", "PA", "NC", "NJ", "OH", "AZ", "VA", "MD", "MI", "WA"]
    rows = sorted(({"state": s, "complaints": int(rnd.uniform(4e3, 7e4))} for s in states),
                  key=lambda r: -r["complaints"])
    _sql_step(step, sql, len(rows))
    return AgentResponse(answer=f"{rows[0]['state']} had the most complaints in 2026.",
                         sql=sql, rows=rows, verification=_verify(step))


def _incorporation_states(step, rnd):
    sql = """SELECT state_incorp, COUNT(*) AS companies
FROM company
WHERE state_incorp IS NOT NULL
GROUP BY state_incorp
ORDER BY companies DESC
LIMIT 10;"""
    counts = [("DE", 330), ("MD", 22), ("NY", 14), ("OH", 11), ("PA", 10), ("VA", 9), ("NC", 8),
              ("TX", 7), ("MN", 7), ("NJ", 6)]
    rows = [{"state_incorp": s, "companies": n + rnd.randint(-2, 2)} for s, n in counts]
    _sql_step(step, sql, len(rows))
    return AgentResponse(answer="Most companies in the database are incorporated in Delaware.",
                         sql=sql, rows=rows, verification=_verify(step))


def _series_list(step):
    sql = """SELECT series_id, title, units, frequency, seasonal_adj
FROM macro_series
ORDER BY series_id;"""
    rows = [
        {"series_id": "GDP", "title": "Gross Domestic Product", "units": "Billions of Dollars",
         "frequency": "Quarterly", "seasonal_adj": "SAAR"},
        {"series_id": "UNRATE", "title": "Unemployment Rate", "units": "Percent",
         "frequency": "Monthly", "seasonal_adj": "SA"},
        {"series_id": "CPIAUCSL", "title": "Consumer Price Index for All Urban Consumers",
         "units": "Index 1982-1984=100", "frequency": "Monthly", "seasonal_adj": "SA"},
        {"series_id": "FEDFUNDS", "title": "Federal Funds Effective Rate", "units": "Percent",
         "frequency": "Monthly", "seasonal_adj": "NSA"},
    ]
    _sql_step(step, sql, len(rows))
    return AgentResponse(answer=f"There are {len(rows)} economic series in the database.",
                         sql=sql, rows=rows)


def _top_gainers(step, rnd):
    sql = """WITH p AS (
  SELECT ticker,
         (ARRAY_AGG(close ORDER BY trade_date))[1] AS first_close,
         (ARRAY_AGG(close ORDER BY trade_date DESC))[1] AS last_close
  FROM price_bar
  WHERE trade_date BETWEEN '2026-01-01' AND '2026-10-31'
  GROUP BY ticker
)
SELECT ticker, first_close, last_close,
       ROUND((100 * (last_close - first_close) / NULLIF(first_close, 0))::numeric, 1) AS pct_change
FROM p
ORDER BY pct_change DESC
LIMIT 10;"""
    tickers = ["PLTR", "NVDA", "VST", "AVGO", "AXON", "ANET", "GE", "NRG", "TPR", "UBER"]
    rows = []
    for t in tickers:
        a = rnd.uniform(40, 400)
        g = rnd.uniform(0.25, 1.4)
        rows.append({"ticker": t, "first_close": round(a, 2), "last_close": round(a * (1 + g), 2),
                     "pct_change": round(100 * g, 1)})
    rows.sort(key=lambda r: -r["pct_change"])
    _sql_step(step, sql, len(rows))
    return AgentResponse(answer=f"{rows[0]['ticker']} had the biggest gain, up {rows[0]['pct_change']}%.",
                         sql=sql, rows=rows, verification=_verify(step))
