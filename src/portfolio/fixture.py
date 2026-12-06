"""Offline market and client input provider. Values are simulated, not historical."""
from datetime import date, timedelta
from random import Random

from .domain import Mandate, Quote


def sessions(start=date(2024, 1, 1), stop=date(2026, 1, 1)):
    day = start
    while day < stop:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


class Fixture:
    def __init__(self, seed, count):
        self.dates = tuple(sessions())
        market = Random(seed)
        prices = [10_000, 10_000, 20_000, 10_000]
        self.opens, self.closes = [], []
        for tick in range(len(self.dates)):
            gap = -620 if tick % 127 == 37 else 0
            for i, scale in enumerate((3, 12, 55, 24)):
                move = market.randint(-scale, scale) + (gap if i >= 2 else 0)
                prices[i] = max(100, prices[i] * (10_002 + move) // 10_000)
            self.opens.append(Quote(tick, tuple(prices),
                                    frozenset({2}) if tick % 83 == 21 else frozenset(),
                                    frozenset({3}) if tick % 61 == 19 else frozenset(),
                                    tuple(market.randint(10, 65) for _ in prices)))
            for i, scale in enumerate((2, 8, 33, 15)):
                prices[i] = max(100, prices[i] * (10_002 + market.randint(-scale, scale)) // 10_000)
            self.closes.append(Quote(tick, tuple(prices), self.opens[-1].halted, self.opens[-1].stale))
        clients = Random(seed ^ 0x5EED)
        self.initial = []
        self.mandates = []
        for account in range(count):
            equity = clients.randint(800, 5900)
            credit = clients.randint(200, min(1300, 6600 - equity))
            liquid = clients.randint(800, 1600)
            cash = clients.randint(700, 1500)
            target = (liquid, 10_000 - equity - credit - liquid - cash, equity, credit)
            self.initial.append(clients.randint(180, 700) * 100_000 + account)
            self.mandates.append(Mandate(1, target, (4500, 8500, equity + 750, 2200),
                                         equity + credit + 850, cash // 2))

    def mandate(self, account, day):
        base = self.mandates[account]
        phase = day - (90 + account % 43)
        if phase < 0:
            return base
        old = base.target
        reduction = old[2] // 2
        target = (old[0], old[1] + reduction + old[3], old[2] - reduction, 0)
        return Mandate(2, target, (4500, 9300, target[2] + 450, 0),
                       target[2] + 500, base.cash_min, frozenset({3}), phase != 0)

    def withdrawal(self, account, day):
        due_day = 270 + account % 71
        amount = self.initial[account] // 9
        return (amount if due_day - 21 <= day <= due_day else 0, day == due_day)
