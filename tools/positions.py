"""Read-only account snapshots and local holdings. No broker data is written to SQLite."""
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
import logging
from pathlib import Path
import re
import sqlite3
from threading import Event, Thread

from market import MARKETS, exchange
from watchlist import normalize


@dataclass(frozen=True)
class Holding:
    platform: str
    symbol: str
    quantity: Decimal
    cost: Decimal | None
    salable: Decimal | None = None
    local_id: int | None = None
    price: Decimal | None = None
    value: Decimal | None = None
    today: Decimal | None = None
    pnl: Decimal | None = None

    @property
    def key(self):
        return self.local_id if self.local_id is not None else (self.platform, self.symbol)

    @property
    def currency(self):
        return exchange(self.symbol).currency

    def quoted(self, quote):
        """Manual entries use the current regular-session quote, never an API position."""
        if self.local_id is None or not quote or quote.symbol != self.symbol:
            return self
        price = Decimal(str(quote.price))
        today = (price - Decimal(str(quote.prev))) * self.quantity if quote.prev else None
        return replace(self, price=price, value=self.quantity * price, today=today,
                       pnl=(price - self.cost) * self.quantity)


def input_number(value, title):
    value = str(value).strip()
    if not re.fullmatch(r'[+-]?(?:[0-9]{1,12}(?:\.[0-9]{0,8})?|\.[0-9]{1,8})', value):
        raise ValueError(f"{title}请输入数字，最多 12 位整数、8 位小数")
    return Decimal(value)


class ManualPositions:
    def __init__(self, db):
        self.db = db

    def read(self):
        return [Holding(platform, code, Decimal(qty), Decimal(cost),
                        Decimal(salable) if salable is not None else None, key)
                for key, platform, code, qty, cost, salable in self.db.execute("""
                    SELECT id,platform,symbol,quantity,cost,salable FROM manual_positions ORDER BY id
                """)]

    def save(self, platform, market, symbol, quantity, cost, salable="", local_id=None):
        platform = platform.strip()
        if not platform or len(platform) > 32 or not platform.isprintable():
            raise ValueError("请填写平台或账户简称，限 32 字")
        code = normalize(market, symbol)
        qty = input_number(quantity, "持仓数量")
        avg = input_number(cost, "每股成本")
        available = input_number(salable, "可卖数量") if str(salable).strip() else None
        if not qty:
            raise ValueError("持仓数量不能为零，清仓请删除记录")
        if avg < 0:
            raise ValueError("每股成本不能小于零")
        if available is not None and not 0 <= available <= max(qty, 0):
            raise ValueError("可卖数量应在 0 和持仓数量之间，空仓请留空或填 0")
        values = (platform, market, code, format(qty, "f"), format(avg, "f"),
                  format(available, "f") if available is not None else None)
        try:
            with self.db:
                if local_id is None:
                    return self.db.execute("""
                        INSERT INTO manual_positions(platform,market,symbol,quantity,cost,salable)
                        VALUES(?,?,?,?,?,?)
                    """, values).lastrowid
                result = self.db.execute("""
                    UPDATE manual_positions SET platform=?,market=?,symbol=?,quantity=?,cost=?,salable=?
                    WHERE id=?
                """, (*values, local_id))
                if not result.rowcount:
                    raise ValueError("记录已被移除，请重新添加")
                return local_id
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"该平台已有 {code}，请编辑原记录或使用不同账户简称") from exc

    def delete(self, local_id):
        with self.db:
            self.db.execute("DELETE FROM manual_positions WHERE id=?", (local_id,))


def decimal_field(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def from_tiger(row, platform):
    qty = decimal_field(getattr(row, "position_qty", None))
    if qty is None:
        qty = decimal_field(row.quantity)
        if qty is None:
            raise ValueError("missing quantity")
        qty = qty.scaleb(-int(row.position_scale or 0))
    if not qty:
        return None
    code = str(row.contract.symbol or "")
    currency = row.contract.currency
    currency = getattr(currency, "value", currency)
    # Only the three market/currency pairs the price feed understands.
    market = next((m for m, info in MARKETS.items() if info.currency == currency), None)
    if not market or (not code.isdigit() and market != "US"):
        raise ValueError("unsupported instrument")
    symbol = normalize(market, code)
    return Holding(platform, symbol, qty, decimal_field(row.average_cost),
                   decimal_field(getattr(row, "salable_qty", None)),
                   price=decimal_field(row.market_price), value=decimal_field(row.market_value),
                   today=decimal_field(getattr(row, "today_pnl", None)), pnl=decimal_field(row.unrealized_pnl))


class TigerPositions:
    """Only get_managed_accounts and get_positions. Keep quote configuration isolated."""
    def __init__(self):
        self.clients = {}

    @staticmethod
    def clients_for(paper):
        from tigeropen.tiger_open_config import TigerOpenClientConfig, AccountUtil
        from tigeropen.trade.trade_client import TradeClient

        logger = logging.getLogger("tiger_openapi")
        logger.disabled = True

        def config():
            cfg = TigerOpenClientConfig(props_path=str(Path(__file__).resolve().parent))
            cfg.retry_max_tries = 1
            cfg.timeout = 6
            return cfg

        profiles = TradeClient(config(), logger=logger).get_managed_accounts()
        if not profiles:
            raise ValueError("missing accounts")
        accounts = sorted({p.account for p in profiles if p.account
                           and AccountUtil.is_paper_account(p.account) == paper})
        clients = []
        for account in accounts:
            cfg = config()
            cfg.account = account
            cfg.is_paper = paper
            cfg.refresh_server_info()
            clients.append((account, TradeClient(cfg, logger=logger)))
        return clients

    def read(self, paper):
        from tigeropen.common.consts import Currency, Market, SecurityType

        if paper not in self.clients:
            self.clients[paper] = self.clients_for(paper)
        clients = self.clients[paper]
        if not clients:
            del self.clients[paper]
            return [], "未找到老虎" + ("模拟" if paper else "实盘") + "账户"
        holdings, skipped = [], 0
        for index, (account, client) in enumerate(clients, 1):
            tag = "老虎模拟" if paper else "老虎实盘"
            if len(clients) > 1:
                tag += f" {index}"
            rows = client.get_positions(account=account, sec_type=SecurityType.STK,
                                        market=Market.ALL, currency=Currency.ALL)
            if rows is None:
                raise ValueError("missing snapshot")
            for row in rows:
                try:
                    position = from_tiger(row, tag)
                except (AttributeError, ValueError, TypeError, InvalidOperation):
                    skipped += 1
                    continue
                if position:
                    holdings.append(position)
        return holdings, f"另有 {skipped} 笔不支持的持仓" if skipped else ""


class PositionSync:
    """One lazy worker. Tag responses so that switching accounts invalidates late results."""
    def __init__(self, output, demo):
        self.output = output
        self.demo = demo
        self.wake = Event()
        self.target = None
        self.thread = None
        self.closed = False
        self.reader = TigerPositions()

    def request(self, target):
        self.target = target
        self.wake.set()
        if target is not None and self.thread is None:
            self.thread = Thread(target=self.run, daemon=True, name="position_snapshots")
            self.thread.start()

    def close(self):
        self.closed = True
        self.wake.set()

    def run(self):
        while True:
            self.wake.clear()
            if self.closed:
                return
            target = self.target
            if target is None:
                self.wake.wait()
                continue
            _, paper = target
            try:
                if self.demo:
                    from demo import demo_positions
                    rows, message = demo_positions(paper), ""
                else:
                    rows, message = self.reader.read(paper)
            except Exception:
                # A broker exception may contain signed request fields. Do not forward it.
                self.reader = TigerPositions()
                rows, message = None, "同步失败，请检查网络及账户权限"
            if not self.closed and target == self.target:
                self.output.put(("positions", target, rows, message))
            self.wake.wait(30)
