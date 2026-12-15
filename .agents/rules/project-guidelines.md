# Receipt workflow

- Keep item prices before tax. Discounts are negative. Include only business lines in the saved total and apply HST once to the taxable subtotal. The rate field `hst_rate_bps` uses basis points (1300 means 13%). Preserve zero, unknown and exempt values.
- Check both direct confirmation and confirmation from a saved preview. Preserve the original receipt total, manual entry and explicit review.
- Exercise add, remove, exclude, exempt, rounding, saved edits and mismatched totals. Simulate disconnection, retry, reconnection, duplicate delivery and deletion without writing customer data.

The server validates edited items and recalculates totals independently of browser values. Keep legacy submissions compatible. Check indexes and audit writes when modifying persistence. Keep serverless OCR dependencies separate from the local PaddleOCR installation.

## Responsive UI requirements

- Every new or changed screen, component and state must work on phones, tablets and desktops. This includes navigation, dialogs, tables, charts, maps, uploads, loading indicators and errors.
- Use responsive CSS in the frontend's `src/index.css`. Reuse the existing `@media (max-width: 700px)` rules for phone layouts. Add scoped media queries where content needs another breakpoint. Use CSS for layout instead of JavaScript screen-width checks.
- Let columns stack, controls wrap and images shrink to fit. Wrap long filenames and messages. Keep page content free of horizontal scrolling. Contain any necessary wide-table scrolling within the table region.
- Keep touch targets at least 44 by 44 CSS pixels and mobile input text at least 16px. Preserve safe-area padding, keyboard access, sticky actions and access to all desktop functions without hover.
- Check changed views at 360 by 800, 390 by 844, tablet and desktop widths. Resize across the affected breakpoints and check for clipping, overlapping controls and hidden actions. Report which sizes you verified and any untested layouts.
- For API changes that affect displayed data, check the corresponding frontend views with long values, missing fields and error responses. Keep presentation rules in the frontend.
