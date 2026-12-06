"""Account agents operate on snapshots and propose bounded, cost-aware trades."""
from .domain import BPS, LOT, Order, allow, excesses, exposures, fee, project


def drift(cash, positions, prices, mandate):
    values, nav = exposures(cash, positions, prices)
    return sum(abs(value * BPS - target * nav)
               for value, target in zip(values, mandate.target)) // max(nav, 1)


class AccountAgent:
    def __init__(self, account, mode):
        self.account = account
        self.mode = mode

    def propose(self, cash, positions, quote, policy, due):
        if not policy.active:
            return None, "MANDATE_INACTIVE"
        before = excesses(cash, positions, quote.prices, policy, due)
        if self.mode == "calendar" and quote.day % 21 and not before and not due:
            return None, "CALENDAR_WAIT"
        old_drift = drift(cash, positions, quote.prices, policy)
        values, nav = exposures(cash, positions, quote.prices)
        best = None
        best_score = 0
        for asset, price in enumerate(quote.prices):
            if asset in quote.halted or asset in quote.stale:
                continue
            unit = price * LOT[asset]
            gap = policy.target[asset] * nav // BPS - values[asset]
            desired = max(1, abs(gap) // unit)
            quantities = {min(desired, 100), max(1, min(desired, 100) // 2), 1, 100}
            for size in sorted(quantities):
                for sign in (-1, 1):
                    lots = sign * (min(positions[asset], size) if sign < 0 else size)
                    if not lots:
                        continue
                    reason = allow(cash, positions, quote.prices, policy, due, asset, lots, price)
                    if reason not in {"APPROVED", "REMEDIATION"}:
                        continue
                    next_cash, next_positions = project(cash, positions, asset, lots, price)
                    improvement = old_drift - drift(next_cash, next_positions, quote.prices, policy)
                    if before:
                        if lots > 0:
                            continue
                        after = excesses(next_cash, next_positions, quote.prices, policy, due)
                        improvement += sum((value > after.get(rule, 0)) * 20_000
                                           for rule, value in before.items())
                        recovered_cash = max(0, due - cash) - max(0, due - next_cash)
                        improvement += recovered_cash * BPS * 20 // max(nav, 1)
                    cost = fee(unit * lots) + abs(unit * lots) * 5 // BPS
                    hurdle = 0 if self.mode == "calendar" else 12
                    score = improvement - cost * BPS // max(nav, 1) - hurdle
                    if score > best_score:
                        best_score = score
                        price_limit = price * (10150 if lots > 0 else 9850) // BPS
                        best = Order(self.account, quote.day, asset, lots, max(1, price_limit), policy.version)
        return best, ("PROPOSED" if best else "NO_FEASIBLE_IMPROVEMENT")
