"""Versioned contracts and integer portfolio arithmetic."""
from dataclasses import dataclass

BPS = 10_000
ASSETS = ("CASHLIKE", "GOVT", "EQUITY", "CREDIT")
GROUPS = ("defensive", "defensive", "growth", "growth")
LOT = (10, 5, 10, 5)


@dataclass(frozen=True)
class Mandate:
    version: int
    target: tuple[int, ...]
    caps: tuple[int, ...]
    growth_cap: int
    cash_min: int
    forbidden: frozenset[int] = frozenset()
    active: bool = True


@dataclass(frozen=True)
class Order:
    account: int
    day: int
    asset: int
    lots: int
    limit: int
    version: int

    @property
    def key(self):
        return f"{self.account}:{self.day}"


@dataclass(frozen=True)
class Quote:
    day: int
    prices: tuple[int, ...]
    halted: frozenset[int] = frozenset()
    stale: frozenset[int] = frozenset()
    depth: tuple[int, ...] = (100, 100, 100, 100)


def fee(notional):
    return (abs(notional) * 8 + BPS - 1) // BPS


def project(cash, positions, asset, lots, price):
    notional = lots * LOT[asset] * price
    updated = list(positions)
    updated[asset] += lots
    return cash - notional - fee(notional), updated


def exposures(cash, positions, prices):
    values = [qty * lot * price for qty, lot, price in zip(positions, LOT, prices)]
    return values, cash + sum(values)


def excesses(cash, positions, prices, policy, due):
    values, nav = exposures(cash, positions, prices)
    if nav <= 0:
        return {"NONPOSITIVE_NAV": 1}

    def weight_excess(value, cap):
        return max(0, (value * BPS + nav - 1) // nav - cap)

    result = {f"ASSET_{i}_CAP": weight_excess(value, policy.caps[i])
              for i, value in enumerate(values)}
    result["GROWTH_CAP"] = weight_excess(sum(values[i] for i in (2, 3)), policy.growth_cap)
    result["CASH_FLOOR"] = max(0, policy.cash_min - (cash - due) * BPS // max(1, nav - due))
    result["WITHDRAWAL_RESERVE"] = max(0, due - cash)
    result.update({f"RESTRICTED_{i}": positions[i] for i in policy.forbidden})
    return {rule: amount for rule, amount in result.items() if amount > 0}


def allow(cash, positions, prices, policy, due, asset, lots, price):
    if not policy.active:
        return "MANDATE_INACTIVE"
    if lots > 0 and asset in policy.forbidden:
        return "RESTRICTED_BUY"
    after_cash, after_positions = project(cash, positions, asset, lots, price)
    if after_cash < 0:
        return "INSUFFICIENT_CASH"
    if min(after_positions) < 0:
        return "INSUFFICIENT_LOTS"
    before = excesses(cash, positions, prices, policy, due)
    after = excesses(after_cash, after_positions, prices, policy, due)
    if not after:
        return "APPROVED"
    if lots < 0 and all(amount <= before.get(rule, 0) for rule, amount in after.items()):
        if any(after.get(rule, 0) < amount for rule, amount in before.items()):
            return "REMEDIATION"
    return next(iter(sorted(after)))
