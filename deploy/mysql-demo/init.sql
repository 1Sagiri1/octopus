-- Optional Demo MySQL Warehouse for offline Phase 2 end-to-end verification
-- Matches backend/tests/fixtures/sample_dbt_mysql/

CREATE DATABASE IF NOT EXISTS warehouse CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE warehouse;

CREATE TABLE IF NOT EXISTS dwd_warehouse_product_inventory_di (
    stat_dt DATE NOT NULL COMMENT '统计日期',
    warehouse_code VARCHAR(32) NOT NULL COMMENT '仓库编码',
    product_code VARCHAR(64) NOT NULL COMMENT '商品SKU编码',
    inventory_qty INT NOT NULL COMMENT '当日结存库存数量',
    inventory_amount DECIMAL(18, 2) NOT NULL COMMENT '当日结存库存成本金额（元）',
    PRIMARY KEY (stat_dt, warehouse_code, product_code)
) COMMENT='仓库商品日粒度库存明细表';

CREATE TABLE IF NOT EXISTS dws_warehouse_product_turnover_days_rolling30d_di (
    record_id VARCHAR(128) NOT NULL PRIMARY KEY COMMENT '汇总主键ID',
    stat_dt DATE NOT NULL COMMENT '统计日期',
    warehouse_code VARCHAR(32) NOT NULL COMMENT '仓库编码',
    product_code VARCHAR(64) NOT NULL COMMENT '商品SKU编码',
    turnover_days DECIMAL(10, 2) NOT NULL COMMENT '近30天库存周转天数',
    inventory_amount DECIMAL(18, 2) NOT NULL COMMENT '近30天平均库存金额（元）',
    etl_updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) COMMENT='仓库商品近30天滚动周转天数汇总宽表';

CREATE TABLE IF NOT EXISTS ads_warehouse_inventory_dashboard (
    stat_dt DATE NOT NULL COMMENT '统计日期',
    warehouse_code VARCHAR(32) NOT NULL COMMENT '仓库编码',
    avg_turnover_days DECIMAL(10, 2) NOT NULL COMMENT '仓库平均库存周转天数',
    total_inventory_amount DECIMAL(18, 2) NOT NULL COMMENT '仓库库存总金额（元）',
    PRIMARY KEY (stat_dt, warehouse_code)
) COMMENT='仓储库存分析看板应用宽表';

-- Seed sample data
INSERT IGNORE INTO dws_warehouse_product_turnover_days_rolling30d_di
    (record_id, stat_dt, warehouse_code, product_code, turnover_days, inventory_amount)
VALUES
    ('2026-12-01_WH_SH_SKU001', '2026-12-01', 'WH_SH', 'SKU001', 18.50, 245000.00),
    ('2026-12-01_WH_BJ_SKU001', '2026-12-01', 'WH_BJ', 'SKU001', 24.20, 198000.00),
    ('2026-12-01_WH_GZ_SKU002', '2026-12-01', 'WH_GZ', 'SKU002', 14.80, 312000.00),
    ('2026-12-05_WH_SH_SKU001', '2026-12-05', 'WH_SH', 'SKU001', 17.90, 238000.00),
    ('2026-12-05_WH_BJ_SKU001', '2026-12-05', 'WH_BJ', 'SKU001', 22.60, 205000.00),
    ('2026-12-05_WH_GZ_SKU002', '2026-12-05', 'WH_GZ', 'SKU002', 15.10, 305000.00),
    ('2026-12-09_WH_SH_SKU001', '2026-12-09', 'WH_SH', 'SKU001', 16.40, 229000.00),
    ('2026-12-09_WH_BJ_SKU001', '2026-12-09', 'WH_BJ', 'SKU001', 21.80, 211000.00),
    ('2026-12-09_WH_GZ_SKU002', '2026-12-09', 'WH_GZ', 'SKU002', 13.90, 326000.00);

INSERT IGNORE INTO ads_warehouse_inventory_dashboard
    (stat_dt, warehouse_code, avg_turnover_days, total_inventory_amount)
SELECT
    stat_dt,
    warehouse_code,
    ROUND(AVG(turnover_days), 2),
    SUM(inventory_amount)
FROM dws_warehouse_product_turnover_days_rolling30d_di
GROUP BY stat_dt, warehouse_code;

-- Strictly read-only BI warehouse account (never grant INSERT/UPDATE/DELETE/DDL)
CREATE USER IF NOT EXISTS 'bi_readonly'@'%' IDENTIFIED BY 'bi_readonly_pass';
GRANT SELECT ON warehouse.* TO 'bi_readonly'@'%';
FLUSH PRIVILEGES;
