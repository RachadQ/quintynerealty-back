import asyncio
import logging
import os
import time
from contextlib import suppress
from datetime import timedelta
from typing import Any
from uuid import UUID

from gridfs.errors import NoFile
from motor.motor_asyncio import AsyncIOMotorGridFSBucket
from pymongo import ReturnDocument

from app.config import get_settings
from app.database import get_database
from app.models import utcnow
from app.services import onedrive
from app.services.invoices import fill_missing
from app.services.ocr import extract_document, suggested_fields, warm_ocr_engine
from app.services.receipt_items import extract_items, printed_hst_rate

logger = logging.getLogger(__name__)
_worker_task: asyncio.Task[None] | None = None
_wake_worker = asyncio.Event()


async def process_preview_job_by_id(job_id: UUID, actor_id: UUID) -> None:
    """Claim and immediately process a specific queued job."""
    db = get_database()
    job = await db.ocr_preview_jobs.find_one_and_update(
        {"_id": job_id, "created_by": actor_id, "document_type": "receipt",
         "$or": [{"status": "queued"}, {"status": "processing", "updated_at": {"$lt": utcnow() - timedelta(minutes=5)}}]},
        {"$set": {"status": "processing", "stage": "loading", "attempt": 1, "started_at": utcnow(), "updated_at": utcnow()}},
        return_document=ReturnDocument.AFTER,
    )
    if job:
        logger.info("[JOB-STEP] Direct claim for queued job %s in active request context", job_id)
        await _process_job(job)


async def enqueue_preview_job(job_id: UUID) -> None:
    _wake_worker.set()


async def read_preview(job, bucket):
    try:
        stream = await bucket.open_download_stream(job["gridfs_file_id"])
        data = await stream.read()
        if data and len(data) == job.get("size_bytes", len(data)):
            return data
    except Exception:
        if not job.get("temporary"):
            raise
    if job.get("temporary"):
        return await onedrive.preview_bytes(job["temporary"])
    raise NoFile("Temporary receipt unavailable")


async def purge_preview(job):
    """Purge private preview data even when cloud cleanup needs to retry later."""
    db = get_database()
    key = job["_id"]
    bucket = AsyncIOMotorGridFSBucket(db, bucket_name="ocr_preview_uploads")
    if job.get("gridfs_file_id") is not None:
        try:
            await bucket.delete(job["gridfs_file_id"])
        except NoFile:
            pass
        except Exception as exc:
            logger.warning("Preview cleanup deferred (%s)", type(exc).__name__)
            return False
    if job.get("temporary") and not await db.receipts.find_one({"_id": key}, {"_id": 1}):
        try:
            await asyncio.wait_for(onedrive.remove_preview(job["temporary"]), 20)
        except Exception as exc:
            logger.warning("Temporary OneDrive cleanup deferred (%s)", type(exc).__name__)
            await db.ocr_preview_jobs.replace_one({"_id": key, "status": "discarding"}, {
                "_id": key, "status": "discarding", "temporary": job["temporary"],
                "expires_at": utcnow() + timedelta(minutes=2),
            })
            return False
    await db.ocr_preview_jobs.delete_one({"_id": key, "status": "discarding"})
    return True


async def retry_preview_cleanup() -> int:
    """Only retry explicit deletions. Older previews may still have expiry timestamps."""
    db = get_database()
    now = utcnow()
    due = {"status": "discarding", "expires_at": {"$lte": now}}
    count = 0
    async for job in db.ocr_preview_jobs.find(due, {"_id": 1}):
        claim = await db.ocr_preview_jobs.find_one_and_update(
            {"_id": job["_id"], **due},
            {"$set": {"expires_at": now + timedelta(minutes=1)}})
        if claim:
            count += int(await purge_preview(claim))
    return count


async def _claim_job() -> dict[str, Any] | None:
    job = await get_database().ocr_preview_jobs.find_one_and_update(
        {"status": "queued"},
        {"$set": {"status": "processing", "stage": "loading", "attempt": 1, "started_at": utcnow(), "updated_at": utcnow()}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if job:
        logger.info("[JOB-STEP] Claimed queued OCR preview job (job_id=%s, mime=%s)", job["_id"], job.get("mime_type"))
    return job


async def _process_job(job: dict[str, Any]) -> None:
    job_id = str(job["_id"])
    logger.info("[JOB-STEP] Beginning process_job for %s (mime=%s)", job_id, job.get("mime_type"))
    db = get_database()
    bucket = AsyncIOMotorGridFSBucket(db, bucket_name="ocr_preview_uploads")
    claim = {"_id": job["_id"], "status": "processing", "started_at": job["started_at"]}

    async def stage(name, attempt=1):
        await db.ocr_preview_jobs.update_one(claim, {"$set": {
            "stage": name, "attempt": attempt, "updated_at": utcnow(),
        }})

    try:
        logger.info("[JOB-STEP] Downloading file from GridFS (file_id=%s)", job.get("gridfs_file_id"))
        content = await read_preview(job, bucket)
        try:
            if not job.get("temporary") and await onedrive.connected():
                await stage("staging")
                await asyncio.wait_for(onedrive.stage_preview(job, content), 25)
        except Exception as exc:
            logger.warning("OneDrive staging unavailable (%s)", type(exc).__name__)
        logger.info("[JOB-STEP] Downloaded %d bytes from GridFS for job %s", len(content), job_id)
        if job["mime_type"].startswith("image/") or job["mime_type"] == "application/pdf":
            await stage("ocr")
            logger.info("[JOB-STEP] Launching extract_document in background thread for job %s", job_id)
            try:
                # Allow rendering and OCR on scans within the five-minute job claim.
                timeout = 240 if job["mime_type"] == "application/pdf" else 150
                extraction = await asyncio.wait_for(asyncio.to_thread(extract_document, content), timeout=timeout)
            except Exception:
                extraction = {"text": "", "engine": "unavailable", "confidence": None}
            text = str(extraction["text"])
            fields = suggested_fields(text)
            logger.info(
                "[JOB-STEP] extract_document returned for job %s: engine=%s, confidence=%s, detected_fields=%s",
                job_id, extraction["engine"], extraction["confidence"], list(fields.keys())
            )
            result = {
                "ocr_text": text,
                **fields,
                "ocr_engine": extraction["engine"],
                "ocr_confidence": extraction["confidence"],
                "message": (
                    "OCR engine is currently unavailable in this environment; please enter receipt details manually."
                    if extraction["engine"] == "unavailable"
                    else None
                ),
            }
        else:
            logger.info("[JOB-STEP] Non-image document (%s) uploaded for job %s; skipping OCR", job["mime_type"], job_id)
            result = {
                "ocr_text": "",
                **suggested_fields(""),
                "ocr_engine": None,
                "ocr_confidence": None,
                "message": "Enter document details manually.",
            }
        if get_settings().gemini_api_key:
            await stage("items")
        result.update(await extract_items(content, job["mime_type"], result["ocr_text"],
                                          result.get("suggested_amount"), on_retry=lambda n: stage("items", n)))
        fill_missing(result, result.pop("model_fields", {}))
        result["hst_rate_bps"] = printed_hst_rate(result["ocr_text"])
        update = {"$set": {"status": "completed", "stage": "ready", "result": result,
                           "completed_at": utcnow(), "updated_at": utcnow()}}
        if job.get("reextracting"):
            previous = job.get("result") or {}
            has_items = bool(result.get("line_items"))
            if not has_items and (not result["ocr_text"].strip() or previous.get("line_items")
                                  or job.get("review_draft", {}).get("items")):
                raise ValueError("No usable replacement extraction")
            update["$unset"] = {"review_draft": "", "reextracting": "", "retry_error": "", "error": ""}
        await db.ocr_preview_jobs.update_one(claim, update)
        logger.info("[JOB-STEP] Job %s successfully marked as completed in MongoDB", job_id)
    except asyncio.CancelledError:
        logger.warning("[JOB-STEP] Job %s was cancelled, resetting to queued status", job_id)
        await db.ocr_preview_jobs.update_one(
            claim,
            {"$set": {"status": "queued", "stage": "queued", "updated_at": utcnow()}, "$unset": {"started_at": ""}},
        )
        raise
    except Exception as exc:
        logger.warning("Receipt preview %s failed (%s)", job_id, type(exc).__name__)
        failure = {"status": "failed", "stage": "failed", "error": "OCR could not read this file. Try a clearer photo."}
        if job.get("reextracting") and job.get("result") is not None:
            failure = {"status": "completed", "stage": "ready",
                       "retry_error": "Re-extraction failed. Your previous review is still available."}
        await db.ocr_preview_jobs.update_one(
            claim,
            {"$set": {**failure, "completed_at": utcnow(), "updated_at": utcnow()},
             "$unset": {"reextracting": ""}},
        )


async def _worker() -> None:
    if os.environ.get("VERCEL") == "1":
        # Process serverless jobs in a dedicated request so status reads never
        # wait on OCR and a frozen background worker cannot hold a claim.
        while True:
            await retry_preview_cleanup()
            await asyncio.sleep(60)
    await retry_preview_cleanup()
    try:
        await asyncio.to_thread(warm_ocr_engine)
    except Exception:
        logger.warning("OCR warm-up failed; the first preview job will retry initialization")
    last_cleanup = time.monotonic()
    while True:
        if time.monotonic() - last_cleanup >= 60:
            await retry_preview_cleanup()
            last_cleanup = time.monotonic()
        _wake_worker.clear()
        job = await _claim_job()
        if job:
            await _process_job(job)
            continue
        try:
            await asyncio.wait_for(_wake_worker.wait(), timeout=5)
        except TimeoutError:
            pass


def start_preview_worker() -> None:
    global _worker_task
    if _worker_task is None or _worker_task.done():
        _worker_task = asyncio.create_task(_worker(), name="receipt-ocr-preview-worker")


async def stop_preview_worker() -> None:
    global _worker_task
    if _worker_task is None:
        return
    _worker_task.cancel()
    with suppress(asyncio.CancelledError):
        await _worker_task
    _worker_task = None
