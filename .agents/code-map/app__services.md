# app/services

## `app/services/currency.py`

- L12 `rates_for`

## `app/services/drive.py`

- L12 `DriveStorage`

## `app/services/ocr.py`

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
- L402 `suggested_vendor`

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
- L213 `upload`
- L243 `rename_file`
- L260 `download`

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

## `app/services/receipt_items.py`

- L15 `ReceiptItem`
- L27 `parse_items`
- L36 `selected_total`
- L40 `business_totals`
- L59 `printed_hst_rate`
- L64 `local_items`
- L80 `extract_items`
- L97 `_extract_with_models`

## `app/services/receipt_jobs.py`

- L24 `process_preview_job_by_id`
- L38 `enqueue_preview_job`
- L42 `cleanup_expired_preview_jobs`
- L60 `_claim_job`
- L72 `_process_job`
- L149 `_worker`
- L177 `start_preview_worker`
- L183 `stop_preview_worker`

## `app/services/receipt_sync.py`

- L21 `bucket`
- L25 `read_file`
- L30 `send`
- L36 `release_copy`
- L48 `drain`
- L91 `reconnect`
- L97 `worker`

## `app/services/trip_spreadsheet.py`

- L22 `csv_text`
- L28 `render_csv`
- L44 `sync`
- L96 `sync_safely`
