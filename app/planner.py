"""Works out what each product needs: will it run out, is a competitor cheaper, and what is each option worth.

Everything here is arithmetic on the store's own data. The agent uses it through the tools in toolbox.py, to see
where the store stands and to test its own ideas. The built-in rules use the recommendations as they are.
"""

import math
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

import numpy as np

from . import db, forecast
from .catalog import COMPETITORS
from .config import COVER_DAYS, HISTORY_DAYS, MIN_MARGIN, SERVICE_Z, SNOOZE_DAYS, UNDERCUT_GAP

LOOK_AHEAD = 35  # days, or longer when a supplier is slow


@dataclass
class Order:
    """What a purchase order would look like if placed today."""

    quantity: int
    packs: int
    total_cents: int
    arrives: str
    worth_cents: int  # profit lost by not ordering, up to two weeks after the delivery
    days_empty: int  # days with nothing to sell before the delivery lands, even if ordered today
    left_at_delivery: int  # stock expected to remain when it lands
    waiting_cents: int = 0  # profit lost by ordering tomorrow instead of today


@dataclass
class PriceMatch:
    """What lowering the price would look like."""

    price_cents: int
    competitor: str
    profit_if_matched_cents: int  # over the next two weeks
    profit_if_held_cents: int

    @property
    def gain_cents(self) -> int:
        return self.profit_if_matched_cents - self.profit_if_held_cents


@dataclass
class Undercut:
    """The cheapest competitor, and what being dearer has done to sales so far."""

    competitor: str
    price_cents: int
    gap: float  # 0.25 = we are 25% dearer
    since: str
    days: int  # days we could measure; sold-out days are left out
    sold: int
    expected: int  # what would normally have sold on those days
    floor_cents: int  # the lowest price that keeps the minimum margin
    why_not_match: str | None = None  # 'margin', 'profit' or 'snoozed' when matching is off the table


@dataclass
class Assessment:
    product_id: int
    sku: str
    name: str
    supplier_id: int
    supplier: str
    lead_days: int
    pack_size: int
    cost_cents: int
    price_cents: int
    stock: int
    on_order: int
    next_delivery: str | None
    next_14_days: int  # forecast sales
    next_14_days_low: int
    next_14_days_high: int
    runs_out_on: str | None  # with nothing new ordered
    until_delivery: int  # forecast sales until an order placed today could arrive, plus a day
    safety_stock: int
    reorder_point: int
    stock_target: int  # enough to last until two weeks after the delivery
    competitors: dict[str, int]
    tested_predicted: int = 0  # what the model would have said two weeks ago
    tested_sold: int = 0  # what really sold
    undercut: Undercut | None = None
    order: Order | None = None
    price_match: PriceMatch | None = None
    order_snoozed: bool = False
    order_due_in: int | None = None  # days until stock is low enough to order; None when that is far away
    daily: dict = field(default_factory=dict)  # day-by-day numbers for the charts

    @property
    def is_low(self) -> bool:
        return self.stock + self.on_order <= self.reorder_point

    @property
    def is_waiting(self) -> bool:
        """Enough is on its way, but the shelf empties before it lands."""
        return bool(self.next_delivery and self.runs_out_on and self.runs_out_on < self.next_delivery)

    @property
    def flagged(self) -> bool:
        return self.is_low or self.is_waiting or self.undercut is not None

    def facts(self) -> dict:
        return asdict(self)


@dataclass
class StoreView:
    """Everything a check found out."""

    today: date
    assessments: list[Assessment]
    accuracy: forecast.Accuracy
    outlooks: dict[int, "Outlook"]  # by product id
    history: dict[int, "History"]


@dataclass
class History:
    """What really happened to one product, for anyone who wants to look back."""

    days: list[str]
    units: np.ndarray
    known: np.ndarray  # False on days it sold out
    price_changes: list[str]  # "Thu 10 Dec: Dealhopper went from $28.99 to $23.99"


def assess(conn: sqlite3.Connection) -> StoreView:
    """Look at every product: forecast its sales, then work out the options."""
    today = db.today(conn)
    products = conn.execute(
        """SELECT p.*, s.name AS supplier, s.lead_days FROM products p
           JOIN suppliers s ON s.id = p.supplier_id ORDER BY p.id"""
    ).fetchall()
    horizon = max(LOOK_AHEAD, max(product["lead_days"] for product in products) + COVER_DAYS)
    days = [today - timedelta(days=HISTORY_DAYS - i) for i in range(HISTORY_DAYS + horizon)]
    column = {day.isoformat(): i for i, day in enumerate(days)}
    row_of = {product["id"]: i for i, product in enumerate(products)}

    units, known, our_price = _load_sales(conn, row_of, column)
    rivals = _load_competitor_prices(conn, row_of, column)  # [product, day, competitor], known up to this morning
    our_price[:, HISTORY_DAYS:] = np.array([p["price_cents"] for p in products])[:, None]

    gap = our_price / rivals.min(axis=2) - 1
    undercut = gap > UNDERCUT_GAP
    past = slice(0, HISTORY_DAYS)
    sensitivity, normal = forecast.price_sensitivity(
        units[:, past], known[:, past], gap[:, past].clip(0), undercut[:, past]
    )
    price_effect = np.exp(-sensitivity[:, None] * gap.clip(0))

    prediction = forecast.expected_sales(units, known, price_effect)
    accuracy = forecast.test_last_two_weeks(units[:, past], known[:, past], price_effect[:, past])

    deliveries = _open_orders(conn)
    snoozed = _recent_rejections(conn, today)

    results, outlooks, history = [], {}, {}
    for i, product in enumerate(products):
        outlook = Outlook(
            demand=prediction.expected[i, HISTORY_DAYS:],
            daily_miss=prediction.daily_miss[i],
            drift=accuracy.drift,
            sensitivity=sensitivity[i],
            arrivals={(day - today).days: n for day, n in deliveries.get(product["id"], {}).items()},
        )
        a = _describe(product, today, outlook, rivals[i, HISTORY_DAYS])
        a.tested_predicted, a.tested_sold = round(accuracy.predicted[i]), round(accuracy.sold[i])
        if a.is_low:
            _work_out_order(a, today, outlook, snoozed)
        if a.competitors and a.price_cents > min(a.competitors.values()) * (1 + UNDERCUT_GAP):
            a.undercut = _measure_undercut(a, today, known[i, past], units[i, past], normal[i], undercut[i, past])
            _work_out_price_match(a, outlook, snoozed)
        a.order_due_in = _days_until_low(a, outlook)
        results.append(a)
        outlooks[a.product_id] = outlook
        changes = _price_changes(days, our_price[i], rivals[i])
        history[a.product_id] = History(list(column)[:HISTORY_DAYS], units[i, past], known[i, past], changes)
    return StoreView(today, results, accuracy, outlooks, history)


@dataclass
class Outlook:
    """What the forecast says about one product."""

    demand: np.ndarray  # expected sales on each coming day, starting today
    daily_miss: float
    drift: float
    sensitivity: float
    arrivals: dict[int, int]  # deliveries already on the way: {days from today: units}

    def spread(self, days: int) -> float:
        return float(forecast.uncertainty(self.demand[:days].sum(), days, self.daily_miss, self.drift))

    def needed_for(self, days: int) -> int:
        """Units that get us through this many days in about 95% of cases."""
        return math.ceil(self.demand[:days].sum() + SERVICE_Z * self.spread(days))

    def demand_at(self, a: Assessment, price_cents: int) -> np.ndarray:
        """Expected sales at another price. Closing the gap to the cheapest competitor wins shoppers back."""
        if not a.competitors:
            return self.demand
        cheapest = min(a.competitors.values())
        gap_now, gap_then = (max(price / cheapest - 1, 0) for price in (a.price_cents, price_cents))
        return self.demand * np.exp(self.sensitivity * (gap_now - gap_then))


def _describe(product: sqlite3.Row, today: date, outlook: Outlook, rivals_today: np.ndarray) -> Assessment:
    """Where the product stands if nothing is done."""
    lead, stock = product["lead_days"], product["stock"]
    two_weeks = outlook.demand[:COVER_DAYS].sum()
    likely = 1.28 * outlook.spread(COVER_DAYS)  # holds the truth in about 80% of cases
    until_delivery = round(outlook.demand[: lead + 1].sum())
    reorder_point = outlook.needed_for(lead + 1)
    _, closing = run_down(outlook.demand, stock, outlook.arrivals)
    empty = np.flatnonzero(closing <= 0)
    return Assessment(
        product_id=product["id"],
        sku=product["sku"],
        name=product["name"],
        supplier_id=product["supplier_id"],
        supplier=product["supplier"],
        lead_days=lead,
        pack_size=product["pack_size"],
        cost_cents=product["cost_cents"],
        price_cents=product["price_cents"],
        stock=stock,
        on_order=sum(outlook.arrivals.values()),
        next_delivery=_day(today, min(outlook.arrivals)) if outlook.arrivals else None,
        next_14_days=round(two_weeks),
        next_14_days_low=round(max(two_weeks - likely, 0)),
        next_14_days_high=round(two_weeks + likely),
        runs_out_on=_day(today, int(empty[0])) if len(empty) else None,
        until_delivery=until_delivery,
        safety_stock=reorder_point - until_delivery,
        reorder_point=reorder_point,
        stock_target=outlook.needed_for(lead + COVER_DAYS),
        competitors={name: int(p) for name, p in zip(COMPETITORS, rivals_today, strict=True) if np.isfinite(p)},
        daily={
            "demand": _rounded(outlook.demand[: lead + COVER_DAYS], 1),
            "stock": _rounded(closing[: lead + COVER_DAYS]),
            "daily_miss": round(float(outlook.daily_miss), 2),
        },
    )


def order_for(a: Assessment, outlook: "Outlook", today: date, quantity: int) -> tuple[Order, list[int]]:
    """What ordering this many today would cost and bring, and the stock level it leads to."""
    with_order = {**outlook.arrivals, a.lead_days: outlook.arrivals.get(a.lead_days, 0) + quantity}
    tomorrow = {**outlook.arrivals, a.lead_days + 1: outlook.arrivals.get(a.lead_days + 1, 0) + quantity}
    demand = outlook.demand[: a.lead_days + COVER_DAYS]
    sold_without, _ = run_down(demand, a.stock, outlook.arrivals)
    sold_with, closing = run_down(demand, a.stock, with_order)
    sold_tomorrow, _ = run_down(demand, a.stock, tomorrow)
    order = Order(
        quantity=quantity,
        packs=quantity // a.pack_size,
        total_cents=quantity * a.cost_cents,
        arrives=_day(today, a.lead_days),
        worth_cents=round((sold_with.sum() - sold_without.sum()) * (a.price_cents - a.cost_cents)),
        days_empty=int((closing[: a.lead_days] <= 0).sum()),
        left_at_delivery=round(closing[a.lead_days - 1]),
        waiting_cents=round((sold_with.sum() - sold_tomorrow.sum()) * (a.price_cents - a.cost_cents)),
    )
    return order, _rounded(closing)


def _work_out_order(a: Assessment, today: date, outlook: "Outlook", snoozed: set) -> None:
    """Option 1: order enough to last until two weeks after the delivery, in full packs."""
    packs = math.ceil((a.stock_target - a.stock - a.on_order) / a.pack_size)
    order, a.daily["stock_with_order"] = order_for(a, outlook, today, packs * a.pack_size)
    a.order_snoozed = (a.product_id, "order") in snoozed
    if not a.order_snoozed:
        a.order = order


def _days_until_low(a: Assessment, outlook: "Outlook") -> int | None:
    left = a.stock + a.on_order - np.cumsum(outlook.demand[:COVER_DAYS])
    low = np.flatnonzero(left <= a.reorder_point)
    return 0 if a.is_low else int(low[0]) + 1 if len(low) else None


def _measure_undercut(a: Assessment, today: date, known, units, normal, undercut_days) -> Undercut:
    """Who is cheaper, since when, and how many sales that has cost."""
    competitor, price = min(a.competitors.items(), key=lambda item: item[1])
    days = 0
    while days < len(undercut_days) and undercut_days[-1 - days]:
        days += 1
    since = slice(len(undercut_days) - days, None)
    a.daily["normal_sales"] = _rounded(normal[since], 1)
    return Undercut(
        competitor=competitor,
        price_cents=price,
        gap=round(a.price_cents / price - 1, 3),
        since=_day(today, -days),
        days=int(known[since].sum()),
        sold=int(units[since][known[since]].sum()),
        expected=round(normal[since][known[since]].sum()),
        floor_cents=lowest_allowed_price(a.cost_cents),
    )


def _work_out_price_match(a: Assessment, outlook: Outlook, snoozed: set) -> None:
    """Option 2: match the cheapest competitor, if that earns more than holding and keeps the minimum margin."""
    cut = a.undercut
    new_price = max(cut.price_cents, cut.floor_cents)
    gap_now, gap_then = (price / cut.price_cents - 1 for price in (a.price_cents, new_price))
    if gap_then > UNDERCUT_GAP or new_price >= a.price_cents:
        cut.why_not_match = "margin"
        return

    a.price_match = price_for(a, outlook, new_price)
    if a.price_match.gain_cents <= 0:
        cut.why_not_match = "profit"
    elif (a.product_id, "price") in snoozed:
        cut.why_not_match = "snoozed"
        a.price_match = None


def price_for(a: Assessment, outlook: "Outlook", price_cents: int) -> PriceMatch:
    """What two weeks at this price would earn, next to keeping today's price."""
    held, _ = run_down(outlook.demand[:COVER_DAYS], a.stock, outlook.arrivals)  # neither can sell more than there is
    matched, _ = run_down(outlook.demand_at(a, price_cents)[:COVER_DAYS], a.stock, outlook.arrivals)
    return PriceMatch(
        price_cents=price_cents,
        competitor=min(a.competitors, key=a.competitors.get),
        profit_if_matched_cents=round(matched.sum() * (price_cents - a.cost_cents)),
        profit_if_held_cents=round(held.sum() * (a.price_cents - a.cost_cents)),
    )


def lowest_allowed_price(cost_cents: int) -> int:
    """The lowest price ending in .99 that still keeps the minimum margin."""
    return math.ceil((cost_cents / (1 - MIN_MARGIN) + 1) / 100) * 100 - 1


def run_down(demand: np.ndarray, stock: float, arrivals: dict[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """Play the coming days forward: what can be sold each day, and what is left on the shelf that evening."""
    sold, closing = np.empty(len(demand)), np.empty(len(demand))
    for day, wanted in enumerate(demand):
        stock += arrivals.get(day, 0)
        sold[day] = min(wanted, stock)
        stock -= sold[day]
        closing[day] = stock
    return sold, closing


def _day(today: date, offset: int) -> str:
    return (today + timedelta(days=offset)).isoformat()


def _rounded(values: np.ndarray, digits: int = 0) -> list:
    return [round(float(v), digits) if digits else round(float(v)) for v in values]


# --- Loading --------------------------------------------------------------------------------------


def _load_sales(conn, row_of, column) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    shape = (len(row_of), len(column))
    units, known, price = np.zeros(shape), np.zeros(shape, dtype=bool), np.ones(shape)
    for sale in conn.execute("SELECT * FROM sales WHERE day >= ?", (next(iter(column)),)):
        at = row_of[sale["product_id"]], column[sale["day"]]
        units[at] = sale["units"]
        known[at] = sale["closing_stock"] > 0  # if it sold out, we only know demand was at least this much
        price[at] = sale["price_cents"]
    return units, known, price


def _load_competitor_prices(conn, row_of, column) -> np.ndarray:
    """Spread each recorded price over the days until the next change."""
    prices = np.full((len(row_of), len(column), len(COMPETITORS)), np.inf)  # infinite: they do not sell it
    first_day = next(iter(column))
    for row in conn.execute("SELECT * FROM competitor_prices ORDER BY day"):
        start = column[max(row["day"], first_day)]
        prices[row_of[row["product_id"]], start:, COMPETITORS.index(row["competitor"])] = row["price_cents"]
    return prices


def _price_changes(days: list[date], ours: np.ndarray, rivals: np.ndarray) -> list[str]:
    changes = []
    for i in range(1, HISTORY_DAYS + 1):
        for who, prices in (("You", ours), *zip(COMPETITORS, rivals.T, strict=True)):
            if prices[i] != prices[i - 1] and np.isfinite(prices[i - 1]):
                before, after = prices[i - 1] / 100, prices[i] / 100
                changes.append(
                    f"{days[i]:%a} {days[i].day} {days[i]:%b}: {who} went from ${before:.2f} to ${after:.2f}"
                )
    return changes


def _open_orders(conn) -> dict[int, dict[date, int]]:
    orders: dict[int, dict[date, int]] = {}
    for row in conn.execute("SELECT product_id, quantity, arrives_day FROM purchase_orders WHERE status = 'approved'"):
        by_day = orders.setdefault(row["product_id"], {})
        arrives = date.fromisoformat(row["arrives_day"])
        by_day[arrives] = by_day.get(arrives, 0) + row["quantity"]
    return orders


def _recent_rejections(conn, today: date) -> set[tuple[int, str]]:
    """Suggestions a person turned down in the last few days. Asking again right away would be nagging."""
    since = (today - timedelta(days=SNOOZE_DAYS)).isoformat()
    return {
        (row["product_id"], kind)
        for kind, table in (("order", "purchase_orders"), ("price", "price_changes"))
        for row in conn.execute(
            f"SELECT product_id FROM {table} WHERE status = 'rejected' AND decided_day > ?", (since,)
        )
    }
