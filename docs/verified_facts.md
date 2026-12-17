# Verified facts

This file lists library facts that later stages may rely on. **What:** exact imports, signatures and behavior of the pinned libraries. **Why:** SPEC 0.2 forbids writing library code from memory. **How:** every fact names its proof: a file under `.venv/lib/python3.14/site-packages/` (shortened to `SP/` below), a command that was run, or an official docs URL. **Impact:** if a later stage sees behavior that differs from this file, it stops and reports (SPEC 0.1 rule 5).

Facts marked **unknown** were not verified. Part B holds the runtime spike results of stage 2.

## Environment

| Item | Value | Proof |
| --- | --- | --- |
| Python | 3.14.4 (system `python3.14`; no 3.12 on this Ubuntu 26.04 host, user approved 3.14) | `.venv/bin/python --version` |
| duckdb | 2.0.1 | `importlib.metadata.version` (see Stage report) |
| sqlglot | 30.40.0 | same |
| fastapi | 0.168.0 (pulls starlette 1.10.0) | same |
| uvicorn | 0.56.0 | same |
| mcp | 2.3.0 (pulls mcp-types 2.3.0, httpx2 2.18.1) | same; `SP/mcp-2.3.0.dist-info/METADATA` |
| pandas / pytest / httpx | 3.1.2 / 9.2.0 / 0.29.0 | same |

All eight versions equal the newest on PyPI at install time (`pip index versions <pkg>`).

## Part A: library API

### A.1 duckdb 2.0.1

| Fact | Detail | Proof |
| --- | --- | --- |
| Open a connection | `duckdb.connect(database: object = ':memory:', read_only: bool = False, config: dict = {}) -> DuckDBPyConnection` | `inspect.signature(duckdb.connect)` |
| Read-only connection | `duckdb.connect("t.duckdb", read_only=True)` works on an existing file; `duckdb_settings()` then reports `access_mode = read_only`. `CREATE TABLE` fails with `InvalidInputException: Cannot execute statement of type "CREATE" on database "t" which is attached in read-only mode!` | probe command in scratchpad (Stage report); reproducible via `scripts/spike_mcp.py` check 2 (B.2) |
| Disable external access | Setting name `enable_external_access` (default `true`). Description: "Allow the database to access external state, e.g. through loading/installing modules, COPY TO/FROM, CSV readers, pandas replacement scans, etc." | `SELECT name, value, description FROM duckdb_settings()` |
| Lock configuration | Setting name `lock_configuration` (default `false`). Description: "Whether configurations can be altered." | same |
| Exceptions to external-access block | `allowed_directories` and `allowed_paths` (both default `[]`) are "ALWAYS allowed ... even when enable_external_access is false". Keep them empty. | same |
| Extension autoload | `autoload_known_extensions` and `autoinstall_known_extensions` both default `true`. Interaction with `enable_external_access=false`: see B.6. | same |
| Apply both settings at open | `config={"enable_external_access": "false", "lock_configuration": "true"}` with `read_only=True`: `read_csv('t.csv')` fails with `PermissionException: ... file system operations are disabled by configuration`; `SET enable_external_access=true` fails with `InvalidInputException: Cannot change configuration option "enable_external_access" - the configuration has been locked` | probe command |
| Load CSV with explicit types | SQL: `CREATE TABLE t AS SELECT * FROM read_csv('t.csv', header=true, columns={'a':'INTEGER','b':'VARCHAR','d':'DATE'})`; `DESCRIBE t` returned `a INTEGER, b VARCHAR, d DATE` | probe command |
| Interrupt a running query | `DuckDBPyConnection.interrupt(self) -> None`, docstring "Interrupt pending operations". Also `query_progress` exists. Stopping a query running in another thread and the exception raised: see B.3. | `duckdb.DuckDBPyConnection.interrupt.__doc__`; `dir(...)` |
| Type stubs | Shipped as `SP/_duckdb-stubs/` (no `.pyi` next to `duckdb/__init__.py`). | `ls SP` |
| Run a query and read results | `DuckDBPyConnection.execute(self, query: object, parameters: object \| None = None) -> DuckDBPyConnection` returns the same connection; then `con.description` (list of 7-tuples, `[0]` is the column name) and `con.fetchall(self) -> list` (list of tuples). Also `fetchmany(self, size: int = 1) -> list`, `close(self) -> None`. | docstrings (`inspect.signature` fails on these nanobind methods); stage 4 probe command (Stage report) |
| Python value types | `DATE` → `datetime.date`, `DECIMAL(10,2)` → `decimal.Decimal`, `INTEGER` → `int`, `VARCHAR` → `str`. `SELECT 1/0` returns `inf` (a float JSON cannot hold). | stage 4 probe command (Stage report) |
| `DESCRIBE <table>` | Columns `column_name, column_type, null, key, default, extra`; `column_type` is a string such as `DECIMAL(10,2)`. | stage 4 probe command (Stage report) |
| ORDER BY in a wrapped query | `SELECT * FROM (\n<query ORDER BY sale_id DESC>\n) AS q LIMIT 3` kept the inner order (`S0288, S0287, S0286` after the stage 6 fixture update; `S0298, S0297, S0296` before). | stage 4 probe command (Stage report); `tests/test_data_service.py::test_order_by_inside_query_is_kept` |
| `interrupt()` with no query running | No effect on the next query (`SELECT 1` then returned `[(1,)]`). So a timeout timer that fires just after a query ends is harmless. | stage 4 probe command (Stage report) |
| Exception classes | `duckdb.Error` is the base; `InterruptException` → `DatabaseError` → `Error`. Others seen: `CatalogException` (unknown table), `BinderException`, `ParserException`, `ConversionException`, `PermissionException`, `InvalidInputException`. | `duckdb.InterruptException.__mro__`; stage 4 probe command (Stage report) |
| Files used as tables | `FROM 'data.csv'` **and** `FROM "data.csv"` (double quotes) are both treated as file scans; with external access off both fail with `PermissionException: ... Cannot access file "data.csv" ...`. | stage 4 probe command (Stage report) |
| File readers are table functions | All `read_*` functions, `parquet_scan`, `parquet_*` metadata functions, `glob`, `sniff_csv`, `query`, `query_table` are `function_type='table'` in `duckdb_functions()`. Scalar use (`SELECT read_csv('x')`) fails with `BinderException: ... is a table function but it was used as a scalar function`. | `SELECT ... FROM duckdb_functions()`; stage 4 probe command (Stage report) |
| Memory use of one large list | Default `memory_limit` of the app connection on this 30 GiB host: `24.4 GiB`. `SELECT count(*) FROM unnest(range(200000000))` peaked at 14.2 GB RSS in 27 s. In a fresh process with `memory_limit='1GB'` (reported as `953.6 MiB`) the same query also succeeded with 14.2 GB peak RSS in 27.4 s: `memory_limit` does not cap it. Through `data_service` (`QUERY_TIMEOUT_S=5`), `unnest(range(50000000))` returned `QUERY_TIMEOUT` after 6.4 s with 3.6 GB peak RSS: the interrupt takes effect only after the list is built. `unnest(range(2000000000))` grew to 21 GB RSS and the kernel OOM killer killed the process (`Out of memory: Killed process ... (python) ... anon-rss:20990260kB`). | stage 4 review probe command; `journalctl -k` |

### A.2 sqlglot 30.40.0

| Fact | Detail | Proof |
| --- | --- | --- |
| Parse with DuckDB dialect | `sqlglot.parse(sql, read=None, dialect=None, **opts) -> list[Expr \| None]`; `sqlglot.parse_one(sql, read=None, dialect=None, into=None, **opts) -> Expr`. Use `dialect="duckdb"`. | `inspect.signature`; `SP/sqlglot/__init__.py:93,116` |
| Number of statements | `len(sqlglot.parse(sql, dialect="duckdb"))`. `"...; DROP TABLE x"` gives 2 (`Select`, `Drop`). Empty string `""` and `";"` both give `[None]` (length 1, element `None`). | probe command |
| Statement type | `isinstance(tree, exp.Query)` is `True` for `Select` and `Union` roots (incl. `WITH ... SELECT`, root is `Select`); `False` for `Insert`, `Pragma`, `Attach`, `Copy`, `Set`, `Drop`. `exp.Query/Select/Union/CTE/Table` live in `sqlglot.expressions.query`; import as `from sqlglot import exp`. | probe command |
| Table references | `tree.find_all(exp.Table)`; `.name` is the table name. `WITH c AS (SELECT * FROM sales) ... JOIN products` gives `['c','products','sales']`. A string as table (`FROM 'data.csv'`) gives a `Table` named `data.csv` with an `Identifier` child. | probe command |
| CTE names | `[c.alias_or_name for c in tree.find_all(exp.CTE)]` gives `['c']` | probe command |
| CTE visibility | `from sqlglot.optimizer.scope import traverse_scope`. `traverse_scope(expression: exp.Expr) -> list[Scope]` groups table references (`scope.tables`) with visible CTEs (`scope.cte_sources`). | Installed source `SP/sqlglot/optimizer/scope.py:181,301,709,908–941` |
| Function calls | `tree.find_all(exp.Func)` (`exp.Func` in `sqlglot.expressions.core`). Known functions get classes (`Sum`, `ReadCSV`, `ReadParquet`); unknown ones are `exp.Anonymous` (e.g. `getenv('HOME')`, `my_func(1)`). | probe command |
| Table functions | `FROM read_csv(...)` gives a `Table` with `.name == ''` and `.this` of type `ReadCSV`; `read_parquet` gives `ReadParquet`; `my_func(1)` gives `Anonymous`. | probe command |
| Parse errors | `sqlglot.errors.ParseError`; `"SELECT ("` raises `ParseError: Required keyword: 'this' missing for <class 'sqlglot.expressions.core.Paren'>. Line 1, Col: 8.` | probe command |
| Invalid SQL that parses | `"SELEC * FRM"` does **not** raise; it parses to `exp.Mul` (not a `Query`). | probe command |
| More statement types | `UPDATE`→`Update`, `DELETE`→`Delete`, `CREATE`→`Create`, `DESCRIBE`→`Describe`, `SHOW`→`Show`, `SUMMARIZE`→`Summarize`, `INSTALL`→`Install`; `LOAD httpfs` and `CALL ...` fall back to `Command` (with a logged warning). None is an `exp.Query`; `FROM sales` (FROM-first) parses to `Select`. `EXPORT DATABASE 'x'` raises `ParseError`. | stage 4 probe command (Stage report) |
| Comment after the last `;` | `"SELECT 1; -- c"` parses to `[Select, Semicolon]`; the `exp.Semicolon` node only holds the comment. `"SELECT 1;\n"` gives `[Select]`; `"  ;  ;"` gives `[None, None]`. | stage 4 probe command (Stage report) |
| Quoted names | `FROM 'data.csv'`, `FROM "data.csv"` and `FROM "sales"` all give `Table` with `Identifier(quoted=True)`; the AST cannot tell a string from a quoted identifier. Unquoted `SALES` keeps its case in `.name`. | stage 4 probe command (Stage report) |
| Qualified names | `FROM main.sales` gives `Table(name='sales', db='main')`; `.db` and `.catalog` are `''` when absent. | stage 4 probe command (Stage report) |
| Function names | `exp.Anonymous` → `.name` (e.g. `read_text`); typed classes → `.sql_name()` (`ReadCSV` → `READ_CSV`, `ReadParquet` → `READ_PARQUET`). In FROM, `range(3)` becomes `GenerateSeries`; `read_csv_auto`, `read_json`, `read_text`, `read_blob`, `parquet_scan`, `glob`, `sniff_csv`, `query`, `query_table`, `duckdb_settings` are `Anonymous`. | stage 4 probe command (Stage report) |
| Tokenizer errors | `"SELECT 'abc"` raises `sqlglot.errors.TokenError` (`Error tokenizing ...`), not `ParseError`; both subclass `SqlglotError`. `ParseError.errors` is a list of dicts with `description`, `line`, `col` (`str(ParseError)` contains ANSI underline codes). | `ParseError.__mro__`; stage 4 probe command (Stage report) |
| Tokenize | `sqlglot.tokenize(sql, read=None, dialect=None) -> list[Token]`; `Token.token_type` (`sqlglot.tokens.TokenType.SEMICOLON` for `;`), `Token.start` is the character index. Comments are not tokens; `';'` inside a string is a `STRING` token. | `inspect.signature`; stage 4 probe command (Stage report) |
| Writes nested in a query | `WITH x AS (DELETE FROM sales RETURNING *) SELECT * FROM x` parses to a `Select` root (an `exp.Query`) that contains an `exp.Delete`; the same holds for `INSERT`/`UPDATE` and for such a CTE inside a subquery. `Expr.find(self, *expression_types, bfs=True) -> E \| None` finds them: `tree.find(exp.Insert, exp.Update, exp.Delete)`. `exp.Update` and `exp.Delete` subclass `exp.DML`; `exp.Insert` does **not** (MRO `Insert, Expression, DDL, Selectable`). Without a guard rule, DuckDB rejects these with `Binder Error: WITH clause containing a data-modifying statement must be at the top level`. | `inspect.signature(exp.Expr.find)`; `__mro__`; `SP/sqlglot/expressions/dml.py`; stage 4 review probe command |
| `unnest` in FROM | `FROM unnest([1,2,3])` parses to `exp.Unnest`, not `exp.Table`, so the guard's `exp.Table` check does not see it; before stage 7 it returned 3 rows. It reads no file. `FROM range(3)` and `FROM generate_series(1, 3)` are `Table` nodes and are rejected. Since stage 7 the guard also rejects every `exp.Unnest` node (`FROM`, `JOIN`, `LATERAL`); a scalar `SELECT unnest([1,2,3])` parses to a different node and is still accepted. | stage 4 review probe command; stage 7 probe with `sqlglot.parse_one(...).find_all(exp.Unnest)`; `tests/test_sql_guard.py` |

### A.3 mcp 2.3.0 (official Python SDK)

| Fact | Detail | Proof |
| --- | --- | --- |
| v1 `FastMCP` removed | `mcp.server.fastmcp` raises `ModuleNotFoundError`: "FastMCP was renamed to MCPServer (from mcp.server.mcpserver import MCPServer)". | `SP/mcp/server/fastmcp.py` |
| Create a server | `from mcp.server.mcpserver import MCPServer`; `MCPServer(name=None, title=None, description=None, instructions=None, ..., version="", *, tools=None, ..., lifespan=None, ...)` | `SP/mcp/server/mcpserver/server.py:157` |
| Register a tool | `@server.tool(name=None, title=None, description=None, annotations=None, icons=None, meta=None, structured_output=None)` (must be called: `@server.tool()`); also `server.add_tool(fn, ...)` | `server.py:669`, `:618` |
| Typed arguments | Input schema is built from type hints. `def sample(table: str, limit: int = 5) -> dict` gives `{"properties": {"table": {"type":"string"}, "limit": {"default":5,"type":"integer"}}, "required":["table"]}`. A bad type (`limit="x"`) returns `is_error=True` with a pydantic message, no exception in the client. | in-process probe with `Client(server)` |
| Tool result shape | A `dict` return arrives as one text content item with the JSON text; `structured_content` was absent in that probe. `CallToolResult` fields: `meta, content, structured_content, is_error, result_type`. | same probe; `CallToolResult.model_fields` |
| Streamable HTTP ASGI app | `server.streamable_http_app(*, streamable_http_path="/mcp", json_response=False, stateless_http=False, ..., transport_security=None, host="127.0.0.1") -> Starlette` | `server.py:1288` |
| Default MCP path | `/mcp` (`streamable_http_path` default). Docs: "`Mount("/", ...)` plus the default `/mcp` path keeps the endpoint at `/mcp`." | `server.py:1291`; https://py.sdk.modelcontextprotocol.io/v2/run/asgi/ |
| DNS-rebinding guard | If `transport_security is None` and `host` is `127.0.0.1`, `localhost` or `::1` (default `127.0.0.1`), the app only accepts Host headers `127.0.0.1:*`, `localhost:*`, `[::1]:*`. Host `127.0.0.1:8000` accepted over real HTTP (B.1); effect inside Docker: see Part C. | `SP/mcp/server/lowlevel/server.py:752-757` |
| Lifespan requirement | The returned Starlette app has `lifespan=lambda app: session_manager.run()`. When mounted, that lifespan does not run; the host app must enter `server.session_manager.run()` in its own lifespan. `run()` may be called only once per instance. Without it: `RuntimeError: Task group is not initialized. Make sure to use run().` | `lowlevel/server.py:856-860`; `SP/mcp/server/streamable_http_manager.py:131-185`; docs run/asgi ("a mounted sub-application's lifespan never runs") |
| `session_manager` property | Raises `RuntimeError` if read before `streamable_http_app()` was called. | `server.py:314-322` |
| Client over Streamable HTTP | `from mcp import Client`; `async with Client("http://localhost:8000/mcp") as client:` then `await client.list_tools()` (returns `ListToolsResult`, `.tools[i].name/.description/.input_schema`) and `await client.call_tool(name, arguments=None, read_timeout_seconds=None, ...) -> CallToolResult`. Lower level: `mcp.client.streamable_http.streamable_http_client(url, *, http_client: httpx2.AsyncClient \| None = None, ...)`. | `SP/mcp/client/client.py:267,756,951`; `streamable_http.py:713`; https://py.sdk.modelcontextprotocol.io/v2/client/transports/ |
| HTTP library | The MCP client uses `httpx2`, not `httpx`. | `streamable_http.py:12`; METADATA `Requires-Dist: httpx2>=2.10.0` |
| Run over a real HTTP socket end to end | Works; see B.1. | — |
| Tool description source | `Tool.from_function`: `func_doc = description or fn.__doc__ or ""` (the docstring is used as is, not dedented). Stage 5 passes `description=` explicitly. | `SP/mcp/server/mcpserver/tools/base.py:85` |
| Sync tools run on a worker thread | `FuncMetadata.call_fn`: async tools are awaited; sync tools run via `anyio.to_thread.run_sync(...)`, so a slow sync tool does not block the event loop. | `SP/mcp/server/mcpserver/utilities/func_metadata.py:150-164` |
| `MCPServer` configures root logging | `MCPServer.__init__` calls `configure_logging(self.settings.log_level)` (default `"INFO"`), which runs `logging.basicConfig(level=..., format="%(message)s", handlers=[RichHandler(stderr) or StreamHandler()])`; in this venv `rich` is absent, so the handler is `StreamHandler(stderr)`. `app/main.py` builds the server at import time, so a later plain `basicConfig` is a no-op: with `LOG_LEVEL=WARNING` the root stayed `INFO`, stderr, format `%(message)s`. `main()` therefore calls `basicConfig(..., force=True)`. | `SP/mcp/server/mcpserver/server.py:267`; `SP/mcp/server/mcpserver/utilities/logging.py:19-39`; stage 5 review probe |

### A.4 fastapi 0.168.0 / starlette 1.10.0

| Fact | Detail | Proof |
| --- | --- | --- |
| Mount a sub-ASGI app | `FastAPI.mount(self, path: str, app: ASGIApp, name: str \| None = None) -> None` | `inspect.signature(FastAPI.mount)` |
| Lifespan parameter | `FastAPI(..., lifespan=...)`: an `@asynccontextmanager` function taking the app. Async-generator and generator functions are deprecated in starlette. | `SP/fastapi/applications.py:548`; `SP/starlette/routing.py:603-620` |
| Lifespan return annotation | Annotate the `@asynccontextmanager` lifespan `-> AsyncGenerator[None]` (`from collections.abc import AsyncGenerator`), as in `scripts/spike_mcp.py:64`. `-> AsyncIterator[None]` is flagged by the type checker only: typeshed marks that overload `@deprecated("Annotating the return type as `-> AsyncIterator[Foo]` with `@asynccontextmanager` is deprecated. Use `-> AsyncGenerator[Foo]` instead.")`. At runtime there is no warning (checked with `python -W error`). | Pylance typeshed `stdlib/contextlib.pyi:110-117` (`ms-python.vscode-pylance-2026.4.1`); `.venv/bin/python -W error -c ...` |
| Mounted apps' lifespans do not run | `Router.lifespan` enters only its own `lifespan_context`; `class Mount` has no lifespan handling (0 matches). Docs: "A mounted sub-application has its own lifespan. Starting the main application runs only the main application's lifespan." | `SP/starlette/routing.py:652-677`; https://fastapi.tiangolo.com/advanced/lifespan/ |
| Combining lifespans | Enter the MCP session manager inside the FastAPI lifespan: `async with mcp_server.session_manager.run(): yield`. The docs pattern for two MCP servers uses one `AsyncExitStack`. Run end to end: see B.1. | docs run/asgi; facts above |
| Lifespan dependencies | `Depends(dependency, *, use_cache=True, scope: Literal['function','request','lifespan'] \| None = None, max_concurrency=None)`; `scope="lifespan"` runs once at startup, cleanup at shutdown. FastAPI merges these with `lifespan=` via `_merge_lifespan_context`. Not needed for this project. | `inspect.signature(fastapi.Depends)`; `applications.py:1021`; `SP/fastapi/routing.py:254` |
| Routers | `APIRouter()` with `@router.get/post(path)`; `FastAPI.include_router(router, *, prefix='', ...)`. Routes included before `app.mount("/", ...)` are served by FastAPI (stage 5 tests). | `inspect.signature(FastAPI.include_router)`; `tests/test_rest.py`, `tests/test_mcp.py` |
| Malformed request handler | `FastAPI.add_exception_handler(exc_class_or_status_code, handler)`. Bad JSON, a missing field, a wrong body type or a non-integer query parameter raise `fastapi.exceptions.RequestValidationError` (`exc.errors()` items have `loc`, `msg`); the default handler answers 422 (`SP/fastapi/exception_handlers.py:20-26`). Stage 5 registers its own handler that answers 400. | `inspect.signature`; stage 5 smoke command (Stage report) |
| Request start time for logging | An exception handler gets no start time, so `rest.RequestStartMiddleware` (plain ASGI middleware, added with `app.add_middleware`) stores `perf_counter()` in `scope["state"]["start_time"]`; handlers read it as `request.state.start_time`. Each request gets its own copy of `scope["state"]` (uvicorn `"state": self.app_state.copy()`, same in `TestClient`). | `SP/starlette/requests.py` (`HTTPConnection.state`); `SP/uvicorn/protocols/http/h11_impl.py:227`; `SP/starlette/testclient.py:274,293` |
| `JSONResponse` | `JSONResponse(content, status_code=200, headers=None, media_type=None, background=None)` | `inspect.signature(JSONResponse.__init__)` |
| In-process test client | `fastapi.testclient.TestClient(app, base_url='http://testserver', ...)`; used as `with TestClient(app) as client:` it runs the app lifespan (log shows `StreamableHTTP session manager started` / `shutting down`). Uses `httpx`. | `inspect.signature(TestClient.__init__)`; stage 5 smoke command |

### A.6 uvicorn 0.56.0

| Fact | Detail | Proof |
| --- | --- | --- |
| Server in a background thread | `uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=..., log_level=...))`; `server.run()` in a thread; poll `server.started`; stop with `server.should_exit = True`. Signal handlers are installed only in the main thread (`capture_signals`). Used by `tests/test_mcp.py`. | `inspect.signature(uvicorn.Config.__init__)`; `SP/uvicorn/server.py:72-73,205,329-333` |

### A.5 pandas 3.1.2 / pytest 9.2.0 (used by `tests/test_fixture.py`)

| Fact | Detail | Proof |
| --- | --- | --- |
| Read CSV | `pd.read_csv(filepath_or_buffer, *, ..., dtype=None, ..., parse_dates=...)` | `inspect.signature(pd.read_csv)`; used in the passing test |
| Duplicate rows | `DataFrame.duplicated(subset=None, keep='first')`; `DataFrame.drop_duplicates(subset=None, *, keep='first', inplace=..., ignore_index=False)` | `inspect.signature` |
| Grouping | `DataFrame.groupby(by=None, ..., as_index=True, sort=True, ...)`; `DataFrameGroupBy.sum(numeric_only=False, ...)`, `.nunique(dropna=True)` | `inspect.signature` |
| Checks | `DataFrame.isna()`, `Series.isin(values)`, `Series.nunique(dropna=True)` | `inspect.signature` |
| pytest fixture | `pytest.fixture(fixture_function=None, *, scope='function', params=None, autouse=False, ids=None, name=None)` | `inspect.signature(pytest.fixture)` |

## Open issues

| Issue | Detail | Needed in |
| --- | --- | --- |
| Error codes from `data_service` (now listed in SPEC 3.4) | `data_service` adds `INVALID_ARGUMENT` (bad `sql`/`limit` type or range), `QUERY_TIMEOUT` (interrupted after `QUERY_TIMEOUT_S`), `QUERY_ERROR` (any other `duckdb.Error`), `INTERNAL_ERROR` (any other exception). Unknown table in schema/sample returns `TABLE_NOT_ALLOWED` (same code as `sql_guard`). Stage 5 maps `TABLE_NOT_ALLOWED` from schema/sample to HTTP 404 (SPEC 3.4 `rest.py`). | resolved in stage 5 (`tests/test_rest.py::test_unknown_table_is_404`) |
| Sample `limit` out of range | `get_table_sample` returns `INVALID_ARGUMENT` for `limit` outside `1..SAMPLE_MAX_ROWS` instead of clamping it. REST answers HTTP 200 with that body; a non-integer `limit` is a malformed request (HTTP 400). | resolved in stage 5 (`tests/test_rest.py`) |
| One shared connection | `data_service` serializes all DuckDB calls with one `threading.Lock` (one connection, timeout via `interrupt()` on it). Concurrent requests wait for each other. Stage 5: REST routes and MCP tools are sync functions run on worker threads, so a waiting request blocks no event loop. Known limitation, not changed. | stage 7 (README) |
| One query can exhaust memory | A valid `SELECT` can grow until the process is killed (A.1); neither `QUERY_TIMEOUT_S` nor DuckDB `memory_limit` stops it. In the container, `mem_limit: 512m` plus a restart policy kills and restarts only the mock container (Part C); in-flight requests are lost. | stage 7 (README) |

## Part B: runtime spike results (stage 2)

**What:** results of `scripts/spike_mcp.py`, run with `.venv/bin/python scripts/spike_mcp.py all` (`MOCK_PORT` unset so default 8000, bind `127.0.0.1`). Checks 1–3 (B.1–B.3; timings below are from the first run, exit 0, 4.2 s) were the stage 2 scope; checks 4–5 (B.5–B.6) were added after review. Latest run of all five: `SUMMARY: ['PASS', 'PASS', 'PASS', 'PASS', 'PASS']`, exit 0, 4.3 s. The script prints the local home directory as `<home>` (function `mask_home`), so messages below show `<home>`. **Why:** SPEC 0.2 rule 2 forbids assuming runtime behavior. **Impact:** stages 4–6 build on these results; timings are from one run on the dev host and are indicative only.

### B.1 Check 1: one ASGI app with `/health` + MCP (A1, A2)

Setup: `FastAPI(lifespan=...)` whose lifespan enters `mcp_server.session_manager.run()`; `@app.get("/health")`; then `app.mount("/", mcp_server.streamable_http_app())` (default path, default `host`/`transport_security`). Served by `uvicorn.run(app, host="127.0.0.1", port=8000)` in a subprocess; the client runs in a second subprocess.

| Step | Result | Time |
| --- | --- | --- |
| Server start until `/health` answers 200 | ready; server log shows `StreamableHTTP session manager started` then `Application startup complete.` | 854 ms |
| `GET /health` (httpx) | `200 {"status":"ok"}` | 26 ms |
| `Client("http://127.0.0.1:8000/mcp")` connect | OK | 29 ms |
| `list_tools()` | 1 tool `hello`, `input_schema={'type':'object','properties':{'name':{'title':'Name','type':'string'}},'required':['name'],'title':'helloArguments'}` | 3 ms |
| `call_tool("hello", {"name": "spike"})` | `is_error=False`, content `['Hello, spike!']`, `structured_content={'result': 'Hello, spike!'}` | 42 ms |
| Server shutdown (SIGTERM) | log shows `StreamableHTTP session manager shutting down`, `Application shutdown complete.` | — |

Observations:
- MCP endpoint is at `/mcp` when mounted at `/`; server log shows each MCP request as `POST /mcp HTTP/1.1" 200 OK` (3 requests for initialize, list, call).
- `/health` declared before the `/` mount is served by FastAPI, not by the MCP app.
- A tool returning `str` produced `structured_content={'result': ...}`; Part A's probe with a `dict` return had no `structured_content`. Both are observed; the cause of the difference was not investigated.
- Host header `127.0.0.1:8000` was accepted with the default DNS-rebinding guard. Behavior through Docker: see Part C.

### B.2 Check 2: DuckDB read-only + locked settings (A3)

Setup: 3-row CSV loaded with `read_csv(..., columns={'id':'INTEGER','name':'VARCHAR','day':'DATE'})` into a file DB (36 ms), closed, reopened with `duckdb.connect(path, read_only=True, config={"enable_external_access": "false", "lock_configuration": "true"})` (18 ms).

| Statement | Result (exact message) | Time |
| --- | --- | --- |
| `duckdb_settings()` | `access_mode=read_only`, `enable_external_access=false`, `lock_configuration=true` | — |
| `SELECT * FROM t ORDER BY id` | 3 rows returned | 1.7 ms |
| `CREATE TABLE x (a INTEGER)` | `InvalidInputException: Invalid Input Error: Cannot execute statement of type "CREATE" on database "spike" which is attached in read-only mode!` | 0.5 ms |
| `SELECT * FROM read_csv('/etc/passwd')` | `PermissionException: Permission Error: Cannot access file "/etc/passwd" - file system operations are disabled by configuration` | 0.4 ms |
| `SET enable_external_access = true` | `InvalidInputException: Invalid Input Error: Cannot change configuration option "enable_external_access" - the configuration has been locked` | 0.2 ms |
| `SET lock_configuration = false` | `InvalidInputException: Invalid Input Error: Cannot change configuration option "lock_configuration" - the configuration has been locked` | 0.2 ms |

Extension behavior under `enable_external_access=false`: see B.6.

### B.3 Check 3: interrupt a slow query (A4)

Setup: on the locked read-only connection from B.2, a worker thread runs `SELECT sum(hash(i)) FROM range(100000000000) t(i)`; the main thread waits 1 s, then calls `con.interrupt()` on the same connection object.

| Step | Result |
| --- | --- |
| Query running after 1 s | yes (`thread.is_alive() == True` at 1000 ms) |
| `con.interrupt()` from another thread | worker finished 0.5 ms after the call |
| Exception in worker | `InterruptException: INTERRUPT Error: Interrupted!` (`duckdb.InterruptException`, caught as `duckdb.Error`); query elapsed 1.0005 s |
| Connection after interrupt | still usable: `SELECT count(*) FROM t` → `[(3,)]` in 1.1 ms |
| `range()` table function with external access disabled | allowed (it ran until interrupted) |

### B.5 MCP tool return annotation vs `structured_content`

Explains the B.1 difference. In-process `Client(server)`, three tools returning the same value:

| Return annotation | `structured_content` | `output_schema` in `list_tools` |
| --- | --- | --- |
| `-> dict` (returns `{"ok": True, "rows": [[1]]}`) | `None` | `None` |
| `-> dict[str, Any]` (same value) | `{'ok': True, 'rows': [[1]]}` | `{'additionalProperties': True, 'title': 't_dict_anyDictOutput', 'type': 'object'}` |
| `-> str` (returns `"x"`) | `{'result': 'x'}` | `{'properties': {'result': {'title': 'Result', 'type': 'string'}}, 'required': ['result'], ...}` |

All three also return the value as one text content item (JSON text for the dicts). Proof: `scripts/spike_mcp.py` check 4 (`.venv/bin/python scripts/spike_mcp.py annotations`, in-process `Client(server)`); auto-detection logic in `SP/mcp/server/mcpserver/utilities/func_metadata.py:278-471` (`structured_output` parameter).

### B.6 DuckDB extensions with external access disabled

Proof: `scripts/spike_mcp.py` check 5 (`.venv/bin/python scripts/spike_mcp.py duckdb`). Extension status on a default in-memory connection (`duckdb_extensions()`):

| Extension | loaded | installed | `install_mode` |
| --- | --- | --- | --- |
| `httpfs` | false | false | `NOT_INSTALLED` |
| `json` | true | true | `STATICALLY_LINKED` |
| `parquet` | true | true | `STATICALLY_LINKED` |

On a connection opened with `read_only=True, config={"enable_external_access": "false", "lock_configuration": "true"}`:

| Statement | Result (exact message, first line) |
| --- | --- |
| `duckdb_settings()` | `autoinstall_known_extensions=true`, `autoload_known_extensions=true`, `autoinstall_extension_repository=''` |
| `INSTALL httpfs` | `PermissionException: Permission Error: Cannot access directory "<home>/.duckdb/extensions/v2.0.1/linux_amd64" - file system operations are disabled by configuration` |
| `LOAD httpfs` | `PermissionException: Permission Error: Loading external extensions is disabled through configuration` |
| `LOAD json` | succeeds (returns `[]`) |
| `SELECT * FROM read_parquet('https://example.com/a.parquet')` | `PermissionException: Permission Error: Cannot access file "https://example.com/a.parquet" - file system operations are disabled by configuration` |
| `SELECT * FROM read_json('/etc/hostname')` | `PermissionException: Permission Error: Cannot access file "/etc/hostname" - file system operations are disabled by configuration` |
| `SELECT getenv('HOME')` | `CatalogException: Catalog Error: Scalar Function with name getenv does not exist!` |
| `SET autoload_known_extensions=false` | `InvalidInputException: ... Cannot change configuration option "autoload_known_extensions" - the configuration has been locked` |
| `SELECT ... FROM duckdb_extensions()` | `PermissionException: ... Cannot access directory "<home>/.duckdb/extensions/v2.0.1/linux_amd64/repositories" - file system operations are disabled by configuration` |

Consistent with the status table: `json` is statically linked into this duckdb build and already loaded, so `LOAD json` needs no file access; `httpfs` is not installed, so installing or loading it needs file access and is blocked. Built-in readers (`read_json`, `read_parquet`) still cannot open local files or URLs. Impact: no extra DuckDB setting is needed; `sql_guard` (stage 4) still rejects file/URL readers as a second layer.

### B.4 Go/no-go

| Check | SPEC assumption | Result | Decision |
| --- | --- | --- | --- |
| 1 | A1: MCP Streamable HTTP + FastAPI in one ASGI process | PASS | Go: one uvicorn server; fallback (two servers) not needed. |
| 1 | A2: MCP path `/mcp` | PASS (`/mcp` with mount at `/`) | Go. |
| 2 | A3: read-only + external access off + config locked | PASS (all 4 negative statements rejected) | Go. |
| 3 | A4: running query can be interrupted | PASS (stopped ~0.5 ms after `interrupt()`) | Go: timeout via timer thread + `interrupt()`. |
| 4 | Stage 5 tool design (SPEC 3.4 `mcp_server.py`) | PASS (`dict[str, Any]` gives `structured_content`) | Go: annotate tools `-> dict[str, Any]`. |
| 5 | A3: no extension or network escape | PASS (only `LOAD json` succeeds; it cannot read files) | Go: no extra setting. |

## Part C: container results (stage 6)

**What:** results of running the image on the dev host (Docker Engine 29.9.2, Compose v5.6.1, host with no swap). **Why:** SPEC 3.6 requires the container guards to be verified, not assumed. **Impact:** stage 7 documents these; agentic-data-investigator connects to `http://127.0.0.1:8000/mcp`.

| Fact | Result | Proof |
| --- | --- | --- |
| Image | `python:3.14-slim` base (Python 3.14.11 inside, host `.venv` is 3.14.4); only the runtime `requirements.txt` installed (duckdb, sqlglot, fastapi, uvicorn, mcp); pandas/pytest/httpx live in `requirements-dev.txt` for the host `.venv` and are absent from the image. Image size 389 MB (614 MB when test tools were included); MCP check output identical to the larger image | `docker compose build`; `docker compose exec mock python --version`; `docker images`; `pip list` in the container |
| Image content under `/app` | `app/*.py` (8 files), `data/seed/` (`.gitkeep`, 2 CSVs), `requirements.txt`. No `tests/`, `scripts/` (so no generator), `docs/` or `.env` | `docker compose exec mock find /app` |
| `.dockerignore` patterns | `__pycache__/` matches only the context root, so it is written `**/__pycache__/` (same for `*.pyc`) | file list above has no `__pycache__` |
| User | `uid=10001(appuser)` | `docker compose exec mock id` |
| Read-only root filesystem | Works with tmpfs `/tmp` (64 MB); `touch /app/x` fails with `Read-only file system`; DuckDB file `/tmp/mockdb-*/mock.duckdb`, 780 KB of the tmpfs used | `docker compose exec`; `df -h /tmp` |
| Port | Published as `127.0.0.1:8000->8000/tcp` only | `docker compose ps`; `ss -tlnp` |
| DNS-rebinding guard in Docker | Default guard kept; MCP client on the host using `http://127.0.0.1:8000/mcp` is accepted. Other Host values were not tried (**unknown**) | `scripts/mcp_client_check.py` |
| MCP check | 4 tools; aggregate query `row_count: 8`; identical output before and after `docker compose restart` | `scripts/mcp_client_check.py` |
| Memory limit | `mem_limit: 512m` plus `memswap_limit: 512m` gives cgroup `memory.max=536870912`, `memory.swap.max=0`: no swap even on a host that has it, so the kill comes at 512 MB. Without `memswap_limit`, `memory.swap.max` was 536870912. Re-run of the oversized query with this setting: `curl` exit 52 after 1 s, events `oom`, `die`, `start`, `healthy`, MCP check identical | `docker inspect`; `/sys/fs/cgroup`; `docker events` |
| Normal memory use | 92 MiB (`docker stats`), peak 110 MB (`memory.peak`) after the aggregate query | same |
| Oversized query | `POST /query` with `SELECT count(*) FROM unnest(range(2000000000))`: client gets `curl: (52) Empty reply from server`; kernel reports `Memory cgroup out of memory: Killed process ... (python)`, exit code 137 | `curl`; `journalctl -k`; `docker events` |
| Restart after the kill | `restart: unless-stopped` restarts it with no compose command: `oom`, `die` (137), `start` 1 s later, `healthy` 5 s after that; the MCP check output is identical again | `docker events`; `docker inspect` (`RestartCount`) |
| `OOMKilled` flag | `true` while the container is `restarting`, reset to `false` once it runs again; use `RestartCount` or `docker events` to see past kills | `docker inspect` |
| Logs | `docker compose logs` shows uvicorn lines and app lines together. The killed query leaves **no** log line (the app logs after a call returns) | `docker compose logs` |
| Re-run after fixture update (contrast category, SPEC 3.4) | New seed (`sales.csv` 289 data rows, 288 distinct `sale_id`): `docker compose build`, `up -d` → healthy; `/health` `{"status":"ok"}`; MCP check 4 tools, `row_count: 8`, identical before and after `docker compose restart`; image under `/app` unchanged (no `tests/`, `scripts/`); tmpfs use 780 KB; port `127.0.0.1:8000` only. The oversized-query (OOM) check was not re-run: it does not depend on the data | same commands as above |

Known limitation: the kill drops every request in flight, and the service is unavailable until healthy again (about 6 s in this run). `mem_limit` protects the host, not the mock service itself.
