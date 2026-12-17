"""SQLite storage for the watchlist, manual holdings and alerts."""
from contextlib import closing
import re
import sqlite3
from pathlib import Path

from market import MARKETS, STOCKS

DATABASE = Path(__file__).resolve().with_name("watchlist.sqlite3")

MANUAL_TABLE = """
    CREATE {scope} TABLE manual_positions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform TEXT NOT NULL COLLATE NOCASE,
        market TEXT NOT NULL CHECK(market IN ('US','HK','CN')),
        symbol TEXT NOT NULL COLLATE NOCASE,
        quantity TEXT NOT NULL,
        cost TEXT NOT NULL,
        salable TEXT,
        UNIQUE(platform, market, symbol)
    )
"""


def normalize(market, value):
    code = value.strip().upper()
    if market == "US" and re.fullmatch(r"[A-Z][A-Z0-9]*(?:[.-][A-Z0-9]+)?", code) and len(code) <= 15:
        return code
    if market in ("HK", "CN"):
        width = 5 if market == "HK" else 6
        if code.isascii() and code.isdigit() and len(code) <= width and int(code):
            return code.zfill(width)
    raise ValueError("请输入正确的股票代码")


def _check_watchlist(db):
    """Reject unrelated databases before changing permissions or migrating."""
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 1 <= version <= 5:
        raise ValueError("请选择本程序支持的自选数据库。")
    db.execute("SELECT id,market,symbol,name,full_name FROM watchlist LIMIT 0")
    return version


def has_login(path):
    """Inspect an existing database without creating it or running migrations."""
    from password import PasswordStore
    if not path.is_file():
        raise ValueError("找不到自选数据库，请重新选择文件。")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        return _check_watchlist(db) >= 5 and PasswordStore(db).configured()


class WatchlistDB:
    def __init__(self, path=DATABASE, *, demo=False, existing=False):
        # mode=rw prevents silently replacing a missing, previously selected file.
        target = Path(path).absolute().as_uri() + "?mode=rw" if existing else path
        self.db = sqlite3.connect(target, uri=existing, timeout=1)
        try:
            if existing:
                _check_watchlist(self.db)
            if str(path) != ":memory:":
                Path(path).chmod(0o600)
            self._initialize(demo)
        except Exception:
            self.db.close()
            raise

    def _initialize(self, demo):
        self.db.execute("PRAGMA foreign_keys=ON")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS watchlist (
                    id INTEGER PRIMARY KEY,
                    market TEXT NOT NULL CHECK (market IN ('US', 'HK', 'CN')),
                    symbol TEXT NOT NULL COLLATE NOCASE,
                    name TEXT NOT NULL,
                    full_name TEXT NOT NULL DEFAULT '',
                    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(market, symbol)
                )
            """)
            # Seed only once, even if the user later removes every entry.
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                self.db.executemany(
                    "INSERT OR IGNORE INTO watchlist(market,symbol,name,full_name) VALUES('US',?,?,?)",
                    [(code, *names) for code, names in STOCKS.items()],
                )
            if version < 2:
                self.db.execute("ALTER TABLE watchlist ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
                self.db.execute("ALTER TABLE watchlist ADD COLUMN pin_order INTEGER")
                self.db.execute("UPDATE watchlist SET sort_order=id")
            if version < 3:
                self.db.execute("""
                    CREATE TABLE alert_log (
                        id INTEGER PRIMARY KEY,
                        title TEXT NOT NULL,
                        message TEXT NOT NULL
                    )
                """)
            if version < 4:
                # Holding-only symbols can have alerts without becoming watchlist entries.
                if version == 3:
                    self.db.execute("ALTER TABLE alert_rules RENAME TO old_alert_rules")
                self.db.execute("""
                    CREATE TABLE alert_rules (
                        id INTEGER PRIMARY KEY,
                        symbol TEXT NOT NULL COLLATE NOCASE,
                        minutes INTEGER NOT NULL CHECK(minutes > 0),
                        metric TEXT NOT NULL CHECK(metric IN ('percent','price')),
                        direction INTEGER NOT NULL CHECK(direction IN (-1,0,1)),
                        threshold REAL NOT NULL CHECK(threshold > 0),
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_day TEXT NOT NULL DEFAULT '',
                        last_side INTEGER NOT NULL DEFAULT 0,
                        UNIQUE(symbol, minutes, metric, direction, threshold)
                    )
                """)
                if version == 3:
                    self.db.execute("""
                        INSERT INTO alert_rules
                        SELECT r.id,w.symbol,r.minutes,r.metric,r.direction,r.threshold,
                               r.enabled,r.last_day,r.last_side
                        FROM old_alert_rules r JOIN watchlist w ON w.id=r.stock_id
                    """)
                    self.db.execute("DROP TABLE old_alert_rules")
                self.db.execute(MANUAL_TABLE.format(scope=""))
                self.db.execute("PRAGMA user_version=4")
            if version < 5:
                # Only a freshly migrated database can enter the initial setup state.
                self.db.execute("""
                    CREATE TABLE app_login (
                        id INTEGER PRIMARY KEY CHECK(id = 1),
                        scheme TEXT,
                        salt BLOB,
                        digest BLOB,
                        CHECK ((scheme IS NULL AND salt IS NULL AND digest IS NULL) OR
                               (scheme IS NOT NULL AND typeof(salt)='blob' AND length(salt)=16
                                AND typeof(digest)='blob' AND length(digest)=32))
                    )
                """)
                self.db.execute("INSERT INTO app_login(id) VALUES (1)")
                self.db.execute("PRAGMA user_version=5")
            if demo:
                # Keep the usual demo watchlist, but never mix simulated prices with real holdings.
                self.db.execute(MANUAL_TABLE.format(scope="TEMP"))

    def stocks(self):
        rows = self.db.execute("""
            SELECT market,symbol,name,full_name FROM watchlist
            ORDER BY pin_order IS NULL, pin_order, sort_order, id
        """)
        return {normalize(m, code): (name, full) for m, code, name, full in rows}

    def pinned(self):
        return {row[0] for row in self.db.execute(
            "SELECT symbol FROM watchlist WHERE pin_order IS NOT NULL"
        )}

    def set_pinned(self, symbol, pinned):
        # Leave sort_order untouched so unpinning restores the previous position.
        with self.db:
            self.db.execute("""
                UPDATE watchlist SET pin_order = CASE WHEN ?
                    THEN (SELECT COALESCE(MIN(pin_order), 0) - 1 FROM watchlist)
                    ELSE NULL END
                WHERE symbol=?
            """, (pinned, symbol))

    def move(self, symbol, index, market=""):
        """Move within the visible group, reusing only that group's current slots."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            rows = self.db.execute("""
                SELECT id,symbol,sort_order,pin_order FROM watchlist
                WHERE ?='' OR market=?
                ORDER BY pin_order IS NULL, pin_order, sort_order, id
            """, (market, market)).fetchall()
            old = next((i for i, row in enumerate(rows) if row[1] == symbol), None)
            if old is None:
                return
            boundary = sum(row[3] is not None for row in rows)
            if old < boundary:
                index = max(0, min(index, boundary - 1))
                field, column = "pin_order", 3
            else:
                index = max(boundary, min(index, len(rows) - 1))
                field, column = "sort_order", 2
            if old == index:
                return
            start, stop = sorted((old, index))
            affected = rows[start:stop + 1]
            ids = [row[0] for row in affected]
            ids.insert(index - start, ids.pop(old - start))
            self.db.executemany(f"UPDATE watchlist SET {field}=? WHERE id=?",
                                [(row[column], key) for row, key in zip(affected, ids)])

    def add(self, market, value, name=""):
        code = normalize(market, value)
        short, full = STOCKS.get(code, (name.strip() or MARKETS[market].label, ""))
        with self.db:
            result = self.db.execute(
                """INSERT INTO watchlist(market,symbol,name,full_name,sort_order)
                   VALUES (?,?,?,?,(SELECT COALESCE(MAX(sort_order),0)+1 FROM watchlist))
                   ON CONFLICT(market,symbol) DO NOTHING""",
                (market, code, short, full),
            )
            if not result.rowcount:
                raise ValueError(f"{code} 已在自选中")
        return code

    def remove(self, market, value):
        code = normalize(market, value)
        with self.db:
            result = self.db.execute("DELETE FROM watchlist WHERE market=? AND symbol=?", (market, code))
            if result.rowcount:
                self.db.execute("DELETE FROM alert_rules WHERE symbol=?", (code,))

    def fill_names(self, market, stocks, catalog):
        """Resolve placeholders left by entries made while the catalog was loading."""
        placeholder = MARKETS[market].label
        updates = [(catalog[code], market, code, placeholder) for code, (name, _) in stocks.items()
                   if name == placeholder and catalog.get(code)]
        if updates:
            with self.db:
                self.db.executemany(
                    "UPDATE watchlist SET name=? WHERE market=? AND symbol=? AND name=?", updates
                )
        return bool(updates)

    def close(self):
        self.db.close()
