"""Business write tool for creating after-sales refund tickets with Human-in-the-loop approval."""

import json
import os
import random
from typing import Any

from langchain_core.tools import tool
from langgraph.types import interrupt
import pymysql

from app.core.langgraph.tools.mcp_client import call_biz_mcp_tool


def _get_write_mysql_connection() -> pymysql.connections.Connection:
    """Create a MySQL connection with write privileges for ticket creation."""
    return pymysql.connect(
        host=os.getenv("BIZ_MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("BIZ_MYSQL_PORT", "3306")),
        user=os.getenv("BIZ_MYSQL_WRITE_USER", os.getenv("BIZ_MYSQL_USER", "root")),
        password=os.getenv("BIZ_MYSQL_WRITE_PASSWORD", os.getenv("BIZ_MYSQL_PASSWORD", "")),
        database=os.getenv("BIZ_MYSQL_DB", "ops_pilot_db"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
        autocommit=False,
    )


def _parse_approval(human_input: Any, default_amount: float) -> tuple[bool, float, str]:
    """Normalize human resume payload (dict, JSON string, or plain text)."""
    if isinstance(human_input, dict):
        approved = bool(human_input.get("approved", False))
        amt = float(human_input.get("refund_amount", default_amount))
        comment = str(human_input.get("comment", ""))
        return approved, amt, comment

    raw = str(human_input).strip()
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                approved = bool(data.get("approved", False))
                amt = float(data.get("refund_amount", default_amount))
                comment = str(data.get("comment", ""))
                return approved, amt, comment
        except json.JSONDecodeError:
            pass

    lower = raw.lower()
    approved = any(k in lower for k in ("approve", "yes", "ok", "同意", "批准", "确认", "通过"))
    return approved, default_amount, raw


@tool
async def create_refund_ticket(order_no: str, refund_amount: float, issue_type: str, reason: str) -> str:
    """Create an after-sales refund ticket in MySQL after mandatory human approval.

    Use this tool when the user explicitly requests to create a refund ticket for an order.
    This tool will automatically pause execution and ask the supervisor for approval before writing to MySQL.

    Args:
        order_no: Order number (e.g. '10024').
        refund_amount: Requested refund amount in RMB.
        issue_type: Category such as '商品破损', '质量问题', '物流延迟', '七天无理由', or '其他'.
        reason: Detailed reason for the refund request.

    Returns:
        JSON string with the created ticket details or cancellation notice.
    """
    if refund_amount <= 0:
        return "[VALIDATION_ERROR] 退款金额必须大于 0。"

    conn = None
    try:
        conn = _get_write_mysql_connection()
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT o.id, o.order_no, o.total_amount, o.status, u.name AS customer_name
                FROM orders o
                JOIN users u ON o.user_id = u.id
                WHERE o.order_no = %s
                """,
                (order_no.strip().lstrip("#"),),
            )
            order = cur.fetchone()

        if not order:
            return f"[NOT_FOUND] 未找到订单号 '{order_no}'，请先核对订单号。"

        max_amount = float(order["total_amount"])
        if refund_amount > max_amount:
            return f"[VALIDATION_ERROR] 申请退款金额 ¥{refund_amount} 超过订单实付总额 ¥{max_amount}。"

        # Mandatory Human-in-the-loop pause before any database write
        human_decision = interrupt(
            {
                "type": "refund_approval",
                "order_no": order["order_no"],
                "customer_name": order["customer_name"],
                "order_amount": max_amount,
                "refund_amount": refund_amount,
                "issue_type": issue_type,
                "reason": reason,
                "message": (
                    f"⏸️ 高危操作二次确认：我已核实订单 #{order['order_no']}（客户：{order['customer_name']}，"
                    f"实付 ¥{max_amount}），即将创建 ¥{refund_amount} 的退款工单（原因：{issue_type} - {reason}）。"
                    f"请在下方确认参数无误后提交，或取消本次操作。"
                ),
            }
        )

        approved, final_amount, comment = _parse_approval(human_decision, refund_amount)
        if not approved:
            return f"[CANCELLED] 已取消订单 #{order['order_no']} 的退款工单提交（备注：{comment or '无'}），未写入数据库。"

        if final_amount <= 0 or final_amount > max_amount:
            return f"[VALIDATION_ERROR] 审批调整后的金额 ¥{final_amount} 超出合理范围（0 ~ ¥{max_amount}）。"

        return await call_biz_mcp_tool(
            "write_refund_ticket",
            {
                "order_id": int(order["id"]),
                "order_no": str(order["order_no"]),
                "issue_type": issue_type,
                "refund_amount": final_amount,
                "reason": reason,
            },
        )
    except Exception as exc:
        if exc.__class__.__name__ == "GraphInterrupt":
            raise
        return f"[TICKET_ERROR] 创建退款工单失败：{exc}"
    finally:
        if conn is not None:
            conn.close()
