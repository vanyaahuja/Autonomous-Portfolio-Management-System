# Problem 5 — Autonomous Portfolio Management System

**Candidate Name:** Vanya Ahuja \
**Institution & Roll Identifier:** Vellore Institute of Technology (23BCE10137) \
**GitHub Repository Link:** https://github.com/vanyaahuja/Autonomous-Portfolio-Management-System.git \
**Target Commit Hash:** a2a2d055be1f19a004b9f3446b8a7039779d3fc3

## 1. Problem Definition

Continuously manage 50 isolated portfolios for two simulated years. Evaluate every simulated fill against the effective client mandate and retain enough evidence to reconstruct the decision. Track passive exposures and funding shortfalls alongside fill suitability.

## 2. Solution Approach with Use Case

A client’s initial mandate specifies target weights, exposure caps, a cash floor and eligible instruments. A dedicated agent evaluates every close and proposes an order only when the policy permits an improvement. For a known withdrawal, the agent starts reserving cash 21 sessions in advance. If the client reduces growth exposure overnight, an outstanding order under the old mandate is canceled and future proposals use the updated limits. The remaining clients continue to run.

## 3. User Interface Design

The offline CLI prints fill, withdrawal, drift, latency, and exception results. Reviewers can filter the persisted timeline by account or by reason, including mandate changes, to inspect the order and effective policy.

## 4. System Architecture & Technical Approach

A seeded market feed and deterministic scheduler activate per-account agents. A bounded whole-lot search scores reductions in L1 target-weight drift after modeled costs and prioritizes permitted repairs. Python’s standard library keeps deployment small. SQLite stores account balances, reservations, venue depth, and the journal. Paise and lots use integer arithmetic. Orders use close data and can execute at the next opening event. Cash settles immediately in the model.

## 5. Invariants, Concurrency & Edge Conditions

Only the execution service writes balances. Inside the session transaction it checks mandate version, mark freshness, order limits, fee-inclusive cash, lots, shared depth, and projected account constraints. A unique event ID prevents repeated economic effects. Per-operation savepoints roll back failed updates. A partial fill cancels its residual. Passive exceptions permit only sales that improve at least one violation without worsening any other under the documented policy. The replay verifier independently reconstructs fills and balances. Thirteen tests cover mandate changes, duplicate fills, quote gaps, stale marks, shared capacity, account isolation, exact cap boundaries, rollback, deterministic replay, and an injected gate bypass.

## 6. Empirical Benchmarks & Performance Metrics

Seed 20261204, 50 accounts, 523 weekday sessions, 26,150 account-days, four synthetic instruments, 8 bp fees, 5 bp slippage, Python 3.14.0 and SQLite 3.50.4 on Windows. The cost-aware strategy produced 990 fills across all 50 accounts, with zero replay verification failures and 50/50 withdrawals fully funded. The calendar baseline produced 162 fills, zero failures, and 50/50 funded. Mean L1 drift was 3,872.69 versus 7,558.60 bp. Gross traded notional was 1.01 versus 0.25 times initial capital. The default command took 21.6 seconds wall-clock from a fresh ZIP extraction, with the pinned interpreter installed. Benchmark JSON records elapsed time, planner percentiles and replay digests.

## 7. Trade-Off Analysis & Scalability Limits

Lower drift came with more orders and higher costs. Scarce shared opening liquidity produces frequent cancellations, and the longest continuous passive exception in the default run was 101 sessions. The greedy search can miss a jointly feasible basket. At 10× accounts, bounded planning work and serialized journal writes grow while simulated depth is shared. Profile those costs separately. Parallelize independent planning and retain ordered atomic fills and shared depth accounting.

## 8. AI Assistance Audit Log

OpenAI Codex assisted implementation, tests, and documentation. Its first planner version used a seven-session withdrawal window and fully funded 46 of 50 withdrawals. The run exposed competition for liquidity despite zero fill violations. The revised implementation starts cash preparation 21 sessions ahead, scores sales by cash recovered, and protects the post-withdrawal cash floor. All 50 withdrawals were funded in the repeat comparison.
