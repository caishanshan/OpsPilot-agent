"""Read-only business database viewer endpoints with pagination for the OpsPilot console."""

import os
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)
import pymysql

from app.api.v1.auth import get_current_user
from app.models.user import User

router = APIRouter()

_TABLE_QUERIES: dict[str, tuple[str, str]] = {
    "orders": (
        """
        SELECT o.order_no, u.name AS customer_name, u.region, o.total_amount, o.status, o.created_at
        FROM orders o
        JOIN users u ON o.user_id = u.id
        ORDER BY o.id DESC
        LIMIT %s OFFSET %s
        """,
        "SELECT COUNT(*) AS cnt FROM orders",
    ),
    "tickets": (
        """
        SELECT t.ticket_no, o.order_no, t.issue_type, t.refund_amount, t.reason, t.status, t.created_at
        FROM support_tickets t
        JOIN orders o ON t.order_id = o.id
        ORDER BY t.id DESC
        LIMIT %s OFFSET %s
        """,
        "SELECT COUNT(*) AS cnt FROM support_tickets",
    ),
    "products": (
        """
        SELECT id, name, category, price, stock
        FROM products
        ORDER BY id ASC
        LIMIT %s OFFSET %s
        """,
        "SELECT COUNT(*) AS cnt FROM products",
    ),
    "users": (
        """
        SELECT id, name, region, vip_level, created_at
        FROM users
        ORDER BY id ASC
        LIMIT %s OFFSET %s
        """,
        "SELECT COUNT(*) AS cnt FROM users",
    ),
}


@router.get("/tables/{table_name}")
async def get_biz_table_preview(
    table_name: Literal["orders", "tickets", "products", "users"],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    _: User = Depends(get_current_user),
):
    """Return paginated rows and total count for a whitelisted business table."""
    data_sql, count_sql = _TABLE_QUERIES[table_name]
    offset = (page - 1) * page_size
    conn = None
    try:
        conn = pymysql.connect(
            host=os.getenv("BIZ_MYSQL_HOST", "127.0.0.1"),
            port=int(os.getenv("BIZ_MYSQL_PORT", "3306")),
            user=os.getenv("BIZ_MYSQL_USER", "opspilot_ro"),
            password=os.getenv("BIZ_MYSQL_PASSWORD", "OpsPilotRO_2026!"),
            database=os.getenv("BIZ_MYSQL_DB", "ops_pilot_db"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=5,
        )
        with conn.cursor() as cur:
            cur.execute(count_sql)
            total = cur.fetchone()["cnt"]
            cur.execute(data_sql, (page_size, offset))
            rows = cur.fetchall()
        return {
            "table": table_name,
            "page": page,
            "page_size": page_size,
            "total": total,
            "rows": rows,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"查询业务表失败：{exc}")
    finally:
        if conn is not None:
            conn.close()


@router.get("/overview")
async def get_biz_overview(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=5, ge=1, le=50),
    _: User = Depends(get_current_user),
):
    """Return KPI metrics and paginated pending after-sales tickets (待审批 / 待财务打款)."""
    offset = (page - 1) * page_size
    conn = None
    try:
        conn = pymysql.connect(
            host=os.getenv("BIZ_MYSQL_HOST", "127.0.0.1"),
            port=int(os.getenv("BIZ_MYSQL_PORT", "3306")),
            user=os.getenv("BIZ_MYSQL_USER", "opspilot_ro"),
            password=os.getenv("BIZ_MYSQL_PASSWORD", "OpsPilotRO_2026!"),
            database=os.getenv("BIZ_MYSQL_DB", "ops_pilot_db"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=5,
            read_timeout=5,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS total_orders FROM orders")
            total_orders = int(cur.fetchone()["total_orders"])

            cur.execute("SELECT COALESCE(SUM(total_amount), 0) AS total_revenue FROM orders WHERE status != '已退款'")
            total_revenue = float(cur.fetchone()["total_revenue"])

            cur.execute(
                "SELECT COUNT(*) AS pending_tickets FROM support_tickets WHERE status IN ('待审批', '待财务打款')"
            )
            pending_tickets = int(cur.fetchone()["pending_tickets"])

            cur.execute(
                """
                SELECT t.ticket_no, o.order_no, u.name AS customer_name,
                       t.issue_type, t.refund_amount, t.status, t.created_at
                FROM support_tickets t
                JOIN orders o ON t.order_id = o.id
                JOIN users u ON o.user_id = u.id
                WHERE t.status IN ('待审批', '待财务打款')
                ORDER BY t.id DESC
                LIMIT %s OFFSET %s
                """,
                (page_size, offset),
            )
            todo_tickets = cur.fetchall()

        return {
            "kpis": {
                "total_orders": total_orders,
                "total_revenue": round(total_revenue, 2),
                "pending_tickets": pending_tickets,
            },
            "page": page,
            "page_size": page_size,
            "todo_tickets": todo_tickets,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"查询经营概览失败：{exc}")
    finally:
        if conn is not None:
            conn.close()
