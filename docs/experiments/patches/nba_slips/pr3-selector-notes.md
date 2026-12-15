# PR3a selector extraction

PR3a extracts the existing C banker, featured game/day and Bet Return selection algorithms into `slips.selection`. Call sites retain their existing interfaces and quote validation; Ladbrokes C uses its own configuration name. `slips.policies` assembles selector configuration by importing the existing module constants. Banker pool rules and product targets remain in `banker.py`, featured thresholds in `featured.py`, and the refund valuation in `nba_bonus_sgm.py`. No policy JSON is used.

The frozen legacy implementation and recorded fixtures compare selector outputs, supplemented by seeded pools and simulated multi-game quote cards, including failed quotes and no-bet days. These are not a complete historical replay or proof of live quote behaviour.

PR3b, making policy files the sole source of numerical values, is deferred for separate design and review, including schema, versioning, and a clear distinction between quote minimums and combination targets.
