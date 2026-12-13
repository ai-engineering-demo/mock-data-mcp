# Data dictionary

**What:** the meaning of every table and column in this dataset. **Why:** a query is only correct if the reader knows what each column measures. **Source files:** [data/seed/products.csv](../data/seed/products.csv), [data/seed/sales.csv](../data/seed/sales.csv).

The data is synthetic e-commerce data covering October and November 2026. All money values are in **EUR**.

## Terms

- **Order:** one purchase, identified by `order_id`. It has one or more order lines.
- **Order line:** one product and its quantity within an order.
- **Grain** (what one row stands for): `products` has one row per product; `sales` has one row per order line.

## Table `products`

| Column | Type | Meaning | Example |
| --- | --- | --- | --- |
| `product_id` | VARCHAR | Product identifier; the key that `sales.product_id` refers to | `P05` |
| `product_name` | VARCHAR | Display name of the product | `Coffee Maker` |
| `category` | VARCHAR | Product category | `Home & Kitchen` |

## Table `sales`

| Column | Type | Meaning | Example |
| --- | --- | --- | --- |
| `sale_id` | VARCHAR | Identifier of the order line; intended to be unique | `S0001` |
| `order_id` | VARCHAR | Order that the line belongs to | `O0001` |
| `product_id` | VARCHAR | Product sold, see `products.product_id` | `P05` |
| `sale_date` | DATE | Date of the sale (`YYYY-MM-DD`) | `2026-10-01` |
| `quantity` | INTEGER | Number of units on the line | `3` |
| `unit_price` | DECIMAL(10,2) | List price of one unit, before discount | `80.00` |
| `discount_amount` | DECIMAL(10,2) | Discount for the whole line (not per unit) | `12.00` |
| `refund_amount` | DECIMAL(10,2) | Amount refunded for the whole line (not per unit); attributed to the original `sale_date` | `0.00` |

Refunds are attributed to the `sale_date` of the original sale, not to the day the money was returned (a simplification).

## Revenue measures

These are not stored columns; compute them in a query.

Agents read these formulas in the `sales` table description returned by `list_tables` and `get_table_schema` (REST `GET /tables`, `GET /tables/sales/schema`); see `TABLE_DESCRIPTIONS` in [app/data_service.py](../app/data_service.py).

| Measure | Meaning | Formula per line |
| --- | --- | --- |
| `gross_revenue` | Value at list price | `quantity * unit_price` |
| `net_revenue` | Value kept after discounts and refunds | `quantity * unit_price - discount_amount - refund_amount` |

A total over many lines is the sum of the per-line values.

Worked example, line `S0001`: `gross_revenue = 3 * 80.00 = 240.00`; `net_revenue = 240.00 - 12.00 - 0.00 = 228.00`.

```sql
SELECT p.category,
       SUM(s.quantity * s.unit_price) AS gross_revenue,
       SUM(s.quantity * s.unit_price - s.discount_amount - s.refund_amount) AS net_revenue
FROM sales AS s
JOIN products AS p ON p.product_id = s.product_id
GROUP BY p.category;
```
