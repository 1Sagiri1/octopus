SELECT CONCAT(CAST(stat_dt AS CHAR), '_', warehouse_code, '_', product_code) AS record_id,
       stat_dt, warehouse_code, product_code, 18.5 AS turnover_days, inventory_amount
FROM {{ ref('dwd_warehouse_product_inventory_di') }}
