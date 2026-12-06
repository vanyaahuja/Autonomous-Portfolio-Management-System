from argparse import ArgumentParser
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sqlite3
from tempfile import mkdtemp

from .fixture import Fixture
from .simulation import run, write_report


def main():
    parser = ArgumentParser(description="Run and independently verify a two-year portfolio simulation")
    parser.add_argument("--accounts", type=int, default=50)
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument("--output", type=Path, default=Path("runs"))
    parser.add_argument("--compare", action="store_true", help="also evaluate the calendar baseline")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--trace-account", type=int, metavar="ID",
                         help="show one account's daily decisions, fills, and balances")
    display.add_argument("--summary-only", action="store_true",
                         help="print just the final report and artifact path")
    args = parser.parse_args()
    if not 1 <= args.accounts <= 1000:
        parser.error("--accounts must be between 1 and 1000")
    if args.trace_account is not None and not 0 <= args.trace_account < args.accounts:
        parser.error("--trace-account must be a zero-based ID below --accounts")
    args.output.mkdir(exist_ok=True, parents=True)
    output = Path(mkdtemp(prefix="simulation-", dir=args.output))
    fixture = Fixture(args.seed, args.accounts)
    modes = ("cost-aware", "calendar") if args.compare else ("cost-aware",)
    report = {
        "seed": args.seed, "accounts": args.accounts, "sessions": len(fixture.dates),
        "from": str(fixture.dates[0]), "through": str(fixture.dates[-1]),
        "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(), "processor": platform.processor(),
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "results": [
            run(fixture, mode, output / f"{mode}.sqlite",
                emit=None if args.summary_only else print, trace_account=args.trace_account)
            for mode in modes
        ],
    }
    write_report(output / "report.json", report)
    print(json.dumps(report, indent=2))
    print(f"Artifacts: {output.resolve()}")
    return int(any(result["verification_failures"] for result in report["results"]))


if __name__ == "__main__":
    raise SystemExit(main())
