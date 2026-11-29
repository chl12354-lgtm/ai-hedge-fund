"""SQLite 저장소: 스키마 생성, 샘플 빵 데이터, 조회/저장 함수."""

import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS breads (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT    NOT NULL UNIQUE,
    price     INTEGER NOT NULL CHECK (price >= 0),
    is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS reservations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    code          TEXT    NOT NULL UNIQUE,
    customer_name TEXT    NOT NULL,
    phone         TEXT    NOT NULL,
    pickup_at     TEXT    NOT NULL,          -- 'YYYY-MM-DD HH:MM' (가게 현지 시간)
    status        TEXT    NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'ready', 'picked_up', 'cancelled')),
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS reservation_items (
    reservation_id INTEGER NOT NULL REFERENCES reservations(id) ON DELETE CASCADE,
    bread_id       INTEGER NOT NULL REFERENCES breads(id),
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (reservation_id, bread_id)
);

CREATE INDEX IF NOT EXISTS idx_reservations_pickup ON reservations(pickup_at);
CREATE INDEX IF NOT EXISTS idx_reservations_phone ON reservations(phone, created_at);
"""

SAMPLE_BREADS = [
    ("우유식빵", 4500),
    ("소금빵", 3000),
    ("크루아상", 3800),
    ("단팥빵", 2500),
    ("바게트", 4000),
    ("통밀 캄파뉴", 6500),
]


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path: str) -> None:
    with closing(connect(path)) as conn:
        conn.executescript(SCHEMA)
        if conn.execute("SELECT COUNT(*) FROM breads").fetchone()[0] == 0:
            conn.executemany("INSERT INTO breads (name, price) VALUES (?, ?)", SAMPLE_BREADS)
        conn.commit()


@contextmanager
def closing(conn: sqlite3.Connection):
    try:
        yield conn
    finally:
        conn.close()


# ---- 빵 ----------------------------------------------------------------

def list_breads(conn, active_only: bool = True):
    sql = "SELECT * FROM breads"
    if active_only:
        sql += " WHERE is_active = 1"
    return conn.execute(sql + " ORDER BY id").fetchall()


def add_bread(conn, name: str, price: int) -> None:
    conn.execute("INSERT INTO breads (name, price) VALUES (?, ?)", (name, price))
    conn.commit()


def set_bread_active(conn, bread_id: int, active: bool) -> None:
    conn.execute("UPDATE breads SET is_active = ? WHERE id = ?", (int(active), bread_id))
    conn.commit()


# ---- 예약 ----------------------------------------------------------------

def create_reservation(conn, code, name, phone, pickup_at, created_at, items) -> None:
    """items: [(bread_id, quantity), ...] — 하나의 트랜잭션으로 저장."""
    with conn:
        cur = conn.execute(
            "INSERT INTO reservations (code, customer_name, phone, pickup_at, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (code, name, phone, pickup_at, created_at),
        )
        conn.executemany(
            "INSERT INTO reservation_items (reservation_id, bread_id, quantity) VALUES (?, ?, ?)",
            [(cur.lastrowid, bread_id, qty) for bread_id, qty in items],
        )


def count_recent_by_phone(conn, phone: str, since: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM reservations WHERE phone = ? AND created_at >= ?",
        (phone, since),
    ).fetchone()[0]


def _items_for(conn, reservation_ids):
    if not reservation_ids:
        return {}
    marks = ",".join("?" * len(reservation_ids))
    rows = conn.execute(
        f"SELECT ri.reservation_id, b.id AS bread_id, b.name, b.price, ri.quantity"
        f" FROM reservation_items ri JOIN breads b ON b.id = ri.bread_id"
        f" WHERE ri.reservation_id IN ({marks}) ORDER BY b.id",
        list(reservation_ids),
    ).fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["reservation_id"], []).append(dict(r))
    return out


def get_reservation_by_code(conn, code: str):
    row = conn.execute("SELECT * FROM reservations WHERE code = ?", (code,)).fetchone()
    if row is None:
        return None
    res = dict(row)
    res["items"] = _items_for(conn, [res["id"]]).get(res["id"], [])
    return res


def list_reservations_for_date(conn, date_str: str):
    rows = conn.execute(
        "SELECT * FROM reservations WHERE substr(pickup_at, 1, 10) = ? ORDER BY pickup_at, id",
        (date_str,),
    ).fetchall()
    reservations = [dict(r) for r in rows]
    items = _items_for(conn, [r["id"] for r in reservations])
    for r in reservations:
        r["items"] = items.get(r["id"], [])
    return reservations


def update_status(conn, reservation_id: int, status: str) -> bool:
    cur = conn.execute("UPDATE reservations SET status = ? WHERE id = ?", (status, reservation_id))
    conn.commit()
    return cur.rowcount == 1
