"""CSV column types shared by the course loader and portfolio validator."""

# Explicit column types per table, in CSV column order (see docs/data_dictionary.md).
COLUMN_TYPES: dict[str, dict[str, str]] = {
    "products": {
        "product_id": "VARCHAR",
        "product_name": "VARCHAR",
        "category": "VARCHAR",
    },
    "sales": {
        "sale_id": "VARCHAR",
        "order_id": "VARCHAR",
        "product_id": "VARCHAR",
        "sale_date": "DATE",
        "quantity": "INTEGER",
        "unit_price": "DECIMAL(10,2)",
        "discount_amount": "DECIMAL(10,2)",
        "refund_amount": "DECIMAL(10,2)",
    },
}
