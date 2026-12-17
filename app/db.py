"""SQLite storage. Money is stored as whole cents and days as ISO dates of the store's own calendar."""

import sqlite3
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import config, snapshots

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE suppliers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    lead_days INTEGER NOT NULL
);

CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    supplier_id INTEGER NOT NULL REFERENCES suppliers (id),
    cost_cents INTEGER NOT NULL,
    price_cents INTEGER NOT NULL,
    regular_price_cents INTEGER NOT NULL,  -- what the price goes back to when a price match ends
    stock INTEGER NOT NULL CHECK (stock >= 0),
    pack_size INTEGER NOT NULL
);

CREATE TABLE sales (
    product_id INTEGER NOT NULL REFERENCES products (id),
    day TEXT NOT NULL,
    units INTEGER NOT NULL,
    price_cents INTEGER NOT NULL,
    closing_stock INTEGER NOT NULL,
    PRIMARY KEY (product_id, day)
) WITHOUT ROWID;

-- One row each time a competitor's price changes; it holds until the next row.
CREATE TABLE competitor_prices (
    product_id INTEGER NOT NULL REFERENCES products (id),
    competitor TEXT NOT NULL,
    day TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    PRIMARY KEY (product_id, competitor, day)
) WITHOUT ROWID;

CREATE TABLE checks (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    products_checked INTEGER NOT NULL,
    products_flagged INTEGER NOT NULL,
    decided_by TEXT NOT NULL,          -- 'agent' or 'rules'
    model TEXT,
    conversation TEXT,                 -- JSON: everything said so far, so the owner can keep talking to the agent
    note TEXT,                         -- why the agent did not decide (everything), if it did not
    summary TEXT NOT NULL,
    accuracy TEXT NOT NULL             -- JSON: how the forecast did on the last two weeks
);

CREATE TABLE decisions (
    id INTEGER PRIMARY KEY,
    check_id INTEGER NOT NULL REFERENCES checks (id),
    product_id INTEGER NOT NULL REFERENCES products (id),
    action TEXT NOT NULL CHECK (action IN ('do_nothing', 'lower_price', 'reorder')),
    headline TEXT NOT NULL,
    explanation TEXT NOT NULL,
    caution TEXT,
    decided_by TEXT NOT NULL,
    rules_action TEXT NOT NULL,        -- what the built-in rules would have done
    flagged INTEGER NOT NULL,          -- 1 if the product needed a closer look
    facts TEXT NOT NULL                -- JSON: the numbers the decision was based on
);

-- AUTOINCREMENT: a number is never used twice, so an old browser tab cannot approve a different order.
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER REFERENCES decisions (id),
    product_id INTEGER NOT NULL REFERENCES products (id),
    supplier_id INTEGER NOT NULL REFERENCES suppliers (id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost_cents INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'received')),
    created_day TEXT NOT NULL,
    decided_day TEXT,
    arrives_day TEXT
);

CREATE TABLE price_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id INTEGER REFERENCES decisions (id),
    product_id INTEGER NOT NULL REFERENCES products (id),
    competitor TEXT NOT NULL,
    old_price_cents INTEGER NOT NULL,
    new_price_cents INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'ended')),
    created_day TEXT NOT NULL,
    decided_day TEXT,
    ended_day TEXT
);

-- What the agent did, one row per step, in order. Messages to and from the owner are steps too.
CREATE TABLE steps (
    id INTEGER PRIMARY KEY,
    check_id INTEGER NOT NULL REFERENCES checks (id),
    kind TEXT NOT NULL CHECK (kind IN ('tool', 'refused', 'agent', 'owner')),
    tool TEXT,
    product_id INTEGER REFERENCES products (id),
    title TEXT NOT NULL,               -- for people: "Tested ordering 600 x Wireless Mouse"
    detail TEXT                        -- what the tool answered
);

-- The agent's memory. It reads every note each morning.
CREATE TABLE notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('owner', 'agent')),
    product_id INTEGER REFERENCES products (id),
    text TEXT NOT NULL
);

CREATE TABLE events (
    id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    kind TEXT NOT NULL,
    product_id INTEGER REFERENCES products (id),
    text TEXT NOT NULL
);

CREATE INDEX decisions_by_check ON decisions (check_id, product_id);
CREATE INDEX events_by_day ON events (day);
CREATE INDEX steps_by_check ON steps (check_id);
"""


# Changes whenever the tables do, so a database saved by an older version of the app is recognised.
SCHEMA_VERSION = zlib.crc32(SCHEMA.encode()) & 0x7FFFFFFF


def connect(path: Path | None = None) -> sqlite3.Connection:
    address = (path or config.DB_PATH).resolve().as_uri() + ("" if path else "?mode=rw")  # rw: never create by accident
    conn = sqlite3.connect(address, uri=True, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def create(fill: Callable[[sqlite3.Connection], None]) -> None:
    """Build a new database on the side, then swap it in, so nobody ever sees a half-filled store."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    draft = config.DB_PATH.with_suffix(".new")
    draft.unlink(missing_ok=True)
    conn = connect(draft)
    try:
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.execute("BEGIN")
        fill(conn)
        conn.commit()
        snapshots.save(conn)
    finally:
        conn.close()
    draft.replace(config.DB_PATH)


def is_ready() -> bool:
    """True once there is a store, and it was made by this version of the app."""
    if not config.DB_PATH.exists():
        return False
    with reading() as conn:
        return conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


@contextmanager
def reading() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def writing() -> Iterator[sqlite3.Connection]:
    """One all-or-nothing change. Once it is committed, a copy goes to long-term storage."""
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    else:
        if conn.total_changes:
            snapshots.save(conn)
    finally:
        conn.close()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


def today(conn: sqlite3.Connection) -> date:
    """The store's calendar, which the demo can move forward faster than the real one."""
    return date.fromisoformat(get_meta(conn, "today"))


def add_note(conn: sqlite3.Connection, source: str, text: str, product_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO notes (day, source, product_id, text) VALUES (?, ?, ?, ?)",
        (today(conn).isoformat(), source, product_id, text),
    )


def spent_today(conn: sqlite3.Connection) -> int:
    """Cents committed to orders approved today."""
    row = conn.execute(
        """SELECT COALESCE(SUM(quantity * unit_cost_cents), 0) AS cents FROM purchase_orders
           WHERE status IN ('approved', 'received') AND decided_day = ?""",
        (today(conn).isoformat(),),
    ).fetchone()
    return row["cents"]


def log(conn: sqlite3.Connection, day: date, kind: str, text: str, product_id: int | None = None) -> None:
    conn.execute(
        "INSERT INTO events (day, kind, product_id, text) VALUES (?, ?, ?, ?)",
        (day.isoformat(), kind, product_id, text),
    )
