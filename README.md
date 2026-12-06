# Yubi Problem 5 — Autonomous Portfolio Management System

This project manages 50 independent, synthetic INR portfolios through 523 weekday sessions from January 2024 through December 2025. It logs why orders were proposed, filled, or blocked, then supplies the journal to a separate replay verifier.

## One-command Docker run

From a fresh checkout, run this from the repository root with Docker Engine in Linux container mode and Docker Compose v2 or later available:

```sh
docker compose run --build --rm -T simulator
```

Compose builds the image from `Dockerfile`, starts the simulator, and returns its exit code. It needs no API key or `.env` file. The build uses the official Python 3.14.0 slim Debian Bookworm image and copies the simulator and tests. There are no third-party Python packages to install. Docker may need internet access to fetch the base image on the first build. The run disables networking, generates the default two-year dataset for 50 accounts, processes the simulation, and runs independent replay verification. It prints the metrics and returns a nonzero exit status if verification finds a failure. The named volume keeps the report and SQLite journal after the container exits.

### See the simulation act on accounts

The default command prints executed buys and sells, paid withdrawals, and mandate-change cancellations as their session commits. A trade line shows units, unit price, fees, and the cash and asset holdings before and after execution. The final summary and audit files are still produced.

For one account's daily decisions and balances, run the full simulation with an account filter on the terminal output:

```sh
docker compose run --build --rm -T simulator python run.py --trace-account 43
```

Use `python run.py --trace-account 43` when running locally. For only the final report, pass `--summary-only` to `python run.py`.

To run the test suite inside the image:

```sh
docker compose run --build --rm -T simulator python -m unittest discover -s tests -v
```

To copy the saved runs out of the Docker volume into the current folder:

```sh
docker create --name yubi-export --mount type=volume,source=yubi-portfolio-runs,target=/app/runs yubi-portfolio:local
docker cp yubi-export:/app/runs ./yubi-docker-runs
docker rm yubi-export
```

### Local Python run

With CPython **3.14.0** installed, run `python run.py`. This writes the same report and SQLite journal to a fresh directory under `runs/`.

```sh
python run.py --compare
python run.py --seed 97173
python run.py --accounts 500
python -m unittest discover -s tests -v
```

See [SUBMISSION.md](SUBMISSION.md) for the challenge report and [benchmarks](benchmarks/) for recorded runs. Use the SQLite path printed in the terminal in the following commands.

```sh
python inspect_run.py PATH_TO_DB --reason MANDATE_CHANGED --limit 3
python inspect_run.py PATH_TO_DB --account 0 --limit 15
```

## Execution flow

```mermaid
flowchart LR
    M[Market feed and simulated clock] --> A[Account planning agents]
    C[Versioned mandates and cash needs] --> A
    A -->|whole-lot order intent| G[Execution service and compliance gate]
    M -->|next opening marks and depth| G
    C -->|current policy| G
    G -->|atomic fill, cancellation, and balance update| J[(SQLite journal)]
    J --> R[Independent replay and reconciliation]
    J --> I[Account timeline]
    R --> O[Report and exit status]
```

- **Market and scheduler.** The seeded market component produces a close and next-session opening event, with gaps, stale marks, halts, and shared liquidity. A fill can only occur at the next simulated session open. Mandate events take precedence over same-session fills. Priority rotates by account to avoid always assigning scarce liquidity to the lowest ID.
- **Account agents.** Each account has separate capital, allocation targets, caps, and a dated withdrawal. Its policy-driven agent wakes on every close and produces an order intent or a recorded hold. Agents share code and have no direct path to mutate holdings. The strategy scores feasible whole-lot proposals on L1 allocation drift, trading cost, and improvement to existing exceptions. This is a greedy search over a bounded candidate set.
- **Execution service.** One outstanding order per account reserves worst-case cash or available lots. A fresh policy, current opening marks, the order limit, and shared depth are checked again when filling. Any residual quantity is canceled after the opening attempt. The execution service owns writes, uses a transaction per session and a savepoint per mutation, and writes fills, depth consumption and balance effects together. Cash is integer paise and positions are integer lots. Settlement is immediate in the simulator.
- **Replay verifier.** Reconstructs expected fills and balances from seeded inputs and recorded events. It independently checks fill side, quantity, timing, price, mandate version, instrument restrictions, cash, exposures, shared depth, and ending balances. The journal SHA-256 lets reviewers compare repeated runs of the same seed and strategy. The hash is a reproducibility check.

## Safety contract

A regular fill must satisfy every encoded hard condition after fees and fill-price slippage. A remediation sale is permitted only when it removes or reduces at least one existing exception without creating or worsening another. Exposure and cash-floor exceptions use conservatively rounded integer basis points. Length and size of restrictions and withdrawal reserves use lots and paise, respectively. A mandated withdrawal is an external cash flow. The reserve is checked before trading and preserves the normal cash floor on the projected portfolio after the withdrawal.

Price changes and newly effective mandates can put existing holdings outside a limit. The report tracks these end-of-day exceptions and how long accounts remain in exception. If stale marks, thin liquidity, or inconsistent constraints prevent correction, the account can hold or cancel until a legal trade is available. A missed withdrawal is reported as a funding failure and any paid amount is recorded. The simulator has no subsequent collection workflow for an unpaid balance.

The simulator reviews all assets when marks are stale or halted, uses one order per account per session, and uses a single trusted scheduler and SQLite writer. Replay verifies a completed run and detects injected bad fills. The CLI starts a fresh simulation after process interruption. The scope is the synthetic policy and execution model. Real-world calendars, custody, delayed settlement, taxes, external broker coordination, and validation against real client mandates are outside this implementation.

## Live defense

1. Run the tests and point to the injected gate bypass. The independent verifier catches the trade.
2. Run the simulation and inspect a `MANDATE_CHANGED` cancellation. The order version in its receipt precedes the effective execution policy.
3. Open the result for the cost-aware planner and calendar baseline. Discuss suitability, withdrawal completion, drift, turnover and liquidity together.
4. Change the seed. Explain why economic outputs and the digest change while the same invariants apply.
5. At 10× accounts, inspect planner latency, writes, and liquidity contention. Cache shared data and partition account planning first. Keep shared venue capacity and per-account commits consistent if moving to concurrent writers.

## Design references

- [SEBI Portfolio Managers Master Circular, client account segregation](https://www.sebi.gov.in/legal/master-circulars/jul-2025/master-circular-for-portfolio-managers_95347.html)
- [SEBI risk profiling and suitability FAQ](https://www.sebi.gov.in/sebi_data/faqfiles/aug-2025/1755174193178.pdf#page=14)
- [Boyd et al., transaction-cost-aware portfolio optimization](https://stanford.edu/~boyd/papers/cvx_portfolio.html)
- [SQLite transaction behavior](https://www.sqlite.org/lang_transaction.html)
