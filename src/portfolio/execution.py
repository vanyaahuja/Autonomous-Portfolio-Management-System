"""Transactional execution, account isolation, and journal persistence."""
from contextlib import contextmanager
from dataclasses import asdict
import json
import sqlite3

from .domain import BPS, LOT, Order, allow, fee, project


class Execution:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
        CREATE TABLE account(id INTEGER PRIMARY KEY, cash INTEGER NOT NULL CHECK(cash>=0),
                             positions TEXT NOT NULL);
        CREATE TABLE pending(account INTEGER PRIMARY KEY REFERENCES account(id),
                             order_id TEXT UNIQUE NOT NULL, body TEXT NOT NULL,
                             reserve_cash INTEGER NOT NULL, reserve_lots INTEGER NOT NULL);
        CREATE TABLE venue_used(day INTEGER, asset INTEGER, lots INTEGER NOT NULL,
                                PRIMARY KEY(day,asset));
        CREATE TABLE journal(seq INTEGER PRIMARY KEY, account INTEGER NOT NULL REFERENCES account(id),
                             day INTEGER NOT NULL, kind TEXT NOT NULL, event_id TEXT UNIQUE,
                             body TEXT NOT NULL);
        """)

    @contextmanager
    def atomic(self):
        nested = self.db.in_transaction
        self.db.execute("SAVEPOINT operation" if nested else "BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("RELEASE operation" if nested else "COMMIT")
        except BaseException:
            if nested:
                self.db.execute("ROLLBACK TO operation")
                self.db.execute("RELEASE operation")
            else:
                self.db.execute("ROLLBACK")
            raise

    def record(self, account, day, kind, body, event_id=None):
        self.db.execute("INSERT INTO journal(account,day,kind,event_id,body) VALUES(?,?,?,?,?)",
                        (account, day, kind, event_id, json.dumps(body, sort_keys=True)))

    def initialize(self, account, cash):
        with self.atomic():
            self.db.execute("INSERT INTO account VALUES(?,?,?)", (account, cash, "[0,0,0,0]"))
            self.record(account, -1, "OPEN", {"cash": cash})

    def state(self, account):
        cash, positions = self.db.execute("SELECT cash,positions FROM account WHERE id=?",
                                          (account,)).fetchone()
        return cash, json.loads(positions)

    def submit(self, order):
        with self.atomic():
            if self.db.execute("SELECT 1 FROM journal WHERE event_id IN (?,?)",
                               ("order:" + order.key, "finish:" + order.key)).fetchone():
                return "DUPLICATE"
            if not 0 <= order.asset < len(LOT) or not order.lots or order.limit < 1:
                return "BAD_ORDER"
            cash, positions = self.state(order.account)
            notional = abs(order.lots) * LOT[order.asset] * order.limit
            reserve_cash = notional + fee(notional) if order.lots > 0 else 0
            reserve_lots = max(0, -order.lots)
            if reserve_cash > cash or reserve_lots > positions[order.asset]:
                self.record(order.account, order.day, "REJECT", {"reason": "RESERVATION_FAILED"})
                return "RESERVATION_FAILED"
            if self.db.execute("SELECT 1 FROM pending WHERE account=?", (order.account,)).fetchone():
                return "ORDER_ALREADY_PENDING"
            body = asdict(order)
            self.db.execute("INSERT INTO pending VALUES(?,?,?,?,?)",
                            (order.account, order.key, json.dumps(body), reserve_cash, reserve_lots))
            self.record(order.account, order.day, "ORDER", body, "order:" + order.key)
            return "RESERVED"

    def execute(self, account, quote, policy, due, capacity):
        """One opening attempt. Any residual quantity is canceled immediately."""
        with self.atomic():
            row = self.db.execute("SELECT body,reserve_cash,reserve_lots FROM pending WHERE account=?",
                                  (account,)).fetchone()
            if row is None:
                return None
            order = Order(**json.loads(row[0]))
            if quote.day <= order.day:
                return None
            asset = order.asset
            buying = order.lots > 0
            used = self.db.execute("SELECT lots FROM venue_used WHERE day=? AND asset=?",
                                   (quote.day, asset)).fetchone()
            remaining = max(0, quote.depth[asset] - (used[0] if used else 0))
            size = min(abs(order.lots), max(0, capacity), remaining)
            lots = size if buying else -size
            mark = quote.prices[asset]
            price = ((mark * (BPS + 5) + BPS - 1) // BPS if buying
                     else max(1, mark * (BPS - 5) // BPS))
            cash, positions = self.state(account)
            reason = self.check(order, quote, policy, due, cash, positions, lots, price, row[1], row[2])
            filled = reason in {"APPROVED", "REMEDIATION"}
            body = {"order": asdict(order), "reason": reason, "lots": lots if filled else 0,
                    "price": price, "marks": quote.prices, "due": due,
                    "policy": policy.version, "fee": fee(lots * LOT[asset] * price) if filled else 0}
            if filled:
                self.db.execute("""INSERT INTO venue_used VALUES(?,?,?)
                                 ON CONFLICT(day,asset) DO UPDATE SET lots=lots+excluded.lots""",
                                (quote.day, asset, size))
                new_cash, new_positions = project(cash, positions, asset, lots, price)
                self.db.execute("UPDATE account SET cash=?,positions=? WHERE id=?",
                                (new_cash, json.dumps(new_positions), account))
            self.record(account, quote.day, "FILL" if filled else "CANCEL", body, "finish:" + order.key)
            self.db.execute("DELETE FROM pending WHERE account=?", (account,))
            return body

    @staticmethod
    def check(order, quote, policy, due, cash, positions, lots, price, reserved_cash, reserved_lots):
        asset = order.asset
        if quote.day != order.day + 1:
            return "EXPIRED"
        if order.version != policy.version or not policy.active:
            return "MANDATE_CHANGED"
        if quote.halted or quote.stale:
            return "PORTFOLIO_MARKS_UNAVAILABLE"
        if not lots:
            return "NO_LIQUIDITY"
        notional = abs(lots) * LOT[asset] * price
        if lots > 0 and (price > order.limit or notional + fee(notional) > reserved_cash):
            return "BUY_LIMIT_OR_RESERVE"
        if lots < 0 and (price < order.limit or -lots > reserved_lots):
            return "SELL_LIMIT_OR_RESERVE"
        return allow(cash, positions, quote.prices, policy, due, asset, lots, price)

    def withdraw(self, account, day, amount):
        event_id = f"withdrawal:{account}:{day}"
        with self.atomic():
            if self.db.execute("SELECT 1 FROM journal WHERE event_id=?", (event_id,)).fetchone():
                return None
            cash, _ = self.state(account)
            if amount <= 0 or self.db.execute("SELECT 1 FROM pending WHERE account=?", (account,)).fetchone():
                raise ValueError("Withdrawal must be positive and settled before placing a new order")
            paid = min(amount, cash)
            self.db.execute("UPDATE account SET cash=cash-? WHERE id=?", (paid, account))
            self.record(account, day, "WITHDRAWAL", {"requested": amount, "paid": paid}, event_id)
            return paid

    def audit(self):
        return self.db.execute("SELECT account,day,kind,event_id,body FROM journal ORDER BY seq")
