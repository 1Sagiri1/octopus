SELECT stat_dt, warehouse_code, product_code, qty AS inventory_qty, qty * unit_cost AS inventory_amount
FROM {{ source('wms_raw', 'ods_wms_inventory') }}
