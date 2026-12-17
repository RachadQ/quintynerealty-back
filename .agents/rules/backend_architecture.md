# Backend architecture

Keep request validation and permission dependencies in routers. Put domain calculations and external service calls in focused services. Avoid blocking the event loop and bound network waits.

MongoDB is the source of truth for receipt state. Keep preview bytes in the OCR bucket until confirmation or explicit deletion and confirmed pending uploads in the durable receipt outbox. Preserve local and Google Drive fallbacks. Claim pending work atomically, exclude soft-deleted receipts and verify conflicts before accepting a retry. Record the remote file identity before releasing the queued copy.

Keep application startup and shutdown symmetric. Workers must tolerate restarts and overlapping API instances. Keep the reconnect callback and authenticated sync route usable on short-lived hosts.
