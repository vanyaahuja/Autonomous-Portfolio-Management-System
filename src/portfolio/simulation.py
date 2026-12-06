"""Deterministic scheduler and competition metrics."""
from collections import Counter
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from .agents import AccountAgent, drift
from .domain import ASSETS, LOT, excesses, exposures
from .execution import Execution
from .fixture import Fixture
from .replay import verify
from .trace import money, trade_line


def percentile(samples, fraction):
    return sorted(samples)[min(len(samples) - 1, int(len(samples) * fraction))]


def run(fixture, mode, database, *, emit=None, trace_account=None):
    started = perf_counter()
    execution = Execution(database)
    count = len(fixture.initial)
    agents = [AccountAgent(account, mode) for account in range(count)]
    for account, cash in enumerate(fixture.initial):
        execution.initialize(account, cash)
    decisions, fills, exceptions = Counter(), Counter(), Counter()
    latency = []
    wealth = [1.0] * count
    peaks = [1.0] * count
    drawdowns = [0.0] * count
    last_navs = fixture.initial.copy()
    fees = traded = withdrawals = funded = drift_total = 0
    exception_days = [0] * count
    longest_exception = 0
    for day, (opening, closing) in enumerate(zip(fixture.opens, fixture.closes)):
        events = []
        with execution.atomic():
            available = list(opening.depth)
            # Rotate first priority under scarce shared liquidity.
            for offset in range(count):
                account = (day + offset) % count
                visible = emit is not None and (trace_account is None or account == trace_account)
                focused = visible and trace_account is not None
                prefix = f"[{mode} | {fixture.dates[day]} | account {account}]" if visible else ""
                policy = fixture.mandate(account, day)
                due, on_date = fixture.withdrawal(account, day)
                pending = execution.db.execute("SELECT body FROM pending WHERE account=?", (account,)).fetchone()
                if pending is not None:
                    asset = json.loads(pending[0])["asset"]
                    before_trade = execution.state(account) if visible else None
                    outcome = execution.execute(account, opening, policy, due, available[asset])
                    if outcome and outcome["lots"]:
                        lots = abs(outcome["lots"])
                        available[asset] -= lots
                        fills[account] += 1
                        fees += outcome["fee"]
                        traded += lots * LOT[asset] * outcome["price"]
                        if lots < abs(outcome["order"]["lots"]):
                            decisions["PARTIAL_FILL"] += 1
                    if outcome:
                        decisions[outcome["reason"]] += 1
                        if visible and (focused or outcome["lots"] or outcome["reason"] == "MANDATE_CHANGED"):
                            line = trade_line(outcome, before_trade, execution.state(account))
                            events.append(f"{prefix} {line}")

                external_flow = 0
                flow_factor = 1.0
                if on_date:
                    before_cash, before_positions = execution.state(account)
                    _, pre_flow_nav = exposures(before_cash, before_positions, opening.prices)
                    external_flow = execution.withdraw(account, day, due)
                    flow_factor = pre_flow_nav / last_navs[account]
                    withdrawals += 1
                    funded += external_flow == due
                    if visible:
                        events.append(
                            f"{prefix} WITHDRAWAL paid {money(external_flow)} of {money(due)} requested. "
                            f"Cash {money(before_cash)} -> {money(before_cash - external_flow)}."
                        )

                cash, positions = execution.state(account)
                _, nav = exposures(cash, positions, closing.prices)
                if on_date:
                    wealth[account] *= flow_factor * nav / (pre_flow_nav - external_flow)
                else:
                    wealth[account] *= nav / last_navs[account]
                last_navs[account] = nav
                peaks[account] = max(peaks[account], wealth[account])
                drawdowns[account] = max(drawdowns[account], 1 - wealth[account] / peaks[account])
                drift_total += drift(cash, positions, closing.prices, policy)

                planning_due = 0 if on_date else due
                breach = excesses(cash, positions, closing.prices, policy, planning_due)
                exceptions.update(breach.keys())
                exception_days[account] = exception_days[account] + 1 if breach else 0
                longest_exception = max(longest_exception, exception_days[account])

                if day + 1 == len(fixture.dates):
                    order, reason = None, "END_OF_HORIZON"
                elif closing.stale or closing.halted:
                    order, reason = None, "PORTFOLIO_MARKS_UNAVAILABLE"
                else:
                    begin = perf_counter()
                    order, reason = agents[account].propose(cash, positions, closing, policy, planning_due)
                    latency.append((perf_counter() - begin) * 1000)
                if order:
                    reason = execution.submit(order)
                decisions[reason] += 1
                execution.record(account, day, "ASSESS", {"reason": reason, "exceptions": breach,
                                                           "policy_version": policy.version})
                if focused:
                    holdings = ", ".join(f"{name}={qty * lot}" for name, qty, lot
                                         in zip(ASSETS, positions, LOT))
                    decision = f"HOLD ({reason.lower().replace('_', ' ')})"
                    if order:
                        side = "BUY" if order.lots > 0 else "SELL"
                        decision = (f"{reason}: {side} {abs(order.lots) * LOT[order.asset]} "
                                    f"{ASSETS[order.asset]} units, limit {money(order.limit)}/unit")
                    events.append(f"{prefix} CLOSE {decision}. Cash {money(cash)}; "
                                  f"portfolio value {money(nav)}; units [{holdings}].")
        for event in events:
            emit(event)
    digest, violations = verify(execution, fixture, complete=True)
    execution.db.close()
    samples = len(fixture.dates) * count
    return {
        "strategy": mode, "runtime_seconds": round(perf_counter() - started, 3),
        "account_days": samples, "accounts_with_fills": len(fills), "fills": sum(fills.values()),
        "verification_failures": len(violations), "verification_examples": violations[:20],
        "journal_sha256": digest, "decisions": dict(decisions),
        "end_of_day_policy_exceptions_by_rule": dict(exceptions),
        "longest_exception_run_sessions": longest_exception,
        "withdrawals_fully_funded": funded, "withdrawals_due": withdrawals,
        "total_fees_paise": fees, "total_notional_traded_paise": traded,
        "gross_traded_over_initial_capital": round(traded / sum(fixture.initial), 4),
        "mean_daily_target_drift_bps_l1": round(drift_total / samples, 2),
        "median_account_twr_pct": round((median(wealth) - 1) * 100, 3),
        "median_max_drawdown_pct": round(median(drawdowns) * 100, 3),
        "planner_ms": {label: round(percentile(latency, value), 3)
                       for label, value in (("p50", .5), ("p95", .95), ("p99", .99))},
    }


def write_report(target, report):
    Path(target).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
