-- Dashboard defaults: JST wall-clock time, inclusive start / exclusive end.
-- Defaults to all actual sales. Add the same JST period/product filters as the UI.
WITH sales AS (
    SELECT *, CAST(at_timezone(with_timezone(confirmed_at, 'UTC'), 'Asia/Tokyo')
                   AS timestamp(6)) AS confirmed_at_jst
    FROM iceberg.gold.fact_order_line
), filtered AS (
    SELECT * FROM sales
    -- Apply the dashboard filters here when comparing a subset.
)
SELECT 'kpi' AS grain, '' AS bucket, sum(net_amount) AS sales_amount,
       sum(quantity) AS sales_quantity, count(DISTINCT order_id) AS confirmed_orders
FROM filtered
UNION ALL
SELECT 'day', CAST(date_trunc('day', confirmed_at_jst) AS varchar),
       sum(net_amount), sum(quantity), count(DISTINCT order_id)
FROM filtered GROUP BY 2
UNION ALL
SELECT 'month', CAST(date_trunc('month', confirmed_at_jst) AS varchar),
       sum(net_amount), sum(quantity), count(DISTINCT order_id)
FROM filtered GROUP BY 2
UNION ALL
SELECT 'product', CAST(inventory_id AS varchar),
       sum(net_amount), sum(quantity), count(DISTINCT order_id)
FROM filtered GROUP BY 2
ORDER BY grain, bucket;
