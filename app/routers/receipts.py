import asyncio
import logging
import re
import unicodedata
from contextlib import suppress
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from gridfs.errors import CorruptGridFile, NoFile
from motor.motor_asyncio import AsyncIOMotorGridFSBucket
from pydantic import BaseModel, Field
from pymongo import ReturnDocument
from starlette.datastructures import Headers

from app.audit import write_audit
from app.config import get_settings
from app.database import get_database
from app.models import serialize, utcnow
from app.security import require_permission, visible_receipts
from app.services.drive import DriveStorage
from app.services import business_activities, onedrive, receipt_categories, receipt_sync
from app.services.ocr import extract_text, hst_breakdown, suggested_total, suggested_vendor, suggested_hst
from app.services.receipt_items import ReceiptItem, business_totals, match_hst_items, parse_items, recover_preview_items, selected_total
from app.services.receipt_jobs import enqueue_preview_job, process_preview_job_by_id, purge_preview, read_preview

router = APIRouter(prefix="/receipts", tags=["receipts"])
settings = get_settings()
ALLOWED_TYPES = {
    "image/jpeg", "image/png", "image/webp", "application/pdf",
    "image/heic", "image/heif", "image/jpg", "image/pjpeg", "image/x-png", "application/x-pdf",
}
MIME_ALIASES = {
    "image/jpg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/x-png": "image/png",
    "application/x-pdf": "application/pdf",
    "image/heic": "image/heic",
    "image/heif": "image/heif",
}


def _normalize_upload_mime(content_type: str | None, filename: str | None, content: bytes) -> str:
    ct = (content_type or "").lower().split(";")[0].strip()
    ct = MIME_ALIASES.get(ct, ct)
    if not ct or ct == "application/octet-stream":
        if content.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if content.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if content.startswith(b"RIFF") and len(content) > 12 and content[8:12] == b"WEBP":
            return "image/webp"
        if content.startswith(b"%PDF"):
            return "application/pdf"
        ext = Path(filename or "").suffix.lower()
        ext_map = {
            ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".jfif": "image/jpeg",
            ".png": "image/png", ".webp": "image/webp", ".pdf": "application/pdf",
            ".heic": "image/heic", ".heif": "image/heif",
        }
        if ext in ext_map:
            return ext_map[ext]
    return ct


BusinessActivity = str


def _activity_filter(value: str) -> dict:
    if value == "other":
        return {"$or": [{"business_activity": {"$in": ["other", "construction", "property_management", "retail"]}}, {"business_activity": None}]}
    return {"business_activity": value}


class ReceiptUpdate(BaseModel):
    source_currency: str | None = Field(None, pattern=r"^(?:[A-Z]{3}|Other)$")
    source_total: float | None = Field(None, gt=0, allow_inf_nan=False)
    receipt_total: float | None = Field(None, gt=0, allow_inf_nan=False)
    memo: str | None = Field(None, max_length=1000)
    line_items: list[ReceiptItem] | None = Field(None, max_length=300)
    hst_override: float | None = Field(None, ge=0, allow_inf_nan=False)
    hst_rate_bps: int | None = Field(None, ge=0, le=10000)
    business_activity: BusinessActivity | None = None
    vendor: str | None = Field(default=None, max_length=160)
    business_subtotal: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    hst_amount: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    category: str | None = None
    transaction_type: str | None = None
    incurred_at: date | None = None
    vehicle_id: UUID | None = None
    fuel_litres: float | None = Field(default=None, gt=0, le=10000, allow_inf_nan=False)


async def _create_single_preview_job(
    file: UploadFile,
    document_type: str,
    actor_id: UUID,
    db: Any,
    bucket: AsyncIOMotorGridFSBucket,
) -> dict[str, Any]:
    content = await file.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(413, f"File '{file.filename}' exceeds upload limit of {settings.max_upload_bytes // (1024*1024)}MB")

    mime_type = _normalize_upload_mime(file.content_type, file.filename, content)
    if mime_type not in ALLOWED_TYPES:
        raise HTTPException(415, f"Unsupported file type for '{file.filename}'. Upload JPEG, PNG, WebP, or PDF.")

    job_id = uuid4()
    filename = _safe_filename(file.filename or "upload")
    now = utcnow()
    file_id = None
    try:
        file_id = await bucket.upload_from_stream(
            filename, content, metadata={"job_id": str(job_id), "mime_type": mime_type},
        )
        await db.ocr_preview_jobs.insert_one({
            "_id": job_id, "status": "queued", "gridfs_file_id": file_id,
            "filename": filename, "mime_type": mime_type, "size_bytes": len(content),
            "document_type": document_type,
            "created_by": actor_id, "created_at": now, "updated_at": now,
        })
    except Exception:
        if file_id is not None:
            with suppress(Exception):
                await bucket.delete(file_id)
        raise
    await enqueue_preview_job(job_id)
    return {"job_id": str(job_id), "filename": filename, "status": "queued", "created_at": now, "mime_type": mime_type}


@router.post("/preview", status_code=202)
async def preview_receipt_ocr(
    request: Request,
    file: UploadFile | None = File(None),
    files: list[UploadFile] | None = File(None),
    document_type: str = Form("receipt"),
    actor: dict = Depends(require_permission("RECEIPTS_CREATE")),
):
    """Queue OCR preview for single or multiple uploaded files (e.g. mobile multi-select)."""
    if document_type != "receipt":
        raise HTTPException(422, "Document type must be receipt")

    upload_list: list[UploadFile] = []
    # Browsers can post a PDF directly. Retain multipart for images and existing clients.
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() == "application/pdf":
        buffer = BytesIO()
        async for chunk in request.stream():
            if buffer.tell() + len(chunk) > settings.max_upload_bytes:
                raise HTTPException(413, "PDF exceeds the configured upload limit")
            buffer.write(chunk)
        size = buffer.tell()
        buffer.seek(0)
        if not buffer.read(1024).lstrip().startswith(b"%PDF-"):
            raise HTTPException(415, "Select a valid PDF file")
        buffer.seek(0)
        filename = unquote(request.headers.get("x-upload-filename", "")) or "receipt.pdf"
        upload_list.append(UploadFile(file=buffer, size=size, filename=filename,
                                      headers=Headers({"content-type": "application/pdf"})))
    if files:
        upload_list.extend(files)
    if file:
        upload_list.append(file)
    if not upload_list:
        raise HTTPException(422, "No upload file provided")

    db = get_database()
    bucket = AsyncIOMotorGridFSBucket(db, bucket_name="ocr_preview_uploads")
    created_jobs = []
    for uploaded in upload_list:
        job_info = await _create_single_preview_job(uploaded, document_type, actor["_id"], db, bucket)
        created_jobs.append(job_info)

    return {"job_id": created_jobs[0]["job_id"], "status": "queued", "jobs": created_jobs}


@router.post("/preview/batch", status_code=202)
@router.post("/preview-batch", status_code=202)
async def preview_receipt_ocr_batch(
    files: list[UploadFile] = File(...),
    document_type: str = Form("receipt"),
    actor: dict = Depends(require_permission("RECEIPTS_CREATE")),
):
    """Explicit batch endpoint for multi-image mobile uploads."""
    if document_type != "receipt":
        raise HTTPException(422, "Document type must be receipt")
    if not files:
        raise HTTPException(422, "No upload files provided")

    db = get_database()
    bucket = AsyncIOMotorGridFSBucket(db, bucket_name="ocr_preview_uploads")
    created_jobs = []
    for uploaded in files:
        job_info = await _create_single_preview_job(uploaded, document_type, actor["_id"], db, bucket)
        created_jobs.append(job_info)

    return {"jobs": created_jobs, "count": len(created_jobs)}


def _preview_status(job: dict) -> dict:
    status = job["status"]
    now = utcnow()
    age = (now - job["created_at"].replace(tzinfo=timezone.utc)).total_seconds()
    stale = status == "processing" and job["updated_at"].replace(tzinfo=timezone.utc) < now - timedelta(minutes=5)
    item = {
        "job_id": str(job["_id"]), "status": status, "stage": job.get("stage", status),
        "attempt": job.get("attempt", 1), "elapsed_seconds": max(0, int(age)),
        "filename": job["filename"], "documentType": job.get("document_type", "receipt"),
        "mime_type": job["mime_type"], "created_at": job["created_at"],
        "needs_processing": stale or status == "queued",
    }
    item["staged"] = bool(job.get("temporary", {}).get("file_id"))
    if job.get("retry_error"):
        item["retry_error"] = job["retry_error"]
    if job.get("review_draft") and not job.get("reextracting"):
        item["review_draft"] = job["review_draft"]
    if status == "completed":
        preview = dict(job.get("result", {}))
        recover_preview_items(preview)
        marks = preview.pop("item_tax_marks", None)
        check = hst_breakdown(preview.get("ocr_text") or "")
        if check:
            preview["line_items"] = match_hst_items(
                preview.get("line_items") or [], check, preview.get("ocr_text") or "", marks
            )
            preview["hst_check"] = check
            preview["suggested_hst_amount"] = check.get("tax")
        item["preview"] = preview
    elif status == "failed":
        item["error"] = job.get("error", "OCR preview failed")
    return item


@router.post("/preview/{job_id}/re-extract", status_code=202)
async def reextract_preview(job_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_CREATE"))):
    # Leave the previous result and draft intact until a replacement is ready.
    job = await get_database().ocr_preview_jobs.find_one_and_update(
        {"_id": job_id, "created_by": actor["_id"], "document_type": "receipt",
         "status": {"$in": ["completed", "failed"]}},
        {"$set": {"status": "queued", "stage": "queued", "reextracting": True,
                  "attempt": 1, "updated_at": utcnow()},
         "$unset": {"error": "", "retry_error": "", "started_at": "", "completed_at": ""}},
        return_document=ReturnDocument.AFTER,
    )
    if not job:
        raise HTTPException(409, "This receipt is already processing or no longer available.")
    await enqueue_preview_job(job_id)
    await write_audit("RECEIPT_PREVIEW_REEXTRACT", actor["_id"], "receipt_preview", job_id)
    return _preview_status(job)


@router.post("/preview/{job_id}/process", status_code=204)
async def run_receipt_preview(job_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_CREATE"))):
    await process_preview_job_by_id(job_id, actor["_id"])


class DraftItem(ReceiptItem):
    model_config = {"allow_inf_nan": False}
    # Incomplete inputs can be restored, but must pass ReceiptItem on confirmation.
    description: str = Field(max_length=300)
    amount: float | Literal[""] = Field(union_mode="left_to_right")


class ReviewDraft(BaseModel):
    model_config = {"allow_inf_nan": False}
    items: list[DraftItem] = Field(min_length=1, max_length=300)
    rate: float | Literal[""]
    use_rate: bool = False
    hst_override: float | Literal[""] | None = None


@router.patch("/preview/{job_id}/review")
async def draft_preview(job_id: UUID, draft: ReviewDraft, actor: dict = Depends(require_permission("RECEIPTS_CREATE", preview_draft=True))):
    result = await get_database().ocr_preview_jobs.update_one({
        "_id": job_id, "created_by": actor["_id"], "document_type": "receipt",
        "status": {"$in": ["completed", "failed"]},
    }, {"$set": {"review_draft": draft.model_dump()}})
    if not result.matched_count:
        raise HTTPException(404, "Receipt preview unavailable")
    await write_audit("RECEIPT_REVIEW_DRAFT", actor["_id"], "receipt_preview", job_id)
    return {"saved": True}


@router.patch("/{receipt_id}/review")
async def draft_receipt(receipt_id: UUID, draft: ReviewDraft, actor: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    db = get_database()
    receipt = await db.receipts.find_one({"_id": receipt_id, "deleted_at": None, "document_type": "receipt"},
                                         {"items_updated_at": 1})
    if not receipt:
        raise HTTPException(404, "Receipt not found")
    key = f"{actor['_id']}:{receipt_id}"
    await db.receipt_review_drafts.update_one({"_id": key}, {"$set": {
        "version": receipt.get("items_updated_at"), "review": draft.model_dump(),
    }}, upsert=True)
    await write_audit("RECEIPT_REVIEW_DRAFT", actor["_id"], "receipt", receipt_id)
    return {"saved": True}


@router.get("/activity")
async def receipt_activity(actor: dict = Depends(require_permission("RECEIPTS_READ"))):
    """Discover changes across devices without repeatedly sending receipt contents."""
    db = get_database()
    query = visible_receipts(actor)
    count, latest = await asyncio.gather(
        db.receipts.count_documents(query),
        db.receipts.find_one(query, {"updated_at": 1}, sort=[("updated_at", -1)]),
    )
    previews = {}
    if actor.get("is_super_admin") or "RECEIPTS_CREATE" in actor["_permissions"]:
        cursor = db.ocr_preview_jobs.find(
            {"created_by": actor["_id"], "document_type": "receipt", "status": {"$ne": "discarding"}},
            {"status": 1},
        )
        previews = {str(job["_id"]): job["status"] async for job in cursor}
    return {"count": count, "latest": latest.get("updated_at") if latest else None, "previews": previews}


@router.get("/preview-jobs")
async def list_receipt_preview_jobs(ids: str | None = None, actor: dict = Depends(require_permission("RECEIPTS_CREATE"))):
    query = {"document_type": "receipt", "created_by": actor["_id"], "status": {"$ne": "discarding"}}
    if ids is not None:
        try:
            if len(ids) > 3700:
                raise ValueError
            query["_id"] = {"$in": [UUID(value) for value in ids.split(",")]}
        except ValueError:
            raise HTTPException(422, "Invalid preview IDs") from None
    cursor = get_database().ocr_preview_jobs.find(query).sort("created_at", -1)
    return [_preview_status(job) async for job in cursor]


@router.delete("/preview/{job_id}")
async def discard_preview(job_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_CREATE", preview_draft=True))):
    jobs = get_database().ocr_preview_jobs
    owner = {"_id": job_id, "created_by": actor["_id"], "document_type": "receipt"}
    job = await jobs.find_one_and_update(
        {**owner, "status": {"$in": ["completed", "failed", "queued"]}},
        {"$set": {"status": "discarding", "expires_at": utcnow() + timedelta(minutes=1)}})
    if not job:
        # A stale tab or a retry after a lost response may reference a removed job.
        # Keep the same owner filter so another user's preview stays private.
        current = await jobs.find_one(owner, {"status": 1})
        if current is None or current["status"] == "discarding":
            return {"already_absent": True, "cleanup_pending": current is not None}
        raise HTTPException(409, "This receipt is being processed or confirmed. Try again when it finishes.")
    removed = await purge_preview(job)
    await write_audit("RECEIPT_PREVIEW_DISCARDED", actor["_id"], "receipt_preview", job_id)
    return {"cleanup_pending": not removed}


@router.get("/preview/{job_id}")
async def get_receipt_preview_job(
    job_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_CREATE")),
):
    job = await get_database().ocr_preview_jobs.find_one({
        "_id": job_id, "document_type": "receipt", "created_by": actor["_id"], "status": {"$ne": "discarding"},
    })
    if not job:
        raise HTTPException(404, "Receipt preview job not found")
    return _preview_status(job)


def _preview_jpeg(content: bytes) -> bytes:
    from PIL import Image, ImageOps

    with Image.open(BytesIO(content)) as image:
        if image.width * image.height > 50_000_000:
            raise ValueError("Image too large to render")
        image.thumbnail((1600, 2000))
        upright = ImageOps.exif_transpose(image)
        if upright.has_transparency_data:
            rgba = upright.convert("RGBA")
            upright = Image.new("RGB", rgba.size, "white")
            upright.paste(rgba, mask=rgba.getchannel("A"))
        output = BytesIO()
        upright.convert("RGB").save(output, "JPEG", quality=84)
        return output.getvalue()


@router.get("/preview/{job_id}/file")
async def get_receipt_preview_file(
    job_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_CREATE")), thumbnail: bool = False,
):
    db = get_database()
    job = await db.ocr_preview_jobs.find_one({
        "_id": job_id, "document_type": "receipt", "created_by": actor["_id"], "status": {"$ne": "discarding"},
    })
    if not job:
        raise HTTPException(404, "Receipt preview job not found")
    bucket = AsyncIOMotorGridFSBucket(db, bucket_name="ocr_preview_uploads")
    try:
        content = await read_preview(job, bucket)
    except (NoFile, CorruptGridFile) as exc:
        raise HTTPException(404, "Temporary receipt file is no longer available") from exc
    mime = job["mime_type"]
    if thumbnail and mime.startswith("image/"):
        try:
            content = await asyncio.to_thread(_preview_jpeg, content)
            mime = "image/jpeg"
        except (OSError, ValueError, SyntaxError):
            # A browser may support formats unavailable to the server.
            pass
    return Response(content, media_type=mime, headers={
        "Content-Disposition": "inline", "Cache-Control": "private, no-store",
    })


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.get("/business-activities")
async def list_business_activities(actor: dict = Depends(require_permission("RECEIPTS_READ"))):
    return await business_activities.choices(get_database())


@router.post("/business-activities", status_code=201)
async def add_business_activity(payload: CategoryCreate, actor: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    if not actor.get("is_super_admin"):
        raise HTTPException(403, "Only administrators can create business types.")
    row = await business_activities.create(get_database(), payload.name, actor["_id"])
    await write_audit("BUSINESS_ACTIVITY_CREATED", actor["_id"], "business_activity", row["id"])
    return row


@router.get("/categories")
async def list_categories(actor: dict = Depends(require_permission("RECEIPTS_CREATE"))):
    labels = await receipt_categories.labels(get_database())
    return [{"id": key, "label": label} for key, label in labels.items()]


@router.post("/categories", status_code=201)
async def add_category(payload: CategoryCreate, actor: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    category = await receipt_categories.create_category(get_database(), payload.name, actor["_id"])
    await write_audit("RECEIPT_CATEGORY_CREATED", actor["_id"], "receipt_category", category["id"])
    return category


async def _validate(category: str, document_type: str, transaction_type: str) -> None:
    await receipt_categories.validate_category(get_database(), category)
    if document_type != "receipt":
        raise HTTPException(422, "Document type must be receipt")
    if transaction_type not in {"expense", "income"}:
        raise HTTPException(422, "Transaction type must be expense or income")


def _safe_filename(filename: str) -> str:
    name = Path(filename).name
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)[:180] or "upload"


def _business_subtotal(total: float | None, hst: float | None) -> float | None:
    if total is None:
        return None
    net = Decimal(str(total)) - Decimal(str(hst or 0))
    return float(net.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _receipt_filename(vendor: str | None, category: str, incurred_at: date, mime: str, original: str) -> str:
    codes = {"gas": "GAS", "client_meals": "MEAL", "maintenance": "MAINT",
             "job_expense": "EXP", "other": "OTH"}
    extensions = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
                  "image/heic": ".heic", "image/heif": ".heif", "application/pdf": ".pdf"}
    extension = extensions[mime]
    if mime == "image/jpeg" and Path(original).suffix.lower() in {".jpeg", ".jfif"}:
        extension = Path(original).suffix.lower()
    ascii_name = unicodedata.normalize("NFKD", vendor or "").encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-zA-Z0-9-]+", "-", ascii_name)[:80].strip("-") or "Receipt"
    code = codes.get(category) or _safe_filename(category).upper()[:40]
    return f"{name}_{code}_{incurred_at.isoformat()}{extension}"


class PreviewUpload(UploadFile):
    """Only the authenticated confirmation handler can attach a staged job."""
    job: dict


@router.post("", status_code=201)
async def upload_receipt(
    file: UploadFile | None = File(None), manual_entry: bool = Form(False),
    category: str = Form("other"), document_type: str = Form("receipt"),
    transaction_type: str = Form("expense"), incurred_at: date = Form(default_factory=date.today),
    amount: float | None = Form(None, ge=0, allow_inf_nan=False), vendor: str | None = Form(None), currency: str = Form("CAD"),
    source_currency: str | None = Form(None, pattern=r"^(?:[A-Z]{3}|Other)$"),
    source_total: float | None = Form(None, gt=0, allow_inf_nan=False),
    purchase_kind: Literal["unknown", "receipt", "invoice"] = Form("unknown"),
    invoice_number: str | None = Form(None, max_length=80),
    memo: str | None = Form(None, max_length=1000),
    vehicle_id: UUID | None = Form(None), fuel_litres: float | None = Form(None),
    hst_amount: float | None = Form(None, ge=0, allow_inf_nan=False),
    hst_override: float | None = Form(None, ge=0, allow_inf_nan=False),
    hst_reviewed: bool = Form(False),
    business_activity: BusinessActivity = Form(...),
    line_items: str | None = Form(None),
    hst_rate_bps: int | None = Form(None, ge=0, le=10000),
    receipt_total: float | None = Form(None, ge=0, allow_inf_nan=False),
    ocr_text_override: str | None = Form(None),
    actor: dict = Depends(require_permission("RECEIPTS_CREATE")),
):
    await business_activities.validate(get_database(), business_activity)
    await _validate(category, document_type, transaction_type)
    if currency.upper() != "CAD":
        raise HTTPException(422, "Enter the actual CAD charge before saving a foreign receipt")
    if source_currency or source_total is not None:
        if not source_currency or source_currency == "CAD" or not source_total or not receipt_total or amount is None or hst_amount is None:
            raise HTTPException(422, "Provide the original charge, CAD total and Canadian HST")
    if vehicle_id is not None:
        if document_type != "receipt" or category != "gas":
            raise HTTPException(422, "A vehicle can only be assigned to a gas receipt")
        if await get_database().vehicles.find_one({"_id": vehicle_id, "deleted_at": None}) is None:
            raise HTTPException(422, "Vehicle not found")
    if fuel_litres is not None and (vehicle_id is None or category != "gas"):
        raise HTTPException(422, "Fuel litres require a vehicle and gas category")
    if manual_entry != (file is None):
        raise HTTPException(422, "Attach a receipt or select manual entry")
    saved_vendor = (vendor or "").strip() or None
    content = b""
    filename = mime_type = None
    ocr_text = ""
    recorded_amount, recorded_hst = amount, hst_amount
    if file is not None:
        content = await file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, "File is larger than the configured upload limit")
        mime_type = _normalize_upload_mime(file.content_type, file.filename, content)
        if mime_type not in ALLOWED_TYPES:
            raise HTTPException(415, "Upload a JPEG, PNG, WebP, or PDF file")
        ocr_text = ocr_text_override.strip() if ocr_text_override is not None else ""
        if ocr_text_override is None and (mime_type.startswith("image/") or mime_type == "application/pdf"):
            try:
                ocr_text = await asyncio.to_thread(extract_text, content)
            except Exception:
                ocr_text = ""
        if amount is None and purchase_kind != "invoice":
            recorded_amount = suggested_total(ocr_text)
        if hst_amount is None and not hst_reviewed:
            recorded_hst = suggested_hst(ocr_text)
        saved_vendor = saved_vendor or suggested_vendor(ocr_text)
        filename = _receipt_filename(saved_vendor, category, incurred_at, mime_type, file.filename or "")
    reviewed_items = None
    if line_items is not None:
        try:
            reviewed_items = parse_items(line_items)
        except ValueError:
            raise HTTPException(422, "Invalid receipt items") from None
        if reviewed_items and hst_rate_bps is None:
            recorded_amount = selected_total(reviewed_items)
            if recorded_amount < 0:
                raise HTTPException(422, "Selected business total cannot be negative")
            if recorded_hst is not None and recorded_hst > recorded_amount:
                raise HTTPException(422, "Business HST cannot exceed selected business total")
    if hst_rate_bps is not None:
        if not reviewed_items:
            raise HTTPException(422, "Add items before applying an HST rate")
        try:
            recorded_amount, recorded_hst = business_totals(reviewed_items, hst_rate_bps, hst_override)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    if recorded_hst is not None and recorded_amount is not None and recorded_hst > recorded_amount:
        raise HTTPException(422, "HST cannot exceed the business total")
    if manual_entry and recorded_amount is None:
        raise HTTPException(422, "Enter a total or add receipt items")
    year = str(incurred_at.year)
    drive_data: dict[str, str] = {}
    staged = file.job if isinstance(file, PreviewUpload) and file.job.get("temporary") else None
    receipt_id = staged["_id"] if staged else uuid4()
    storage_provider = "manual" if manual_entry else "gridfs"
    if not manual_entry and not staged and await onedrive.connected():
        try:
            drive_data = await receipt_sync.send(receipt_id, content, filename, mime_type, incurred_at, category)
            storage_provider = "onedrive"
        except Exception as exc:
            logging.getLogger(__name__).warning("OneDrive upload deferred (%s)", type(exc).__name__)
    queue = {}
    if storage_provider == "gridfs":
        queue = {"named_receipt": True, "onedrive_pending": True, "sync_after": utcnow()}
        if staged:
            queue["temporary"] = staged["temporary"]
        elif settings.google_drive_credentials_json and settings.google_drive_root_folder_id:
            try:
                drive = DriveStorage(settings.google_drive_credentials_json, settings.google_drive_root_folder_id)
                folders = ["Receipts", year, category.replace("_", " ").title()]
                drive_data = await asyncio.to_thread(drive.upload, content, filename, mime_type, folders)
                storage_provider = "google_drive"
            except Exception as exc:
                logging.getLogger(__name__).warning("Drive fallback unavailable (%s)", type(exc).__name__)
        else:
            # Local disk may be read-only or ephemeral in serverless deployments.
            with suppress(OSError):
                target = Path(settings.local_upload_directory) / "Receipts" / year / category
                target.mkdir(parents=True, exist_ok=True)
                path = target / f"{receipt_id.hex}-{filename}"
                await asyncio.to_thread(path.write_bytes, content)
                drive_data = {"local_path": str(path)}
                storage_provider = "local"
        await receipt_sync.bucket().upload_from_stream_with_id(receipt_id, filename, content)
    now = utcnow()
    document = {
        "_id": receipt_id, **queue, "document_type": document_type, "transaction_type": transaction_type,
        "business_activity": business_activity, "line_items": reviewed_items, "receipt_total": receipt_total,
        "hst_rate_bps": hst_rate_bps, "hst_override": hst_override if hst_rate_bps is not None else None,
        "memo": (memo or "").strip() or None,
        "business_subtotal": _business_subtotal(recorded_amount, recorded_hst),
        "purchase_kind": purchase_kind,
        "invoice_number": (invoice_number or "").strip() or None if purchase_kind == "invoice" else None,
        "category": category, "vendor": saved_vendor, "amount": recorded_amount, "hst_amount": round(recorded_hst, 2) if recorded_hst is not None else None,
        "currency": "CAD", "source_currency": source_currency, "source_total": source_total, "incurred_at": datetime.combine(incurred_at, time.min, tzinfo=timezone.utc),
        "filename": filename, "mime_type": mime_type, "size_bytes": len(content), "ocr_text": ocr_text,
        "vehicle_id": vehicle_id, "fuel_litres": fuel_litres,
        "storage_provider": storage_provider, **drive_data, "created_by": actor["_id"], "created_at": now,
        "updated_at": now, "deleted_at": None,
    }
    await get_database().receipts.insert_one(document)
    await write_audit("RECEIPT_CREATED" if manual_entry else "RECEIPT_UPLOADED", actor["_id"], document_type, document["_id"])
    if staged:
        # Commit the durable outbox before moving the cloud file. A failed move is retryable.
        with suppress(Exception):
            await receipt_sync.drain(only_id=receipt_id)
            document = await get_database().receipts.find_one({"_id": receipt_id}) or document
        document.pop("temporary", None)
    return serialize(document)


@router.post("/from-preview/{job_id}", status_code=201)
async def upload_receipt_from_preview(
    job_id: UUID, category: str = Form("other"), document_type: str = Form("receipt"),
    transaction_type: str = Form("expense"), incurred_at: date = Form(default_factory=date.today),
    amount: float | None = Form(None, ge=0, allow_inf_nan=False), vendor: str | None = Form(None), currency: str = Form("CAD"),
    source_currency: str | None = Form(None, pattern=r"^(?:[A-Z]{3}|Other)$"),
    source_total: float | None = Form(None, gt=0, allow_inf_nan=False),
    purchase_kind: Literal["unknown", "receipt", "invoice"] = Form("unknown"),
    invoice_number: str | None = Form(None, max_length=80),
    memo: str | None = Form(None, max_length=1000),
    vehicle_id: UUID | None = Form(None), fuel_litres: float | None = Form(None),
    hst_amount: float | None = Form(None, ge=0, allow_inf_nan=False),
    hst_override: float | None = Form(None, ge=0, allow_inf_nan=False),
    hst_reviewed: bool = Form(False),
    business_activity: BusinessActivity = Form(...),
    line_items: str | None = Form(None),
    hst_rate_bps: int | None = Form(None, ge=0, le=10000),
    receipt_total: float | None = Form(None, ge=0, allow_inf_nan=False),
    ocr_text_override: str | None = Form(None),
    actor: dict = Depends(require_permission("RECEIPTS_CREATE")),
):
    await business_activities.validate(get_database(), business_activity)
    await _validate(category, document_type, transaction_type)
    db = get_database()
    job = await db.ocr_preview_jobs.find_one_and_update(
        {"_id": job_id, "document_type": "receipt", "created_by": actor["_id"], "status": {"$in": ["completed", "failed"]}},
        {"$set": {"status": "confirming", "updated_at": utcnow()}},
        return_document=ReturnDocument.BEFORE,
    )
    if not job:
        raise HTTPException(409, "Receipt preview is not ready or is already being confirmed")
    bucket = AsyncIOMotorGridFSBucket(db, bucket_name="ocr_preview_uploads")
    try:
        content = await read_preview(job, bucket)
        reviewed_text = ocr_text_override
        if reviewed_text is None:
            reviewed_text = str(job.get("result", {}).get("ocr_text", ""))
        upload = PreviewUpload(
            file=BytesIO(content), filename=job["filename"], size=len(content),
            headers=Headers({"content-type": job["mime_type"]}),
        )
        upload.job = job
        saved = await upload_receipt(
            file=upload, manual_entry=False, category=category, document_type=document_type,
            transaction_type=transaction_type, incurred_at=incurred_at, amount=amount,
            vendor=vendor, memo=memo, currency=currency,
            source_currency=source_currency, source_total=source_total,
            purchase_kind=purchase_kind, invoice_number=invoice_number,
            vehicle_id=vehicle_id, fuel_litres=fuel_litres,
            business_activity=business_activity, hst_amount=hst_amount, hst_reviewed=hst_reviewed,
            ocr_text_override=reviewed_text, line_items=line_items, receipt_total=receipt_total,
            hst_rate_bps=hst_rate_bps, hst_override=hst_override, actor=actor,
        )
    except Exception:
        await db.ocr_preview_jobs.update_one(
            {"_id": job_id, "status": "confirming"},
            {"$set": {"status": job["status"], "updated_at": utcnow()}},
        )
        raise
    # Keep a cleanup record until the preview bytes are removed. The confirmed
    # receipt now owns any staged OneDrive file.
    await db.ocr_preview_jobs.update_one(
        {"_id": job_id, "status": "confirming"},
        {"$set": {"status": "discarding", "expires_at": utcnow() + timedelta(minutes=1)},
         "$unset": {"temporary": ""}},
    )
    await purge_preview({"_id": job_id, "gridfs_file_id": job["gridfs_file_id"]})
    return saved


@router.get("")
async def list_receipts(year: int | None = None, category: str | None = None, document_type: str | None = None, business_activity: BusinessActivity | None = None,
                        actor: dict = Depends(require_permission("RECEIPTS_READ"))):
    query = visible_receipts(actor)
    if business_activity is not None:
        await business_activities.validate(get_database(), business_activity)
        query.update(_activity_filter(business_activity))
    if year:
        query["incurred_at"] = {"$gte": datetime(year, 1, 1, tzinfo=timezone.utc), "$lt": datetime(year + 1, 1, 1, tzinfo=timezone.utc)}
    if category:
        query["category"] = category
    if document_type and document_type != "receipt":
        raise HTTPException(422, "Document type must be receipt")
    db = get_database()
    items = []
    labels = await receipt_categories.labels(db)
    async for item in db.receipts.find(query).sort("incurred_at", -1):
        if item.get("currency") in ("CHF", None, ""):
            item["currency"] = "CAD"
        item.pop("temporary", None)
        item.pop("vending_reviews", None)
        item["category_label"] = labels.get(item.get("category"))
        item["business_subtotal"] = _business_subtotal(item.get("amount"), item.get("hst_amount"))
        items.append(item)
    # Use the built-in _id index and only return the current user's drafts.
    by_key = {f"{actor['_id']}:{item['_id']}": item for item in items}
    async for draft in db.receipt_review_drafts.find({"_id": {"$in": list(by_key)}}):
        item = by_key[draft["_id"]]
        if draft["version"] == item.get("items_updated_at"):
            item["review_draft"] = draft["review"]
    return [serialize(item) for item in items]


def _resolve_local_file(local_path: str | None) -> Path | None:
    if not local_path:
        return None
    p = Path(local_path)
    if p.is_file():
        return p
    from app.config import BACKEND_ROOT
    candidate = BACKEND_ROOT / local_path
    if candidate.is_file():
        return candidate
    candidate2 = BACKEND_ROOT / settings.local_upload_directory / p.name
    if candidate2.is_file():
        return candidate2
    return None


@router.get("/{receipt_id}/file")
async def download_receipt_file(receipt_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_READ"))):
    query = {"_id": receipt_id, **visible_receipts(actor)}
    document = await get_database().receipts.find_one(query)
    if document is None:
        raise HTTPException(404, "Document not found")
    if document.get("storage_provider") == "manual":
        raise HTTPException(404, "Manual entry has no attached file")
    if document.get("onedrive_pending"):
        try:
            content = await receipt_sync.read_file(receipt_id)
            return Response(content, media_type=document["mime_type"], headers={"Cache-Control": "private, no-store"})
        except (NoFile, CorruptGridFile):
            # Sync may have committed the remote ID and removed the copy during this request.
            document = await get_database().receipts.find_one(
                {**query, "storage_provider": "onedrive"})
            if not document:
                raise HTTPException(503, "Receipt image temporarily unavailable") from None
    if document.get("storage_provider") == "onedrive":
        content = await onedrive.download(document["drive_id"], document["file_id"])
        return Response(content, media_type=document.get("mime_type") or "application/octet-stream",
                        headers={"Content-Disposition": 'inline; filename="' + _safe_filename(document.get("filename") or "receipt") + '"', "Cache-Control": "private, no-store"})
    if document.get("storage_provider") == "google_drive" or document.get("web_url"):
        web_url = document.get("web_url")
        if web_url:
            return RedirectResponse(web_url, status_code=307)
    resolved = _resolve_local_file(document.get("local_path"))
    if resolved:
        return FileResponse(resolved, media_type=document.get("mime_type") or "application/octet-stream",
                            filename=document.get("filename") or "receipt",
                            content_disposition_type="inline")
    if document.get("web_url"):
        return RedirectResponse(document["web_url"], status_code=307)
    raise HTTPException(404, "Receipt file is no longer available on disk")




















@router.patch("/{receipt_id}")
async def update_receipt(receipt_id: UUID, payload: ReceiptUpdate, actor: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    changes = payload.model_dump(exclude_none=True)
    if "business_activity" in changes:
        await business_activities.validate(get_database(), changes["business_activity"])
    if "memo" in payload.model_fields_set:
        changes["memo"] = (payload.memo or "").strip() or None
    if "hst_amount" in payload.model_fields_set:
        changes["hst_amount"] = payload.hst_amount
    if "line_items" in changes or "hst_rate_bps" in changes or "hst_override" in changes:
        if not changes.get("line_items") or "hst_rate_bps" not in changes:
            raise HTTPException(422, "Provide receipt items and an HST rate together")
        try:
            changes["hst_override"] = payload.hst_override
            changes["amount"], changes["hst_amount"] = business_totals(
                changes["line_items"], changes["hst_rate_bps"], payload.hst_override
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    if "category" in changes:
        await receipt_categories.validate_category(get_database(), changes["category"])
    if "transaction_type" in changes and changes["transaction_type"] not in {"expense", "income"}:
        raise HTTPException(422, "Invalid transaction type")
    if isinstance(changes.get("incurred_at"), date):
        changes["incurred_at"] = datetime.combine(changes["incurred_at"], time.min, tzinfo=timezone.utc)
    converting = bool({"source_currency", "source_total", "receipt_total"} & changes.keys())
    if converting and (not payload.source_currency or payload.source_currency == "CAD" or not payload.source_total
                       or not payload.receipt_total or changes.get("amount") is None or changes.get("hst_amount") is None):
        raise HTTPException(422, "Provide the original charge, CAD total and Canadian HST")
    if "business_subtotal" in changes and ("amount" in changes or converting):
        raise HTTPException(422, "Provide either the subtotal or the total")
    if {"business_subtotal", "hst_amount", "amount"} & changes.keys():
        current = await get_database().receipts.find_one({"_id": receipt_id, "document_type": "receipt", "deleted_at": None})
        if current is None:
            raise HTTPException(404, "Receipt not found")
        if converting:
            if current.get("currency") != payload.source_currency:
                raise HTTPException(409, "Currency changed. Reload the receipt before converting.")
            if current.get("line_items") and not changes.get("line_items"):
                raise HTTPException(422, "Convert the receipt items to CAD as well")
            changes["currency"] = "CAD"
        if current.get("hst_rate_bps") is not None and "line_items" not in changes:
            raise HTTPException(422, "Edit the business items and HST rate to change this total")
        tax = changes.get("hst_amount", current.get("hst_amount"))
        if "business_subtotal" in changes:
            if current.get("line_items"):
                raise HTTPException(422, "Adjust the selected items to change their subtotal")
            subtotal = Decimal(str(changes["business_subtotal"]))
            changes["amount"] = float((subtotal + Decimal(str(tax or 0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        total = changes.get("amount", current.get("amount"))
        if tax is not None and total is not None and tax > total:
            raise HTTPException(422, "HST cannot exceed the receipt total")
        if changes.get("hst_amount") is not None:
            changes["hst_amount"] = round(changes["hst_amount"], 2)
        changes["business_subtotal"] = _business_subtotal(total, changes.get("hst_amount", tax))
    changes["updated_at"] = utcnow()
    if "line_items" in changes:
        changes["items_updated_at"] = changes["updated_at"]
    match = {"_id": receipt_id, "document_type": "receipt", "deleted_at": None}
    if converting:
        match["currency"] = payload.source_currency
    item = await get_database().receipts.find_one_and_update(match, {"$set": changes}, return_document=ReturnDocument.AFTER)
    if not item:
        raise HTTPException(404, "Receipt not found")
    if "line_items" in changes:
        await get_database().receipt_review_drafts.delete_one({"_id": f"{actor['_id']}:{receipt_id}"})
    audit_changes = dict(changes)
    if "memo" in audit_changes:
        audit_changes["memo"] = "updated" if changes["memo"] else "cleared"
    await write_audit("RECEIPT_UPDATED", actor["_id"], "receipt", receipt_id, audit_changes)
    item["business_subtotal"] = _business_subtotal(item.get("amount"), item.get("hst_amount"))
    item.pop("temporary", None)
    item.pop("vending_reviews", None)
    return serialize(item)


@router.delete("/{receipt_id}")
async def delete_receipt(receipt_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_DELETE"))):
    result = await get_database().receipts.update_one({"_id": receipt_id, "document_type": "receipt", "deleted_at": None}, {"$set": {"deleted_at": utcnow()}})
    if not result.matched_count:
        raise HTTPException(404, "Receipt not found")
    await write_audit("RECEIPT_DELETED", actor["_id"], "receipt", receipt_id)
    return {"success": True}


@router.get("/reports/summary")
async def receipt_summary(year: int | Literal["all"] = date.today().year, currency: str | None = None, business_activity: BusinessActivity | None = None,
                          _: dict = Depends(require_permission("RECEIPTS_READ_ALL"))):
    if year != "all" and (year < 1900 or year > 9998):
        raise HTTPException(422, "Year must be between 1900 and 9998")
    match = {"deleted_at": None, "document_type": "receipt"}
    if business_activity is not None:
        await business_activities.validate(get_database(), business_activity)
        match.update(_activity_filter(business_activity))
    if year != "all":
        start, end = datetime(year, 1, 1, tzinfo=timezone.utc), datetime(year + 1, 1, 1, tzinfo=timezone.utc)
        match["incurred_at"] = {"$gte": start, "$lt": end}
    items = [item async for item in get_database().receipts.find(match)]
    hst_paid = hst_collected = Decimal("0")
    hst_missing = hst_non_cad = 0
    income = expenses = 0.0
    labels = await receipt_categories.labels(get_database())
    categories = {name: 0.0 for name in sorted(labels)}
    month_totals = {value: {"income": 0.0, "expenses": 0.0} for value in range(1, 13)}
    week_totals: dict[int, dict[str, float]] = {}
    year_totals: dict[int, dict[str, float]] = {}
    for item in items:
        expense = item.get("transaction_type") != "income"
        tax = item.get("hst_amount")
        if (item.get("currency") or "CAD") not in {"CAD", "CHF"}:
            hst_non_cad += 1
            continue
        elif tax is None:
            if expense:
                hst_missing += 1
        elif expense:
            hst_paid += Decimal(str(tax))
        else:
            hst_collected += Decimal(str(tax))
        if item.get("amount") is None:
            continue
        # Derive from gross for older receipts too. Never subtract HST twice.
        amount = _business_subtotal(item["amount"], tax)
        bucket = "income" if item.get("transaction_type") == "income" else "expenses"
        if bucket == "income":
            income += amount
        else:
            expenses += amount
            category = item.get("category")
            if category in categories:
                categories[category] = round(categories[category] + amount, 2)
        incurred_at = item["incurred_at"]
        week = incurred_at.isocalendar().week
        for period in (
            month_totals[incurred_at.month],
            week_totals.setdefault(week, {"income": 0.0, "expenses": 0.0}),
            year_totals.setdefault(incurred_at.year, {"income": 0.0, "expenses": 0.0}),
        ):
            period[bucket] = round(period[bucket] + amount, 2)
    months = [{"month": value, **month_totals[value]} for value in range(1, 13)]
    weeks = [{"week": value, **week_totals[value]} for value in sorted(week_totals)]
    years = [{"year": value, **year_totals[value]} for value in sorted(year_totals)]
    return {"year": year, "business_activity": business_activity,
            "currency": "CAD", "currencies": ["CAD"], "mixed_currency": False,
            "income": round(income, 2), "expenses": round(expenses, 2),
            "hst_paid": float(round(hst_paid, 2)), "hst_collected": float(round(hst_collected, 2)),
            "hst_missing_receipts": hst_missing, "hst_non_cad_receipts": hst_non_cad,
            "profit_loss": round(income - expenses, 2), "categories": categories, "category_labels": labels,
            "months": months if year != "all" else [], "weeks": weeks if year != "all" else [], "years": years}
