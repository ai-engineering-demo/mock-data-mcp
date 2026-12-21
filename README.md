# Mock Data Platform (mock-data-mcp)

[![Offline tests](https://github.com/ai-engineering-demo/mock-data-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/ai-engineering-demo/mock-data-mcp/actions/workflows/tests.yml)

> A small data platform: it validates raw sales CSVs, publishes reconciled and versioned DuckDB batches, and serves exactly one version read-only over MCP and REST to the AI agents of [agentic-data-investigator](https://github.com/ai-engineering-demo/agentic-data-investigator).

## Purpose

**What:** a batch pipeline plus one Docker container for a small, synthetic e-commerce dataset (two tables, `products` and `sales`). **Why:** an AI agent that investigates revenue needs clean, versioned data it cannot change, without real data, credentials or a VPN. **Impact:** the agents read the data only through 4 read-only MCP tools, and every answer carries the `data_version` it came from; the REST API is for smoke tests and manual debugging.

Terms: **MCP** (Model Context Protocol) is a standard way for a program to list and call "tools" on a server. **Streamable HTTP** is the MCP transport that runs over normal HTTP. **DuckDB** is an embedded SQL database (no separate database server).

Flow, in order:

1. [Publish](scripts/publish_batch.py) clean DuckDB from [seed CSVs](data/seed/). [db.py](app/db.py) opens it read-only and refuses startup without a valid publication.
2. A request arrives over REST ([app/rest.py](app/rest.py)) or MCP ([app/mcp_server.py](app/mcp_server.py)).
3. Both call the same functions in [app/data_service.py](app/data_service.py). SQL text is first checked by [app/sql_guard.py](app/sql_guard.py).
4. The result, or a structured error, is returned and one log line is written.

The meaning of every table and column, and the revenue formulas, are in the [data dictionary](docs/data_dictionary.md). The design is in [SPEC.md](SPEC.md); verified library and container behavior is in [docs/verified_facts.md](docs/verified_facts.md).

## Pipeline at a glance

Follow the numbers: only the batch job (1–3) writes data; the container (4–5) only reads the version that `current.json` names.

```mermaid
flowchart LR
    S[("Source CSVs<br/>products · sales<br/>never modified")] -->|1. validate| V["validate_batch<br/>types · keys · references<br/>duplicates"]
    V -->|rejected| X["manifest.json lists the errors<br/>last good version kept"]
    V -->|2. validated| P["publish_batch<br/>DuckDB + monthly_revenue.csv<br/>totals reconciled to the cent"]
    P -->|3. atomic switch| C["current.json<br/>data_version"]
    C -->|4. read-only mount| D["Container: FastAPI + MCP<br/>SQL guard · row and time limits"]
    D -->|5. MCP tools| A["agentic-data-investigator<br/>Lead · Analyst · Critic"]
    D -->|REST| R["curl / smoke tests"]

    classDef data fill:#e8f1fd,stroke:#257de0,color:#0b2540
    classDef serve fill:#eef6ee,stroke:#3c8c3c,color:#0f2e0f
    class S,V,X,P,C data
    class D,R,A serve
```

**Why the validation step matters.** In the source `sales.csv`, lines 111 and 112 are identical copies of order line `S0110` (4 × €60.00). Validation keeps one copy and records the other in `excluded.json`:

| Data | October order lines | October net revenue |
| --- | --- | --- |
| Source CSV, every line summed | 151 | €9,884.40 |
| Published batch | 150 | €9,644.40 |
| Difference: the excluded copy | 1 | €240.00 |

Net revenue = `SUM(quantity * unit_price - discount_amount - refund_amount)`. The sections below run each numbered step and show its output.

## Prerequisites

| Needed for | Requirement |
| --- | --- |
| Running the service | Docker with Docker Compose. The image installs only [requirements.txt](requirements.txt). |
| Publication and tests | Python 3.14 and [requirements-dev.txt](requirements-dev.txt) on the host |

No API key, LLM or VPN is needed. Building the image and installing packages download from the internet; the running service makes no calls to outside services.

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
```

## 1. Validate and clean a batch

From the repository root, run the [local validator](scripts/validate_batch.py) with the development environment. The source CSVs are never modified.

```bash
.venv/bin/python -m scripts.validate_batch
.venv/bin/python -m pytest tests/test_validate_batch.py -q
```

By default the job reads [data/seed](data/seed/). Use `--source DIR` for an isolated pair of CSVs. It checks the [declared columns and types](app/schema.py), product keys and references. Each invocation creates a separate directory under `outputs/portfolio/` and prints the outcome and manifest path.

- **validated** (exit 0) stages `products.csv` and `sales.csv` for later processing. In the seed, lines 111 and 112 are identical copies of order line `S0110`. Keeping line 111 leaves 289 − 1 = **288 sales rows**, excluding the header.
- **rejected** (exit 1) produces no clean CSVs. Conflicting versions of a sale ID are excluded together. Duplicate product keys, missing products and invalid files also reject the batch.

Open `manifest.json` for the status, input hashes, transformation revision, errors and original line numbers in output order. Inspect `excluded.json` locally for row values and reasons, such as `identical_sale_copy` on line 112. These files stay outside the serving database. Only a final `validated` manifest marks a batch ready for the next step.

## 2–3. Publish monthly revenue

The [publisher](scripts/publish_batch.py) validates a fresh batch before publication. Use `--source DIR` for isolated CSVs.

```bash
.venv/bin/python -m scripts.publish_batch
.venv/bin/python -m pytest tests/test_publish_batch.py -q
```

The command prints `published` and the batch directory on success. Open its `monthly_revenue.csv` to inspect one row per calendar month and category.

| Column | Meaning and calculation | Denominator | Example |
| --- | --- | --- | --- |
| `sale_month` | Year and month of the sale, `strftime(sale_date, '%Y-%m')` | None | `2026-10` |
| `category` | Product group, `products.category` matched on `product_id` | None | `Electronics` |
| `net_revenue` | EUR retained after discounts and refunds, `SUM(quantity * unit_price - discount_amount - refund_amount)` within that month and category | None, a total | `2684.25` |

DuckDB checks that each clean line matches exactly one product. Category totals must equal the direct monthly sum from clean sales to the cent. For October, €2,684.25 + €2,811.75 + €2,557.40 + €1,591.00 = **€9,644.40**. November totals **€8,065.35**.

The closed `portfolio.duckdb` holds only products and sales. After reconciliation, a single rename replaces `outputs/portfolio/current.json`. Its `data_version` names the active directory. Repeating the same inputs creates a new directory with identical sorted data and totals. Earlier directories stay readable.

If publication fails, inspect `manifest.json` for input errors or `failure.json` for build and switch errors. An interruption before the rename leaves the last selection intact. A directory alone never proves publication. The batch history in `publication.json` may be missing after an interruption or write warning. Use `current.json` to determine the active version.

## 4–5. Serve one read-only version

After publication choose one startup method. For local Python, `PORTFOLIO_DIR` defaults to `outputs/portfolio`.

```bash
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

[Compose](docker-compose.yml) includes [read-only mounts](docker-compose.portfolio.yml) for the pointer and database. Recreate the container after publication.

```bash
PORTFOLIO_VERSION=$(.venv/bin/python -c 'import json, re; v=json.load(open("outputs/portfolio/current.json"))["data_version"]; print(re.fullmatch(r"batch-[a-zA-Z0-9_-]+", v).group())') &&
export PORTFOLIO_VERSION && docker compose up -d --build --force-recreate
```

The [database loader](app/db.py) pins one version until restart. A missing pointer, unreadable file or invalid table schema stops startup. [MCP](http://127.0.0.1:8000/mcp) and REST share the same four operations and read-only permissions. In another terminal, inspect the table list and look for duplicated sale IDs.

```bash
curl -s http://127.0.0.1:8000/tables
curl -s http://127.0.0.1:8000/query -H 'Content-Type: application/json' \
  -d '{"sql":"SELECT sale_id FROM sales GROUP BY sale_id HAVING COUNT(*) > 1"}'
```

For the clean seed batch the second query returns `rows: []`. Every successful data response includes `data_version`, the batch ID pinned at startup, for example `batch-_arur0l_`. Restart the local process after publication.

## Start and stop

```bash
.venv/bin/python -m scripts.publish_batch &&
PORTFOLIO_VERSION=$(.venv/bin/python -c 'import json, re; v=json.load(open("outputs/portfolio/current.json"))["data_version"]; print(re.fullmatch(r"batch-[a-zA-Z0-9_-]+", v).group())') &&
export PORTFOLIO_VERSION && docker compose up -d --build --force-recreate
docker compose ps              # wait until STATUS shows "healthy"
curl -s http://127.0.0.1:8000/health
docker compose logs --tail 20  # one line per request or tool call
docker compose restart         # reopen the same mounted version
docker compose down            # stop and remove the container
```

Output of the health call: `{"status":"ok"}`.

Compose requires `PORTFOLIO_VERSION` in the shell for every command. See [.env.example](.env.example) for optional settings.

| Variable | Default | Meaning |
| --- | --- | --- |
| `MOCK_PORT` | 8000 | Port, published on `127.0.0.1` only (1024–65535) |
| `MAX_ROWS` | 500 | Most rows one query returns |
| `SAMPLE_MAX_ROWS` | 20 | Highest sample `limit` |
| `QUERY_TIMEOUT_S` | 5 | Seconds before a query is interrupted |
| `LOG_LEVEL` | INFO | Log level |

If port 8000 is taken, use for example `MOCK_PORT=8001 docker compose up -d` and replace `8000` in the URLs below.

## MCP URL for agentic-data-investigator

```text
http://127.0.0.1:8000/mcp
```

Transport: Streamable HTTP, no authentication. This was verified from a client on the same host. Access from another container or another machine was not tested; the port is published on the host loopback address only.

| MCP tool | Arguments | REST route | Returns |
| --- | --- | --- | --- |
| `list_tables` | none | `GET /tables` | Table names and descriptions |
| `get_table_schema` | `table` | `GET /tables/{table}/schema` | Columns, types, descriptions, row count |
| `get_table_sample` | `table`, `limit` (default 5) | `GET /tables/{table}/sample?limit=n` | First rows of a table |
| `execute_readonly_query` | `sql` | `POST /query` | Rows of one read-only query |
| — | — | `GET /health` | Readiness |

### Result fields

| Field | Meaning | How it is computed | Example |
| --- | --- | --- | --- |
| `ok` | The call succeeded | `false` whenever `error` is present | `true` |
| `columns` | Column names | From the DuckDB result | `["category", "product_count"]` |
| `rows` | Rows as lists, in `columns` order | Dates as `YYYY-MM-DD` text, decimals as numbers | `[["Electronics", 3]]` |
| `row_count` (query, sample) | Number of rows **returned** | `min(rows the query produces, row cap)`; the cap is `MAX_ROWS`, or `limit` for a sample | 4 categories → `4` |
| `row_count` (schema) | Number of rows in the table | `count(*)` | `288` for `sales` |
| `truncated` | More rows exist than were returned | The service reads up to cap + 1 rows; `true` if the extra row exists | sample of 3 from 12 products → `true` |

Failures are `{"ok": false, "error": {"code": ..., "message": ...}}`.

## REST examples

Outputs below are from a fresh clone of this repository.

List the tables:

```bash
curl -s http://127.0.0.1:8000/tables
```

```json
{"ok":true,"tables":[{"name":"products","description":"One row per product: identifier, name and category."},{"name":"sales","description":"One row per order line (October and November 2026); money values in EUR. Per line: gross_revenue = quantity * unit_price; net_revenue = quantity * unit_price - discount_amount - refund_amount. Totals are sums of the per-line values."}],"data_version":"batch-_arur0l_"}
```

Table schema (output shortened at `…`):

```bash
curl -s http://127.0.0.1:8000/tables/sales/schema
```

```json
{"ok":true,"table":"sales","description":"One row per order line …","columns":[{"name":"sale_id","type":"VARCHAR","description":"Identifier of the order line"},{"name":"order_id","type":"VARCHAR","description":"Order that the line belongs to"}],"row_count":288,"data_version":"batch-_arur0l_"}
```

Sample rows:

```bash
curl -s "http://127.0.0.1:8000/tables/products/sample?limit=3"
```

```json
{"ok":true,"columns":["product_id","product_name","category"],"rows":[["P01","Wireless Mouse","Electronics"],["P02","Bluetooth Speaker","Electronics"],["P03","USB-C Hub","Electronics"]],"row_count":3,"truncated":true,"data_version":"batch-_arur0l_"}
```

Aggregate query:

```bash
curl -s -X POST http://127.0.0.1:8000/query -H 'Content-Type: application/json' \
  -d '{"sql": "SELECT category, count(*) AS product_count FROM products GROUP BY category ORDER BY category"}'
```

```json
{"ok":true,"columns":["category","product_count"],"rows":[["Electronics",3],["Home & Kitchen",3],["Office",3],["Sports",3]],"row_count":4,"truncated":false,"data_version":"batch-_arur0l_"}
```

A rejected write (HTTP 200 with `ok: false`):

```bash
curl -s -X POST http://127.0.0.1:8000/query -H 'Content-Type: application/json' \
  -d '{"sql": "DELETE FROM sales"}'
```

```json
{"ok":false,"error":{"code":"NOT_READ_ONLY","message":"Use a read-only SELECT on products and sales."}}
```

An unknown table on schema or sample (HTTP 404):

```bash
curl -s http://127.0.0.1:8000/tables/customers/schema
```

```json
{"ok":false,"error":{"code":"TABLE_NOT_ALLOWED","message":"Unknown table. Use one of: products, sales"}}
```

A malformed request (bad JSON, missing `sql`, non-integer `limit`) returns HTTP 400 with code `INVALID_ARGUMENT`.

## MCP examples

One successful query and one rejected query, using the official `mcp` client:

```bash
.venv/bin/python - <<'EOF'
import asyncio
import json

from mcp import Client

SQL = (
    "SELECT sale_id, sale_date, quantity * unit_price AS gross_revenue "
    "FROM sales ORDER BY sale_id LIMIT 3"
)


async def main() -> None:
    async with Client("http://127.0.0.1:8000/mcp") as client:
        tools = (await client.list_tools()).tools
        print([tool.name for tool in tools])
        for sql in (SQL, "SELECT * FROM read_csv('/etc/passwd')"):
            result = await client.call_tool("execute_readonly_query", {"sql": sql})
            print(json.dumps(result.structured_content))


asyncio.run(main())
EOF
```

```text
['list_tables', 'get_table_schema', 'get_table_sample', 'execute_readonly_query']
{"ok":true,"columns":["sale_id","sale_date","gross_revenue"],"rows":[["S0001","2026-10-01",240.0],["S0002","2026-10-01",120.0],["S0003","2026-10-01",12.0]],"row_count":3,"truncated":false,"data_version":"batch-_arur0l_"}
{"ok":false,"error":{"code":"FUNCTION_NOT_ALLOWED","message":"Use a read-only SELECT on products and sales."}}
```

The check script [scripts/mcp_client_check.py](scripts/mcp_client_check.py) lists the tools and runs one aggregate query:

```bash
.venv/bin/python scripts/mcp_client_check.py            # optional argument: MCP URL
```

It prints these lines first, then the column names and the first 5 rows, and exits with code 0:

```text
url: http://127.0.0.1:8000/mcp
tools (4): list_tables, get_table_schema, get_table_sample, execute_readonly_query
row_count: 8 (truncated: False)
```

## Preview the sales data

From the project root, run [export_charts.py](scripts/export_charts.py) with the local Python 3.14 environment. It reads both [seed CSVs](data/seed/) directly and needs no running container.

```bash
.venv/bin/python scripts/export_charts.py
```

Open the two SVGs in `outputs/run_charts/`. `01-order-line.svg` shows how to calculate net revenue for one sale. `02-s1-s7.svg` compares all categories (S1) with Sports (S7) after counting identical lines once. Bars show the effect on net revenue. For example, €42.25 less in Sports discounts adds €42.25 to net revenue.

## Tests

```bash
.venv/bin/python -m pytest
```

```text
195 passed in 4.74s
```

The tests run on the host and do not need the container. The time differs between runs.

## Safeguards

| Layer | What it does |
| --- | --- |
| SQL check ([app/sql_guard.py](app/sql_guard.py)) | Allows one read-only `SELECT` / `WITH` / `UNION` query over `products`, `sales` and visible common table expressions (CTEs). A name defined by `WITH` inside a subquery stays local to that subquery. Rejects file and URL readers. |
| Database ([app/db.py](app/db.py)) | Opened read-only, external access disabled, configuration locked |
| Limits | `MAX_ROWS`, `SAMPLE_MAX_ROWS`, `QUERY_TIMEOUT_S` |
| Container ([docker-compose.yml](docker-compose.yml)) | Non-root user, port on `127.0.0.1` only, read-only root filesystem with a 64 MB `/tmp`, `mem_limit` 512 MB without swap, `restart: unless-stopped` |
| Logs | Interface, operation, status, duration, arguments cut to 200 characters; no result rows |

Error codes: `MULTIPLE_OR_EMPTY`, `NOT_READ_ONLY`, `TABLE_NOT_ALLOWED`, `FUNCTION_NOT_ALLOWED`, `PARSE_ERROR` (SQL check); `INVALID_ARGUMENT`, `QUERY_TIMEOUT`, `QUERY_ERROR`, `INTERNAL_ERROR` (execution).

### Known limitations

- **One query can use all the container memory.** This was measured with `unnest(range(2000000000))` in `FROM`, which the SQL check now rejects (`FUNCTION_NOT_ALLOWED`). List functions in the select list, such as `SELECT unnest(range(n))`, still pass the check; that form was not measured. Neither the timeout nor DuckDB's own memory setting prevents this. The kernel then kills the container and Docker restarts it; requests in progress are lost and the killed call leaves no log line. See [docs/verified_facts.md](docs/verified_facts.md), Part C.
- **One shared database connection:** queries run one at a time, so a request waits for the one before it.
- **No authentication.** The service is meant for the local host only.

## Versions

| Component | Version |
| --- | --- |
| Python (host, tests) | 3.14.4 |
| Python (image, `python:3.14-slim`) | 3.14.11; the tag is not pinned to a patch version |
| duckdb | 2.0.1 |
| sqlglot | 30.40.0 |
| fastapi | 0.168.0 |
| uvicorn | 0.56.0 |
| mcp | 2.3.0 |
| pandas / pytest / httpx (host only) | 3.1.2 / 9.2.0 / 0.29.0 |
| Docker Engine / Compose used for verification | 29.9.2 / 5.6.1 |
