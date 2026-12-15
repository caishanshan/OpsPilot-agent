"""Seed realistic e-commerce & after-sales test data into ops_pilot_db.

Usage:
    uv add pymysql
    uv run python scripts/seed_mysql_biz.py
"""

from datetime import datetime, timedelta
import os
import random

import pymysql

MYSQL_HOST = os.getenv("BIZ_MYSQL_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("BIZ_MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("BIZ_MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("BIZ_MYSQL_PASSWORD", "")
MYSQL_DB = os.getenv("BIZ_MYSQL_DB", "ops_pilot_db")


def main() -> None:
    """Insert deterministic demo records and 200+ randomized business records."""
    random.seed(42)
    conn = pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DB,
        charset="utf8mb4",
        autocommit=False,
    )

    try:
        with conn.cursor() as cur:
            # 幂等清理旧数据
            cur.execute("SET FOREIGN_KEY_CHECKS = 0")
            for tbl in ("support_tickets", "order_items", "orders", "products", "users"):
                cur.execute(f"TRUNCATE TABLE {tbl}")
            cur.execute("SET FOREIGN_KEY_CHECKS = 1")

            now = datetime.now()

            # 1. 插入客户（前 4 条与原型 Demo 一致，再补充 36 条）
            regions = ["华东区", "华南区", "华北区", "西南区"]
            vip_levels = ["普通", "黄金", "VIP"]
            surnames = ["张", "李", "王", "赵", "陈", "刘", "周", "吴", "孙", "林"]
            given_names = ["伟", "芳", "敏", "静", "磊", "洋", "艳", "勇", "杰", "婷"]

            users_data = [
                ("张三", "华东区", "VIP", now - timedelta(days=120)),
                ("李四", "华东区", "普通", now - timedelta(days=90)),
                ("王五", "华南区", "VIP", now - timedelta(days=200)),
                ("赵六", "华东区", "黄金", now - timedelta(days=60)),
            ]
            for _ in range(36):
                name = random.choice(surnames) + random.choice(given_names)
                region = random.choices(regions, weights=[0.4, 0.25, 0.2, 0.15])[0]
                vip = random.choices(vip_levels, weights=[0.5, 0.3, 0.2])[0]
                created = now - timedelta(days=random.randint(30, 365))
                users_data.append((name, region, vip, created))

            cur.executemany(
                "INSERT INTO users (name, region, vip_level, created_at) VALUES (%s, %s, %s, %s)",
                users_data,
            )

            # 2. 插入商品（10 款核心商品）
            products_data = [
                ("无线降噪耳机 Pro", "数码", 699.00, 120),
                ("便携咖啡机", "小家电", 399.00, 85),
                ("人体工学靠垫", "家居", 199.00, 210),
                ("智能保温杯", "日用", 129.00, 300),
                ("机械键盘 K8", "数码", 459.00, 95),
                ("桌面空气净化器", "小家电", 529.00, 60),
                ("记忆棉颈枕", "家居", 159.00, 180),
                ("4K 高清扩展坞", "数码", 289.00, 140),
                ("超声波洗眼镜机", "小家电", 169.00, 110),
                ("双层玻璃茶具", "日用", 99.00, 260),
            ]
            cur.executemany(
                "INSERT INTO products (name, category, price, stock) VALUES (%s, %s, %s, %s)",
                products_data,
            )

            # 3. 插入订单与明细（前 4 单固定为 10021~10024，方便对照原型演示）
            fixed_orders = [
                ("10021", 2, 699.00, "部分退款", now - timedelta(days=22), 1, 1),
                ("10022", 4, 399.00, "已退款", now - timedelta(days=18), 2, 1),
                ("10023", 3, 129.00, "已完成", now - timedelta(days=15), 4, 1),
                ("10024", 1, 199.00, "已签收", now - timedelta(days=3), 3, 1),
            ]
            for order_no, uid, total, status, created, pid, qty in fixed_orders:
                cur.execute(
                    "INSERT INTO orders (order_no, user_id, total_amount, status, created_at) VALUES (%s, %s, %s, %s, %s)",
                    (order_no, uid, total, status, created),
                )
                oid = cur.lastrowid
                cur.execute(
                    "INSERT INTO order_items (order_id, product_id, quantity, subtotal) VALUES (%s, %s, %s, %s)",
                    (oid, pid, qty, total),
                )

            # 固定两条初始工单（对应 10021 和 10022）
            cur.execute(
                """
                INSERT INTO support_tickets (ticket_no, order_id, issue_type, refund_amount, reason, status, created_at)
                VALUES
                  ('TK-8798', 1, '质量问题', 300.00, '右耳降噪开启后有轻微杂音', '已打款', %s),
                  ('TK-8799', 2, '质量问题', 399.00, '机器无法通电加热', '已打款', %s)
                """,
                (now - timedelta(days=20), now - timedelta(days=16)),
            )

            # 补充 200 笔随机订单（最近 60 天内）
            statuses = ["已完成", "已签收", "已发货", "部分退款", "已退款"]
            issue_types = ["商品破损", "质量问题", "物流延迟", "七天无理由"]
            reasons_map = {
                "商品破损": "外包装挤压变形导致商品破损",
                "质量问题": "使用两天后出现故障无法正常工作",
                "物流延迟": "承诺48小时达实际延迟超过5天",
                "七天无理由": "尺寸或颜色不符合预期申请退货",
            }
            ticket_seq = 8801

            for idx in range(200):
                order_no = str(10025 + idx)
                uid = random.randint(1, len(users_data))
                created = now - timedelta(days=random.randint(1, 60), hours=random.randint(0, 23))
                status = random.choices(statuses, weights=[0.5, 0.2, 0.1, 0.1, 0.1])[0]

                # 每笔订单 1~2 个商品
                chosen_pids = random.sample(range(1, len(products_data) + 1), k=random.choice([1, 1, 2]))
                items = []
                total_amount = 0.0
                for pid in chosen_pids:
                    qty = random.choice([1, 1, 2])
                    price = float(products_data[pid - 1][2])
                    sub = round(price * qty, 2)
                    total_amount += sub
                    items.append((pid, qty, sub))

                cur.execute(
                    "INSERT INTO orders (order_no, user_id, total_amount, status, created_at) VALUES (%s, %s, %s, %s, %s)",
                    (order_no, uid, round(total_amount, 2), status, created),
                )
                oid = cur.lastrowid

                for pid, qty, sub in items:
                    cur.execute(
                        "INSERT INTO order_items (order_id, product_id, quantity, subtotal) VALUES (%s, %s, %s, %s)",
                        (oid, pid, qty, sub),
                    )

                if status in ("部分退款", "已退款"):
                    issue = random.choice(issue_types)
                    refund_amt = round(total_amount * (0.5 if status == "部分退款" else 1.0), 2)
                    t_status = random.choice(["已打款", "待财务打款"])
                    t_created = created + timedelta(days=random.randint(1, 3))
                    cur.execute(
                        """
                        INSERT INTO support_tickets (ticket_no, order_id, issue_type, refund_amount, reason, status, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        """,
                        (f"TK-{ticket_seq}", oid, issue, refund_amt, reasons_map[issue], t_status, t_created),
                    )
                    ticket_seq += 1

        conn.commit()
        print("✅ 模拟业务数据初始化完成！已生成 40 位客户、10 款商品、204 笔订单及对应售后工单。")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
