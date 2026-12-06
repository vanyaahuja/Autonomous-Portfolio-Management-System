"""Replay verifier. Policy and ledger checks do not call the execution gate."""
from collections import defaultdict
import hashlib
import json

from .domain import LOT


def constraints(cash, positions, prices, mandate, due):
    values = [qty * lot * mark for qty, lot, mark in zip(positions, LOT, prices)]
    nav = sum(values) + cash
    if nav <= 0:
        return {"nav": 1}
    violations = {}
    for key, numerator, cap in (
        *((f"asset{i}", value, mandate.caps[i]) for i, value in enumerate(values)),
        ("growth", values[2] + values[3], mandate.growth_cap),
    ):
        if numerator * 10_000 > nav * cap:
            violations[key] = (numerator * 10_000 - nav * cap + nav - 1) // nav
    cash_base = max(1, nav - due)
    if (cash - due) * 10_000 < cash_base * mandate.cash_min:
        violations["cash"] = mandate.cash_min - (cash - due) * 10_000 // cash_base
    if cash < due:
        violations["due"] = due - cash
    for asset in mandate.forbidden:
        if positions[asset]:
            violations[f"restriction{asset}"] = positions[asset]
    return violations


def verify(execution, fixture, *, complete=False):
    balances, pending, seen = {}, {}, set()
    liquidity = defaultdict(int)
    digest = hashlib.sha256()
    violations = []
    assessed = set()
    withdrawals = set()
    for account, day, kind, event_id, raw in execution.audit():
        digest.update((json.dumps([account, day, kind, event_id, raw]) + "\n").encode())
        body = json.loads(raw)
        if event_id:
            if event_id in seen:
                violations.append((account, day, "DUPLICATE"))
            seen.add(event_id)
        if kind == "OPEN":
            if account in balances or body["cash"] != fixture.initial[account]:
                violations.append((account, day, "OPEN"))
            balances[account] = body["cash"], [0] * len(LOT)
            continue
        cash, positions = balances[account]
        if kind == "ORDER":
            if account in pending or body["account"] != account or body["day"] != day:
                violations.append((account, day, "ORDER_SCOPE"))
            pending[account] = body
        if kind in {"CANCEL", "FILL"}:
            order = pending.pop(account, None)
            if body["order"] != order:
                violations.append((account, day, "ORDER_LINK"))
                continue
        if kind == "ASSESS":
            key = account, day
            if key in assessed or body["policy_version"] != fixture.mandate(account, day).version:
                violations.append((account, day, "ASSESSMENT"))
            assessed.add(key)
        if kind == "WITHDRAWAL":
            withdrawals.add((account, day))
            due, on_date = fixture.withdrawal(account, day)
            if not on_date or body["requested"] != due or body["paid"] != min(cash, due):
                violations.append((account, day, "WITHDRAWAL"))
            balances[account] = cash - body["paid"], positions
        if kind != "FILL":
            continue
        asset = order["asset"]
        lots, price = body["lots"], body["price"]
        quote = fixture.opens[day]
        policy = fixture.mandate(account, day)
        due, _ = fixture.withdrawal(account, day)
        liquidity[day, asset] += abs(lots)
        expected_price = ((quote.prices[asset] * 10005 + 9999) // 10000 if lots > 0
                          else max(1, quote.prices[asset] * 9995 // 10000))
        if (day != order["day"] + 1 or policy.version != order["version"]
                or body["policy"] != policy.version or not policy.active or quote.stale or quote.halted
                or tuple(body["marks"]) != quote.prices or body["due"] != due
                or not lots or lots * order["lots"] <= 0 or abs(lots) > abs(order["lots"])
                or price != expected_price or liquidity[day, asset] > quote.depth[asset]
                or (lots > 0 and (price > order["limit"] or asset in policy.forbidden))
                or (lots < 0 and price < order["limit"])):
            violations.append((account, day, "FILL_TERMS"))
        gross = lots * LOT[asset] * price
        expected_fee = (abs(gross) * 8 + 9999) // 10000
        updated = positions.copy()
        updated[asset] += lots
        after_cash = cash - gross - expected_fee
        before = constraints(cash, positions, quote.prices, policy, due)
        after = constraints(after_cash, updated, quote.prices, policy, due)
        repair = (lots < 0 and all(amount <= before.get(rule, 0) for rule, amount in after.items())
                  and any(after.get(rule, 0) < amount for rule, amount in before.items()))
        if after_cash < 0 or min(updated) < 0 or body["fee"] != expected_fee or (after and not repair):
            violations.append((account, day, "FILL_SUITABILITY"))
        balances[account] = after_cash, updated
    for account, balance in balances.items():
        if execution.state(account) != balance:
            violations.append((account, None, "LEDGER_DIVERGENCE"))
    if pending or execution.db.execute("SELECT COUNT(*) FROM pending").fetchone()[0]:
        violations.append((None, None, "OPEN_AT_END"))
    if complete:
        expected_assessments = {(account, day) for account in range(len(fixture.initial))
                                for day in range(len(fixture.dates))}
        expected_withdrawals = {(account, day) for account, day in expected_assessments
                                if fixture.withdrawal(account, day)[1]}
        if assessed != expected_assessments or withdrawals != expected_withdrawals:
            violations.append((None, None, "INCOMPLETE_HORIZON"))
        usage = {(day, asset): lots for day, asset, lots in
                 execution.db.execute("SELECT day,asset,lots FROM venue_used")}
        if usage != liquidity:
            violations.append((None, None, "VENUE_RECONCILIATION"))
    return digest.hexdigest(), violations
