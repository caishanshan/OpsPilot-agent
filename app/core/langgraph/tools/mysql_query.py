"""Read-only MySQL Text2SQL query tool backed by the OpsPilot MCP Server."""

import re

from langchain_core.tools import tool

from app.core.langgraph.tools.mcp_client import call_biz_mcp_tool

_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE|EXEC|EXECUTE|CALL|SLEEP|BENCHMARK)\b|"
    r"\bINTO\s+(OUTFILE|DUMPFILE)\b|\bLOAD_FILE\b",
    re.IGNORECASE,
)


def _validate_and_normalize_sql(raw_sql: str) -> str:
    """Validate that SQL is a single read-only SELECT/WITH statement and enforce LIMIT."""
    sql = raw_sql.strip().rstrip(";").strip()
    if not sql:
        raise ValueError("SQL 语句不能为空。")

    if ";" in sql:
        raise ValueError("出于安全限制，禁止一次执行多条 SQL 语句。")

    upper_sql = sql.upper()
    if not (upper_sql.startswith("SELECT") or upper_sql.startswith("WITH")):
        raise ValueError("仅允许执行 SELECT 或 WITH 只读查询语句。")

    match = _FORBIDDEN_KEYWORDS_RE.search(sql)
    if match:
        raise ValueError(f"检测到禁止的关键字 '{match.group(0)}'，只读工具禁止任何写操作或高危函数。")

    if not re.search(r"\bLIMIT\b", sql, re.IGNORECASE):
        sql = f"{sql} LIMIT 100"

    return sql


@tool
async def mysql_query_tool(sql: str) -> str:
    """Execute a read-only MySQL SELECT query against ops_pilot_db via MCP.

    Use this tool whenever the user asks about orders, products, customers, sales, or refund tickets.
    Only single SELECT/WITH queries are allowed. Write operations (INSERT/UPDATE/DELETE/DROP) are blocked.

    Args:
        sql: A valid MySQL SELECT query string.

    Returns:
        JSON string containing the queried rows or a structured error message.
    """
    try:
        safe_sql = _validate_and_normalize_sql(sql)
    except ValueError as sec_err:
        return f"[SECURITY_BLOCKED] {sec_err}"

    return await call_biz_mcp_tool("query_ops_db", {"sql": safe_sql})
