# app/services

## `app/services/business_activities.py`

- `choices`, `validate` and `create` combine built-ins with shared custom types keyed by normalized MongoDB IDs.

## `app/services/currency.py`

- L12 `rates_for`

## `app/services/drive.py`

- L12 `DriveStorage`

## `app/services/ocr.py`

_restore_faint_print checks local ink contrast after resizing and applies OpenCV CLAHE only to faint OCR working copies before PaddleOCR or RapidOCR.

hst_breakdown checks printed HST bases and rates against the subtotal and total.

- L24 `_get_rapid_engine`
- L47 `_extract_with_rapid`
- L70 `_paddle_payload`
- L79 `_get_paddle_engine`
- L99 `_extract_with_paddle`
- L133 `warm_ocr_engine`
- L152 `extract_document`
- L198 `extract_text`
- L205 `_parse_amount`
- L219 `suggested_total`
- L239 `suggested_hst`
- L258 `suggested_date`
- L285 `suggested_currency`
- L301 `_parse_unit_price`
- L324 `suggested_litres`
- L364 `suggested_category`
- L383 `suggested_fields`
- L460 `suggested_vendor`

## `app/services/onedrive.py`

- L26 `RedactDownloadUrl`
- L49 `cipher`
- L54 `encrypt_tokens`
- L58 `decrypt_tokens`
- L65 `authority`
- L72 `callback_origin`
- L85 `safe_web_url`
- L94 `token_error_detail`
- L122 `token_request`
- L142 `connected`
- L146 `access_token`
- L169 `graph_request`
- L179 `ensure_folder`
- L194 `establish`
- L213 `stage_preview`
- L237 `_temp_path`
- L241 `_temporary_item`
- L258 `remove_preview`
- L271 `preview_bytes`
- L285 `upload`
- L333 `rename_file`
- L350 `download`

## `app/services/vending_stock.py`

- stock_line projects eligible receipt lines. apply_history suggests previously confirmed vendor and description matches without approving new purchases.

## `app/services/vending_lookup.py`

- lookup searches Open Food Facts on demand. expand_name uses the existing Gemini configuration for unverified suggestions.

## `app/services/product_lookup.py`

- L17 `_public_url`
- L35 `_product_jsonld`
- L52 `_clean_price`
- L59 `_clean_name`
- L76 `_visible_heading`
- L86 `_embedded_product`
- L155 `_url_fallback`
- L167 `parse_product_html`
- L359 `_fetch_browser_html`
- L407 `extract_product_info`

## `app/services/quote_pdf.py`

- L25 `render_quote_pdf`

## `app/services/receipt_categories.py`

Seeds built-in categories, validates storage keys and creates shared categories in MongoDB.

## `app/services/receipt_items.py`

match_hst_items checks for a unique combination of exempt items using verified amounts and receipt tax markers. AI marks can resolve ties only when consistent with printed codes and totals.

business_totals accepts optional manual business HST.

- L15 `ReceiptItem`
- L27 `parse_items`
- L36 `selected_total`
- L40 `business_totals`
- L59 `printed_hst_rate`
- `_column_items` pairs grouped product IDs, names, codes and prices when the subtotal matches.
- `local_items` excludes payment rows and receipt footers.
- `recover_preview_items` repairs older local fallback previews on read.
- L80 `extract_items`
- L97 `_extract_with_models`

## `app/services/receipt_jobs.py`

- L25 `process_preview_job_by_id`
- L39 `enqueue_preview_job`
- L43 `read_preview`
- L58 `purge_preview`
- L80 `retry_preview_cleanup`
- L98 `_claim_job`
- `_process_job` keeps the previous result and draft when re-extraction fails.
- L192 `_worker`
- L220 `start_preview_worker`
- L226 `stop_preview_worker`

## `app/services/receipt_sync.py`

- L21 `bucket`
- L25 `read_file`
- L30 `send`
- L36 `release_copy`
- L48 `drain`
- L92 `reconnect`
- L98 `worker`

## `app/services/trip_spreadsheet.py`

- L22 `csv_text`
- L28 `render_csv`
- L44 `sync`
- L96 `sync_safely`

- `invoices.py` reads PDFs, classifies purchases and fills missing invoice fields. `invoice_vendor` stops guessing at recipient headings and `_matches_recipient` checks model suggestions. `ocr.py` and `receipt_jobs.py` merge local suggestions with validated `receipt_items.py` model results.

## app/services/cleaning_photos.py
prepare makes a metadata-free 192px JPEG thumbnail and identifies the original format. Original bytes go to OneDrive. folders groups uploads by house and room.

## app/services/room_types.py
ensure_room_types registers legacy names. create and change handle unique active names and soft deletion. bind_rooms and resolve_rooms map current labels to stable references without updating historical visits.
resolve_rooms makes tasks local when their type is deleted. DEFAULT_LABELS seeds stable built-in codes. change edits or retires their display labels and restore_default makes them available again.

## app/services/cleaning_progress.py
membership matches a creator or teammate. eligible_cleaners lists active users assigned cleaning submission rights. show_times checks admin or owner access. present strips private times and computes checked indexes. task_count counts general tasks once, then shared and local tasks per room, counting each nested item separately.
