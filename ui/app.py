# CSE 412 Group 34 - Streamlit UI for the database agent
# Author: Conor (UI)
# run with: streamlit run app.py (from inside the ui folder)
from __future__ import annotations

import io

import pandas as pd
import streamlit as st

from backend import EXAMPLE_QUESTIONS, AgentResponse, Step, load_schema, missing_settings, run_agent

st.set_page_config(page_title="FinScope - Group 34", layout="wide")

# custom css so it looks a little cleaner than default streamlit
st.markdown("""
<style>
  .block-container {padding-top: 2rem; max-width: 1150px;}
  .hero h1 {font-size: 2.1rem; margin-bottom: .2rem;}
  .hero p  {color: #6b7280; font-size: 1.02rem; margin-top: 0;}
  .src-card {border: 1px solid rgba(128,128,128,.25); border-radius: 12px; padding: .8rem 1rem;
             height: 100%;}
  .src-card b {font-size: .95rem;} .src-card span {color: #6b7280; font-size: .85rem;}
  .step {font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .85rem;
         padding: .15rem 0;}
  .step .tool {color: #2563eb; font-weight: 600;} .step .sum {color: #6b7280;}
  .pill {display:inline-block; padding:.1rem .55rem; border-radius:999px; font-size:.78rem;
         font-weight:600; margin-right:.35rem;}
  .pill-ok {background:#dcfce7; color:#166534;} .pill-warn {background:#fef3c7; color:#92400e;}
  .pill-info {background:#e0e7ff; color:#3730a3;}
  [data-testid="stSidebar"] .stButton button {text-align:left; justify-content:flex-start;
         font-size:.85rem; white-space:normal; height:auto; padding:.45rem .7rem;}
</style>
""", unsafe_allow_html=True)

# friendly messages for the error codes in AGENT_CONTEXT.md
ERRORS = {
    "AMBIGUOUS_INPUT": ("I need a bit more detail",
                        "Try naming the company or ticker, the metric, and the time period."),
    "SCHEMA_MISMATCH": ("That data isn't in our database",
                        "We have SEC filings and financials, daily stock prices, FRED economic series, "
                        "and CFPB consumer complaints."),
    "OUT_OF_SCOPE": ("That's outside what this app covers",
                     "Ask about companies, stocks, financial statements, the economy, or complaints."),
    "PROHIBITED_OPERATION": ("This app is read-only",
                             "You can look up and analyze data, but nothing can be added, changed, or deleted."),
    "CONTRADICTORY_INPUT": ("Parts of that question conflict",
                            "Check the dates and filters, then try again."),
    "INVALID_INPUT": ("I couldn't understand that", "Try asking a full question in plain English."),
    "INSTRUCTION_OVERRIDE": ("I can't do that", "Ask a question about the financial data instead."),
    "QUERY_GENERATION_FAILED": ("I couldn't build a query for that",
                                "Try breaking the question into smaller parts."),
    "DB_ERROR": ("The query didn't run", "Try rephrasing. The details are below."),
    "APP_ERROR": ("Something went wrong", "Check the database connection and API key, then try again."),
}

SOURCES = [
    ("SEC EDGAR", "Companies, filings, financial facts"),
    ("Stock prices", "Daily open/high/low/close and volume"),
    ("FRED", "GDP, unemployment, revisions"),
    ("CFPB", "Consumer complaints by company"),
]

# how tables are grouped in the sidebar
GROUPS = {
    "SEC EDGAR": ["company", "filing", "financial_fact", "xbrl_tag"],
    "Stock market": ["security", "price_bar"],
    "Consumer complaints": ["company_alias", "complaint"],
    "Economy (FRED)": ["macro_series", "series_obs"],
    "Agent metadata": ["data_source", "ingestion_run", "verification_rule", "discrepancy_log"],
}

# the app only works against the real database, so stop here if it isn't configured
missing = missing_settings()
if missing:
    st.error("**Not connected.** Add " + " and ".join(f"`{m}`" for m in missing)
             + " to your `.env` file (or set them in the terminal), then restart the app.")
    st.stop()

if "messages" not in st.session_state:
    st.session_state.messages = []
if "pending" not in st.session_state:
    st.session_state.pending = None


@st.cache_data(show_spinner=False)
def cached_schema():
    return load_schema()


def step_html(s: Step) -> str:
    arg = ""
    if s.args:
        k, v = next(iter(s.args.items()))
        v = str(v).replace("\n", " ")
        # dont print the whole sql query here, its shown below anyway
        arg = f"{k}={v[:60] + '...' if len(v) > 60 else v!r}" if s.tool != "execute_sql" else "query"
    summ = f' <span class="sum">-> {s.summary}</span>' if s.summary else ""
    return f'<div class="step"><span class="tool">{s.tool}</span>({arg}){summ}</div>'


def is_text(s: pd.Series) -> bool:
    return s.dtype == object or pd.api.types.is_string_dtype(s)


def to_frame(rows) -> pd.DataFrame:
    # convert date and number columns so the charts work
    df = pd.DataFrame(rows)
    for c in df.columns:
        if is_text(df[c]) and any(w in c.lower() for w in ("date", "quarter", "period", "month")):
            parsed = pd.to_datetime(df[c], errors="coerce")
            if parsed.notna().mean() > 0.9:
                df[c] = parsed
        if is_text(df[c]):
            num = pd.to_numeric(df[c], errors="coerce")
            if num.notna().all() and len(df):
                df[c] = num
    return df


def draw_chart(df: pd.DataFrame, key: str) -> bool:
    # picks line chart for time series, bar chart for comparisons, otherwise nothing
    if df.empty or len(df) < 2:
        return False
    dates = [c for c in df.columns if pd.api.types.is_datetime64_any_dtype(df[c])]
    nums = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
            and not any(w in c.lower() for w in ("year", "cik", "_id", "volume"))]
    texts = [c for c in df.columns if is_text(df[c])]
    if dates and nums:
        x = dates[0]
        if texts and len(nums) == 1 and df[texts[0]].nunique() <= 8:  # e.g. one row per ticker per date
            wide = df.pivot_table(index=x, columns=texts[0], values=nums[0])
            st.line_chart(wide, height=320)
        else:
            # only show columns on a similar scale by default
            top = df[nums[0]].abs().max() or 1
            cols = [c for c in nums if (df[c].abs().max() or 0) * 10 >= top][:4] or nums[:1]
            choice = st.multiselect("Series", nums, default=cols, key=f"ms_{key}") if len(nums) > 1 else cols
            if choice:
                st.line_chart(df.set_index(x)[choice], height=320)
        return True
    if texts and nums and len(df) <= 40:
        top = df[nums[-1]].abs().max() or 1
        ys = [c for c in nums if (df[c].abs().max() or 0) * 10 >= top and
              (df[c].abs().max() or 0) <= top * 10][-3:] or nums[-1:]
        data = df[[texts[0], *ys]].sort_values(ys[0], ascending=False)
        kw = dict(x=texts[0], y=ys if len(ys) > 1 else ys[0], horizontal=True,
                  height=max(220, (34 + 14 * (len(ys) - 1)) * len(data)))
        try:
            if len(ys) > 1:
                st.bar_chart(data, stack=False, sort=False, x_label="", y_label="", **kw)
            else:
                st.bar_chart(data, sort=f"-{ys[0]}", y_label="", **kw)
        except TypeError:  # older streamlit versions dont have sort
            st.bar_chart(data.set_index(texts[0])[ys], height=320, horizontal=True)
        return True
    return False


def render_response(resp: AgentResponse, key: str):
    if resp.steps:
        with st.expander(f"Agent steps ({len(resp.steps)} tool call{'s' * (len(resp.steps) != 1)}, "
                         f"{resp.elapsed:.1f}s)", expanded=False):
            st.markdown("".join(step_html(s) for s in resp.steps), unsafe_allow_html=True)

    if resp.error_code:
        title, tip = ERRORS.get(resp.error_code, ("Something went wrong", ""))
        st.warning(f"**{title}**  \n{resp.error_message or ''}  \n\n{tip}")
        st.caption(f"Error code: `{resp.error_code}`")
        if resp.sql:
            with st.expander("SQL that was attempted"):
                st.code(resp.sql, language="sql")
        return

    if resp.answer:
        st.markdown(resp.answer)

    pills = []
    if resp.rows:
        pills.append(f'<span class="pill pill-info">{len(resp.rows)} rows</span>')
    v = resp.verification
    if v is not None:
        if v.get("passed"):
            pills.append('<span class="pill pill-ok">Verified</span>')
        else:
            n = v.get("mismatch_count") or len(v.get("problems", []))
            pills.append(f'<span class="pill pill-warn">{n} issue{"s" * (n != 1)} flagged</span>')
    if pills:
        st.markdown("".join(pills), unsafe_allow_html=True)

    if resp.rows:
        df = to_frame(resp.rows)
        tab_chart, tab_table = st.tabs(["Chart", "Table"])
        with tab_chart:
            if not draw_chart(df, key):
                st.caption("No chart for this result, see the Table tab.")
        with tab_table:
            st.dataframe(df, width="stretch", hide_index=True, height=min(38 + 35 * len(df), 420))
            buf = io.StringIO()
            df.to_csv(buf, index=False)
            st.download_button("Download CSV", buf.getvalue(), file_name="finscope_result.csv",
                               mime="text/csv", key=f"dl_{key}")
    elif resp.sql and not resp.answer:
        st.info("The query ran but returned no rows.")

    if resp.sql:
        with st.expander("SQL query"):
            st.code(resp.sql, language="sql")
    if v and not v.get("passed") and (v.get("problems") or v.get("mismatches")):
        with st.expander("Verification details"):
            for p in v.get("problems", []):
                st.markdown(f"- {p}")
            if v.get("mismatches"):
                st.dataframe(pd.DataFrame(v["mismatches"]), hide_index=True, width="stretch")
            if v.get("check_id"):
                st.caption(f"Logged in discrepancy_log with check_id `{v['check_id']}`")
    if resp.provenance:
        with st.expander("Where this data came from"):
            for p in resp.provenance:
                src = p.get("source", {}) if isinstance(p, dict) else {}
                st.markdown(f"**{src.get('name', 'Source')}** - {src.get('access_method', '')}  \n"
                            f"{src.get('base_url', '')}")
                if isinstance(p, dict) and p.get("record"):
                    st.json(p["record"], expanded=False)


# sidebar
with st.sidebar:
    st.markdown("## FinScope")
    st.markdown(":green[**Live**]  \n<small>Agent connected to Postgres</small>", unsafe_allow_html=True)

    st.markdown("#### Try asking")
    for i, q in enumerate(EXAMPLE_QUESTIONS):
        if st.button(q, key=f"ex_{i}", width="stretch"):
            st.session_state.pending = q

    st.markdown("#### Database schema")
    try:
        schema = cached_schema()
    except Exception as e:
        st.error(f"Couldn't load the schema from the database: {e}")
        schema = {}
    shown = set()
    for group, tables in GROUPS.items():
        present = [t for t in tables if t in schema]
        if not present:
            continue
        with st.expander(group):
            for t in present:
                shown.add(t)
                cols = ", ".join(f"`{c}`" for c, _ in schema[t])
                st.markdown(f"**{t}**  \n<small>{cols}</small>", unsafe_allow_html=True)
    extra = [t for t in schema if t not in shown]
    if extra:
        with st.expander("Other tables"):
            for t in extra:
                st.markdown(f"**{t}**  \n<small>{', '.join(c for c, _ in schema[t])}</small>",
                            unsafe_allow_html=True)

    st.divider()
    if st.button("Clear conversation", width="stretch"):
        st.session_state.messages = []
        st.rerun()
    st.caption("CSE 412 Group 34 | Read-only access")

# main page
if not st.session_state.messages:
    st.markdown('<div class="hero"><h1>Ask the market a question</h1>'
                '<p>Plain-English questions about companies, stocks, the economy, and consumer complaints. '
                'The AI agent writes the SQL, runs it on our database, and checks the result.</p></div>',
                unsafe_allow_html=True)
    cols = st.columns(4)
    for c, (t, d) in zip(cols, SOURCES):
        c.markdown(f'<div class="src-card"><b>{t}</b><br><span>{d}</span></div>', unsafe_allow_html=True)
    st.write("")
    st.markdown("**Start with one of these:**")
    c1, c2 = st.columns(2)
    for i, q in enumerate(EXAMPLE_QUESTIONS[:4]):
        if (c1 if i % 2 == 0 else c2).button(q, key=f"hero_{i}", width="stretch"):
            st.session_state.pending = q
            st.rerun()

# history
for i, m in enumerate(st.session_state.messages):
    with st.chat_message(m["role"]):
        if m["role"] == "user":
            st.markdown(m["content"])
        else:
            render_response(m["response"], key=str(i))

typed = st.chat_input("Ask about companies, stock prices, GDP, complaints...")
question = typed or st.session_state.pending
st.session_state.pending = None

# run the agent and show each tool call as it happens
if question:
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        live = []
        with st.status("Thinking...", expanded=True) as status:
            box = st.empty()

            def on_step(tool, args, summary):
                live.append(Step(tool, args, summary))
                box.markdown("".join(step_html(s) for s in live), unsafe_allow_html=True)
                status.update(label=f"Running {tool}...")

            history = [{"role": m["role"],
                        "content": m["content"] if m["role"] == "user"
                        else (m["response"].answer or m["response"].error_message or "")}
                       for m in st.session_state.messages[:-1]]
            resp = run_agent(question, history, on_step)
            status.update(label="Couldn't answer" if resp.error_code else "Done",
                          state="error" if resp.error_code else "complete", expanded=False)
    st.session_state.messages.append({"role": "assistant", "response": resp})
    st.rerun()
