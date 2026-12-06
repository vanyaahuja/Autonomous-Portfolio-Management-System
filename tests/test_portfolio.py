import json
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from portfolio.domain import Mandate, Order, Quote, allow
from portfolio.execution import Execution
from portfolio.fixture import Fixture
from portfolio.replay import verify
from portfolio.simulation import run


class GateTest(unittest.TestCase):
    def setUp(self):
        self.store = Execution(":memory:")
        self.addCleanup(self.store.db.close)
        self.store.initialize(0, 100_000_000)
        self.store.initialize(1, 1_000_000)
        self.mandate = Mandate(1, (2000, 2000, 2000, 1000), (8000,) * 4, 7000, 500)
        self.quote = Quote(1, (10_000,) * 4)
        self.order = Order(0, 0, 2, 10, 10100, 1)

    def test_recheck_policy_and_release_reservation(self):
        self.assertEqual(self.store.submit(self.order), "RESERVED")
        result = self.store.execute(0, self.quote, replace(self.mandate, version=2), 0, 100)
        self.assertEqual(result["reason"], "MANDATE_CHANGED")
        self.assertEqual(self.store.state(0), (100_000_000, [0] * 4))
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM pending").fetchone()[0], 0)

    def test_partial_fill_duplicate_and_account_isolation(self):
        self.store.submit(self.order)
        self.assertEqual(self.store.submit(self.order), "DUPLICATE")
        result = self.store.execute(0, self.quote, self.mandate, 0, 3)
        self.assertEqual(result["lots"], 3)
        self.assertEqual(self.store.state(0)[1][2], 3)
        self.assertIsNone(self.store.execute(0, self.quote, self.mandate, 0, 3))
        self.assertEqual(self.store.state(1), (1_000_000, [0] * 4))

    def test_shared_depth_is_enforced_inside_the_transaction(self):
        self.store.initialize(2, 100_000_000)
        self.store.submit(self.order)
        self.store.submit(replace(self.order, account=2))
        opening = replace(self.quote, depth=(100, 100, 3, 100))
        self.assertEqual(self.store.execute(0, opening, self.mandate, 0, 100)["lots"], 3)
        self.assertEqual(self.store.execute(2, opening, self.mandate, 0, 100)["reason"], "NO_LIQUIDITY")

    def test_stale_mark_and_no_lookahead(self):
        self.store.submit(self.order)
        self.assertIsNone(self.store.execute(0, replace(self.quote, day=0), self.mandate, 0, 100))
        result = self.store.execute(0, replace(self.quote, stale=frozenset({1})), self.mandate, 0, 100)
        self.assertEqual(result["reason"], "PORTFOLIO_MARKS_UNAVAILABLE")

    def test_price_jump_is_rejected(self):
        self.store.submit(self.order)
        result = self.store.execute(0, replace(self.quote, prices=(10_500,) * 4), self.mandate, 0, 100)
        self.assertEqual(result["reason"], "BUY_LIMIT_OR_RESERVE")

    def test_two_orders_cannot_double_reserve(self):
        self.assertEqual(self.store.submit(self.order), "RESERVED")
        self.assertEqual(self.store.submit(replace(self.order, day=1)), "ORDER_ALREADY_PENDING")

    def test_reservation_and_withdrawal_guards(self):
        large = replace(self.order, account=1, lots=100)
        self.assertEqual(self.store.submit(large), "RESERVATION_FAILED")
        self.assertEqual(self.store.withdraw(1, 1, 300), 300)
        self.assertIsNone(self.store.withdraw(1, 1, 300))
        self.assertEqual(self.store.state(1)[0], 999700)

    def test_transaction_rolls_back_on_journal_failure(self):
        self.store.submit(self.order)
        original = self.store.record

        def fail(*args, **kwargs):
            raise RuntimeError("injected write failure")

        self.store.record = fail
        with self.assertRaises(RuntimeError):
            self.store.execute(0, self.quote, self.mandate, 0, 100)
        self.assertEqual(self.store.state(0), (100_000_000, [0] * 4))
        self.store.record = original
        self.assertEqual(self.store.execute(0, self.quote, self.mandate, 0, 100)["lots"], 10)

    def test_passive_breach_only_allows_a_reducing_sale(self):
        prices = (10_000,) * 4
        self.assertEqual(allow(100_000, [0, 0, 8, 0], prices, self.mandate, 0, 2, -1, 10_000),
                         "REMEDIATION")
        self.assertNotIn(allow(200_000, [0, 0, 8, 0], prices, self.mandate, 0, 2, 1, 10_000),
                         {"APPROVED", "REMEDIATION"})

    def test_basis_point_boundary(self):
        rule = replace(self.mandate, cash_min=0, caps=(8000, 8000, 2000, 8000))
        self.assertEqual(allow(500_080, [0] * 4, (10_000,) * 4, rule, 0, 2, 1, 10_000), "APPROVED")
        self.assertEqual(allow(500_079, [0] * 4, (10_000,) * 4, rule, 0, 2, 1, 10_000), "ASSET_2_CAP")


class ReplayTest(unittest.TestCase):
    def test_uncorrupted_replay_and_determinism(self):
        with TemporaryDirectory() as folder:
            fixture = Fixture(715, 4)
            first = run(fixture, "cost-aware", Path(folder) / "a.sqlite")
            second = run(fixture, "cost-aware", Path(folder) / "b.sqlite")
            self.assertEqual(first["verification_failures"], 0)
            self.assertEqual(first["journal_sha256"], second["journal_sha256"])
            self.assertGreater(first["fills"], 0)
            self.assertEqual(first["account_days"], len(fixture.dates) * 4)

    def test_independent_replay_detects_gate_bypass(self):
        fixture = Fixture(23, 1)
        store = Execution(":memory:")
        self.addCleanup(store.db.close)
        store.initialize(0, fixture.initial[0])
        # Inject a genuine unsafe code path: execution ignores a mandated version update.
        store.check = lambda *args: "APPROVED"
        order = Order(0, 89, 3, 1, 20_000, 1)
        store.submit(order)
        quote = fixture.opens[90]
        self.assertEqual(store.execute(0, quote, fixture.mandate(0, 90), 0, quote.depth[3])["lots"], 1)
        _, violations = verify(store, fixture)
        self.assertIn((0, 90, "FILL_TERMS"), violations)

    def test_replay_detects_unjournaled_balance_change(self):
        fixture = Fixture(11, 1)
        store = Execution(":memory:")
        self.addCleanup(store.db.close)
        store.initialize(0, fixture.initial[0])
        store.db.execute("UPDATE account SET cash=cash+1 WHERE id=0")
        self.assertEqual(verify(store, fixture)[1], [(0, None, "LEDGER_DIVERGENCE")])


if __name__ == "__main__":
    unittest.main()
