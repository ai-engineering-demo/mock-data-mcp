"""Spike: ASGI + MCP + DuckDB checks (stage 2 only).

Usage (from the project root, with the project venv):
    .venv/bin/python scripts/spike_mcp.py all        # run every check
    .venv/bin/python scripts/spike_mcp.py server     # check 1 server only (blocks)
    .venv/bin/python scripts/spike_mcp.py client     # check 1 client only
    .venv/bin/python scripts/spike_mcp.py duckdb     # checks 2, 3 and 5
    .venv/bin/python scripts/spike_mcp.py annotations  # check 4

The port comes from MOCK_PORT via app/config.py (the only module that reads env).
"""

import asyncio
import contextlib
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # allow `import app` when run as a script

import duckdb  # noqa: E402
import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402

from app.config import settings  # noqa: E402

HOST = "127.0.0.1"
LOCKED_CONFIG = {"enable_external_access": "false", "lock_configuration": "true"}
SLOW_SQL = "SELECT sum(hash(i)) FROM range(100000000000) t(i)"


def base_url() -> str:
    return f"http://{HOST}:{settings.mock_port}"


def ms(start: float) -> str:
    return f"{(time.perf_counter() - start) * 1000:.1f} ms"


# ---------- Check 1: one ASGI app with /health + MCP ----------

def build_app() -> FastAPI:
    """FastAPI app with GET /health and the MCP Streamable HTTP app mounted at '/'."""
    mcp_server = MCPServer(name="spike")

    @mcp_server.tool()
    def hello(name: str) -> str:
        """Return a greeting for the given name."""
        return f"Hello, {name}!"

    mcp_app = mcp_server.streamable_http_app()  # default path /mcp

    # Mounted lifespans never run (verified_facts A.4), so enter the session manager here.
    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(lifespan=lifespan)

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    app.mount("/", mcp_app)
    return app


def run_server() -> None:
    uvicorn.run(build_app(), host=HOST, port=settings.mock_port, log_level="info")


async def run_client() -> int:
    """Separate process: GET /health, then MCP list_tools and call_tool over HTTP."""
    url = base_url()
    failed = 0

    start = time.perf_counter()
    resp = httpx.get(f"{url}/health", timeout=5)
    print(f"[client] GET /health -> {resp.status_code} {resp.text} ({ms(start)})")
    failed += resp.status_code != 200

    start = time.perf_counter()
    async with Client(f"{url}/mcp") as client:
        print(f"[client] connected to {url}/mcp ({ms(start)})")

        start = time.perf_counter()
        tools = await client.list_tools()
        for tool in tools.tools:
            print(f"[client] tool: name={tool.name!r} input_schema={tool.input_schema}")
        print(f"[client] list_tools -> {len(tools.tools)} tool(s) ({ms(start)})")
        failed += [t.name for t in tools.tools] != ["hello"]

        start = time.perf_counter()
        result = await client.call_tool("hello", {"name": "spike"})
        texts = [getattr(c, "text", repr(c)) for c in result.content]
        print(
            f"[client] call_tool hello -> is_error={result.is_error} content={texts} "
            f"structured_content={result.structured_content} ({ms(start)})"
        )
        failed += bool(result.is_error)
    return failed


def wait_for_health(timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with contextlib.suppress(httpx.HTTPError):
            if httpx.get(f"{base_url()}/health", timeout=1).status_code == 200:
                return True
        time.sleep(0.2)
    return False


def check_asgi_mcp(log_dir: Path) -> bool:
    print(f"\n=== Check 1: one ASGI app, /health + MCP, port {settings.mock_port} ===")
    log_path = log_dir / "server.log"
    script = str(Path(__file__).resolve())
    with open(log_path, "w") as log:
        start = time.perf_counter()
        server = subprocess.Popen([sys.executable, script, "server"], stdout=log, stderr=subprocess.STDOUT)
        try:
            ready = wait_for_health(15)
            print(f"[main] server pid={server.pid} ready={ready} ({ms(start)})")
            ok = False
            if ready:
                start = time.perf_counter()
                client = subprocess.run(
                    [sys.executable, script, "client"], capture_output=True, text=True, timeout=60
                )
                print(client.stdout, end="")
                if client.stderr:
                    print(f"[client stderr]\n{client.stderr}", end="")
                print(f"[main] client process exit={client.returncode} ({ms(start)})")
                ok = client.returncode == 0
        finally:
            server.terminate()
            server.wait(timeout=10)
    print(f"[server log]\n{log_path.read_text()}", end="")
    print(f"RESULT check 1: {'PASS' if ok else 'FAIL'}")
    return ok


# ---------- Check 2: DuckDB read-only + locked settings ----------

def expect_failure(con: duckdb.DuckDBPyConnection, label: str, sql: str) -> bool:
    start = time.perf_counter()
    try:
        rows = con.execute(sql).fetchall()
    except duckdb.Error as err:
        print(f"[{label}] FAILED as expected: {type(err).__name__}: {err} ({ms(start)})")
        return True
    print(f"[{label}] UNEXPECTEDLY SUCCEEDED: {rows} ({ms(start)})")
    return False


def open_locked(db_path: Path) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(db_path), read_only=True, config=LOCKED_CONFIG)


def check_duckdb_lock(work: Path) -> bool:
    print("\n=== Check 2: DuckDB read-only + external access disabled + config locked ===")
    csv_path = work / "spike.csv"
    csv_path.write_text("id,name,day\n1,alpha,2025-10-01\n2,beta,2025-10-02\n3,gamma,2025-11-01\n")
    db_path = work / "spike.duckdb"

    start = time.perf_counter()
    con = duckdb.connect(str(db_path))
    con.execute(
        f"CREATE TABLE t AS SELECT * FROM read_csv('{csv_path}', header=true, "
        "columns={'id':'INTEGER','name':'VARCHAR','day':'DATE'})"
    )
    con.close()
    print(f"[load] wrote {db_path.name} from 3-row CSV ({ms(start)})")

    start = time.perf_counter()
    con = open_locked(db_path)
    print(f"[open] read_only=True config={LOCKED_CONFIG} ({ms(start)})")
    settings_rows = con.execute(
        "SELECT name, value FROM duckdb_settings() WHERE name IN "
        "('access_mode','enable_external_access','lock_configuration') ORDER BY name"
    ).fetchall()
    print(f"[settings] {settings_rows}")

    start = time.perf_counter()
    rows = con.execute("SELECT * FROM t ORDER BY id").fetchall()
    print(f"[select] {rows} ({ms(start)})")
    ok = len(rows) == 3

    ok &= expect_failure(con, "create", "CREATE TABLE x (a INTEGER)")
    ok &= expect_failure(con, "read_csv", "SELECT * FROM read_csv('/etc/passwd')")
    ok &= expect_failure(con, "set external", "SET enable_external_access = true")
    ok &= expect_failure(con, "set lock", "SET lock_configuration = false")
    con.close()
    print(f"RESULT check 2: {'PASS' if ok else 'FAIL'}")
    return ok


# ---------- Check 3: interrupt a slow query ----------

def check_duckdb_interrupt(work: Path) -> bool:
    print("\n=== Check 3: interrupt a slow query after 1 s ===")
    con = open_locked(work / "spike.duckdb")
    outcome: dict = {}

    def worker() -> None:
        start = time.perf_counter()
        try:
            outcome["rows"] = con.execute(SLOW_SQL).fetchall()
        except duckdb.Error as err:
            outcome["error"] = f"{type(err).__name__}: {err}"
        outcome["elapsed_s"] = time.perf_counter() - start

    print(f"[query] {SLOW_SQL}")
    thread = threading.Thread(target=worker)
    start = time.perf_counter()
    thread.start()
    thread.join(1.0)
    still_running = thread.is_alive()
    print(f"[main] after {ms(start)}: query still running = {still_running}")
    interrupt_at = time.perf_counter()
    con.interrupt()
    thread.join(30)
    print(f"[main] worker alive after join(30) = {thread.is_alive()}")
    print(f"[main] interrupt() -> worker finished {ms(interrupt_at)} after the call")
    print(f"[worker] outcome={outcome}")

    # Is the connection still usable after the interrupt?
    after = time.perf_counter()
    try:
        print(f"[after] SELECT count(*) FROM t -> {con.execute('SELECT count(*) FROM t').fetchall()} ({ms(after)})")
    except duckdb.Error as err:
        print(f"[after] connection error: {type(err).__name__}: {err} ({ms(after)})")
    con.close()
    ok = still_running and "error" in outcome and not thread.is_alive()
    print(f"RESULT check 3: {'PASS' if ok else 'FAIL'}")
    return ok


def mask_home(text: str) -> str:
    """Hide the local home directory in printed messages (docs show `<home>`)."""
    return text.replace(str(Path.home()), "<home>")


# ---------- Check 4: tool return annotation vs structured_content ----------

async def probe_return_annotations() -> bool:
    server = MCPServer(name="annotations")

    @server.tool()
    def t_dict() -> dict:
        return {"ok": True, "rows": [[1]]}

    @server.tool()
    def t_dict_any() -> dict[str, Any]:
        return {"ok": True, "rows": [[1]]}

    @server.tool()
    def t_str() -> str:
        return "x"

    async with Client(server) as client:  # in-process transport
        schemas = {t.name: t.output_schema for t in (await client.list_tools()).tools}
        structured = {}
        for name in ("t_dict", "t_dict_any", "t_str"):
            result = await client.call_tool(name, {})
            texts = [getattr(c, "text", repr(c)) for c in result.content]
            structured[name] = result.structured_content
            print(f"[{name}] content={texts!r} structured_content={result.structured_content}")
            print(f"[{name}] output_schema={schemas[name]}")
    return structured["t_dict"] is None and structured["t_dict_any"] == {"ok": True, "rows": [[1]]}


def check_mcp_return_annotation() -> bool:
    print("\n=== Check 4: MCP tool return annotation vs structured_content ===")
    ok = asyncio.run(probe_return_annotations())
    print(f"RESULT check 4: {'PASS' if ok else 'FAIL'} (expected: bare dict -> None, dict[str, Any] -> the dict)")
    return ok


# ---------- Check 5: extensions with external access disabled ----------

EXTENSION_SQL = [
    "INSTALL httpfs",
    "LOAD httpfs",
    "LOAD json",
    "SELECT * FROM read_parquet('https://example.com/a.parquet')",
    "SELECT * FROM read_json('/etc/hostname')",
    "SELECT getenv('HOME')",
    "SET autoload_known_extensions = false",
    "SELECT extension_name FROM duckdb_extensions()",
]
# Statements that must not succeed on the locked connection.
MUST_FAIL = {sql for sql in EXTENSION_SQL if sql != "LOAD json"}


def check_duckdb_extensions(work: Path) -> bool:
    print("\n=== Check 5: DuckDB extensions with external access disabled ===")
    plain = duckdb.connect()  # default settings, in memory
    modes = plain.execute(
        "SELECT extension_name, loaded, installed, install_mode FROM duckdb_extensions() "
        "WHERE extension_name IN ('httpfs', 'json', 'parquet') ORDER BY extension_name"
    ).fetchall()
    plain.close()
    print(f"[default connection] (name, loaded, installed, install_mode) = {modes}")

    con = open_locked(work / "spike.duckdb")
    autoload = con.execute(
        "SELECT name, value FROM duckdb_settings() WHERE name LIKE 'auto%extension%' ORDER BY name"
    ).fetchall()
    print(f"[locked settings] {autoload}")
    ok = True
    for sql in EXTENSION_SQL:
        start = time.perf_counter()
        try:
            rows = con.execute(sql).fetchall()
            print(f"[locked] OK   {sql} -> {rows} ({ms(start)})")
            ok &= sql not in MUST_FAIL
        except duckdb.Error as err:
            first_line = mask_home(str(err).splitlines()[0])
            print(f"[locked] FAIL {sql} -> {type(err).__name__}: {first_line} ({ms(start)})")
    con.close()
    print(f"RESULT check 5: {'PASS' if ok else 'FAIL'} (expected: only 'LOAD json' succeeds)")
    return ok


def run_duckdb_checks(work: Path) -> list[bool]:
    return [check_duckdb_lock(work), check_duckdb_interrupt(work), check_duckdb_extensions(work)]


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    print(f"duckdb={duckdb.__version__} python={sys.version.split()[0]}")
    if mode == "server":
        run_server()
        return 0
    if mode == "client":
        return 1 if asyncio.run(run_client()) else 0
    with tempfile.TemporaryDirectory(prefix="spike_") as tmp:
        work = Path(tmp)
        if mode == "duckdb":
            results = run_duckdb_checks(work)
        elif mode == "all":
            results = [check_asgi_mcp(work), *run_duckdb_checks(work), check_mcp_return_annotation()]
        elif mode == "annotations":
            results = [check_mcp_return_annotation()]
        else:
            print(f"unknown mode {mode!r}; use all, server, client, duckdb or annotations")
            return 2
    print(f"\nSUMMARY: {['PASS' if r else 'FAIL' for r in results]}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
