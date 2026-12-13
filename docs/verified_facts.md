# Verified facts

This file lists library facts that later stages may rely on. **What:** exact imports, signatures and behavior of the pinned libraries. **Why:** SPEC 0.2 forbids writing library code from memory. **How:** every fact names its proof: a file under `.venv/lib/python3.14/site-packages/` (shortened to `SP/` below), a command that was run, or an official docs URL. **Impact:** if a later stage sees behavior that differs from this file, it stops and reports (SPEC 0.1 rule 5).

Facts marked **unknown** were not verified. Part B (runtime spike results) is written in stage 2.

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
| Read-only connection | `duckdb.connect("t.duckdb", read_only=True)` works on an existing file; `duckdb_settings()` then reports `access_mode = read_only`. `CREATE TABLE` fails with `InvalidInputException: Cannot execute statement of type "CREATE" on database "t" which is attached in read-only mode!` | probe command in scratchpad (Stage report) |
| Disable external access | Setting name `enable_external_access` (default `true`). Description: "Allow the database to access external state, e.g. through loading/installing modules, COPY TO/FROM, CSV readers, pandas replacement scans, etc." | `SELECT name, value, description FROM duckdb_settings()` |
| Lock configuration | Setting name `lock_configuration` (default `false`). Description: "Whether configurations can be altered." | same |
| Exceptions to external-access block | `allowed_directories` and `allowed_paths` (both default `[]`) are "ALWAYS allowed ... even when enable_external_access is false". Keep them empty. | same |
| Extension autoload | `autoload_known_extensions` and `autoinstall_known_extensions` both default `true`. Interaction with `enable_external_access=false`: **unknown** (stage 2). | same |
| Apply both settings at open | `config={"enable_external_access": "false", "lock_configuration": "true"}` with `read_only=True`: `read_csv('t.csv')` fails with `PermissionException: ... file system operations are disabled by configuration`; `SET enable_external_access=true` fails with `InvalidInputException: Cannot change configuration option "enable_external_access" - the configuration has been locked` | probe command |
| Load CSV with explicit types | SQL: `CREATE TABLE t AS SELECT * FROM read_csv('t.csv', header=true, columns={'a':'INTEGER','b':'VARCHAR','d':'DATE'})`; `DESCRIBE t` returned `a INTEGER, b VARCHAR, d DATE` | probe command |
| Interrupt a running query | `DuckDBPyConnection.interrupt(self) -> None`, docstring "Interrupt pending operations". Also `query_progress` exists. Whether it stops a query running in another thread, and the exception raised: **unknown** (stage 2, A4). | `duckdb.DuckDBPyConnection.interrupt.__doc__`; `dir(...)` |
| Type stubs | Shipped as `SP/_duckdb-stubs/` (no `.pyi` next to `duckdb/__init__.py`). | `ls SP` |

### A.2 sqlglot 30.40.0

| Fact | Detail | Proof |
| --- | --- | --- |
| Parse with DuckDB dialect | `sqlglot.parse(sql, read=None, dialect=None, **opts) -> list[Expr \| None]`; `sqlglot.parse_one(sql, read=None, dialect=None, into=None, **opts) -> Expr`. Use `dialect="duckdb"`. | `inspect.signature`; `SP/sqlglot/__init__.py:93,116` |
| Number of statements | `len(sqlglot.parse(sql, dialect="duckdb"))`. `"...; DROP TABLE x"` gives 2 (`Select`, `Drop`). Empty string `""` and `";"` both give `[None]` (length 1, element `None`). | probe command |
| Statement type | `isinstance(tree, exp.Query)` is `True` for `Select` and `Union` roots (incl. `WITH ... SELECT`, root is `Select`); `False` for `Insert`, `Pragma`, `Attach`, `Copy`, `Set`, `Drop`. `exp.Query/Select/Union/CTE/Table` live in `sqlglot.expressions.query`; import as `from sqlglot import exp`. | probe command |
| Table references | `tree.find_all(exp.Table)`; `.name` is the table name. `WITH c AS (SELECT * FROM sales) ... JOIN products` gives `['c','products','sales']`. A string as table (`FROM 'data.csv'`) gives a `Table` named `data.csv` with an `Identifier` child. | probe command |
| CTE names | `[c.alias_or_name for c in tree.find_all(exp.CTE)]` gives `['c']` | probe command |
| Function calls | `tree.find_all(exp.Func)` (`exp.Func` in `sqlglot.expressions.core`). Known functions get classes (`Sum`, `ReadCSV`, `ReadParquet`); unknown ones are `exp.Anonymous` (e.g. `getenv('HOME')`, `my_func(1)`). | probe command |
| Table functions | `FROM read_csv(...)` gives a `Table` with `.name == ''` and `.this` of type `ReadCSV`; `read_parquet` gives `ReadParquet`; `my_func(1)` gives `Anonymous`. | probe command |
| Parse errors | `sqlglot.errors.ParseError`; `"SELECT ("` raises `ParseError: Required keyword: 'this' missing for <class 'sqlglot.expressions.core.Paren'>. Line 1, Col: 8.` | probe command |
| Invalid SQL that parses | `"SELEC * FRM"` does **not** raise; it parses to `exp.Mul` (not a `Query`). | probe command |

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
| DNS-rebinding guard | If `transport_security is None` and `host` is `127.0.0.1`, `localhost` or `::1` (default `127.0.0.1`), the app only accepts Host headers `127.0.0.1:*`, `localhost:*`, `[::1]:*`. Effect inside Docker: **unknown** (stage 2/6). | `SP/mcp/server/lowlevel/server.py:752-757` |
| Lifespan requirement | The returned Starlette app has `lifespan=lambda app: session_manager.run()`. When mounted, that lifespan does not run; the host app must enter `server.session_manager.run()` in its own lifespan. `run()` may be called only once per instance. Without it: `RuntimeError: Task group is not initialized. Make sure to use run().` | `lowlevel/server.py:856-860`; `SP/mcp/server/streamable_http_manager.py:131-185`; docs run/asgi ("a mounted sub-application's lifespan never runs") |
| `session_manager` property | Raises `RuntimeError` if read before `streamable_http_app()` was called. | `server.py:314-322` |
| Client over Streamable HTTP | `from mcp import Client`; `async with Client("http://localhost:8000/mcp") as client:` then `await client.list_tools()` (returns `ListToolsResult`, `.tools[i].name/.description/.input_schema`) and `await client.call_tool(name, arguments=None, read_timeout_seconds=None, ...) -> CallToolResult`. Lower level: `mcp.client.streamable_http.streamable_http_client(url, *, http_client: httpx2.AsyncClient \| None = None, ...)`. | `SP/mcp/client/client.py:267,756,951`; `streamable_http.py:713`; https://py.sdk.modelcontextprotocol.io/v2/client/transports/ |
| HTTP library | The MCP client uses `httpx2`, not `httpx`. | `streamable_http.py:12`; METADATA `Requires-Dist: httpx2>=2.10.0` |
| Run over a real HTTP socket end to end | **unknown** (stage 2, A1). Only the in-process `Client(server)` path was run. | — |

### A.4 fastapi 0.168.0 / starlette 1.10.0

| Fact | Detail | Proof |
| --- | --- | --- |
| Mount a sub-ASGI app | `FastAPI.mount(self, path: str, app: ASGIApp, name: str \| None = None) -> None` | `inspect.signature(FastAPI.mount)` |
| Lifespan parameter | `FastAPI(..., lifespan=...)`: an `@asynccontextmanager` function taking the app. Async-generator and generator functions are deprecated in starlette. | `SP/fastapi/applications.py:548`; `SP/starlette/routing.py:603-620` |
| Mounted apps' lifespans do not run | `Router.lifespan` enters only its own `lifespan_context`; `class Mount` has no lifespan handling (0 matches). Docs: "A mounted sub-application has its own lifespan. Starting the main application runs only the main application's lifespan." | `SP/starlette/routing.py:652-677`; https://fastapi.tiangolo.com/advanced/lifespan/ |
| Combining lifespans | Enter the MCP session manager inside the FastAPI lifespan: `async with mcp_server.session_manager.run(): yield`. The docs pattern for two MCP servers uses one `AsyncExitStack`. Composition run end to end: **unknown** (stage 2). | docs run/asgi; facts above |
| Lifespan dependencies | `Depends(dependency, *, use_cache=True, scope: Literal['function','request','lifespan'] \| None = None, max_concurrency=None)`; `scope="lifespan"` runs once at startup, cleanup at shutdown. FastAPI merges these with `lifespan=` via `_merge_lifespan_context`. Not needed for this project. | `inspect.signature(fastapi.Depends)`; `applications.py:1021`; `SP/fastapi/routing.py:254` |
