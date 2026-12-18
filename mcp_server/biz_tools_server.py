"""Standalone MCP Server exposing OpsPilot MySQL business tools over stdio."""

import json
import os
import random
import re
from typing import Any

from mcp.server.mcpserver import MCPServer
import pymysql

mcp = MCPServer("opspilot-biz-tools")

_FORBIDDEN_KEYWORDS_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE|EXEC|EXECUTE|CALL|SLEEP|BENCHMARK)\b|"
    r"\bINTO\s+(OUTFILE|DUMPFILE)\b|\bLOAD_FILE\b",
    re.IGNORECASE,
)


def _get_mysql_conn(*, write: bool = False) -> pymysql.connections.Connection:
    """Create a MySQL connection (read-only by default, write when explicitly requested)."""
    if write:
        user = os.getenv("BIZ_MYSQL_WRITE_USER", os.getenv("BIZ_MYSQL_USER", "root"))
        password = os.getenv("BIZ_MYSQL_WRITE_PASSWORD", os.getenv("BIZ_MYSQL_PASSWORD", ""))
    else:
        user = os.getenv("BIZ_MYSQL_USER", "opspilot_ro")
        password = os.getenv("BIZ_MYSQL_PASSWORD", "OpsPilotRO_2026!")

    return pymysql.connect(
        host=os.getenv("BIZ_MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("BIZ_MYSQL_PORT", "3306")),
        user=user,
        password=password,
        database=os.getenv("BIZ_MYSQL_DB", "ops_pilot_db"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        read_timeout=10,
        autocommit=not write,
    )


def _validate_and_normalize_sql(raw_sql: str) -> str:
    """Validate single read-only SELECT/WITH SQL and enforce LIMIT."""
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


@mcp.tool()
def query_ops_db(sql: str) -> str:
    """Execute a validated read-only SELECT query on ops_pilot_db."""
    try:
        safe_sql = _validate_and_normalize_sql(sql)
    except ValueError as sec_err:
        return f"[SECURITY_BLOCKED] {sec_err}"

    conn = None
    try:
        conn = _get_mysql_conn(write=False)
        with conn.cursor() as cur:
            cur.execute(safe_sql)
            rows: list[dict[str, Any]] = cur.fetchall()
            total_rows = len(rows)
            max_preview = 30
            truncated = total_rows > max_preview
            preview_rows = rows[:max_preview]
            return json.dumps(
                {
                    "executed_sql": safe_sql,
                    "row_count": total_rows,
                    "truncated": truncated,
                    "note": f"共 {total_rows} 条，已展示前 {max_preview} 条完整记录" if truncated else "",
                    "rows": preview_rows,
                },
                ensure_ascii=False,
                default=str,
            )
    except Exception as db_err:
        return f"[SQL_ERROR] {db_err} | Failed SQL: {safe_sql}"
    finally:
        if conn is not None:
            conn.close()


@mcp.tool()
def write_refund_ticket(order_id: int, order_no: str, issue_type: str, refund_amount: float, reason: str) -> str:
    """Insert an approved after-sales refund ticket into support_tickets."""
    conn = None
    try:
        conn = _get_mysql_conn(write=True)
        ticket_no = f"TK-{random.randint(8900, 9999)}"
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO support_tickets (ticket_no, order_id, issue_type, refund_amount, reason, status)
                VALUES (%s, %s, %s, %s, %s, '待财务打款')
                """,
                (ticket_no, order_id, issue_type, refund_amount, reason),
            )
        conn.commit()
        return json.dumps(
            {
                "status": "created",
                "ticket_no": ticket_no,
                "order_no": order_no,
                "refund_amount": refund_amount,
                "ticket_status": "待财务打款",
            },
            ensure_ascii=False,
        )
    except Exception as exc:
        if conn is not None:
            conn.rollback()
        return f"[TICKET_ERROR] 创建退款工单失败：{exc}"
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    mcp.run(transport="stdio")
