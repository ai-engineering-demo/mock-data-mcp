# SPEC.md: Mock Data Platform (mock-data-mcp)

> Audience: AI coding agent in VS Code. Read this whole file before writing code.
> Goal: one Docker container that serves a small, fixed synthetic e-commerce dataset through a read-only REST API and an MCP server (Streamable HTTP), so that agentic-data-investigator can investigate it. If requirements conflict, stop and ask the author.
> Sections 0–9 describe the course baseline. Section 10 changes loading and version metadata only in portfolio mode.
> Keep the code simple. Do not add features, options, abstractions or dependencies that this SPEC does not ask for.

## 0. Rules

### 0.1 Security, cost, politeness
1. Secrets only in `.env` (read in one `config.py`), never printed, logged, written to outputs/docs/README, or committed. Commit only `.env.example`. This project needs **no** secrets and **no** LLM key; if you think one is needed, stop and ask.
2. This project must run without VPN or internet access at runtime. Do not add any network call to outside services.
3. Cost control: this project makes no LLM calls. Do not add any.
4. Generated outputs (DuckDB file, logs, caches) are git-ignored. The seed CSV files are committed.
5. **Unexpected library behavior = stop and report, never loop.** If a library behaves differently from `docs/verified_facts.md`, stop after the first occurrence and report: exact error, command, stage, and what you verified is **not** the cause. The human decides the next step.

### 0.2 Anti-hallucination
1. Do not write framework/library code from memory. Read the **installed** package (source, `inspect.signature`, official docs for the pinned version) and record exact imports/signatures in `docs/verified_facts.md` (part A), each with its proof (file or command). Write `unknown` when unverified.
2. Do not assume runtime behavior (MCP transport mounting, DuckDB settings, timeouts). Verify in the spike stage; record in `docs/verified_facts.md` (part B).
3. No claim that a stage works without evidence. Every stage ends with a **Stage report**: commands run, a real output excerpt, files changed, open problems.
4. Report real errors. No canned responses presented as query results.
5. No subjective claims about quality in any file; objective results only.
6. Ambiguity, or real output differs from this SPEC → stop and ask.
7. Do exactly one stage per instruction and stop.

### 0.3 Grading-critical constraints (from the assignments)
| # | Constraint | Source |
| --- | --- | --- |
| G1 | Exactly 4 MCP tools: `list_tables`, `get_table_schema`, `get_table_sample`, `execute_readonly_query`. | sub §4 |
| G2 | MCP transport Streamable HTTP; app listens on `0.0.0.0:${MOCK_PORT}` inside the container; compose publishes `127.0.0.1:${MOCK_PORT}` only. | root D1 |
| G3 | MCP tools and REST routes call the same `data_service`; MCP never calls REST over HTTP. | sub §2 |
| G4 | Only read-only queries on `products` and `sales`. Enforced by SQL validation **and** DuckDB settings. | sub §5 |
| G5 | Results are real DuckDB results from the committed seed CSV. No hard-coded answers. | sub §1, MAC-02 |
| G6 | No expected answers, ground truth or seeded-issue hints anywhere in this project's image, DB, tools or data dictionary. | root D3 |
| G7 | Runs without LLM credentials and without VPN. | MAC-01 |
| G8 | No extra containers, no auth system, no caching. | sub §5–6 |

## 1. Repository structure

```text
mock-data-mcp/
├── SPEC.md  README.md
├── requirements.txt          # pinned, runtime only (installed in the image)
├── requirements-dev.txt      # -r requirements.txt + test/fixture tools (host only)
├── .env.example  .gitignore  .dockerignore
├── Dockerfile  docker-compose.yml
├── docs/
│   ├── data_dictionary.md    # semantics only, no seeded issues
│   └── verified_facts.md     # part A (library API), part B (spike results)
├── data/seed/
│   ├── products.csv
│   └── sales.csv
├── scripts/
│   ├── generate_fixture.py   # deterministic, fixed seed; run once, output committed
│   ├── spike_mcp.py          # stage 2 only
│   └── mcp_client_check.py   # standalone MCP client used for MAC-04
├── app/
│   ├── __init__.py
│   ├── config.py             # env settings
│   ├── db.py                 # build DuckDB from CSV, open locked read-only connection
│   ├── sql_guard.py          # parse + allow/deny rules
│   ├── data_service.py       # the 4 operations, limits, structured results/errors
│   ├── rest.py               # FastAPI routes -> data_service
│   ├── mcp_server.py         # MCP tools -> data_service
│   └── main.py               # one ASGI app serving REST + MCP
└── tests/
    ├── test_fixture.py       # fixture properties (see §3.4)
    ├── test_sql_guard.py
    ├── test_data_service.py
    ├── test_rest.py
    └── test_mcp.py
```

Do **not** create: an expected-answers file (it lives in `agentic-data-investigator/eval/`), a separate API doc (README covers it), any web UI, any auth module.
`.dockerignore` must exclude `tests/`, `scripts/spike_mcp.py`, `scripts/generate_fixture.py` (it shows how the data was built; G6), `.env`, `.venv/`, `.git/`.

## 2. Configuration

`.env.example` (no secrets in this project):
```text
MOCK_PORT=8000
MAX_ROWS=500
SAMPLE_MAX_ROWS=20
QUERY_TIMEOUT_S=5
LOG_LEVEL=INFO
```
`config.py`: read env once, validate types and ranges (port 1024–65535, positive ints), fail with a clear message. No other module reads env directly.

`requirements.txt`: only what the running service imports, pinned after stage 1: `duckdb`, `sqlglot`, `fastapi`, `uvicorn`, `mcp` (official Python SDK). The Docker image installs only this file. `requirements-dev.txt`: `-r requirements.txt` plus `pandas` (fixture generator and tests), `pytest`, `httpx`; installed in the host `.venv`, where tests run (the image has no `tests/`). Python 3.14. Add nothing else without asking.

## 3. Design

### 3.0 Technology decisions and assumptions register

| Topic | Decision | Why |
| --- | --- | --- |
| RAG / fine-tuning / long context / LLM | No | This is data infrastructure, not an AI component. |
| Tools | Yes: 4 MCP tools | agentic-data-investigator must reach data through MCP (root D2). |
| Database | DuckDB from CSV | Embedded, no server, SQL over small analytical data, mimics Parquet-style analytics. |
| SQL validation | sqlglot | Real parser instead of string prefix checks. |
| REST | FastAPI | Smoke tests and debugging; small and common. |
| MCP | Official `mcp` Python SDK, Streamable HTTP | Standard implementation; transport per D1. |

| # | Assumption | Verified in stage | Fallback |
| --- | --- | --- | --- |
| A1 | MCP SDK can serve Streamable HTTP from an ASGI app that can be combined with FastAPI in one process. | 2 | Run MCP app and REST app as two uvicorn servers in the same container on two ports (still one container). |
| A2 | Default MCP path is `/mcp` (or can be set). | 1–2 | Use whatever path is verified; document it in README. |
| A3 | DuckDB supports a read-only connection plus disabling external access and locking configuration. | 1–2 | Stop and ask. |
| A4 | A running DuckDB query can be interrupted after `QUERY_TIMEOUT_S`. | 2 | Rely on row limit + small data; document the limitation. |
| A5 | sqlglot DuckDB dialect exposes statement type, table references and function calls. | 1 | Stop and ask. |

### 3.1 Data flow

```text
client ──HTTP──▶ main.py (one ASGI app, uvicorn, 0.0.0.0:MOCK_PORT)
                   ├── /health, /tables, /tables/{t}/schema, /tables/{t}/sample, /query  (rest.py)
                   └── /mcp  (mcp_server.py, Streamable HTTP)
                            │ both call
                            ▼
                     data_service.py ──▶ sql_guard.py (only for queries)
                            │
                            ▼
                     db.py: locked read-only DuckDB connection
                            ▲ built at startup from data/seed/*.csv
```
Why one process: fewest moving parts; both interfaces share exactly the same validation and limits. Rejected: MCP server calling REST over HTTP (extra hop, extra failure mode, no benefit in a mock); two containers (no integration reason).

### 3.2 Model vs harness
Not applicable (no model). Everything is deterministic code.

### 3.3 Context strategy
Not applicable. Note for agentic-data-investigator: tool descriptions and result size are the only "context" this project influences, so descriptions are short and results are capped.

### 3.4 Components

**`scripts/generate_fixture.py`**: fixed random seed; writes `products.csv` and `sales.csv`. Run once; outputs committed. Target properties (asserted by `tests/test_fixture.py`, not stored as answers):
- 4 categories, 12 products (3 per category), `unit_price` fixed per product.
- October and November of the same year, excluding the duplicate: 140–160 rows in October, 130–150 in November (fewer because of the contrast category below).
- Without the duplicate: November `net_revenue` is 10–20% lower than October.
- Decomposition `Δnet = Δgross − Δdiscount − Δrefund` (Nov minus Oct): the discount increase accounts for ≥ 60% of the net decline; `|Δgross|` ≤ 5% of October gross; refunds nonzero in both months and differ by ≤ 15%.
- Exactly one row in October duplicated exactly (same `sale_id` and all values), placed in the middle part of October (not among the first or last rows of the file). With it, the naive Oct→Nov net decline is at least 2 percentage points larger than without it.
- No other duplicate `sale_id`, no nulls.
- Contrast category (a second, different driver, so that "discounts" is not the correct explanation for every "why" question): exactly one category loses 25–40% of its November `quantity` (fewer order lines) and keeps the October discount rule. For it, without the duplicate: `Δdiscount` ≤ 0 and the gross decline is ≥ 80% of its net decline. Each of the other three categories: net revenue declines, `|Δquantity|` ≤ 10% of October, and its discount increase is ≥ 60% of its net decline.

**`db.py`**: at startup, create a DuckDB file in a temp directory, load both CSVs with explicit column types, close. Reopen **read-only**, then apply verified settings: external access disabled, configuration locked. Expose one function to get the connection. If loading fails, the app fails to start with a clear log message.

**`sql_guard.py`**: `validate(sql: str) -> GuardResult(ok, code, message)`. Rules:
- Exactly one statement; empty or multiple → `MULTIPLE_OR_EMPTY`.
- Root must be a SELECT query (SELECT, WITH…SELECT, UNION of SELECTs), and no INSERT/UPDATE/DELETE anywhere in the tree (e.g. inside a CTE) → else `NOT_READ_ONLY`.
- Every table reference is `products`, `sales` or a CTE defined in the same query → else `TABLE_NOT_ALLOWED`.
- No table functions, and no file/URL readers anywhere in the query (the readers listed in `docs/verified_facts.md` A.1, e.g. `read_csv`, `read_parquet`; any string used as a table) → `FUNCTION_NOT_ALLOWED`.
- Parse error → `PARSE_ERROR` with the parser message.

**`data_service.py`**: four functions returning plain dicts:
- Success: `{"ok": true, "columns": [...], "rows": [[...]], "row_count": int, "truncated": bool}` (schema returns `{"ok": true, "table", "description", "columns": [{"name","type","description"}], "row_count"}`; list returns `{"ok": true, "tables": [{"name","description"}]}`).
- Failure: `{"ok": false, "error": {"code": str, "message": str}}`. Never raises to callers.
- Error codes besides the `sql_guard` codes: `INVALID_ARGUMENT` (wrong argument type or range, e.g. sample `limit` outside `1..SAMPLE_MAX_ROWS`), `QUERY_TIMEOUT` (stopped after `QUERY_TIMEOUT_S`), `QUERY_ERROR` (any other DuckDB error), `INTERNAL_ERROR` (any other exception). Unknown table in schema/sample → `TABLE_NOT_ALLOWED`.
- Query execution wraps the validated SQL as `SELECT * FROM (<sql>) AS q LIMIT MAX_ROWS+1` to detect truncation; returns at most `MAX_ROWS` rows. Timeout per A4. Values JSON-safe (dates as ISO strings, decimals as float).
- Table and column descriptions, including the revenue formulas, come from `data_dictionary.md` content kept in a small Python dict (single source: the dict; the markdown is generated or kept in sync by a test). Both `list_tables` and `get_table_schema` return the table description, so an agent sees the revenue formulas whichever tool it calls first.

**`rest.py`**: routes per sub §4; HTTP 200 with `ok:false` body for validation errors (400 for malformed request bodies, 404 for unknown table on schema/sample).

**`mcp_server.py`**: 4 tools with typed arguments and LLM-readable descriptions (what it does, limits, one example). Arguments: `list_tables()`, `get_table_schema(table: str)`, `get_table_sample(table: str, limit: int = 5)`, `execute_readonly_query(sql: str)`. Return the `data_service` dict unchanged. Annotate every tool `-> dict[str, Any]` so the dict arrives as `structured_content` (bare `-> dict` gives none; verified_facts B.5).

**`main.py`**: compose REST and MCP in one ASGI app per verified facts (A1). Startup builds the DB once. Keep the MCP DNS-rebinding guard at its default (do not pass a custom `transport_security`); stage 6 verifies it through the published port. If a request is rejected by Host checks, stop and report (0.1 rule 5).

### 3.5 Tools
See `mcp_server.py`. Least privilege: no write, no file, no network tools. Errors are returned, not raised.

### 3.6 Guards
- Validation (sql_guard) + isolation (read-only connection, settings locked) + limits (rows, timeout).
- Container: non-root user, port published on `127.0.0.1` only, `read_only: true` root filesystem with a tmpfs for the DuckDB temp dir if verified to work; otherwise document.
- Container memory limit (`mem_limit`) and a restart policy, so one query that exhausts memory kills only the mock container, not other processes on the shared host (the timeout does not prevent it; `docs/verified_facts.md` open issues). Verified in stage 6 (`docs/verified_facts.md` Part C): `mem_limit: 512m`, `memswap_limit: 512m` (no swap) and `restart: unless-stopped`; normal queries pass, an oversized query kills only the container, and it restarts.
- Prompt-injection exposure: none inside this project (no model). Data values are returned as data.

### 3.7 Logging
One log line per request/tool call: interface (rest/mcp), route or tool, status (ok/error code), duration ms. Never log result rows. SQL text may be logged truncated to 200 chars. Logs to stdout (docker logs). The line is written after the call returns, so a call whose process is killed (e.g. by the container memory limit) leaves no log line.

## 4. Prompts
None. Tool descriptions in `mcp_server.py` are the only text an LLM will read; keep each under 80 words.

## 5. Outputs and reproducibility
Deliverables: image built by `docker compose build`, seed CSVs, data dictionary, README, tests. Reproducibility: fixed seed, committed CSV, DB rebuilt on every start. `README` records Python and package versions. No known non-determinism.

## 6. Evaluation
| Metric | Source | Why |
| --- | --- | --- |
| Fixture properties hold (including the contrast category) | `tests/test_fixture.py` | agentic-data-investigator's scenarios depend on them (MAC-02). |
| REST and MCP return identical results for the same query | `tests/test_mcp.py` | Proves G3. |
| All negative cases rejected | `tests/test_sql_guard.py`, `tests/test_data_service.py` | Proves G4 (MAC-05). |
| Container smoke check passes | `scripts/mcp_client_check.py` against the running container | MAC-01, MAC-04. |

No LLM evaluation in this project.

## 7. Stages (one per instruction; stop after each)
| # | Stage | Check | Wait for human? |
|---|---|---|---|
| 1 | Setup + verify library API (duckdb, sqlglot, fastapi, mcp) | `verified_facts.md` part A | yes |
| 2 | **Spike**: one ASGI app serving `/health` + MCP hello tool; DuckDB read-only settings; query interrupt | part B; go/no-go table | yes |
| 3 | Fixture generator + data dictionary + fixture tests | `pytest tests/test_fixture.py` | yes |
| 4 | `db.py`, `sql_guard.py`, `data_service.py` + unit tests | `pytest` (guard + service) | yes |
| 5 | `rest.py`, `mcp_server.py`, `main.py` + in-process tests | `pytest` all | yes |
| 6 | Docker + compose + `mcp_client_check.py` against container | container logs, script output | yes |
| 7 | README + final check | §8 checklist | yes |

## 8. Acceptance criteria
- [ ] MAC-01 `docker compose up -d` → `/health` ready, no credentials.
- [ ] MAC-02 restart gives identical data; fixture tests pass.
- [ ] MAC-03 REST smoke tests pass.
- [ ] MAC-04 `mcp_client_check.py` lists exactly 4 tools and runs an aggregate query with real rows.
- [ ] MAC-05 negative tests pass (writes, multi-statement, file/URL functions, unknown table, huge result).
- [ ] MAC-06 README complete (start, stop, data dictionary, example calls, MCP URL).
- [ ] G6: grep the image file list and repo for answer/expected files → none.
- [ ] No secret in tracked files; fresh-clone run works; tests pass.
- [ ] (Optional) Stage reports saved in `docs/stage_reports.md`.

## 9. Out of scope (future work)
S3/Parquet/Delta, more datasets or scenario generators, auth, caching, metrics endpoints, multiple containers, web UI.

## 10. Portfolio workflow (approved design, pending implementation)

### 10.1 Validate and clean (portfolio step 3)

Keep the original startup path in [db.py](app/db.py) as the default. A separate local batch job is the only portfolio writer. Read immutable [seed CSVs](data/seed/) using the declared column names and types. Track the input content version, transformation revision and source row positions. Never use an LLM or evaluation answers.

- Require all declared fields, valid types, nonempty keys, one product per `product_id` and an existing product for each sale. A sale represents one order line, keyed by `sale_id`. An order can have many lines.
- For identical copies across all fields, keep one and record each excluded position and reason. Two identical copies give one clean line and one excluded copy. For the same ID with conflicting values, isolate the entire group and reject the batch. Reject missing fields, invalid keys, broken references or unreadable inputs. Record the failure without publishing partial data.
- Keep rejected rows and batch records outside the serving database and image. Record the outcome and reason per batch. Do not log raw rows.

### 10.2 Reconcile and publish (portfolio step 4)

Join clean sales to products on `product_id`. Group by calendar month of `sale_date` and category. Store the monthly breakdown locally for inspection. As defined in the [dictionary](docs/data_dictionary.md), `net_revenue` is money retained after discounts and refunds, computed as `SUM(quantity * unit_price - discount_amount - refund_amount)` in decimal EUR. This total has no denominator. For line S0001, 3 × €80 − €12 − €0 = €228.

Reconcile each monthly category sum across categories with the direct monthly total from clean sales to the cent. Require one joined row per clean line. Build and close a separate DuckDB version with only `products` and `sales`. Publish by atomically switching the current version reference after all checks pass. An interrupted or rejected load must leave the previous version readable. Reloading identical inputs with the same rules must yield identical sorted rows and totals.

### 10.3 Serve and verify (portfolio step 5)

Mount published data read-only. At startup in portfolio mode, pin one published version until restart. Fail clearly if it is missing or invalid. Never fall back to course data. Preserve §3.6 safeguards, the two-table allowlist and four MCP tools. Add `data_mode=portfolio` and an opaque `data_version` identifying the published snapshot to every successful data-service response, including discovery. Expose no file paths, expected values or hints. Keep the course response format unchanged.

Acceptance requires identical REST and MCP results for the same query and version, refusal of writes and external access, and no access to local review files. Verify a successful load, a repeat, a conflicting row and an interrupted publication on isolated inputs. The [investigator](../agentic-data-investigator/SPEC.md) §10 checks version consistency and numerical claims separately.
