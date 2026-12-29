---
name: whaisheng-daily-review
description: Produce an A-share short-term daily review using market height, same-tier promotion rates, established-core versus new-high status, sector support, and auction/open confirmation; do not rank a stock first merely because it is the highest board.
metadata:
  short-description: whaisheng 连板梯队日复盘
---

# whaisheng 连板梯队日复盘

Use this skill for a **daily market review and next-session conditional plan** built around whaisheng's observable decision sequence. It focuses on market height, ladder promotion, core status, sector cooperation, relative strength, and auction/open confirmation. Keep it distinct from [whaisheng-ladder-backtest](../whaisheng-ladder-backtest/SKILL.md): use that skill when the user asks to reconstruct his public trades or run a historical strategy backtest.

## The decision rule

Start with **whether the market is supporting continuation**, then compare **who has earned core status inside each ladder**, then test whether **the sector and next-session auction support the thesis**. The highest board earns attention, not automatic priority. An established core and a newly topped stock are different candidates even when they have the same board count.

Do not turn this sequence into a universal fixed score or numeric buy threshold. The historical proxy in the backtest skill is an experiment, not a proven live edge. A review can end with no reliable promotion candidate when the evidence does not support one.

## Review the close in this order

### 1. Fix the session, source, and information cutoff

Name the review session, the source used for the closing limit-up pool, and the latest available update time. Check source, status, declared count, actual event rows, note, and `fetched_at` before interpreting a missing stock as a market failure. If the source changes between adjacent dates, do not compute promotion across that boundary.

When reading the local archive, follow [docs/AGENT-DATA-READING.md](../../docs/AGENT-DATA-READING.md): resolve the active archive with `database.local_db_path()` and use SQLite `mode=ro`; do not assume repo `data/` is the active user store. Never read, search, preview, or cite forum material in `output/`.

### 2. Describe index context, market height, and the ladder's recent odds

- Record whether the index is falling, stabilizing, rebounding, or extending a rebound, and state what would invalidate that read. The same candidate has different continuation tolerance in a selloff than at a credible stabilization/rebound turn.
- Record the recent 3–5 sessions' market-high board and board counts, and mark the height path as rising, contracting, flat, mixed, or unknown.
- For each ladder present or relevant to the candidates, calculate `1→2`, `2→3`, `3→4`, `4→5`, and higher transitions where available, on the same source and definition.
- Show the recent 5-, 10-, and 20-pair views when coverage permits. For each, report `promoted / eligible` and the rate. Eligible stocks are the complete same-source closing cohort at that board; promoted stocks are the same codes at `boards >= prior boards + 1` on the next successful adjacent session.
- Exclude failed, incomplete, cross-source, or manually excluded dates. Say how many adjacent day-pairs and stocks support a rate; sparse high-board samples are especially unstable.

Use the rates to calibrate the environment, not to promote a weak individual. If the market high has contracted and a ladder's rate has worsened, lower confidence in continuation. A single day's new high does not erase a recent contraction.

### 3. Establish each candidate's ladder role

Freeze the closing candidate set from one source. For promotion candidates, start with the confirmed `boards >= 2` pool. For each relevant name, identify whether it is:

- an established core repeatedly confirmed by the market;
- a newly topped stock without repeated confirmation;
- a same-tier rival or possible card-in candidate;
- a follower/sector helper; or
- a name with only a thematic association and no demonstrated ladder role.

**Give every named stock its own role entry.** Use one table row per ticker, even when several names share a board or theme. Never write a grouped row such as “二板股：恒宝、德豪、爱丽” with one role for the group. For each name, state its board count, specific role, the evidence that distinguishes it from same-tier peers, and whether it is a core, rival/card-in, follower, independent branch, or failed prior high. If the evidence is too thin to assign a stronger role, label it “角色未确立” and say what is missing; do not let a shared theme stand in for a demonstrated ladder role.

Do not infer established-core status from one strong close. Look back across preceding sessions and include counterevidence, such as weak peer feedback or failed follow-through.

### 4. Reconstruct the previous 30 trading days of first-board pools

The prior-first-board history is a required input to every daily review, not an optional check. For review session `D`, use the **30 actual exchange sessions immediately before `D`**, excluding `D` itself. For each session, collect the full closing first-board pool (`boards = 1`) from one consistent source. Use closing pools, not intraday/live pools, and never infer first-board status from labels such as “N天M板”.

- Prefer the active local archive resolved with `database.local_db_path()` and read it through SQLite `mode=ro`. Confirm `days.status`, `source`, `count`, `note`, and `fetched_at` for every date before using its events.
- If the archive does not cover all 30 sessions, use a consistent source that does cover the same dates, or state the exact dates and names that are missing. Do not silently extend the window to older dates, mix providers within one pool window, or treat a missing/failed archive day as an empty pool.
- List the **complete pool for each of the 30 dates** in a compact appendix, one dated line per session with each stock's code and name. Do not replace the lists with a top-N sample or a count-only summary. State the source, coverage (`covered / 30`), and update cutoff next to the appendix.
- Cross-reference every current `boards >= 2` candidate against these pools. Show its prior first-board appearance date(s), count of distinct appearances, intervening outcomes (next-session promotion or failure when verifiable), and whether the current run is a first attempt, repeated selection, or rebound after a break. Keep the current session's first-board pool separate from the 30-session lookback.
- Use the dated pools to identify repeated first-board names and theme recurrence only when the membership supports it. Repeated appearance is evidence of renewed attention, not proof of core status or a causal “capital flow”; compare it with board progression, failed attempts, sector breadth, and counterevidence.

If fewer than 30 complete same-source pools are available, still deliver the available dated pools and candidate cross-reference, then clearly mark the window incomplete. Do not fabricate missing members or calculate a complete-window recurrence rate from partial coverage.

### 5. Compare peers and verify sector cooperation

Compare candidates with same-board or genuinely similar competitive roles. Use only available facts: promotion/failed attempts, first seal time, opens, turnover, support after reopening, and relative strength. Missing fields remain unknown, not zero.

For each sector or theme that changes the candidate's case, record its leader, same-theme board members, first-board breadth, and notable laggards. Identify a competing direction only when its relative strength and ladder/sector evidence show actual competition for attention. A weak stock or down sector alone does not prove an opposing theme or a flow of funds.

The 30-session first-board cross-reference is required for every current `boards >= 2` candidate. When a candidate's case also depends on a broader sector rotation or rebound, use the dated pool memberships to show that specific path; do not infer a sustained theme from a single day's first-board breadth.

Separate source facts from interpretation. A possible sector or regional connection is a hypothesis; never claim to know the identity or route of actual capital from limit-up outcomes alone.

### 6. Freeze a next-session plan for each named candidate

Write the case as **strength / weakness / what would confirm it / what would invalidate it / conditional action**. The plan should answer:

- If this is the core or card-in candidate, what relative auction/open response should appear against its same-tier peers?
- Which sector leader or helpers should confirm the theme, and what would count as missing support?
- If the expected one-price leader is unavailable or fails, is there a separately justified alternative—or is the correct action to wait?
- What observable weakness means reduce attention, abandon the setup, or review an existing position?

Use auction amount, cancellations, and unmatched-order evidence only when the source and timestamp are available for comparable peers. Do not invent numeric cutoffs, infer an executable fill from a closing pool, or claim an auction signal that was not captured. Allow “wait” and “no trade.”

If the user asks for a forecast, freeze its review date, next verification session, candidates, boards, source, evidence, and event definition before the next session. Keep later outcomes in a separate verification record; do not rewrite the original forecast.

## Check the next session without hindsight

At the next auction/open, compare the observed candidates against the frozen relative expectations: peer auction strength, order changes if available, sector leader/helpers, and early support. Classify each as met, exceeded, missed, or unscorable. A missing auction snapshot is unscorable, not a weak auction.

At the close, verify the ladder event from the same-source successful pool. Promotion means `next boards >= review-day boards + 1`. If the next date is missing, incomplete, or from another source, do not count the absence as failure. Keep this event result separate from account P&L and from whether a normal buy window existed.

## Keep the daily output useful

Start with the market-height conclusion. Use one concise comparison table and conditional plans for the names the user asked about; add more market detail only when it changes their relative ranking. The table must have one row per named ticker, with no merged same-theme or same-board rows. Follow it with the complete 30-session first-board-pool appendix and the candidate-by-candidate first-board history described above; keep those lists compact by putting one full date's stock codes and names on each line.

| Candidate | Board / role | Relative peer evidence | Sector support / competition | Strength and weakness | Next-session confirmation and invalidation |
|---|---|---|---|---|---|

Then state the same-source ladder window (`k/n`, rates, and missing coverage) and the key next-session condition. If the user requested his own transactions, record his explicit self-reported buys, sells, and holds as real reported actions; separate unfilled or unresolved orders, and do not attribute other commenters' actions to him. See `whaisheng-ladder-backtest` for the detailed ledger and reproducible scoring rules.
