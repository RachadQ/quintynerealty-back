# Backend project index

- `server.py` exposes the application. `app/main.py` owns middleware, route registration and worker lifecycle.
- `app/routers/` contains FastAPI routes for authentication, permissions, receipts, OneDrive, vehicles and vending.
- `app/services/` contains OCR, item review, background jobs, storage, trip exports, currency, product lookup and PDF logic.
- `app/database.py` owns MongoDB connections and indexes. Shared models and serialization live in `app/models.py`.
- `app/security.py`, `app/audit.py` and `app/config.py` own access checks, audit events and settings. Treat `app/vendor/` as third-party code.

See [symbol maps](code-map.md), [project guidelines](rules/project-guidelines.md) and [project structure](rules/project-structure.md).
