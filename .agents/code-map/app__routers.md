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

- L21 `RedactCallbackQuery`
- L34 `admin`
- L41 `status` `router.get('/storage/onedrive/status')`
- L61 `connect` `router.get('/storage/onedrive/connect')`
- L75 `callback` `router.get('/auth/microsoft/callback')`
- L95 `sync_receipts` `router.post('/storage/onedrive/sync')`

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
- L187 `list_receipt_preview_jobs` `router.get('/preview-jobs')`
- L213 `get_receipt_preview_job` `router.get('/preview/{job_id}')`
- L235 `get_receipt_preview_file` `router.get('/preview/{job_id}/file')`
- L253 `_validate`
- L262 `_safe_filename`
- L268 `upload_receipt` `router.post('', status_code=201)`
- L378 `upload_receipt_from_preview` `router.post('/from-preview/{job_id}', status_code=201)`
- L434 `list_receipts` `router.get('')`
- L454 `_resolve_local_file`
- L471 `download_receipt_file` `router.get('/{receipt_id}/file')`
- L522 `update_receipt` `router.patch('/{receipt_id}')`
- L560 `delete_receipt` `router.delete('/{receipt_id}')`
- L569 `receipt_summary` `router.get('/reports/summary')`

## `app/routers/vehicles.py`

- L43 `_client`
- L54 `close_external_client`
- L61 `_street_tokens`
- L84 `_address_label`
- L93 `_matches_numbered_address`
- L99 `VehicleCreate`
- L109 `InsuranceUpdate`
- L113 `TripCreate`
- L124 `RoutePoint`
- L129 `RouteRequest`
- L136 `fuel_summary`
- L150 `receipt_usage`
- L185 `insurance_summary`
- L202 `_read_catalog_cache`
- L214 `_parse_catalog`
- L221 `_write_catalog_cache`
- L231 `_catalog`
- L250 `vehicle_catalog` `router.get('/catalog')`
- L270 `place_suggestions` `router.get('/place-suggestions')`
- L342 `list_vehicles` `router.get('')`
- L376 `create_vehicle` `router.post('', status_code=201)`
- L392 `update_vehicle_insurance` `router.patch('/{vehicle_id}/insurance')`
- L407 `set_default_vehicle` `router.patch('/{vehicle_id}/default')`
- L422 `delete_vehicle` `router.delete('/{vehicle_id}', status_code=204)`
- L440 `create_trip` `router.post('/{vehicle_id}/trips', status_code=201)`
- L475 `retry_trip_spreadsheet` `router.post('/{vehicle_id}/trips/{trip_id}/sync-spreadsheet')`
- L486 `remove_bookmark` `router.delete('/{vehicle_id}/trips/{trip_id}/bookmark', status_code=204)`
- L498 `_geocode`
- L517 `route_distance` `router.post('/route-distance')`

## `app/routers/vending.py`

- L17 `MachineInput`
- L33 `list_machines` `router.get('')`
- L39 `lookup_address` `router.get('/locations')`
- L44 `location_fields`
- L64 `create_machine` `router.post('', status_code=201)`
- L74 `update_machine` `router.put('/{machine_id}')`
- L89 `delete_machine` `router.delete('/{machine_id}', status_code=204)`
