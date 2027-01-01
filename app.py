"""Streamlit client. The graph owns validation, decisions and analytics execution."""

import json
import logging
import os
import sqlite3
from uuid import uuid4

import pandas as pd
import streamlit as st

from evaluations.run import CASES, evaluate
from sql_backend import model
from sql_backend.audit import events, runtime_dir, usage_summary
from sql_backend.catalog import BALANCES, COUNTRIES, REGIONS, THRESHOLD, checks, examples
from sql_backend.config import DATA, DATABASES, MAX_QUESTION_LENGTH, ROLES, UPLOAD
from sql_backend.formatting import display, label
from sql_backend.tools import schema_for
from sql_backend.uploads import MAX_MB, import_dataset, use_dataset
from sql_backend.visualization import chart_options, csv_bytes, default_measures, figure
from sql_backend.workspace import Conversation

st.set_page_config(
    page_title="Query Desk · SQL Analyst", page_icon=":material/query_stats:", layout="wide"
)
st.markdown(
    """<style>
.block-container {max-width:1190px;padding-top:3.4rem;padding-bottom:3rem}
[data-testid=stSidebar] [data-testid=stSidebarContent] {padding-top:0}
h1,h2,h3{letter-spacing:-.035em}
h1{font-size:2.05rem!important;padding:0 0 .45rem!important}
h3{font-size:1.18rem!important}
[data-testid=stMetricValue] {font-variant-numeric:tabular-nums;font-size:1.55rem}
[data-testid=stMetric], [data-testid=stVerticalBlockBorderWrapper] {background:#fff}
[data-testid=stMetric] {border:1px solid #dce6ea;padding:.85rem 1rem;border-radius:12px}
[data-testid=stForm]{background:white}
.st-key-guides button {background:white;text-align:left;justify-content:flex-start;min-height:4rem}
.eyebrow {color:#087966;font-weight:700;font-size:.73rem;letter-spacing:.12em;margin-bottom:.45rem}
.brand {font-size:1.35rem;font-weight:730;letter-spacing:-.045em;margin:0 0 .7rem}
.brand b {background:#087966;color:white;padding:.19rem .45rem;border-radius:.5rem;margin-right:.55rem}
</style>""",
    unsafe_allow_html=True,
)

ss = st.session_state
ss.setdefault("session_id", uuid4().hex)
fixed = os.getenv("ANALYST_FIXED_ROLE", "").strip()
if fixed and fixed not in ROLES:
    st.error("Invalid ANALYST_FIXED_ROLE. Use Analyst, Manager or Admin.")
    st.stop()


def select_upload():
    ss.source = UPLOAD
    ss.page = "Ask"


def get_upload():
    st.caption(
        "Use non-sensitive data only. Files are processed in server memory for this session."
    )
    file = st.file_uploader(
        "Upload a CSV or TSV", type=["csv", "tsv"], max_upload_size=MAX_MB, key="input_data"
    )
    if file is None:
        ss.pop("dataset", None)
        ss.pop("upload_id", None)
        return None
    if ss.get("upload_id") != file.file_id:
        ss.pop("dataset", None)
        ss.pop("upload_id", None)
        try:
            ss.dataset = import_dataset(file.name, file.getvalue())
        except ValueError as exc:
            st.error(str(exc))
            return None
        except sqlite3.Error:
            st.error("Could not import this table. Check the encoding and column names.")
            return None
        ss.upload_id = file.file_id
    return ss.dataset


gemini_choice = model.GEMINI_MODELS[0]
with st.sidebar:
    st.markdown('<div class="brand"><b>↗</b>Query Desk</div>', unsafe_allow_html=True)
    database = st.selectbox(
        "Database",
        [*DATABASES, UPLOAD],
        key="source",
        format_func=lambda d: {
            "ERP": "Enterprise ERP",
            "Chinook": "Chinook Music",
            UPLOAD: "Upload dataset",
        }[d],
    )
    dataset = None
    if database == UPLOAD:
        dataset = get_upload()
        if dataset is not None:
            st.caption(f"{dataset.count:,} rows · {len(dataset.columns)} columns · Table `dataset`")
    else:
        ss.pop("dataset", None)
        ss.pop("upload_id", None)
        st.button(
            "Upload dataset", icon=":material/upload_file:", width="stretch", on_click=select_upload
        )
    if fixed:
        role = fixed
        st.caption(f"Fixed access · {role}")
    else:
        role = st.selectbox(
            "Demo role",
            ROLES,
            index=1,
            help="Simulates a role for this sample data. No authentication.",
        )
    mode = st.radio("Query engine", ["Offline", "Live AI"], horizontal=True)
    if mode == "Live AI":
        if ss.get("provider_credentials"):
            st.success(f"{ss.provider_credentials[0]} connected")
            if st.button("Disconnect key", width="stretch"):
                ss.pop("provider_credentials")
                st.rerun()
        elif model.configured():
            st.caption(" → ".join(model.configured()))
        else:
            st.warning("Connect a key on the Ask page.")
        active_providers = (
            [ss.provider_credentials[0]] if ss.get("provider_credentials") else model.configured()
        )
        if "Gemini" in active_providers:
            gemini_choice = st.selectbox("Gemini model", model.GEMINI_MODELS, key="gemini_model")
        st.caption(
            "Sends questions, permitted schema, recent approved SQL and approved results for AI analysis."
        )
    else:
        st.caption(
            "Column-based questions · no API calls"
            if database == UPLOAD
            else "Curated SQL templates · no API calls"
        )
    st.divider()
    pages = ["Ask", "Data quality", "Schema", "History", "Evaluation"] + (
        ["Audit"] if role == "Admin" else []
    )
    if database == UPLOAD:
        pages = ["Ask", "Data quality", "Schema", "History"]
    if ss.get("page") not in pages:
        ss.page = "Ask"
    page = st.radio("Workspace", pages, key="page")
    fresh = st.button("New conversation", icon=":material/add:", width="stretch")
    st.caption(
        "Read-only SQLite · session upload"
        if database == UPLOAD
        else "Read-only SQLite · sample data"
    )
    if not fixed:
        st.caption("Role simulator · local demo only")
credentials = ss.get("provider_credentials") if mode == "Live AI" else None
need_key = mode == "Live AI" and not credentials and not model.configured()
scope = (database, role, mode)
connection_id = credentials[0] if credentials else None
if (
    fresh
    or ss.get("scope") != scope
    or ss.get("connection_id") != connection_id
    or ss.get("active_file") != ss.get("upload_id")
):
    if "conversation" in ss:
        previous = ss.conversation
        if previous.pending:
            previous.decide("reject", "")
        previous.clear()
    ss.active_file = ss.get("upload_id")
    ss.scope = scope
    ss.connection_id = connection_id
    ss.pop("conversation", None)
    ss.pop("display_page", None)
if database == UPLOAD and dataset is None:
    st.title("Upload a dataset")
    st.write("Choose a CSV or TSV file in the sidebar. Include a header row and save it as UTF-8.")
    st.caption(
        "Up to 5 MB · 50,000 rows · 64 columns · 500,000 cells. For Excel, export a sheet as CSV UTF-8."
    )
    st.download_button(
        "Download example CSV",
        (DATA / "deliveries.csv").read_bytes(),
        "deliveries.csv",
        "text/csv",
    )
    st.stop()
if dataset is not None and not dataset.permitted(role):
    st.warning("This role has no visible columns. Choose another dataset.")
    st.stop()
if "conversation" not in ss:
    ss.conversation = Conversation(runtime_dir(), ss.session_id, *scope, dataset=dataset)
elif not isinstance(ss.conversation, Conversation):
    # A Streamlit code rerun can retain the old class and its module-level graph.
    # Rebind to the current graph so it sees the same session credential context as the UI.
    previous = ss.conversation
    current = Conversation(runtime_dir(), ss.session_id, *scope, dataset=dataset)
    if dataset is not None:
        current._memory = previous._memory
    current.thread = previous.thread
    current.config = previous.config
    current.state = previous.state
    current.history = previous.history
    current.steps = previous.steps
    ss.conversation = current
c = ss.conversation
c.recover_completed()


def heading(title, description):
    tag = (
        "ENTERPRISE ERP &nbsp;/&nbsp; 31 DEC 2025 &nbsp;·&nbsp; INR"
        if database == "ERP"
        else "CHINOOK MUSIC &nbsp;/&nbsp; 2009 – 2013"
    )
    if dataset is not None:
        tag = f"UPLOADED DATA &nbsp;/&nbsp; {dataset.count:,} ROWS"
    st.markdown(
        f'<div class="eyebrow">QUERY DESK &nbsp;/&nbsp; {tag} &nbsp;·&nbsp; {mode.upper()}</div>',
        unsafe_allow_html=True,
    )
    st.title(title)
    if description:
        st.caption(description)


def process(fn, *args, **kwargs):
    ss.display_page = page
    with st.status("Processing request", expanded=True) as box:

        def show_rows(data):
            box.update(label="SQL complete · preparing the summary")
            if data["truncated"]:
                box.warning("Partial results shown.")
            box.dataframe(
                pd.DataFrame(data["rows"], columns=data["columns"]),
                hide_index=True,
                width="stretch",
            )

        try:
            if fn == c.decide and mode == "Live AI":
                kwargs["on_rows"] = show_rows
            with model.use_credentials(credentials, gemini_choice):
                state = fn(*args, **kwargs, callback=lambda text: box.write(text))
        except Exception as exc:  # noqa: BLE001 - redact arbitrary provider errors at the UI boundary
            if c.recover_completed():
                st.rerun()
            logging.getLogger(__name__).error("Workflow interrupted (%s)", type(exc).__name__)
            box.update(label="Request interrupted", state="error")
            st.error("Processing failed. Start a new conversation and check local database access.")
            st.stop()
        box.update(
            label="Ready for review" if c.pending else state["status"].capitalize(),
            state="complete",
        )
    st.rerun()


def propose(question, kind="question", sql=""):
    process(c.ask, question, kind=kind, sql=sql)


def review():
    s = c.state
    st.subheader("Review SQL")
    st.text(s["resolved"])
    if s["explanation"] and s["explanation"] != s["resolved"]:
        st.text(s["explanation"])
    st.caption(
        " · ".join(
            [
                database,
                role,
                "Read only",
                ", ".join(s["sources"]) or "No tables",
                f"Attempt {s['attempts']}",
            ]
        )
    )
    if s["glossary"]:
        with st.expander("Business definitions used for context"):
            for term, definition in s["glossary"].items():
                st.write(f"**{term}**  {definition}")
    if mode == "Live AI" and not s["submitted_sql"]:
        st.info(
            "Approval sends the permitted result rows to the configured AI provider for summarization."
        )
    original = s["validated_query"]
    # Keep a single submit action for edits. The approve path rechecks the exact text.
    edited = st.text_area(
        "SQL to execute",
        value=original,
        height=175,
        max_chars=10000,
        key=f"sql_{s['request_id']}_{s['attempts']}_{s['edits']}",
    )
    a, b, d = st.columns(3)
    if a.button(
        "Approve & execute",
        icon=":material/check:",
        type="primary",
        width="stretch",
        disabled=edited != original,
    ):
        return "approve", edited
    if b.button(
        "Validate edit", width="stretch", disabled=not edited.strip() or edited == original
    ):
        return "edit", edited
    if d.button("Reject", width="stretch"):
        return "reject", ""
    st.caption(
        "Edits require another validation and approval. A new conversation discards this review."
    )


def plot(frame, key):
    options, dims, measures = chart_options(frame)
    if not options:
        st.caption("The returned columns are best viewed as a table.")
        return
    if options == ["KPI"]:
        # Include identifying columns and NULL aggregates alongside all the measures.
        row = frame.to_dict("records")[0]
        for i in range(0, len(frame.columns), 2):
            fields = frame.columns[i : i + 2]
            for slot, field in zip(st.columns(len(fields)), fields):
                slot.metric(label(field), display(row[field]))
        return
    graph_slot = st.container()
    a, b, d = st.columns([1, 1, 1.5])
    style = a.selectbox("Chart", options, key="chart" + key)
    horizontal = measures if style == "Scatter" else dims
    x = b.selectbox(
        "Horizontal axis" if style != "Donut" else "Category", horizontal, key="x" + key + style
    )
    remaining = [m for m in measures if m != x]
    if not remaining:
        st.caption("Choose another horizontal axis.")
        return
    if style in ("Scatter", "Donut"):
        ys = [d.selectbox("Measure", remaining, key="y" + key + style + x)]
    else:
        ys = d.multiselect(
            "Measures", remaining, default=default_measures(remaining), key="y" + key + style + x
        )
    if ys:
        try:
            graph_slot.plotly_chart(
                figure(frame, style, x, ys),
                theme=None,
                config={"displayModeBar": False},
                key="p" + key,
            )
        except ValueError as error:
            st.info(str(error))


def result():
    s = c.state
    if not s or c.pending or ss.get("display_page") != page:
        return
    if s["status"] != "success":
        if s["status"] == "error":
            st.error(s["answer"])
            if s["error"] == "provider_unavailable":
                st.caption("No results were returned. Edit your question above or try again.")
        else:
            if s["status"] == "rejected":
                st.warning("Request declined")
            st.text(s["answer"])
        if s.get("query"):
            st.code(s["query"], language="sql")
        return
    data = s["result"]
    frame = pd.DataFrame(data["rows"], columns=data["columns"])
    known = s["resolved"] in {**examples(database, role), **checks(database, role)}
    st.subheader(s["resolved"] if known else "Query result")
    if not known:
        st.text(s["resolved"])
    if s["edits"]:
        st.caption("Reviewed SQL was edited. Interpret the result using the executed statement.")
    if data["truncated"]:
        st.warning("Partial result. The table, chart and CSV cover only the displayed rows.")
    st.text(s["answer"])
    one, two, three = st.columns(3)
    one.metric("Rows shown", data["row_count"])
    two.metric("SQL execution", f"{data['execution_time'] * 1000:.1f} ms")
    three.metric("SQL attempts", s["attempts"])
    visual = bool(chart_options(frame)[0]) and page == "Ask"
    names = (["Chart"] if visual else []) + ["Results", "Executed SQL", "Sources", "Run details"]
    tabs = dict(zip(names, st.tabs(names)))
    if visual:
        with tabs["Chart"]:
            plot(frame, s["request_id"])
    with tabs["Results"]:
        st.dataframe(frame, hide_index=True, width="stretch")
        st.download_button(
            "Download displayed rows",
            csv_bytes(frame),
            "query-results.csv",
            "text/csv",
            icon=":material/download:",
        )
    with tabs["Executed SQL"]:
        st.code(s["approved_query"], language="sql")
        st.download_button("Download SQL", s["approved_query"], "query.sql", "text/plain")
    with tabs["Sources"]:
        for table, info in s["schema"].items():
            if table.lower() in {t.lower() for t in s["sources"]}:
                with st.expander(table):
                    show_schema(info)
        if not s["sources"]:
            st.caption("No table references.")
        if database == UPLOAD:
            st.caption("Uploaded table · session only")
        elif database == "Chinook":
            st.markdown("[Chinook dataset](https://github.com/lerocha/chinook-database)")
        else:
            st.caption("Synthetic ERP snapshot · data/build_erp.py")
    with tabs["Run details"]:
        provider, tokens, cost = usage_summary(s["usage"])
        st.json(
            {
                "database": database,
                "role": role,
                "models": provider,
                "reported_tokens": tokens,
                "estimated_usd": cost,
                "attempts": s["attempts"],
                "reviewer_edits": s["edits"],
                "approved": True,
                "truncated": data["truncated"],
                "business_context": s["glossary"],
            }
        )
        st.caption("Missing usage or rates appear as null. Model names follow call order.")


def show_schema(info):
    st.dataframe(pd.DataFrame(info["columns"]), hide_index=True, width="stretch")
    if info["foreign_keys"]:
        st.caption("Foreign keys")
        st.dataframe(pd.DataFrame(info["foreign_keys"]), hide_index=True, width="stretch")


def connect_provider():
    heading(
        "Connect Live AI",
        "Connect a provider to ask free-form questions and get plain-language answers.",
    )
    with st.container(border=True):
        provider = st.radio("Provider", list(model.MODELS), horizontal=True)
        url = {
            "Groq": "https://console.groq.com/keys",
            "Gemini": "https://aistudio.google.com/apikey",
        }[provider]
        st.markdown(f"[Get a {provider} API key]({url}) · `{model.MODELS[provider]}`")
        with st.form("connect_" + provider, clear_on_submit=True):
            key = st.text_input(
                f"{provider} API key", type="password", max_chars=512, autocomplete="off"
            )
            st.caption(
                "The key stays in server memory for this session. Reloading clears it. The connection test sends a greeting to the selected provider and may use quota."
            )
            if st.form_submit_button("Test & connect", type="primary"):
                try:
                    with st.spinner(f"Checking {provider}…"):
                        ss.provider_credentials = model.verify_key(provider, key)
                except (ValueError, RuntimeError) as exc:
                    st.error(str(exc))
                else:
                    st.rerun()
    st.caption(
        "The provider receives questions, schema, recent approved SQL and approved result rows. "
        "Keep secrets and personal information out of your questions and uploads."
    )


def ask():
    if need_key:
        connect_provider()
        return
    heading(
        "Ask your data",
        (
            "Ask in your own words. Data queries pause for SQL review."
            if mode == "Live AI"
            else "Choose an example or select Live AI in the sidebar to ask in your own words."
        )
        if not c.state
        else "",
    )
    if c.pending:
        return
    if dataset is not None:
        columns = dict(dataset.permitted(role))
        if mode == "Live AI":
            st.caption(
                "Live AI shares questions, column names, types and recent approved SQL with the provider. Approval also sends result rows."
            )
        with st.expander(f"Table dataset · {len(columns)} available columns"):
            st.dataframe(
                pd.DataFrame(
                    [
                        {"File header": raw, "SQL column": name, "Type": kind}
                        for raw, name, kind in dataset.columns
                        if name in columns
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
            st.caption(
                "Blank cells become NULL. Dates stay as text. Use YYYY-MM-DD for date comparisons."
            )
        if len(columns) < len(dataset.columns):
            st.caption("Some columns are hidden for the selected role.")
    options = list(examples(database, role))
    last = c.state.get("memory", [])
    follow = ""
    if last:
        prev = last[-1]["question"]
        if prev == BALANCES:
            follow = "Only above ₹5 lakh"
        for base, y in ((COUNTRIES, 2013), (REGIONS, 2025)):
            if prev == base:
                follow = f"Only for {y}"
            elif prev == f"{base} in {y}":
                follow = f"Compare with {y - 1}"
    composer = (
        st.expander("Ask another question")
        if c.state.get("status") == "success" and ss.get("display_page") == page
        else st.container()
    )
    with composer.form("ask_" + c.thread, clear_on_submit=True):
        q = st.text_input(
            "Question",
            value=c.state["question"]
            if c.state.get("status") == "error"
            and c.state.get("kind") == "question"
            and ss.get("display_page") == page
            else "",
            placeholder="Ask about the data, business metrics or SQL…"
            if mode == "Live AI"
            else options[0],
            max_chars=MAX_QUESTION_LENGTH,
            label_visibility="collapsed",
        )
        a, b = st.columns([3, 1])
        picked = a.selectbox(
            "Examples", ["Choose an example"] + options, label_visibility="collapsed"
        )
        submitted = b.form_submit_button(
            "Ask AI" if mode == "Live AI" else "Prepare SQL", type="primary", width="stretch"
        )
        if submitted:
            question = q.strip() or (picked if picked in options else "")
            if question:
                propose(question)
            st.warning("Type a question or select an example.")
    if follow and st.button(f"Follow up · {follow}", icon=":material/subdirectory_arrow_right:"):
        propose(follow)
    if not c.state or ss.get("display_page") != page:
        st.subheader("Start exploring")
        samples = options[:3]
        if THRESHOLD in options:
            samples = [
                BALANCES,
                "Which departments exceeded their 2025 budgets?",
                "Show monthly revenue for 2025",
            ]
        with st.container(key="guides"):
            for col, title, icon in zip(
                st.columns(3), samples, ["bar_chart", "query_stats", "monitoring"]
            ):
                if col.button(title, icon=f":material/{icon}:", width="stretch", wrap=True):
                    propose(title)
        if database != UPLOAD:
            st.button(
                "Use your own CSV or TSV", icon=":material/upload_file:", on_click=select_upload
            )
        st.divider()
        st.subheader("How it works")
        for col, (title, text) in zip(
            st.columns(3),
            [
                ("01    Prepare", "Use the permitted schema and business definitions."),
                ("02    Review", "Inspect the SQL, edit it or decline the request."),
                ("03    Explore", "Chart the returned rows or download a CSV."),
            ],
        ):
            col.markdown(f"**{title}**")
            col.caption(text)


def quality():
    heading(
        "Data quality",
        "Each rule lists exceptions. A complete result with zero rows passes the check.",
    )
    if not c.pending:
        rules = checks(database, role)
        if not rules:
            st.info("ERP finance checks require Manager or Admin access.")
            return
        titles = list(rules)
        prior = c.state.get("resolved")
        with st.container(border=True):
            chosen = st.selectbox(
                "Validation rule", titles, index=titles.index(prior) if prior in titles else 0
            )
            if st.button("Review check", type="primary"):
                propose(chosen, "check", rules[chosen].strip())
        st.caption("Fixed SQL rules run locally, including when Live AI is selected.")


def schema():
    heading("Schema explorer", "Only permitted tables and columns are available for preview.")
    if not c.pending:
        catalog = schema_for(database, role)
        prior = c.state.get("resolved", "").removeprefix("Preview ")
        names = list(catalog)
        name = st.selectbox(
            f"{len(catalog)} available tables and views",
            names,
            index=names.index(prior) if prior in names else 0,
        )
        info = catalog[name]
        show_schema(info)
        if st.button("Review 10-row preview", icon=":material/table_view:"):
            cols = ", ".join('"' + col["name"].replace('"', '""') + '"' for col in info["columns"])
            propose("Preview " + name, "preview", f'SELECT {cols} FROM "{name}" LIMIT 10')


def history():
    heading("Query history", "Last 30 requests in this conversation. Replays require fresh review.")
    if not c.history:
        st.info("No completed requests yet.")
    if c.pending:
        return
    for item in c.history:
        with st.container(border=True):
            st.text(item["resolved"])
            st.caption(item["status"].capitalize())
            if item["approved_query"]:
                st.code(item["approved_query"], language="sql")
                if st.button("Review again", key=item["request_id"]):
                    propose(item["resolved"], "replay", item["approved_query"])


def evaluation():
    heading(
        "Evaluation",
        "Offline regression results cover curated SQL and saved rows. They measure workflow behavior, not LLM accuracy.",
    )
    if role != "Admin":
        st.info("Admin access is required to run a benchmark across both databases.")
        return
    live = runtime_dir() / "live.json"
    path = runtime_dir() / "offline.json"
    if live.exists() and st.toggle("Show manually reviewed live run"):
        path = live
    elif st.button(f"Run {len(CASES)} offline cases and policy checks", type="primary"):
        progress = st.progress(0)
        report = evaluate(progress=lambda i, n: progress.progress(i / n))
        path.write_text(json.dumps(report, indent=2))
        progress.empty()
    if not path.exists():
        return
    r = json.loads(path.read_text())
    st.caption(f"{r['mode']}  ·  {r['timestamp']}")
    for col, (name, value) in zip(
        st.columns(4),
        [
            ("Correct results", f"{r['matches']} / {r['count']}"),
            ("Executed", f"{r['executed']} / {r['count']}"),
            ("Blocked requests", f"{r['blocked']} / {r['probes']}"),
            ("Mean latency", f"{r['latency_ms']} ms"),
        ],
    ):
        col.metric(name, value)
    st.write(
        f"First pass {r['first_pass']} of {r['count']} · Repaired {r['repaired']} of {r['retries']} retries"
    )
    st.caption(
        f"Reported tokens {r['tokens']} · Estimated USD {r['estimated_usd'] if r['estimated_usd'] is not None else 'unavailable'}"
    )
    st.dataframe(pd.DataFrame(r["cases"]), hide_index=True, width="stretch")


with use_dataset(dataset):
    if c.pending and ss.get("display_page") != page:
        st.info(f"Review the pending query in {ss.display_page}, or start a new conversation.")
        st.stop()
    if page == "Audit":
        heading(
            "Audit trail",
            "Latest 200 events for this browser session across demo roles. SQL literals are masked.",
        )
        st.dataframe(
            pd.DataFrame(events(c.audit, role, ss.session_id)), hide_index=True, width="stretch"
        )
    else:
        {
            "Ask": ask,
            "Data quality": quality,
            "Schema": schema,
            "History": history,
            "Evaluation": evaluation,
        }[page]()
    if c.pending:
        review_slot = st.empty()
        with review_slot.container():
            decision = review()
        if decision:
            review_slot.empty()
            process(c.decide, *decision)
    else:
        result()
    if page == "Ask" and not c.pending and c.state.get("memory"):
        with st.expander("Recent conversation"):
            for entry in c.state["memory"]:
                st.text(entry["question"])
                st.code(entry["sql"], language="sql")
    if c.steps and ss.get("display_page") == page:
        with st.expander("Workflow steps"):
            for n, step in enumerate(c.steps, 1):
                st.caption(f"{n:02d}  ·  {step}")
