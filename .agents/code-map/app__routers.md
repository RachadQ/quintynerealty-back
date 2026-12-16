# app/routers

## `app/routers/auth.py`

- L20 `GoogleLoginRequest`
- L25 `google_config` `router.get('/google/config')`
- L30 `google_login` `router.post('/google')`
- L61 `bootstrap` `router.get('/bootstrap')`
- L70 `csrf_token` `router.get('/csrf')`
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
- L64 `list_roles` `router.get('/configuration/roles')`
- L69 `create_role` `router.post('/configuration/roles', status_code=status.HTTP_201_CREATED)`
- L81 `update_role` `router.patch('/configuration/roles/{role_id}')`
- L93 `audit_logs` `router.get('/audit-logs')`

## `app/routers/receipts.py`

- L48 `_normalize_upload_mime`
- L74 `_activity_filter`
- L80 `ReceiptUpdate`
- L94 `_create_single_preview_job`
- L135 `preview_receipt_ocr` `router.post('/preview', status_code=202)`
- L165 `preview_receipt_ocr_batch` `router.post('/preview/batch', status_code=202)` `router.post('/preview-batch', status_code=202)`
- L186 `_preview_status`
- L208 `run_receipt_preview` `router.post('/preview/{job_id}/process', status_code=204)`
- L212 `DraftItem`
- L219 `ReviewDraft`
- L226 `draft_preview` `router.patch('/preview/{job_id}/review')`
- L238 `draft_receipt` `router.patch('/{receipt_id}/review')`
- L253 `list_receipt_preview_jobs` `router.get('/preview-jobs')`
- L267 `get_receipt_preview_job` `router.get('/preview/{job_id}')`
- L279 `get_receipt_preview_file` `router.get('/preview/{job_id}/file')`
- L297 `_validate`
- L306 `_safe_filename`
- L312 `upload_receipt` `router.post('', status_code=201)`
- L422 `upload_receipt_from_preview` `router.post('/from-preview/{job_id}', status_code=201)`
- L478 `list_receipts` `router.get('')`
- L504 `_resolve_local_file`
- L521 `download_receipt_file` `router.get('/{receipt_id}/file')`
- L572 `update_receipt` `router.patch('/{receipt_id}')`
- L614 `delete_receipt` `router.delete('/{receipt_id}')`
- L623 `receipt_summary` `router.get('/reports/summary')`

## `app/routers/vehicles.py`

- L43 `_client`
- L54 `close_external_client`
- L61 `_street_tokens`
- L85 `_address_label`
- L94 `_matches_numbered_address`
- L100 `VehicleCreate`
- L110 `InsuranceUpdate`
- L114 `TripCreate`
- L125 `RoutePoint`
- L130 `RouteRequest`
- L137 `fuel_summary`
- L151 `receipt_usage`
- L186 `insurance_summary`
- L203 `_read_catalog_cache`
- L215 `_parse_catalog`
- L222 `_write_catalog_cache`
- L232 `_catalog`
- L251 `vehicle_catalog` `router.get('/catalog')`
- L271 `place_suggestions` `router.get('/place-suggestions')`
- L343 `list_vehicles` `router.get('')`
- L377 `create_vehicle` `router.post('', status_code=201)`
- L393 `update_vehicle_insurance` `router.patch('/{vehicle_id}/insurance')`
- L408 `set_default_vehicle` `router.patch('/{vehicle_id}/default')`
- L423 `delete_vehicle` `router.delete('/{vehicle_id}', status_code=204)`
- L441 `create_trip` `router.post('/{vehicle_id}/trips', status_code=201)`
- L476 `retry_trip_spreadsheet` `router.post('/{vehicle_id}/trips/{trip_id}/sync-spreadsheet')`
- L487 `remove_bookmark` `router.delete('/{vehicle_id}/trips/{trip_id}/bookmark', status_code=204)`
- L499 `_geocode`
- L518 `route_distance` `router.post('/route-distance')`

## `app/routers/vending.py`

- L17 `MachineInput`
- L33 `list_machines` `router.get('')`
- L39 `lookup_address` `router.get('/locations')`
- L44 `location_fields`
- L64 `create_machine` `router.post('', status_code=201)`
- L74 `update_machine` `router.put('/{machine_id}')`
- L89 `delete_machine` `router.delete('/{machine_id}', status_code=204)`
