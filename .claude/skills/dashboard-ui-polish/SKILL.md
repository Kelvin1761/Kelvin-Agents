---
name: dashboard-ui-polish
description: Specialized UI/UX and visual polish guide for the Wong Choi Horse Racing & Sports Dashboard (`Horse_Racing_Dashboard/`). Use whenever redesigning, auditing, or building components for `static_template.html`, `frontend/` (React 18 + Vite), or Cloudflare Pages deployment to achieve crisp, scannable sports-telemetry aesthetics while honoring Wong Choi single-source-of-truth chip/tooltip rules.
---

# Dashboard UI Polish (Wong Choi Telemetry)

Target codebase: `Horse_Racing_Dashboard/` (`static_template.html`, `generate_static.py`, `frontend/` React 18 + Vite + Biome, `functions/` Cloudflare Pages).

Combine this skill with the `frontend-design` skill, `web-design-guidelines`, and the dataset scripts in `.agents/.shared/ui-ux-pro-max/` when making layout, palette, typography, or accessibility improvements.

## 1. Visual Identity & Anti-Cliché Rules
- **Telemetry-first, not generic SaaS**: Avoid purple/pink AI gradients, generic bento-box marketing grids, and excessive glassmorphism blur that reduces contrast on data tables.
- **High-contrast sportsbook / racing terminal feel**: Use crisp slate/obsidian surfaces (dark mode) or warm newsprint/ivory surfaces (light mode) with disciplined semantic accents:
  - Gold / Amber: Top pick / Tier A / Strong value edge
  - Emerald: Positive EV / Win / Confirmed live odds
  - Crimson / Coral: Drift warning / Risk flag / Scratching / Lay
  - Muted Slate: Secondary metadata and un-scored ("未入分") informational tags
- **Numerical discipline**: Every odds, probability (`%`), margin, ROI (`u` / `%`), barrier, and weight column MUST use `font-variant-numeric: tabular-nums;` and right-aligned numbers so columns align vertically and never jitter when odds refresh.

## 2. Information Hierarchy (< 2-Second Race-Day Scan)
1. **Primary row / card focal point**: Horse/Selection number + Name + Model Rank/Score + Live Odds + Value/Edge badge.
2. **Secondary metadata**: Barrier + Draw/Run-Style single unified chip (see rule below), Jockey/Trainer, Recent form string.
3. **Progressive disclosure**: Detailed factor breakdown, model provenance, and historical stats live in expandable drawers or structured tooltips — never dump 15 micro-badges onto a single horse row.

## 3. Wong Choi Single-Source-of-Truth & Display Rules (`AGENTS.md`)
- **One concept = one chip**: Never render duplicate chips for the same underlying concept on one horse (e.g., combine barrier + barrier×run-style into one chip with its breakdown inside the tooltip).
- **Explicit un-scored labeling**: Signals that are tracked/displayed for visibility but NOT yet fed into model scoring MUST carry a clear `"未入分"` label/tooltip. Never pretend missing signals are populated.
- **Keep Portfolio ROI clean**: `nba` (`TRACK_ONLY` $1 SGM) stays out of the Portfolio summary; NBA ROI reflects `nba_featured` (`featured_records`).

## 4. Mobile & Performance Budgets
- **Live race-day mobile ergonomics**: Minimum `44x44px` tap targets for race tabs, bet-card toggles, and filter pills; sticky race header + horizontal scrollable meeting pills without horizontal page overflow.
- **Static & React bundle hygiene**:
  - For `Horse_Racing_Dashboard/frontend/`: run `npm run lint` (Biome) and `npm run build` after UI edits.
  - For `Horse_Racing_Dashboard/static_template.html` & `generate_static.py`: keep inline CSS/JS lean, avoid blocking external fonts/assets when offline, and run `Horse_Racing_Dashboard/tests` + Node tests (`./檢查.sh`) after edits.

## 5. Gemini Web App (1M Context + Canvas) Prototyping (Zero API Credit)
- Before spending Claude/Codex edits on big layout experiments, generate a structured prompt with:
  ```bash
  python3 .agents/skills/horserace_game_developers/scripts/gemini_game_asset.py canvas-prompt --target dashboard --desc "<目標改動>"
  ```
- Paste the prompt + relevant component/CSS into `gemini.google.com` (**Gemini 4 Neon + Canvas mode**) to iterate visually in real time, then port the approved design cleanly into `Horse_Racing_Dashboard/`.

## 6. Verification Checklist
- Run `python3 .agents/skills/frontend-design/scripts/ux_audit.py Horse_Racing_Dashboard` (when applicable) and `Horse_Racing_Dashboard` Python + Node test suites.
- Visually inspect desktop (1440px) and mobile (390px) viewports in a browser (via the `browser` subagent or `webapp-testing` Playwright) before declaring UI polish done.
