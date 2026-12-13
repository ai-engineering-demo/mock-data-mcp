"""Deterministic fixture generator (stage 3).

Writes data/seed/products.csv and data/seed/sales.csv. Money is computed in
integer cents so the output never depends on float rounding.
"""

import csv
import random
from dataclasses import astuple, dataclass, fields, replace
from datetime import date
from pathlib import Path

SEED = 20260301
SEED_DIR = Path(__file__).resolve().parents[1] / "data" / "seed"
YEAR = 2026

# (product_id, product_name, category, unit_price in cents)
PRODUCTS = [
    ("P01", "Wireless Mouse", "Electronics", 2500),
    ("P02", "Bluetooth Speaker", "Electronics", 6000),
    ("P03", "USB-C Hub", "Electronics", 4000),
    ("P04", "Chef Knife", "Home & Kitchen", 4500),
    ("P05", "Coffee Maker", "Home & Kitchen", 8000),
    ("P06", "Storage Jar Set", "Home & Kitchen", 2000),
    ("P07", "Yoga Mat", "Sports", 3000),
    ("P08", "Dumbbell Pair", "Sports", 5500),
    ("P09", "Water Bottle", "Sports", 1500),
    ("P10", "Desk Lamp", "Office", 3500),
    ("P11", "Notebook Pack", "Office", 1200),
    ("P12", "Laptop Stand", "Office", 5000),
]

CATEGORY_BY_PRODUCT = {product_id: category for product_id, _, category, _ in PRODUCTS}

QUANTITIES = [1, 2, 3, 4]
QUANTITY_WEIGHTS = [45, 30, 17, 8]

OCTOBER_LINES = 150
NOVEMBER_DROPPED_LINES = 2
NOVEMBER_QUANTITY_CHANGES = 24
OCTOBER_REFUND_LINES = 12
NOVEMBER_EXTRA_REFUND_LINES = 1
REFUND_SHARE_OF_UNIT_PRICE = 50  # percent

# (share of lines with a discount, possible discount percentages)
OCTOBER_DISCOUNTS = (0.40, [5, 10, 15])
NOVEMBER_DISCOUNTS = (0.75, [15, 20, 25])

# Contrast category (SPEC 3.4): in November it loses order lines (volume) and
# keeps October's discount rule, so its decline has a different driver.
CONTRAST_CATEGORY = "Sports"
CONTRAST_DROPPED_SHARE = 0.35


@dataclass(frozen=True)
class Line:
    """One order line before ids and dates are assigned."""

    product_id: str
    unit_price: int
    quantity: int
    refunded: bool = False


@dataclass(frozen=True)
class Sale:
    """One row of sales.csv, with money already formatted as EUR."""

    sale_id: str
    order_id: str
    product_id: str
    sale_date: str
    quantity: int
    unit_price: str
    discount_amount: str
    refund_amount: str


def euros(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def october_lines(rng: random.Random) -> list[Line]:
    lines = []
    for _ in range(OCTOBER_LINES):
        product_id, _, _, price = rng.choice(PRODUCTS)
        quantity = rng.choices(QUANTITIES, QUANTITY_WEIGHTS)[0]
        lines.append(Line(product_id, price, quantity))
    for index in rng.sample(range(len(lines)), OCTOBER_REFUND_LINES):
        lines[index] = replace(lines[index], refunded=True)
    return lines


def november_lines(rng: random.Random, october: list[Line]) -> list[Line]:
    """Reuse October's product mix so gross revenue stays close between months."""
    plain = [i for i, line in enumerate(october) if not line.refunded]
    dropped = set(rng.sample(plain, NOVEMBER_DROPPED_LINES))
    lines = [line for i, line in enumerate(october) if i not in dropped]
    plain = [i for i, line in enumerate(lines) if not line.refunded]
    for index in rng.sample(plain, NOVEMBER_QUANTITY_CHANGES):
        step = -1 if lines[index].quantity > 1 and rng.random() < 0.6 else 1
        lines[index] = replace(lines[index], quantity=lines[index].quantity + step)
    plain = [i for i, line in enumerate(lines) if not line.refunded]
    for index in rng.sample(plain, NOVEMBER_EXTRA_REFUND_LINES):
        lines[index] = replace(lines[index], refunded=True)
    lines = drop_contrast_lines(rng, lines)
    rng.shuffle(lines)
    return lines


def drop_contrast_lines(rng: random.Random, lines: list[Line]) -> list[Line]:
    """Remove a share of the contrast category's non-refunded lines (volume drop)."""
    contrast = [
        i
        for i, line in enumerate(lines)
        if CATEGORY_BY_PRODUCT[line.product_id] == CONTRAST_CATEGORY and not line.refunded
    ]
    dropped = set(rng.sample(contrast, round(len(contrast) * CONTRAST_DROPPED_SHARE)))
    return [line for i, line in enumerate(lines) if i not in dropped]


def month_sales(
    rng: random.Random,
    month: int,
    days: int,
    lines: list[Line],
    discounts: tuple[float, list[int]],
    first_sale: int,
    first_order: int,
) -> list[Sale]:
    """Assign dates, orders (1-3 lines each), discounts and refunds.

    The contrast category always uses the October discount rule.
    """
    order_sizes = []
    while sum(order_sizes) < len(lines):
        size = rng.choices([1, 2, 3], [60, 30, 10])[0]
        order_sizes.append(min(size, len(lines) - sum(order_sizes)))
    order_days = sorted(rng.randint(1, days) for _ in order_sizes)

    sales: list[Sale] = []
    remaining = iter(lines)
    for offset, (size, day) in enumerate(zip(order_sizes, order_days)):
        for _ in range(size):
            line = next(remaining)
            is_contrast = CATEGORY_BY_PRODUCT[line.product_id] == CONTRAST_CATEGORY
            share, percentages = OCTOBER_DISCOUNTS if is_contrast else discounts
            percent = rng.choice(percentages) if rng.random() < share else 0
            gross = line.quantity * line.unit_price
            refund = line.unit_price * REFUND_SHARE_OF_UNIT_PRICE // 100 if line.refunded else 0
            sales.append(
                Sale(
                    sale_id=f"S{first_sale + len(sales):04d}",
                    order_id=f"O{first_order + offset:04d}",
                    product_id=line.product_id,
                    sale_date=date(YEAR, month, day).isoformat(),
                    quantity=line.quantity,
                    unit_price=euros(line.unit_price),
                    discount_amount=euros((gross * percent + 50) // 100),
                    refund_amount=euros(refund),
                )
            )
    return sales


def add_repeated_row(sales: list[Sale]) -> list[Sale]:
    """Repeat the highest-value line with no discount and no refund.

    Ties go to the line closest to the middle of the month, so the repeated
    row is not visible at the top or bottom of the file.
    """
    middle = len(sales) / 2
    plain = [
        (index, s)
        for index, s in enumerate(sales)
        if s.discount_amount == "0.00" and s.refund_amount == "0.00"
    ]
    index, chosen = max(
        plain, key=lambda item: (item[1].quantity * float(item[1].unit_price), -abs(item[0] - middle))
    )
    position = index + 1
    return sales[:position] + [chosen] + sales[position:]


def build_sales() -> list[Sale]:
    rng = random.Random(SEED)
    first_month = october_lines(rng)
    second_month = november_lines(rng, first_month)
    october = month_sales(rng, 10, 31, first_month, OCTOBER_DISCOUNTS, 1, 1)
    last_order = int(october[-1].order_id[1:])
    november = month_sales(
        rng, 11, 30, second_month, NOVEMBER_DISCOUNTS, len(october) + 1, last_order + 1
    )
    return add_repeated_row(october) + november


def write_csv(path: Path, header: list[str], rows: list[tuple]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def main() -> None:
    write_csv(
        SEED_DIR / "products.csv",
        ["product_id", "product_name", "category"],
        [product[:3] for product in PRODUCTS],
    )
    sales = build_sales()
    write_csv(
        SEED_DIR / "sales.csv",
        [field.name for field in fields(Sale)],
        [astuple(sale) for sale in sales],
    )
    print(f"Wrote {len(PRODUCTS)} products and {len(sales)} sales rows to {SEED_DIR}")


if __name__ == "__main__":
    main()
