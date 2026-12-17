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
- L71 `ensure_indexes`

## `app/main.py`

- L32 `lifespan`
- L70 `database_unavailable_handler`
- L78 `security_headers`
- L109 `root`
- L114 `health`

## `app/models.py`

- L8 `utcnow`
- L12 `UserCreate`
- L20 `UserUpdate`
- L27 `RoleCreate`
- L33 `RoleUpdate`
- L39 `user_document`
- L56 `serialize`

## `app/security.py`

- L20 `create_access_token`
- L31 `set_auth_cookies`
- L40 `clear_auth_cookies`
- L45 `get_current_user`
- L79 `user_permissions`
- L90 `require_permission`
- L99 `csrf_protect`
- L113 `RateLimiter`
- L131 `token_fingerprint`
