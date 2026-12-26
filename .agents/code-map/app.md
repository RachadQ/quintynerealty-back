# app

## `app/audit.py`

- L8 `write_audit`

## `app/config.py`

- L12 `Settings`
- L129 `get_settings`

## `app/database.py`

Index vending_products by deletion status and name.

ensure_categories adds missing built-in receipt categories on startup.

The receipt activity index covers deleted_at, document_type and updated_at.

- L14 `DatabaseUnavailableError`
- L18 `connect_database`
- L45 `close_database`
- L53 `get_database`
- L59 `database_is_available`
- L63 `remove_login_history`
- `ensure_indexes` calls `ensure_employee_role` to seed Employee and Employee - Cleaner (EMPLOYEE_CLEANER, CLEANING_SUBMIT) via _ensure_system_role without overwriting existing roles.

## `app/main.py`

- L32 `lifespan`
- L70 `database_unavailable_handler`
- `security_headers` returns pre-handler CSRF_INVALID and rate limit errors as JSON with their original HTTP status.
- L109 `root`
- L114 `health`

## `app/models.py`

- L8 `utcnow`
- L12 `UserCreate`
- L20 `UserUpdate`
- `RoleCreate` and RoleUpdate accept only read grants defined by RolePermission.
- L33 `RoleUpdate`
- L39 `user_document`
- L56 `serialize`

## `app/security.py`

- L20 `create_access_token`
- L31 `set_auth_cookies`
- L40 `clear_auth_cookies`
- L45 `get_current_user`
- `visible_receipts` limits employees to their created_by ID. RECEIPTS_READ_ALL is derived for readers without Employee and permits financial reports.
- `user_permissions` filters role grants through ROLE_PERMISSIONS. Active EMPLOYEE with RECEIPTS_READ can also create business records. Only super admins can edit or delete saved data or manage configuration.
- `require_permission` limits employee PATCH and DELETE to owner-scoped temporary preview drafts.
- L99 `csrf_protect`
- L113 `RateLimiter`
- L131 `token_fingerprint`

main.py registers cleaning_router. models.py RolePermission includes CLEANING_SUBMIT and CLEANING_REVIEW.
main.py registers inventory_router for Airbnb supply requests.
ensure_indexes allows one active cleaning per house and team member via partial unique indexes. ensure_indexes calls ensure_room_types to index active custom names and retain legacy room type identities.
