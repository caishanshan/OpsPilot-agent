-- ============================================================
-- OpsPilot-Agent 模拟业务数据库初始化脚本 (电商运营与售后退款场景)
-- 注意：字段 COMMENT 非常重要，后续 Text2SQL 工具会读取这些注释来理解表结构
-- ============================================================

CREATE DATABASE IF NOT EXISTS ops_pilot_db
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE ops_pilot_db;

-- 1. 客户表
CREATE TABLE IF NOT EXISTS users (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '客户ID',
  name VARCHAR(64) NOT NULL COMMENT '客户姓名',
  region VARCHAR(32) NOT NULL COMMENT '所属大区（如：华东区、华南区、华北区、西南区）',
  vip_level VARCHAR(16) NOT NULL DEFAULT '普通' COMMENT '会员等级（普通、黄金、VIP）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '注册时间',
  INDEX idx_users_region (region)
) ENGINE=InnoDB COMMENT='客户信息表';

-- 2. 商品表
CREATE TABLE IF NOT EXISTS products (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '商品ID',
  name VARCHAR(128) NOT NULL COMMENT '商品名称',
  category VARCHAR(32) NOT NULL COMMENT '商品品类（数码、小家电、家居、日用）',
  price DECIMAL(10, 2) NOT NULL COMMENT '商品单价（元）',
  stock INT NOT NULL DEFAULT 100 COMMENT '当前库存数量',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '上架时间',
  INDEX idx_products_category (category)
) ENGINE=InnoDB COMMENT='在售商品表';

-- 3. 订单主表
CREATE TABLE IF NOT EXISTS orders (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '订单主键ID',
  order_no VARCHAR(32) NOT NULL UNIQUE COMMENT '订单编号（如：10024）',
  user_id BIGINT NOT NULL COMMENT '下单客户ID，关联 users.id',
  total_amount DECIMAL(10, 2) NOT NULL COMMENT '订单实付总金额（元）',
  status VARCHAR(24) NOT NULL COMMENT '订单状态（已支付、已发货、已签收、已完成、部分退款、已退款）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '下单时间',
  INDEX idx_orders_user (user_id),
  INDEX idx_orders_created (created_at),
  CONSTRAINT fk_orders_user FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB COMMENT='客户订单主表';

-- 4. 订单商品明细表
CREATE TABLE IF NOT EXISTS order_items (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '明细ID',
  order_id BIGINT NOT NULL COMMENT '订单ID，关联 orders.id',
  product_id BIGINT NOT NULL COMMENT '商品ID，关联 products.id',
  quantity INT NOT NULL DEFAULT 1 COMMENT '购买数量',
  subtotal DECIMAL(10, 2) NOT NULL COMMENT '该商品小计金额（元）',
  INDEX idx_items_order (order_id),
  INDEX idx_items_product (product_id),
  CONSTRAINT fk_items_order FOREIGN KEY (order_id) REFERENCES orders(id),
  CONSTRAINT fk_items_product FOREIGN KEY (product_id) REFERENCES products(id)
) ENGINE=InnoDB COMMENT='订单商品明细表';

-- 5. 售后退款工单表
CREATE TABLE IF NOT EXISTS support_tickets (
  id BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '工单主键ID',
  ticket_no VARCHAR(32) NOT NULL UNIQUE COMMENT '工单编号（如：TK-8801）',
  order_id BIGINT NOT NULL COMMENT '关联订单ID，关联 orders.id',
  issue_type VARCHAR(32) NOT NULL COMMENT '售后问题类型（商品破损、质量问题、物流延迟、七天无理由）',
  refund_amount DECIMAL(10, 2) NOT NULL DEFAULT 0.00 COMMENT '申请退款金额（元）',
  reason VARCHAR(255) NOT NULL COMMENT '具体退款原因说明',
  status VARCHAR(24) NOT NULL DEFAULT '待审批' COMMENT '工单状态（待审批、待财务打款、已打款、已驳回）',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '工单创建时间',
  INDEX idx_tickets_order (order_id),
  INDEX idx_tickets_status (status),
  CONSTRAINT fk_tickets_order FOREIGN KEY (order_id) REFERENCES orders(id)
) ENGINE=InnoDB COMMENT='售后退款工单表';

-- 创建只读账号（最小权限原则，专门供 Text2SQL 查询工具使用）
CREATE USER IF NOT EXISTS 'opspilot_ro'@'%' IDENTIFIED BY 'OpsPilotRO_2026!';
GRANT SELECT ON ops_pilot_db.* TO 'opspilot_ro'@'%';
FLUSH PRIVILEGES;
