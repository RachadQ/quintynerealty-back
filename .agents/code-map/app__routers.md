# app/routers

## `app/routers/auth.py`

- L20 `GoogleLoginRequest`
- L25 `google_config` `router.get('/google/config')`
- L30 `google_login` `router.post('/google')`
- L61 `bootstrap` `router.get('/bootstrap')`
- `csrf_token` includes the authenticated user ID for same-account retry checks via `router.get('/csrf')`
- L83 `heartbeat` `router.post('/heartbeat')`
- L92 `logout` `router.post('/logout')`

## `app/routers/onedrive.py`

- L23 `RedactCallbackQuery`
- L36 `admin`
- L43 `status` `router.get('/storage/onedrive/status')`
- L63 `connect` `router.get('/storage/onedrive/connect')`
- L85 `callback` `router.get('/auth/microsoft/callback')`
- L99 `finish_app_connection` `router.get('/auth/microsoft/finish')`
- L114 `finish_connection`
- L134 `sync_receipts` `router.post('/storage/onedrive/sync')`

## `app/routers/rbac.py`

- L16 `my_permissions` `router.get('/me/permissions')`
- L21 `list_users` `router.get('/configuration/users')`
- L29 `create_user` `router.post('/configuration/users', status_code=status.HTTP_201_CREATED)`
- L40 `update_user` `router.patch('/configuration/users/{user_id}')`
- L52 `delete_user` `router.delete('/configuration/users/{user_id}')`
- `list_roles` shows effective read permissions via `router.get('/configuration/roles')`
- L69 `create_role` `router.post('/configuration/roles', status_code=status.HTTP_201_CREATED)`
- L81 `update_role` `router.patch('/configuration/roles/{role_id}')`
- L93 `audit_logs` `router.get('/audit-logs')`

## `app/routers/receipts.py`

GET and POST /receipts/categories list and create categories for users with RECEIPTS_CREATE.

Direct uploads and preview confirmation require business_activity.
GET /receipts/business-activities lists available types for receipt readers. POST creates an audited type for super admins. Receipt writes and report filters validate registered IDs.

GET /receipts/activity returns saved receipt count, latest update and owner-scoped preview statuses.

Preview responses recover misread payment lines from saved OCR and identify code, price or AI matches and flag unresolved ties. Review drafts preserve use_rate.

Pending receipts remain available until confirmed or deleted. Preview responses include hst_check when the printed HST base is detected.

Itemized uploads, drafts and edits support hst_override.

- L49 `_normalize_upload_mime`
- L75 `_activity_filter`
- Employees can enter new receipts and manage their own unsaved previews. Category management and saved edits require a super admin.
- `ReceiptUpdate` accepts a business_subtotal for non-itemized amounts and derives the total with HST.
- L96 `_create_single_preview_job`
- `preview_receipt_ocr` accepts bounded application/pdf bodies with X-Upload-Filename or multipart uploads via `router.post('/preview', status_code=202)`
- L167 `preview_receipt_ocr_batch` `router.post('/preview/batch', status_code=202)` `router.post('/preview-batch', status_code=202)`
- L188 `_preview_status`
- `reextract_preview` POST /preview/{job_id}/re-extract queues an owned completed or failed preview.
- `run_receipt_preview` `router.post('/preview/{job_id}/process', status_code=204)`
- L215 `DraftItem`
- L222 `ReviewDraft`
- L229 `draft_preview` `router.patch('/preview/{job_id}/review')`
- L241 `draft_receipt` `router.patch('/{receipt_id}/review')`
- L256 `list_receipt_preview_jobs` `router.get('/preview-jobs')`
- L270 `discard_preview` `router.delete('/preview/{job_id}')` returns success for absent previews and 409 for busy ones.
- L283 `get_receipt_preview_job` `router.get('/preview/{job_id}')`
- L294 `_preview_jpeg`
- L312 `get_receipt_preview_file` `router.get('/preview/{job_id}/file')`
- L339 `_validate`
- L348 `_safe_filename`
- L353 `_business_subtotal`
- L360 `_receipt_filename`
- L373 `PreviewUpload`
- `upload_receipt` accepts a file or explicit manual_entry=true without file storage via `router.post('', status_code=201)`
- L501 `upload_receipt_from_preview` `router.post('/from-preview/{job_id}', status_code=201)`
- `receipt_activity`, `download_receipt_file` and `list_receipts` share actor-scoped receipt visibility.
- `list_receipts` `router.get('')`
- L586 `_resolve_local_file`
- L603 `download_receipt_file` `router.get('/{receipt_id}/file')`
- L654 `update_receipt` `router.patch('/{receipt_id}')`
- L704 `delete_receipt` `router.delete('/{receipt_id}')`
- `receipt_summary` requires full receipt access via `router.get('/reports/summary')`

## `app/routers/vehicles.py`

- L43 `_client`
- L54 `close_external_client`
- L61 `_street_tokens`
- L85 `_address_label`
- L94 `_matches_numbered_address`
- L100 `VehicleCreate`
- L110 `InsuranceUpdate`
- L114 `TripDetails`
- L123 `TripCreate`
- L128 `TripUpdate`
- L133 `RoutePoint`
- L138 `RouteRequest`
- L145 `fuel_summary`
- L159 `receipt_usage`
- L194 `insurance_summary`
- L211 `_read_catalog_cache`
- L223 `_parse_catalog`
- L230 `_write_catalog_cache`
- L240 `_catalog`
- L259 `vehicle_catalog` `router.get('/catalog')`
- L279 `place_suggestions` `router.get('/place-suggestions')`
- `list_vehicles` scopes employee fuel usage to their own entries via `router.get('')`
- L385 `create_vehicle` `router.post('', status_code=201)`
- Insurance, default vehicle, spreadsheet retry and removing saved shortcuts require admin update rights.
- L401 `update_vehicle_insurance` `router.patch('/{vehicle_id}/insurance')`
- L416 `set_default_vehicle` `router.patch('/{vehicle_id}/default')`
- L431 `delete_vehicle` `router.delete('/{vehicle_id}', status_code=204)`
- L449 `list_trips` `router.get('/trips')`
- L478 `update_trip` `router.put('/{vehicle_id}/trips/{trip_id}')`
- L508 `create_trip` `router.post('/{vehicle_id}/trips', status_code=201)`
- L543 `retry_trip_spreadsheet` `router.post('/{vehicle_id}/trips/{trip_id}/sync-spreadsheet')`
- L554 `remove_bookmark` `router.delete('/{vehicle_id}/trips/{trip_id}/bookmark', status_code=204)`
- L566 `_geocode`
- L585 `route_distance` `router.post('/route-distance')`

## `app/routers/vending.py`

The admin-only /vending-machines/stock-review routes list_stock_lines, lookup_stock and review_stock project eligible items, search by name on demand and record explicit decisions with revision checks.

ProductInput and the /vending-machines/products endpoints manage pricing assumptions shared across machines or assigned to one.

- L17 `MachineInput`
- L33 `list_machines` `router.get('')`
- L39 `lookup_address` `router.get('/locations')`
- L44 `location_fields`
- L64 `create_machine` `router.post('', status_code=201)`
- L74 `update_machine` `router.put('/{machine_id}')`
- L89 `delete_machine` `router.delete('/{machine_id}', status_code=204)`

- `receipts.py` accepts purchase_kind and invoice_number for direct and preview confirmation.

- Receipt uploads store CAD and original source_currency/source_total. ReceiptUpdate supports foreign conversion. receipt_summary excludes unconverted purchases.

## app/routers/cleaning.py
/cleaning/houses allows super admins to create empty houses and edit_house to update rooms with revision checks. HouseEdit.removed_photos explicitly unlinks selected reference photos. start_cleaning snapshots the checklist. active_cleanings returns scoped tickets, update_task uses server time and submit atomically closes a complete ticket. audit_logs filters progress events by timestamp access. list_cleaners returns eligible teammate names and IDs. read_ticket requires membership. visits returns the last 100 personal or shared completions, or all houses for CLEANING_REVIEW.
House.validate_links checks bedroom links. upload_photo saves OneDrive references or visit photos. room_photo checks access before download.
Room.floor is an optional floor label stored with each room and included in visit snapshots.
Room.normalize_kind accepts custom room types and preserves built-in codes for bedroom and washroom links.
ChecklistTask accepts plain text or a TaskGroup with a title and ordered items. House.general_tasks is captured once per ticket and can be used without rooms. House.shared_tasks applies to each room. Room.type_task_count marks the matching prefix validated across rooms of the same type. validate_checklists counts shared and local tasks together. checklist_snapshot preserves both for review.
upload_photo accepts optional owner-scoped reference job IDs and checks the prior photo to avoid stale replacements on retries.

## app/routers/inventory_requests.py
/airbnb/inventory-requests supports list_requests and request_item with cleaning permissions. Super admins use fulfill_request to mark supplies delivered.
room_photo checks the same permissions for originals and ?thumbnail=true. upload_photo caches the JPEG thumbnail in cleaning_photos, with lazy backfill for older records.
GET and POST /cleaning/room-types (room_types, add_room_type) list and immediately register shared custom names for super admins independently of house saves.
Super admins rename_room_type or delete_room_type via PATCH or DELETE /cleaning/room-types?current=... . include_defaults=true lists editable system labels. POST can restore a retired default without changing room links.
create_house and edit_house accept optional owner and job UUIDs for retry-safe background saves. save_token binds the operation to the authenticated admin.
