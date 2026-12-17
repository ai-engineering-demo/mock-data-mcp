"""Export standalone SVG illustrations from the fixed October–November 2026 fixture."""

from collections import Counter
from csv import DictReader
from dataclasses import dataclass
from decimal import Decimal
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "outputs/run_charts"
INK, MUTED, PAPER = "#142f48", "#496075", "#edf3f7"
TEAL, RED = "#00786e", "#b44029"


@dataclass(frozen=True)
class Line:
    sale_id: str
    order_id: str
    product_id: str
    sale_date: str
    quantity: int
    unit_price: Decimal
    discount_amount: Decimal
    refund_amount: Decimal

    @property
    def gross(self) -> Decimal:
        return self.quantity * self.unit_price

    @property
    def net(self) -> Decimal:
        return self.gross - self.discount_amount - self.refund_amount


def read_rows(name: str) -> list[dict[str, str]]:
    with (ROOT / "data/seed" / name).open(encoding="utf-8", newline="") as source:
        return list(DictReader(source))


def read_sales() -> list[Line]:
    return [
        Line(row["sale_id"], row["order_id"], row["product_id"], row["sale_date"],
             int(row["quantity"]), Decimal(row["unit_price"]),
             Decimal(row["discount_amount"]), Decimal(row["refund_amount"]))
        for row in read_rows("sales.csv")
    ]


def money(value: Decimal, signed: bool = False) -> str:
    sign = "−" if value < 0 else "+" if signed and value else ""
    return f"{sign}€{abs(value):,.2f}"


class Chart:
    def __init__(self, title: str, subtitle: str, height: int) -> None:
        self.height = height
        self.parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="{height}" '
            f'viewBox="0 0 1040 {height}" font-family="Arial, sans-serif">',
            f'<title>{escape(title)}</title><desc>{escape(subtitle)}</desc>',
        ]
        self.box(0, 0, 1040, height, "#ffffff")
        self.label(40, 40, "MOCK DATA MCP    /    SYNTHETIC SALES    /    OCT–NOV 2026", 16, TEAL, True)
        self.label(40, 91, title, 36, INK, True)
        self.label(40, 129, subtitle, 21, MUTED)

    def label(self, x: int, y: int, text: str, size: int = 20, color: str = INK,
              bold: bool = False, anchor: str = "start") -> None:
        self.parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{color}" '
            f'font-size="{size}" font-weight="{700 if bold else 400}">{escape(text)}</text>'
        )

    def box(self, x: int, y: int, width: float, height: int, color: str) -> None:
        self.parts.append(
            f'<rect x="{x}" y="{y}" width="{width:.2f}" height="{height}" fill="{color}"/>'
        )

    def save(self, name: str, note: str) -> None:
        self.box(40, self.height - 67, 960, 1, "#cad7df")
        self.label(40, self.height - 26, note, 18, MUTED)
        path = OUTPUT / f"{name}.svg"
        path.write_text("\n".join([*self.parts, "</svg>"]) + "\n", encoding="utf-8")
        print(path.relative_to(ROOT))


def order_line(line: Line, product: dict[str, str]) -> None:
    chart = Chart("How one order line becomes net revenue",
                  "Match product_id in sales and products to find the product and its category.", 496)
    for x, heading, detail in [
        (40, f"sales   /   {line.sale_id}", f"{line.sale_date}    ·    {line.quantity} units × {money(line.unit_price)}"),
        (595, f"products   /   {product['product_name']}", product["category"]),
    ]:
        chart.box(x, 162, 405, 102, PAPER)
        chart.label(x + 20, 202, heading, 23, INK, True)
        chart.label(x + 20, 239, detail, 21)
    chart.box(445, 212, 150, 2, TEAL)
    chart.box(477, 190, 86, 46, TEAL)
    chart.label(520, 221, line.product_id, 23, "#ffffff", True, "middle")
    for i, (name, value) in enumerate([
        ("Gross revenue", line.gross), ("Discount", line.discount_amount),
        ("Refund", line.refund_amount), ("Net revenue", line.net),
    ]):
        x = 145 + i * 250
        chart.label(x, 323, name, 21, MUTED, False, "middle")
        chart.label(x, 376, money(value), 32, TEAL if i == 3 else INK, True, "middle")
        if i:
            chart.label(x - 125, 374, "=" if i == 3 else "−", 32, MUTED, False, "middle")
    chart.save("01-order-line", "Subtract the discount and refund once per line, even when the customer buys several units.")


@dataclass(frozen=True)
class Month:
    units: int
    gross: Decimal
    discounts: Decimal
    refunds: Decimal

    @property
    def net(self) -> Decimal:
        return self.gross - self.discounts - self.refunds


def summarize(lines: list[Line], month: str) -> Month:
    rows = [line for line in lines if line.sale_date.startswith(month)]
    return Month(
        sum(line.quantity for line in rows),
        sum(line.gross for line in rows),
        sum(line.discount_amount for line in rows),
        sum(line.refund_amount for line in rows),
    )


def comparison(lines: list[Line], sports: list[Line], duplicate: Line) -> None:
    chart = Chart("Why did net revenue fall in November?",
                  "Higher discounts led the overall decline. Fewer units sold led the decline in Sports.", 685)
    chart.label(40, 343, "Effect on net revenue    /    − reduces revenue     + increases revenue", 19, MUTED, True)
    for i, label in enumerate(["Gross revenue", "Discounts", "Refunds"]):
        chart.label(40, 400 + 55 * i, label, 21, INK, True)
    chart.label(40, 572, "Net change", 22, INK, True)

    titles = ("S1   /   All categories", "S7   /   Sports")
    months = [(summarize(rows, "2026-10"), summarize(rows, "2026-11")) for rows in (lines, sports)]
    effects = [(b.gross - a.gross, a.discounts - b.discounts, a.refunds - b.refunds)
               for a, b in months]
    peak = max(abs(value) for group in effects for value in group)
    for i, (title, (a, b), changes) in enumerate(zip(titles, months, effects, strict=True)):
        x = 245 + i * 390
        chart.box(x, 162, 365, 136, PAPER)
        chart.label(x + 16, 195, title, 22, TEAL, True)
        chart.label(x + 16, 237, f"{money(a.net)} → {money(b.net)}", 23, INK, True)
        chart.label(x + 16, 274, f"{a.units} → {b.units}", 19, MUTED)
        zero = x + 173
        chart.box(zero, 366, 1, 162, "#afbdca")
        for j, value in enumerate(changes):
            y = 400 + 55 * j
            width = 158 * float(abs(value) / peak)
            color = RED if value < 0 else TEAL
            chart.box(zero - width if value < 0 else zero, y - 18, width, 18, color)
            chart.label(x + 349, y, money(value, True), 21, color, True, "end")
        chart.box(x, 539, 365, 49, PAPER)
        chart.label(x + 349, 572, money(b.net - a.net, True), 24, INK, True, "end")
    chart.label(40, 195, "Oct → Nov", 20, MUTED, True)
    chart.label(40, 237, "Net revenue", 20, MUTED)
    chart.label(40, 274, "Units sold", 20, MUTED)
    chart.save("02-s1-s7", f"Count {duplicate.sale_id} once to exclude {money(duplicate.net)} from October. Sports is included in the overall total.")


def main() -> None:
    products = {p["product_id"]: p for p in read_rows("products.csv")}
    raw = read_sales()
    counts = Counter(raw)
    duplicate, = [line for line, count in counts.items() if count > 1]
    clean = list(counts)
    sports = [line for line in clean if products[line.product_id]["category"] == "Sports"]
    OUTPUT.mkdir(parents=True, exist_ok=True)
    order_line(raw[0], products[raw[0].product_id])
    comparison(clean, sports, duplicate)


if __name__ == "__main__":
    main()
