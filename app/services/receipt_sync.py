"""Durable confirmed uploads. These files have no OCR preview expiry."""
import asyncio
import logging
import time
from datetime import timedelta
from uuid import uuid4

from gridfs.errors import NoFile
from motor.motor_asyncio import AsyncIOMotorGridFSBucket
from pymongo import ReturnDocument

from app.audit import write_audit
from app.database import get_database
from app.models import utcnow
from app.services import onedrive

logger = logging.getLogger(__name__)
pending = {"onedrive_pending": True, "deleted_at": None, "document_type": "receipt"}


def bucket():
    return AsyncIOMotorGridFSBucket(get_database(), bucket_name="receipt_outbox")


async def read_file(receipt_id):
    stream = await bucket().open_download_stream(receipt_id)
    return await stream.read()


async def send(receipt_id, content, filename, mime, date, category, *, named=True, temporary=None):
    folders = [str(date.year), "Business Expenses" if category == "job_expense" else category.replace("_", " ").title(),
               date.strftime("%m - %B")]
    return await asyncio.wait_for(onedrive.upload(content, filename, mime, folders, receipt_id=receipt_id, named=named, temporary=temporary), 75)


async def release_copy(receipts, key):
    # The receipt already points to OneDrive. An interrupted cleanup is safe to repeat.
    try:
        await bucket().delete(key)
    except NoFile:
        pass
    except Exception as exc:
        logger.warning("Receipt outbox cleanup deferred (%s)", type(exc).__name__)
        return
    await receipts.update_one({"_id": key, "outbox_cleanup": True}, {"$unset": {"outbox_cleanup": ""}})


async def drain(only_id=None):
    receipts = get_database().receipts
    cleanup = {"outbox_cleanup": True, "storage_provider": "onedrive", "onedrive_pending": False}
    async for row in receipts.find(cleanup, {"_id": 1}).limit(20):
        await release_copy(receipts, row["_id"])
    if not await onedrive.connected():
        return 0
    completed = 0
    deadline = time.monotonic() + 150
    for _ in range(1 if only_id else 10):
        if time.monotonic() >= deadline:
            break
        now = utcnow()
        lease = uuid4()
        item = await receipts.find_one_and_update(
            {**pending, **({"_id": only_id} if only_id else {}), "sync_after": {"$lte": now}},
            {"$set": {"sync_lease": lease, "sync_after": now + timedelta(minutes=3)}},
            sort=[("sync_after", 1)], return_document=ReturnDocument.AFTER)
        if not item:
            break
        key = item["_id"]
        claim = {**pending, "_id": key, "sync_lease": lease}
        try:
            content = await read_file(key)
            if not content or len(content) != item["size_bytes"]:
                raise ValueError("Incomplete queued receipt")
            result = await send(key, content, item["filename"], item["mime_type"], item["incurred_at"], item["category"],
                                named=item.get("named_receipt", False), temporary=item.get("temporary"))
        except Exception as exc:
            logger.warning("Receipt sync deferred (%s)", type(exc).__name__)
            await receipts.update_one(claim, {"$set": {"sync_after": utcnow() + timedelta(minutes=2),
                                                       "sync_failed": True}, "$unset": {"sync_lease": ""}})
            break
        update = await receipts.update_one(claim, {
            "$set": {**result, "storage_provider": "onedrive", "onedrive_pending": False, "outbox_cleanup": True, "updated_at": utcnow()},
            "$unset": {"sync_after": "", "sync_lease": "", "sync_failed": "", "named_receipt": "", "temporary": "",
                       **({} if "web_url" in result else {"web_url": ""})}})
        if update.modified_count:
            completed += 1
            await write_audit("RECEIPT_SYNCED_TO_ONEDRIVE", None, "receipt", key)
            await release_copy(receipts, key)
    return completed


async def reconnect():
    await get_database().receipts.update_many(
        {**pending, "sync_lease": {"$exists": False}}, {"$set": {"sync_after": utcnow()}})
    await drain()


async def worker():
    while True:
        try:
            count = await drain()
        except Exception as exc:
            logger.warning("Receipt sync interrupted (%s)", type(exc).__name__)
            count = 0
        await asyncio.sleep(1 if count == 10 else 60)
