# Query Desk · Enterprise SQL Analyst

Query Desk helps an analyst inspect supplier balances, reconcile invoices and explore sales through reviewed SQL. A LangGraph workflow connects a Streamlit interface, role-filtered schema discovery, business definitions, SQLGlot checks, human approval, SQLite and Plotly.

 · [Example questions](sql_backend/catalog.py) · [Expected results](evaluations/benchmark.json)

## Run locally

Python 3.13 and the two included sample databases are sufficient. The initial offline mode requires no provider account.

```bash
uv sync --locked
uv run streamlit run app.py --server.address 127.0.0.1
```

If you have a working virtual environment, start it directly with `.venv/bin/streamlit run app.py --server.address 127.0.0.1`. Alternatively, install the application dependencies with `python -m pip install -r requirements.txt` inside a Python 3.13 virtual environment. Open Query Desk.

Start with **Enterprise ERP → Manager → Offline**. Choose **Show outstanding payments by supplier**, inspect the SQL, and click **Approve & execute**. Select **Only above ₹5 lakh** for the follow-up. Switch to **Data quality** to review exception queries. Changing role, database or engine clears the conversation and cancels pending reviews.

## Upload a dataset

Open **Upload dataset** in the sidebar, then choose one UTF-8 CSV or TSV with a header. For a spreadsheet, export one sheet as CSV UTF-8. The limits are 5 MB, 50,000 data rows, 64 columns and 500,000 cells. Each row may contain up to 60,000 bytes of values.

- **Inspect the columns** under **Table dataset**. Query Desk converts headings to SQL identifiers and makes duplicate names unique. It infers integer, real and text columns. Blank cells become NULL. Mixed types, dates and codes with leading zeros stay as text. Use ISO dates and plain numbers for analysis.
- **Offline** builds examples from the visible columns, including counts, numeric summaries and grouped totals. **Data quality** checks for missing values and duplicate rows across the visible columns. Review and edit the SQL before running it.
- **Live AI** supports free-form questions and follow-ups. Try the [delivery sample](data/deliveries.csv) and ask “Which hub handled the most parcels?” Then ask “For that hub, how many parcels took more than two days?” The verified totals are 150 parcels for Kochi and 110 taking more than two days.

Each uploaded file gets a separate in-memory SQLite table named `dataset`. Replacing or removing it clears the conversation and pending approval. Switching to a sample database discards the upload. Upload conversations use in-memory checkpoints and skip the disk audit log. The role filters cover known column names only and cannot identify all sensitive information. Use non-sensitive data. Live AI shares the question, permitted schema and recent approved context with the provider. Approving an AI query also sends its returned rows for summarization.

## How questions become results

```mermaid
flowchart TD
    A[Question] --> B[Check input and load permitted schema]
    B --> C[Resolve follow-ups and retrieve business definitions]
    C --> D[Offline templates or structured live generation]
    D -->|Conversation, schema, refusal or clarification| E[Answer without analysis]
    D -->|Proposed SQL| F[Validate business rules, syntax, permissions and query plan]
    F -->|Valid| G{Human review}
    G -->|Edit| F
    G -->|Decline| H[Stop]
    G -->|Approve matching SQL| I[Recheck and execute read only]
    F -->|Failure| J{Live retry available?}
    I -->|Failure| J
    J -->|Yes| D
    J -->|No| H
    I -->|Success| K[Summarize, chart and export]
```

- **Offline** resolves curated questions and specific follow-ups against the last approved analysis. It executes real SQL on the samples. Unknown requests prompt clarification. The picker lists the supported analyses and Data quality lists the checks.
- **Live AI** accepts free-form questions. Choose **Live AI → Ask**, select Groq or Gemini, enter your key in the masked field and click **Test & connect**. A short structured greeting verifies the selected provider. A session key is used only with that provider. Disconnect it or reload to clear the browser session. For persistent server configuration instead, copy `.env.example` to `.env` and supply `GROQ_API_KEY` or `GOOGLE_API_KEY`. Restart the server after editing the file. Groq uses `openai/gpt-oss-120b` and Gemini defaults to `gemini-3.5-flash-lite`, with `gemini-3.6-flash` selectable in the sidebar. Clients are created only when their credentials are configured. If both are enabled, a failed call can be sent to the other provider. Check model availability with your account before a demo.
- **Business context** uses keyword overlap to retrieve up to three applicable definitions from [the glossary](data/business_glossary.json). Retrieval respects table visibility. Live generation receives this context plus the last three approved questions and SQL statements. The prompt guides interpretation. Python and SQLite enforce policy.
- **Review** pauses with a LangGraph interrupt. Edited SQL receives a new review. Invalid manual edits stop the request. Generated live SQL can be corrected up to three total generation attempts, each requiring approval before execution. After approval, result rows appear while the live summary is being prepared. A failed summary falls back to a local description. Timing in the result measures SQL work only.
- **Charts** choose a KPI, bar, line or scatter from result types. Suitable categories also support a donut. Change the axes and measures below the chart. The CSV protects formula-like strings and includes only the displayed rows.
- **History** keeps the last 30 completed requests from this conversation. Replay revalidates the saved SQL. **Audit** shows the current browser session's recent events across simulated roles, including decisions, attempts, edits, reported provider usage and masked SQL.

## Sample data

| Database | Contents | Example |
| --- | --- | --- |
| Enterprise ERP | Synthetic INR amounts, 192 invoices, purchase orders, supplier payments, inventory, staff and sales. Reporting date 31 December 2025. | Which departments exceeded their 2025 budgets? |
| [Chinook](https://github.com/lerocha/chinook-database) | Music store with 412 invoices, 2,240 invoice lines and 3,503 tracks from the bundled sample. | Show the top 5 countries by revenue |

Both databases use SQLite. The ERP data is a local simulation. No Oracle credentials or connection are used. The [deterministic generator](data/build_erp.py) refuses to overwrite an existing database. It intentionally includes a payment referencing a missing invoice, two duplicate invoice references, overpayment, missing detail and incorrect totals. Run `python data/build_erp.py` only when the ERP file is absent.

The Payables view sums payments by invoice before calculating balances. Outstanding totals include only positive balances. The business checker flags common repeated header sums and averages through direct joins, aliases, simple derived tables and CTEs. It does not prove arbitrary SQL is financially correct. The reviewer remains responsible for the reporting period, joins, data quality and meaning of each measure.

## Roles and limits

| Scope | Analyst | Manager | Admin |
| --- | --- | --- | --- |
| Sales, catalog, inventory and employee counts | Yes | Yes | Yes |
| ERP purchasing, budgets and payables | No | Yes | Yes |
| Customer and supplier email | No | Yes | Yes |
| Employee identity and pay | No | No | Yes |
| Audit and cross-dataset evaluation | No | No | Yes |

The role selector is a **local simulator**. `ANALYST_FIXED_ROLE=Analyst` hides the selector and fixes the server role. No identity verification or independent reviewer is provided. Use only sample data. A production deployment needs authenticated roles, independent approval, protected storage and quotas.

SQLite runs in read-only mode with query-only enabled, an authorizer, function restrictions and a five-second progress budget. The SQL layer allows a single SELECT, including supported non-recursive CTEs. A 50-row cap and a 30,000-byte serialized column/row budget limit results. An explicit SQL LIMIT can itself restrict an answer. The partial-result warning only indicates extra rows detected by the application.

Live AI transmits the question, available schema, business context, recent approved SQL and correction feedback to configured providers. Approved live analysis rows may also be sent for summarization. Fixed checks, previews and history replay use local summaries. Do not include secrets in questions or edits.

SQLite checkpoints in `.runtime/checkpoints.db` can contain original questions, SQL and results. New conversation clears the current thread. Disconnected sessions can leave checkpoints on disk. The UI starts a fresh session on reload. `.runtime/audit.db` persists events with best-effort question redaction and SQL literal masking. Files are local and unencrypted. Keep `.runtime/`, `.env` and Streamlit secrets private.

## Test and evaluate

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python -m evaluations.run
```

The offline benchmark compares 39 curated questions and checks against frozen results from the sample SQL, including row order and truncation, and runs eight separate policy probes. It reports first-pass matches, execution rate, repaired requests, latency and available usage. The sample regression baseline measures predictable behavior on known questions. Independent tests also assert control totals and planted exceptions. These scores do not establish free-form model accuracy.

The [free-form review](evaluations/FREE_FORM.md) covers 11 Gemini Flash-Lite questions, including seven follow-ups. The tests replay the reviewed SQL against independent calculations from the ERP source tables without using a key.

With provider keys configured, `uv run python -m evaluations.run --live` asks for review before every generated query and can incur API costs. It excludes reviewer wait time from latency. The Evaluation page under Admin displays local reports. Supply provider-specific per-million token rates in `.env` for estimated costs. Missing rates or unreported usage are shown as unavailable. Provider billing can include failed calls that return no usage.

## Code map

| File | Responsibility |
| --- | --- |
| [app.py](app.py) | Streamlit workflow, history, data quality, evaluation and audit |
| [graph.py](sql_backend/graph.py), [nodes.py](sql_backend/nodes.py), [workspace.py](sql_backend/workspace.py) | Graph, state transitions, persistent interrupts and UI session scope |
| [model.py](sql_backend/model.py), [catalog.py](sql_backend/catalog.py) | Structured generation, fallback, offline templates and glossary retrieval |
| [guardrails.py](sql_backend/guardrails.py), [permissions.py](sql_backend/permissions.py), [business_rules.py](sql_backend/business_rules.py) | SQL policy, table and column visibility, repeated-amount checks |
| [tools.py](sql_backend/tools.py), [connection.py](sql_backend/connection.py) | Schema, preflight, read-only execution and limits |
| [tests](tests), [evaluations](evaluations) | Automated tests, sample baselines and opt-in live benchmark |

The original [development notebook](sql_agent.ipynb) is retained as a historical experiment. The application and tests use the Python modules above. Install the optional notebook environment with `uv sync --group notebook`.

Original project by [Nandyala Anvesh Reddy](https://github.com/Anvesh-Nandyala).
