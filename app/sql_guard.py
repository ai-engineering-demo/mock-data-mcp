"""Parse SQL with sqlglot (DuckDB dialect) and apply the read-only allow/deny rules."""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError
from sqlglot.optimizer.scope import traverse_scope
from sqlglot.tokens import TokenType

ALLOWED_TABLES = frozenset({"products", "sales"})

# DuckDB functions that read files/URLs or run SQL text (all are table functions in
# duckdb 2.0.1, see verified_facts A.1). Rejected anywhere in the query, not only in FROM.
FILE_READER_FUNCTIONS = frozenset(
    {"glob", "parquet_scan", "query", "query_table", "sniff_csv"}
)
FILE_READER_PREFIXES = ("read_", "parquet_")

# A table name containing any of these is treated as a file path or URL (replacement scan).
PATH_CHARACTERS = ("/", "\\", ".", ":")

# Writes that can hide inside a SELECT root, e.g. in a CTE. Listed explicitly because
# exp.Insert does not subclass exp.DML (verified_facts A.2).
WRITE_STATEMENTS = (exp.Insert, exp.Update, exp.Delete)

OK = "OK"
MULTIPLE_OR_EMPTY = "MULTIPLE_OR_EMPTY"
NOT_READ_ONLY = "NOT_READ_ONLY"
TABLE_NOT_ALLOWED = "TABLE_NOT_ALLOWED"
FUNCTION_NOT_ALLOWED = "FUNCTION_NOT_ALLOWED"
PARSE_ERROR = "PARSE_ERROR"


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    code: str
    message: str


def _reject(code: str, message: str) -> GuardResult:
    return GuardResult(ok=False, code=code, message=message)


def _parse_error_message(exc: ParseError | TokenError) -> str:
    # str(ParseError) embeds ANSI underline codes; the structured errors list does not.
    errors = getattr(exc, "errors", None)
    if errors:
        first = errors[0]
        return f"{first['description']} (line {first['line']}, col {first['col']})"
    return str(exc)


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return node.name.lower()
    return node.sql_name().lower()


def _is_file_reader(name: str) -> bool:
    return name in FILE_READER_FUNCTIONS or name.startswith(FILE_READER_PREFIXES)


def _check_functions(tree: exp.Expr) -> GuardResult | None:
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            source = table.this.sql(dialect="duckdb")
            return _reject(FUNCTION_NOT_ALLOWED, f"Table functions are not allowed: {source}")
    # sqlglot parses unnest in FROM/JOIN/LATERAL as exp.Unnest, not exp.Table
    # (verified_facts A); a scalar unnest in the select list is a different node.
    unnest = tree.find(exp.Unnest)
    if unnest is not None:
        source = unnest.sql(dialect="duckdb")
        return _reject(FUNCTION_NOT_ALLOWED, f"Table functions are not allowed: {source}")
    for func in tree.find_all(exp.Func):
        name = _function_name(func)
        if _is_file_reader(name):
            return _reject(
                FUNCTION_NOT_ALLOWED, f"File/URL reader functions are not allowed: {name}"
            )
    return None


def _cte_references(tree: exp.Expr) -> set[int]:
    # Identical table names can refer to different sources in nested queries.
    references: set[int] = set()
    for scope in traverse_scope(tree):
        visible = {name.lower() for name in scope.cte_sources}
        references.update(id(table) for table in scope.tables if table.name.lower() in visible)
    return references


def _check_tables(tree: exp.Expr) -> GuardResult | None:
    cte_references = _cte_references(tree)
    for table in tree.find_all(exp.Table):
        name = table.name
        if table.db or table.catalog:
            return _reject(
                TABLE_NOT_ALLOWED,
                f"Qualified table names are not allowed: {table.sql(dialect='duckdb')}. "
                f"Use one of: {', '.join(sorted(ALLOWED_TABLES))}",
            )
        if name.lower() in ALLOWED_TABLES or id(table) in cte_references:
            continue
        if any(char in name for char in PATH_CHARACTERS):
            return _reject(
                FUNCTION_NOT_ALLOWED, f"Files or URLs cannot be used as tables: {name!r}"
            )
        return _reject(
            TABLE_NOT_ALLOWED,
            f"Table {name!r} is not allowed. Use one of: {', '.join(sorted(ALLOWED_TABLES))}",
        )
    return None


def strip_trailing_semicolons(sql: str) -> str:
    """Cut the statement terminator(s) and anything after them, so the query can be nested.

    Uses tokens, so a ';' inside a string or comment is not treated as a terminator.
    Call only on SQL that passed validate().
    """
    end = len(sql)
    for token in reversed(sqlglot.tokenize(sql, dialect="duckdb")):
        if token.token_type != TokenType.SEMICOLON:
            break
        end = token.start
    return sql[:end]


def validate(sql: str) -> GuardResult:
    """Accept exactly one read-only SELECT query over the allowed tables."""
    try:
        parsed = sqlglot.parse(sql, dialect="duckdb")
    except (ParseError, TokenError) as exc:
        return _reject(PARSE_ERROR, _parse_error_message(exc))

    # Empty statements: None for "" or ";", exp.Semicolon for a comment after the last ";".
    statements = [
        tree for tree in parsed if tree is not None and not isinstance(tree, exp.Semicolon)
    ]
    if len(statements) != 1:
        return _reject(
            MULTIPLE_OR_EMPTY, f"Expected exactly one SQL statement, got {len(statements)}"
        )
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        return _reject(
            NOT_READ_ONLY,
            f"Only SELECT queries are allowed (SELECT, WITH ... SELECT, UNION); "
            f"got {type(tree).__name__}",
        )
    nested_write = tree.find(*WRITE_STATEMENTS)
    if nested_write is not None:
        return _reject(
            NOT_READ_ONLY,
            f"Data-modifying statements are not allowed anywhere in the query; "
            f"found {type(nested_write).__name__}",
        )

    rejection = _check_functions(tree) or _check_tables(tree)
    if rejection is not None:
        return rejection
    return GuardResult(ok=True, code=OK, message="OK")
