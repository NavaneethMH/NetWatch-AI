# Phase 5 implementation report

Work on the dashboard after the [UI/UX audit](PHASE-5-UI-UX-AUDIT.md), 23 December 2026, on `main` at `d249e7d`, uncommitted. Finding IDs (A1, B3…) refer to the audit.

<div align="justify">

## Summary

The audit's display and accuracy defects are fixed, together with every contrast, text-size and target-size failure that was measured. The Overview and Alerts pages are restructured as approved.

All 54 page views (9 pages × 6 widths) were measured before and after. Each count is the number of distinct failing element types per view, added up over the 54 views:

| Measure | Before | After |
|---|---|---|
| Contrast below WCAG AA | 596 | 0 |
| Text under 12 px | 34 | 0 |
| Targets under 24 px (44 px on phones) | 80 | 0 |
| Page-level sideways scrolling | 0 | 0 |

No backend, API, detection or threshold code changed. No dependency was added. No value is invented: where data doesn't exist, the UI shows "—" or says why.

## The three conditions

1. **System health and security status are separate.**
   - The health card is now "Host and network health". Its score is unchanged, and it says that possible threats are shown elsewhere.
   - A new "Security status" card sits beside it, with active alerts by severity and the three most severe.
   - A critical possible threat appears on the Overview without touching a 100/100 score. A test covers exactly this case.
2. **Important network information stays one step away.** The cumulative totals and the adapter table left the Overview. A "Network at a glance" card shows the active adapter, devices online, open connections, packet rate, received/sent since start, and drops and errors. Each row links to its page. The full totals remain on Network, and the full adapter table on Interfaces.
3. **Alerts open on Active.**
   - Filters: Active, New, Acknowledged, Resolved and All. Counts are shown where the live summary provides them (Active, New, Acknowledged); it doesn't count resolved alerts.
   - The 150-alert limit is kept, including for the merged Active list, and a notice says when it is reached.

## Changes by finding

| Finding | What changed | Files |
|---|---|---|
| A1 Headline numbers at 12 px | Headline sizes restated in `system.css`, which loads after the `devices.css` rule that shrank them. The 12 px `.mono` default stays for tables and badges, where it is intended. | `system.css` |
| A2 Empty health bar | `--accent-green`, `--accent-amber` and `--accent-red` defined as aliases of the status tokens. This also fixes the "Healthy" and "Critical" badge text that used them. | `system.css` |
| A3 Healthy beside a critical alert | New Security status card on the Overview; health card renamed and scoped. | `components/overview/SecurityStatus.tsx`, `NetworkHealthModule.tsx`, `OverviewPage.tsx` |
| A4 DNS counted twice | Protocol bars stack TCP, UDP, ICMP and Other (total minus the three). DNS moved to the tooltip as "of which DNS". The report donut has no DNS slice; its DNS share notes "inside TCP and UDP". | `HistoryPage.tsx` |
| A5 Donut of 100 % "Other" | Donuts are hidden when the range has no packets. | `HistoryPage.tsx` |
| A6 Smoothed curves | All 10 charts draw straight lines between samples. | `HistoryPage.tsx`, `ThroughputChart.tsx` |
| A7 CPU line at 90 % | Removed. The real alert limits aren't available in the browser, so no line is drawn instead of a wrong one. | `HistoryPage.tsx` |
| A8 Stray "0" | Fixed with the adapter table rewrite. | `InterfacesTable.tsx` |
| A9 Wrong empty reason | "No adapter data yet" before the first sample; "No network adapters found" only for a real empty list. | `InterfacesTable.tsx` |
| A10 "Offline" when signed out | The header shows a neutral "Signed out" badge, and hides the storage badge, when the stream was refused for auth. | `Header.tsx`, `App.tsx` |
| A11 Alarm colours on values | Connection quality values are neutral. One labelled status badge carries the colour (Reachable, Some probes lost, Unreachable, Probe failed, Out of date, No live data). | `NetworkQualitySection.tsx` |
| A12 Multi-day ticks without a day | Ticks include the day when the range is longer than 24 hours. | `formatters.ts` (`axisTime`), `HistoryPage.tsx` |
| A13 Units | One rate formatter: kbps, Mbps or Gbps with about three significant digits ("6.4 kbps", "84.2 Mbps", "1.25 Gbps"). It's used by the banner, adapter table, live chart tooltip and Protocols. The History axis shows "Mbps" instead of "M". The stored-samples table keeps raw three-decimal values on purpose. | `formatters.ts`, components above |
| A14 Boot time without a date | "Started 22 Dec, 04:15 pm" when the boot wasn't today. | `MetricBanner.tsx` |
| A15 Bars overstating zero | Memory, disk and health bars draw their true width. | `MetricBanner.tsx`, `NetworkHealthModule.tsx` |
| B1 Phone alerts off-screen | Below 768 px the alerts table becomes a stacked card per alert. Title first, then severity, source, values, times, status and actions, all visible without sideways scrolling. | `AlertsPage.tsx`, `system.css` |
| B2 Overview hierarchy | New order: monitoring status, security status beside health, live metrics, throughput chart, then network at a glance beside connection quality. | `OverviewPage.tsx`, `components/overview/*` |
| B3 Silent cap, no search | Search over the loaded alerts (title, message, source, rule), a "Showing N alerts" line, and the limit notice. | `AlertsPage.tsx` |
| B4 Status colours compete with severity | New, Acknowledged and Resolved badges are neutral. Acknowledge uses the accent colour. Severity keeps red, orange, amber and blue. | `system.css` |
| B5 Adapters shown twice | One table with status, addresses, link speed, live rates and received/sent totals. Down adapters show "—" instead of a measured 0. | `InterfacesTable.tsx`, `InterfacesPage.tsx` |
| B7 Sidebar | Groups stack from the top; the box is labelled "Dashboard address". | `system.css`, `Sidebar.tsx` |
| C1, C2, C5 Contrast | `--text-dim` raised to `#8391a7`, which is 4.52:1 or better on every surface. Chart axes use it too. The Critical badge, the CLOSE_WAIT badge and the ICMP colour were lightened. | `index.css`, `system.css`, `HistoryPage.tsx`, `ProtocolsPage.tsx`, `protocols.css` |
| C3 Targets | Sort headers at least 24 px (44 px on phones), Acknowledge 28 px (44 on phones), links 24/44 px, and the skip link 44 px on phones. | `system.css` |
| C6 10 px ticks | 12 px. | `ThroughputChart.tsx` |
| C7 Headings | Panel and card titles are h2 under the page h1 on Overview, Interfaces, History and the shared chart. | several |
| D1, D2 Copy | Examples: "Saving" instead of "SQLite WAL"; "Connection quality"; "every 1.0 s" instead of "Δt: 1.02s"; "—" instead of "NULL"; sentence-case chart titles and coverage labels; "Up"/"Down"; "Live". | several |
| — | The status filter's count was part of its accessible name without a space ("Active2"). Found by the new tests; fixed. | `AlertsPage.tsx` |

## New and shared pieces

- **`utils/formatters.ts`:** adds `rateParts`, `formatRate`, `formatWhen` (local time, with the date when not today) and `axisTime`. All are covered by `formatters.test.ts`.
- **`utils/severity.ts`:** adds `bySeverity`, which sorts the most severe first, then the most recent. Used by Alerts and the Overview.
- **`components/overview/MonitoringStatus.tsx`:**
  - One labelled state each for live updates, storage, network counters, latency probe, connections, packet capture and device discovery. All come from fields the live stream already sends.
  - Shows "Unknown" for everything while live data is missing, instead of the last state.
- **`components/overview/SecurityStatus.tsx`:** active counts from the live summary, plus the three most severe active alerts. It uses the existing `/api/alerts` endpoint with its existing `status` filter.
- **`components/overview/NetworkGlance.tsx`:** the network facts with links to their pages.
- **`system.css`:** new rules only use existing tokens: the `tone-*` classes (`tone-high` and `tone-muted` added), the type scale, borders and surfaces.

## Design decisions

- **Correct, don't redesign.** Same dark console, fonts, severity colours and card surfaces. The Overview's new cards reuse the existing card style.
- **Severity owns colour.** Red, orange, amber and blue mean severity only. Status badges, actions and values are neutral, so the eye goes to severity first.
- **Fix at the token where possible.** One token change (`--text-dim`) removed most contrast failures. Defining the three missing tokens fixed both the health bar and its badges.
- **Override instead of removing `.mono { font-size: 12px }`.** 147 elements rely on it; removing it would have changed every table and badge at once.
- **"Active" from two requests.** The API filters by one status at a time, and the brief rules out API changes. Active fetches new and acknowledged alerts separately, merges them, removes duplicates and sorts by severity. It stays within 150.
- **Less instead of guessing.** The CPU limit line was removed, not redrawn, because the browser doesn't know the configured limits. Resolved alerts get no count, because the summary doesn't count them.

## Test results (23 December, this PC)

| Check | Result |
|---|---|
| Type check (`tsc -b`) | Pass |
| Lint | 0 errors; the same 2 warnings as before this phase (`AuthModal.tsx`, `useTelemetry.ts`) |
| Unit tests (Vitest) | 78 passed (was 59). New: 11 in `formatters.test.ts`, 8 in `test/phase5.test.tsx`. One existing test updated for the new "No active alerts" wording. |
| Production build | Pass |
| Browser tests (Playwright, Edge, production build, real backend on a temporary database) | 8 passed. Covers sign-in, every page at 375 and 1280 px, acknowledge, history, the silent stream, the menu and the keyboard. |
| Measured views (9 pages × 375, 768, 1024, 1280, 1440, 1920) | See the table in the summary; 0 script errors apart from expected 401s while signed out |
| Live database | Unchanged (`2c018e8b…`); every run used temporary databases |

All screenshots used a temporary database with synthetic alerts, devices and 26 hours of history. Live host readings (CPU, adapters, sockets, packet capture) came from this PC.

## Before and after screenshots

18 pairs (9 pages at 375 and 1280 px), and all 54 views of both runs, are kept in a local working folder outside the repository. They are not added to the repository: they show this PC's real adapter addresses, open sockets and LAN device names. A copy for the repository would need synthetic adapters and sockets, which the test server can't provide without backend changes.

## Performance impact

- **Initial JavaScript:** 298.5 kB (gzip 91.9 kB), up from 292.9 kB (+5.6 kB) for the three Overview panels and the formatters.
- **CSS:** 64.1 kB (gzip 11.6 kB).
- **Requests:** the Overview makes two extra alert requests every 10 seconds, and only while alerts are active. The Alerts page makes two requests per refresh in the Active view instead of one.
- **Charts:** straight lines are slightly cheaper to draw than smoothed curves.
- **Not measured:** render time and memory, beyond the unchanged browser tests.

## Remaining issues

- **On phones, other tables still scroll sideways inside their panel:** Interfaces (723 px), Connections (916 px), Devices (931 px) and the Protocols history (840 px). The page itself doesn't scroll, and each table's first column (status) is visible. Alerts was the priority, because it carries actions.
- **C4 Chart text alternatives:** not done. Charts still have no text summary or table view for screen readers.
- **B6 Device discovery status bar:** not changed apart from neutral Offline badges. Its limitation text comes from the backend and still names the environment variable.
- **E1–E4 Consolidation:** partly done. There are no shared `Card`, `Stat`, `SegmentedControl` or `DataTable` components yet; the duplicates remain. The 44 unused CSS classes were not removed, and some hard-coded colours remain in History and Protocols. I judged this refactor riskier than useful within this phase.
- **D2 Uppercase text:** some remains, for example connection states such as `ESTABLISHED`, which are the operating system's own terms, and the Protocols history status column.
- **Intermittent frontend test:** the first full test run after many source edits timed out on `app.test.tsx > keeps old readings marked as old…` (10.6 s against a 5 s limit). Three later runs took about 0.57 s each. This matches the unidentified failure after the Phase 4 merge, which was also a first run after many files changed. It is a strong lead, not a confirmed cause, and it is not fixed.
- **Not tested:** real screen readers, Firefox and Safari, Windows high-contrast mode, and 200 % zoom.
- **Unslop:** not used. The inconsistencies found were fixed directly against the audit.

</div>
