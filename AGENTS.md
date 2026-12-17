# Backend agent guidance

## Working in this repository

- Start with `.agents/project-index.md` and search the relevant folder map under `.agents/code-map/` for the symbol or route. Check current source before editing. Update affected map entries when symbols move or change.
- Read the relevant sections of `.agents/rules/project-guidelines.md` and `.agents/rules/project-structure.md`. Paths in this guide are relative to the repository root.
- Keep plans short and searches focused. Reuse existing findings and avoid unrelated scans, refactors, dependency changes and formatting churn. Delegate only when requested.
- Trace the affected workflow from the triggering action through callbacks, API contracts, persistence and error handling. Check the other repository when changing a shared field or endpoint.
- Give each module one clear responsibility. Preserve public interfaces and follow the existing directory layout. Ask before destructive database or infrastructure changes.
- Run targeted checks and `git diff --check`. Report changed files, checks, results and any limitations. Distinguish existing failures from new ones.
- Keep the agent entry files in sync when changing shared instructions. They are AGENTS.md, CLAUDE.md, GEMINI.md, antigravity.md and .github/copilot-instructions.md.
- Consult `.agents/rules/backend_architecture.md` for service boundaries and persistence.

This FastAPI application serves the Quintyne Realty inc React client. It uses MongoDB, signed cookie sessions, Microsoft OAuth, CSRF protection, RBAC, and immutable audit events.

## Commands

- Run locally: `python -m uvicorn server:app --host 127.0.0.1 --port 8002`.
- Compile check: `python -m compileall -q app`.
- Temporary tests (when present): `python -m pytest -q`. Remove all test files and test artifacts after verification as described below.
- Install dependencies: `python -m pip install -r requirements.txt`.

## API and security

- Require `get_current_user` or a specific `require_permission()` dependency on non-public routes.
- Keep CSRF protection on cookie-authenticated mutations.
- Production must fail closed when authentication or MongoDB is unavailable. The local authentication bypass is permitted only with `APP_ENV=development` and loopback-only frontend, CORS, and trusted-host settings.
- Validate MIME type and `MAX_UPLOAD_BYTES` before processing uploads.
- Never log authentication tokens, service-account JSON, full OCR documents, or customer financial data.
- Audit create, update, delete, login, logout, receipt, and RFI operations.
- Use soft deletion for business records.
- Add indexes for new query patterns and serialize UUID values through `app.models.serialize`.

## Receipt, OCR, and Drive behavior

- `POST /receipts/preview` queues OCR and stores the upload temporarily in MongoDB GridFS so previews survive a browser refresh.
- Keep receipt previews and their GridFS bytes until explicit confirmation or deletion. Clean up preview bytes after either action.
- Preview job lists, status, and files are exposed only to the user who created them.
- `POST /receipts` is the explicit confirmation step and may accept corrected OCR text from the client.
- PaddleOCR PP-OCRv5 mobile detection/recognition is the primary free local OCR implementation, with RapidOCR as its fallback. Do not reintroduce document-layout models for ordinary receipts.
- Google Drive storage uses a service account and creates `Receipts/<year>/<category>` or `RFI/<year>/<category>` below the configured root folder.
- Preserve local filesystem fallback when Drive is not configured.
- Never overwrite an existing Drive file based only on its display name.
- Keep the built-in receipt categories and support shared categories from MongoDB receipt_categories.
- Work links use `link_type`, `link_id`, and `link_label` until first-class job, quote, and estimate collections exist.
- RFIs must be excluded from every financial aggregate.
- Financial reports must distinguish income, expenses, and net profit/loss and support weekly, monthly, and yearly views.

## Configuration

Document every new setting in `.env.example`. Do not commit a real `.env`, OAuth secret, JWT secret, session secret, or Google service-account credential.

## Cleanup after verification

- After verification, remove all project-owned test files, including test scripts, automated test suites, test-only fixtures, and test helpers, regardless of their name or location. This includes `test_receipt_upload.py` and files under `tests/`.
- Remove generated test caches, reports, and empty test directories. Do not remove tests bundled inside installed dependencies or virtual environments.
- Tests may be created temporarily for verification, but must not remain in the final working tree or be committed unless the user explicitly requests retaining them.
- Remove sample or seeded receipt records and files created during testing.
- Never commit real receipt images, OCR output, test credentials, or development-only authentication data.

## Responsive UI requirements

- Every new or changed screen, component and state must work on phones, tablets and desktops. This includes navigation, dialogs, tables, charts, maps, uploads, loading indicators and errors.
- Use responsive CSS in the frontend's `src/index.css`. Reuse the existing `@media (max-width: 700px)` rules for phone layouts. Add scoped media queries where content needs another breakpoint. Use CSS for layout instead of JavaScript screen-width checks.
- Let columns stack, controls wrap and images shrink to fit. Wrap long filenames and messages. Keep page content free of horizontal scrolling. Contain any necessary wide-table scrolling within the table region.
- Keep touch targets at least 44 by 44 CSS pixels and mobile input text at least 16px. Preserve safe-area padding, keyboard access, sticky actions and access to all desktop functions without hover.
- Check changed views at 360 by 800, 390 by 844, tablet and desktop widths. Resize across the affected breakpoints and check for clipping, overlapping controls and hidden actions. Report which sizes you verified and any untested layouts.
- For API changes that affect displayed data, check the corresponding frontend views with long values, missing fields and error responses. Keep presentation rules in the frontend.
