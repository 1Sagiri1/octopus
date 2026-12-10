SELECT stat_dt, warehouse_code, avg(turnover_days) AS avg_turnover_days, sum(inventory_amount) AS total_inventory_amount
FROM {{ ref('dws_warehouse_product_turnover_days_rolling30d_di') }}
GROUP BY stat_dt, warehouse_code
