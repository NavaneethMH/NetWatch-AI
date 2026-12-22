# Phase 5 UI/UX audit

Audit of the dashboard on `main` at `d249e7d`, 21–23 December 2026. No code was changed.

<div align="justify">

## How this was checked

- **Code:** every page, shared component and stylesheet in `frontend/src`, read against `.ux-profile.md` (Linear-style dark console, WCAG 2.1 AA, one severity scale, Lucide icons).
- **Screenshots:** all nine pages at 375, 768, 1024, 1280, 1440 and 1920 px (54 screenshots), plus extra states:
  - signed out;
  - the alert details panel;
  - the History 7-day range and report;
  - every API request failing.
- **Data:** the production build, served by the real backend on a temporary database at port 8790, with synthetic alerts, devices and 26 hours of history (including a 2-hour gap). Live readings (CPU, adapters, sockets, packet capture through Npcap) came from this PC.
- **Measurements, in the browser:**
  - text contrast against the real composited background;
  - text under 12 px;
  - controls smaller than 24 px (44 px on phones);
  - page-level horizontal overflow;
  - sideways-scrolling regions;
  - heading structure.
- **Not checked:**
  - real screen readers (NVDA, Narrator);
  - Firefox and Safari;
  - Windows high-contrast mode;
  - 200 % zoom.

The screenshots stay in the local scratch folder and are not added to the repository: they show this PC's real adapter addresses, sockets and LAN devices. Before/after evidence for the repository will be taken with synthetic data only.

## Summary

The dashboard is in better shape than its rough edges suggest:

- No page scrolls sideways at any of the six widths.
- Every data page has loading, empty, no-results and error states.
- Severity is never shown by colour alone.
- Alerts open into a details panel with evidence, meaning and usual causes.

The problems fall into four groups:

1. **Defects that show wrong or missing information.** Headline numbers render at 12 px, the health bar is always empty, DNS packets are counted twice in charts, a stray "0" appears beside disconnected adapters, and a 100/100 "Healthy" score sits next to an active critical alert with nothing on the Overview to reconcile them. These come first.
2. **Accessibility.** One text colour token fails contrast in about 25 places on every page. Chart axis labels drop to 1.7:1. Sort controls are 17 px tall.
3. **Hierarchy.** The Overview shows host counters and adapter tables, but not alerts, devices or whether the collectors are working. On phones the alerts table hides status and actions off-screen.
4. **Consistency.** Eight card styles, three segmented-control styles, 34 distinct hard-coded colours in CSS and 46 in components, and 44 unused CSS classes.

## Findings

Severity: **High** means it misleads the operator, hides security information, or fails WCAG AA widely. **Medium** means a real usability or clarity cost. **Low** means polish.

### A. Wrong or misleading information

| ID | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| A1 | High | **Headline numbers render at 12 px.** `devices.css` sets `.mono { font-size: 12px }`. The file is loaded app-wide and after `index.css`, so it overrides `.noc-cell-value` (26 px), `.noc-health-num` (32 px), `.noc-summary-value` (24 px) and `.noc-total-val` (18 px). Download, upload, latency, CPU, the health score and the alert counts all look like body text. | `devices.css:192`; screenshots `overview-1280`, `alerts-1280` | Remove the font size from `.mono` (it should set only the font family); scope Devices' small mono text to its own class. |
| A2 | High | **The health bar is always empty.** Its fills use `--accent-green`, `--accent-amber` and `--accent-red`, which are not defined anywhere, so the bar is transparent at every score. | `index.css:838–852`; `overview-1280` (100/100 with an empty bar) | Use the status tokens (`--status-ok`, `--status-warning`, `--sev-high`, `--status-critical`). |
| A3 | High | **"Healthy, 100/100" beside an active critical alert.** The health score only covers host and network conditions (by design, in the backend). The Overview never shows alerts, so a possible port scan is invisible on the landing page. | `overview-1280` vs `alerts-1280` at the same time | Add an active-alerts panel to the Overview and label the score "Host and network health" so its scope is clear. |
| A4 | High | **DNS packets are counted twice.** The backend counts DNS as a subset of TCP and UDP (port 53). History's protocol-mix bars stack DNS on top of TCP+UDP, and the Report donut gives DNS its own slice. In the report screenshot the slices add up to 120.6 %. | `backend/collectors/packets.py:137–154`; `HistoryPage.tsx` protocol pie and stacked bar; `history-report` | Stack TCP, UDP, ICMP and Other only; show DNS as a separate count or line, labelled "of which DNS". |
| A5 | Medium | **"Other" can be shown at 100 %.** The donut's "Other" slice is computed as 100 minus the shares. When no packets were captured, the shares are 0, so it shows a full donut of "Other". | `HistoryPage.tsx` `protoPie` | Use `other_transport` from the data, and show "No packets captured in this range" when the total is 0. |
| A6 | Medium | **Curves invent shape.** All 10 charts use `type="monotone"` smoothing. On the Overview, one 2-second spike is drawn as a 10-second hill, and stored history gets rounded peaks and dips that were never measured. | `overview-1280`; 10 occurrences in `src` | Use straight lines between samples (`linear`) for measurements. |
| A7 | Medium | **The CPU chart's red line at 90 % matches no alert limit.** The CPU alert limits are 80 % (warning) and 95 % (critical). | `HistoryPage.tsx:382`; `backend/core/config.py:94–95` | Remove the line. If a limit line is wanted, it needs the real value and a label, which the frontend doesn't have today (no API change in this phase). |
| A8 | Medium | **A stray "0" appears beside disconnected adapters.** `speed_mbps && …` renders the number 0. | `InterfacesPage.tsx:42`; `interfaces-1280` | Compare with `> 0` before rendering. |
| A9 | Medium | **Wrong reason when there is no data.** Signed out or before the first sample, Interfaces says "No network interfaces detected. Check system network stack permissions." The same panel appears on the Overview. | `InterfacesTable.tsx`; `signedout-interfaces` | Show the loading or signed-out state; keep "none detected" for a real empty list. |
| A10 | Medium | **Signed out shows "Offline" in red.** The header badge shows Offline while the banner explains that sign-in is needed. The backend is reachable; only access is missing. | `signedout-overview` | Show "Signed out" (neutral) in the header when the stream was refused for auth. |
| A11 | Medium | **Colour suggests alarm where there is none.** Average latency is always drawn in red (`#f43f5e`), even at 1 ms. Any packet loss above 0 is red. "Offline" is shown as a red value under "Reachability". | `NetworkQualitySection.tsx` | Use neutral text for values; colour only the status label, from the same tokens as alerts. |
| A12 | Medium | **Multi-day charts show only clock times.** History ticks such as "12:30 am" carry no day on the 7-day and All ranges, so a reader can't tell which day a peak was on. | `history-7d` | Add the day to tick labels on ranges of 24 hours or more. |
| A13 | Medium | **Inconsistent and over-precise units.** Values like "0.000 Mbps" appear in many places. Protocols uses kbps, the History axis shows "24M" (meaning Mbps), coverage cards show ISO times ending in "Z", and alert times are local. | Several pages | Use one rate formatter (kbps/Mbps/Gbps with 2–3 significant digits), one local date-time format, and UTC only in technical details. |
| A14 | Low | **Uptime shows the boot time without a date.** "Booted 07:43 pm" for a host up for days. | `MetricBanner.tsx` | Add the date when the boot wasn't today. |
| A15 | Low | **Usage bars overstate zero.** RAM, disk and health bars have a minimum width of 3–5 %, so 0 % looks like a small value. The disk bar is green even when nearly full. | `MetricBanner.tsx`, `NetworkHealthModule.tsx` | Draw the true width; colour by the alert limits. |

### B. Security information, hierarchy and layout

| ID | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| B1 | High | **On a phone, alert status and actions are off-screen.** The alerts table is 850 px wide in a 317 px box. Status, "Acknowledge" and "Inspect" need sideways scrolling, and titles wrap to one word per line. Connections (902 px) and Devices (931 px) behave the same way. CLAUDE.md requires active alerts to stay visible at every width. | `alerts-375`; measured scroll widths | Below 768 px, show alerts (and devices) as a stacked list: severity, title, source, time, status, action. |
| B2 | Medium | **The Overview lacks the operator's first questions.** It shows host counters, cumulative totals and the full adapter table, but not active alerts, devices online, or whether each collector (network, latency, connections, packet capture, discovery, storage) is working. All of that is already in the live stream. | `OverviewPage.tsx` | Restructure the Overview; see "Design direction". |
| B3 | Medium | **Alerts are capped without saying so, and have no search.** The list asks for 150 alerts and the API's `total` equals the number returned, so older alerts vanish silently. There is no text search by source or title, and the default view mixes resolved alerts with active ones. | `AlertsPage.tsx` (`limit: '150'`); `backend/api/alerts.py` | Say "Showing the 150 most recent" when the cap is reached; add search over the loaded alerts; consider "Active" as the default view (needs your decision). |
| B4 | Medium | **Status colours compete with severity.** A "New" status badge is red like Critical, and the Acknowledge button is amber like Medium. | `alerts-1280` | Neutral status badges; the accent colour for actions. Reserve red, orange, amber and blue for severity. |
| B5 | Medium | **Interfaces shows every adapter twice.** A table and a stack of full-width cards with the same numbers. Down adapters show "0.000 Mbps" as if they were measured. | `interfaces-1280` | Keep one table (or one card grid) and show "—" for down adapters. |
| B6 | Low | **Device discovery's status bar reads like a configuration message.** "Set DEVICE_MAX_AUTO_SCAN_HOSTS env var to override", the scan button sits mid-bar, and Offline devices are red although being offline is a normal state. | `devices-1280` | Plain status line, an explanation of the limit with the setting in a details row, and neutral Offline. |
| B7 | Low | **The sidebar groups drift.** `justify-content: space-between` floats the Security group to mid-height. The "HOST" box shows the browser's address, not the monitored machine. | `index.css:244–252`; every screenshot | Stack the groups at the top; label the box "Dashboard address" or drop it. |

### C. Accessibility

| ID | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| C1 | High | **Muted text fails contrast across the app.** `--text-dim` (#64748b) gives 3.7–3.9:1 on panels. It's used by about 25 classes: field labels, table headers, units, nav group labels, "Updated", "HOST", subtitles and card hints. | Browser measurement on every page | Raise `--text-dim` to at least 4.5:1 on `--bg-card` (about #8291a8); keep the darker shade only for borders and decoration. |
| C2 | High | **Chart axes are nearly unreadable.** History tick labels use `#374151`, at 1.71:1. Range buttons are 3.48:1, coverage text 3.48:1. | `HistoryPage.tsx` colour constants | Axis text in the muted text token; grid lines can stay faint. |
| C3 | Medium | **Small targets.** Sortable column headers are 17 px tall on every width, and the Acknowledge button is 22 px on desktop. | Browser measurement | At least 24 px on desktop and 44 px on phones. |
| C4 | Medium | **Charts have no text alternative.** Throughput, CPU, latency and protocol charts have no summary or data table for screen readers. | Chart components | Add a short text summary per chart (range, min, max, latest), or a "Show as table" toggle on History. |
| C5 | Medium | **Badges just below AA.** The Critical severity badge and the device Offline badge are 4.19:1; Connections' CLOSE_WAIT badge is 4.05:1. | Browser measurement | Lighten the badge text colours slightly. |
| C6 | Low | **10 px chart labels.** Overview and Network chart ticks are 10 px, below the 12 px minimum in `.ux-profile.md`. | `ThroughputChart.tsx` (`fontSize={10}`) | 12 px. |
| C7 | Low | **Heading structure skips levels.** Overview goes from h1 to h3, Interfaces uses h4 for cards, and several pages have no h2 at all. | Heading scan | h1 for the page, h2 for each section. |

### D. Copy

| ID | Severity | Finding | Recommendation |
|---|---|---|---|
| D1 | Low | **Jargon and internal terms:** "SQLite WAL" badge in the header, "Network quality & real probes", "Computing initial deterministic health metrics...", "Δt: 1.02s", "NULL" in the audit table, "Telemetry engine will plot samples as valid counter deltas arrive". | Plain words: "Stored", "Connection quality", "Waiting for the first health check", "Sample interval 1.0 s", "—". |
| D2 | Low | **Case is inconsistent:** Title Case chart titles ("Network Throughput", "CPU & Memory Usage", "Packets per Second (PPS)") and uppercase labels ("LIVE (100% REACHABLE)", "INITIALIZING", "OFFLINE", "UP"/"DOWN"), against the sentence case required by `.ux-profile.md`. | Sentence case everywhere. |

### E. Frontend structure (affects consistency, not users directly)

| ID | Finding | Evidence |
|---|---|---|
| E1 | Eight card or tile styles do the same job: `noc-panel`, `noc-card`, `noc-banner-cell`, `noc-total-card`, `noc-summary-card`, `conn-kpi-card`, `protocol-card`, `analytics-chart-card` / `analytics-kpi`. | CSS |
| E2 | Three segmented-control styles: `seg`, `noc-pill`, `analytics-range` / `analytics-tab`. Two page containers: `noc-page-container`, `page-container`. | CSS, pages |
| E3 | 34 distinct hard-coded colours in CSS and 46 in components, many duplicating tokens (e.g. `#10b981` for `--status-ok`). Eleven different border radii. | grep |
| E4 | 44 of 418 CSS classes are never used. Inline styles concentrate in Protocols (27) and NetworkQualitySection (14). | grep |
| E5 | `.mono`, `.text-muted` and similar utilities are redefined in page stylesheets with different sizes, which is what caused A1. | `devices.css:192–194` |

## What already works

- **Layout:** no page-level horizontal overflow at 375, 768, 1024, 1280, 1440 or 1920 px. Measured on all 54 views.
- **Loading and errors:** every data page has loading, empty, no-results and error states. Last-good data stays visible, dimmed, with a notice. A failed load never looks like an empty list.
- **Alert details:** severity badges always pair colour with an icon and a label. The details panel shows evidence, what it means, usual causes and full details.
- **Keyboard:** skip link, visible focus ring, focus moved to the page after navigation, keyboard-operable rows and sort headers. The browser test covers the skip link and the phone menu.
- **Stale data:** stale and offline data is dimmed and labelled. Connection, protocol and storage failures are announced, not hidden.
- **Errors:** 0 script errors in the browser apart from the expected 401s while signed out.

## Design direction (proposed, needs your approval)

The visual identity stays: the dark Linear-style console, Geist and JetBrains Mono, the current colours for severity and status. This is a correction and consolidation pass, not a redesign.

1. **Fix the defects in A first.** They are small changes with large effects (A1, A2, A4 and A8 are a few lines each).
2. **Tokens.**
   - Raise `--text-dim` to pass AA.
   - Define every token that is used (`--accent-green` and the others).
   - Add spacing (4/8/12/16/24) and radius (4 and 6 px only) tokens.
   - Map every hard-coded colour in CSS and components to a token.
   - Severity colours are for severity only; status and actions get neutral and accent styles.
3. **Shared components** in `components/ui`, replacing the duplicates in E1–E2:
   - `Card` (with header and actions);
   - `Stat` (label, value, unit, freshness);
   - `SegmentedControl`;
   - `StatusBadge` (tone + label);
   - `DataTable` with a stacked phone layout;
   - one rate and time formatter module.

   Page stylesheets keep only page-specific rules.
4. **Overview, top to bottom:**
   1. A *monitoring status* row: live stream, storage, network counters, latency probe, connections, packet capture, device discovery. Each item shows OK, warming up, stale or failing, from fields already in the live stream.
   2. *Active alerts*: counts by severity and the three most severe active alerts, linking to Alerts.
   3. Live throughput, latency and packet loss as headline stats with real units.
   4. The throughput chart.
   5. Host resources (CPU, memory, disk) and *devices online*.
   6. The cumulative totals and the adapter table move to Network and Interfaces, where they already exist.
5. **Alerts:**
   - Stacked list on phones (B1).
   - Search over loaded alerts.
   - A clear cap notice.
   - Neutral status badges.
   - Sorted by severity within the active alerts.
6. **Charts:**
   - Straight lines, real gaps, correct protocol stacking.
   - Units on axes, days on long ranges, 12 px ticks.
   - A text summary per chart.
7. **Responsive and accessibility:**
   - Stacked tables under 768 px.
   - 24/44 px targets.
   - h1/h2 structure.
   - Rechecked at all six widths with screenshots.

All of this uses existing API responses and live-stream fields. No backend, API, detection or threshold changes, no new dependencies, and no invented values: where data doesn't exist (for example the CPU alert limit in the browser), the UI shows less instead of guessing.

### Decisions for you

- **Overview restructure (item 4).** It moves the totals and adapter table off the Overview, onto Network and Interfaces.
- **Alerts default view.** Changing it from "All" to "Active" (new + acknowledged) hides resolved alerts until a filter is chosen.

</div>
