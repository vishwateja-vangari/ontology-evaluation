WITH refunds AS (
    SELECT line_key, SUM(amount_cents) AS refunded_cents
    FROM rtn_evt
    WHERE code = 'C' AND post_day <= CAST(:refund_through AS DATE)
    GROUP BY line_key
), cohort AS (
    SELECT s.district AS district, l.ext_cents, l.adj_cents,
           COALESCE(r.refunded_cents, 0) AS refunded_cents
    FROM pos_line AS l
    JOIN shops AS s ON s.shop_key = l.shop_key
    JOIN promo AS p ON p.promo_key = l.promo_key
    LEFT JOIN refunds AS r ON r.line_key = l.line_key
    WHERE p.label = :promotion_label AND l.state = 'P'
      AND l.biz_day >= CAST(:sale_from AS DATE) AND l.biz_day <= CAST(:sale_through AS DATE)
)
SELECT district,
       SUM(ext_cents) AS gross_cents,
       SUM(adj_cents) AS discount_cents,
       SUM(refunded_cents) AS refund_cents,
       SUM(ext_cents - adj_cents - refunded_cents) AS net_cents
FROM cohort
GROUP BY district
ORDER BY district;
