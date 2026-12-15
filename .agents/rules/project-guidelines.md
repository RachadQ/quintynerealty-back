# Receipt workflow

- Keep item prices before tax. Discounts are negative. Include only business lines in the saved total and apply HST once to the taxable subtotal. The rate field `hst_rate_bps` uses basis points (1300 means 13%). Preserve zero, unknown and exempt values.
- Check both direct confirmation and confirmation from a saved preview. Preserve the original receipt total, manual entry and explicit review.
- Exercise add, remove, exclude, exempt, rounding, saved edits and mismatched totals. Simulate disconnection, retry, reconnection, duplicate delivery and deletion without writing customer data.

The server validates edited items and recalculates totals independently of browser values. Keep legacy submissions compatible. Check indexes and audit writes when modifying persistence. Keep serverless OCR dependencies separate from the local PaddleOCR installation.
