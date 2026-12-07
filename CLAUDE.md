# NetWatch-AI

Real-time network monitoring and threat detection. FastAPI backend in `backend/`, React 19 + TypeScript + Vite frontend in `frontend/`.

## UI/UX skills

Taste, a11y, bans, voice, and icon library for this project live in `.ux-profile.md`.
Run `setup-ui-ux-skills` again only to change those defaults.
Before UI or microcopy work, read `.ux-profile.md`, then the matching domain skill (page-patterns, viewports, forms, surfaces, loaders, empty-states, copy, motion).
Before creating a new page, read `page-patterns` and name the pattern. Do not write page markup until the pattern is named.
Layouts must pass `viewports` at 375px and 1280px.
Before finishing UI, run `ux-audit`.

## UI constraints

- Reuse existing components, CSS tokens (`frontend/src/index.css`, `frontend/src/ui.css`) and patterns before adding new ones. Avoid new dependencies.
- Do not change backend logic, APIs, database operations or detection algorithms to suit the UI, and never substitute mock data for backend data.
- Use the one severity scale in `.ux-profile.md` (Critical / High / Medium / Low) everywhere.
- Keep security-critical information (active alerts, critical incidents, connection state) visible at every viewport width.
- Every async view needs loading, empty, no-results and error states.
- Checks before finishing frontend work: `npx tsc -b`, `npm run lint`, `npm run build` in `frontend/`.
