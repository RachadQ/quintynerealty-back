"""Shared receipt categories. Stable IDs also serve as storage folder names."""
import re
import unicodedata

from fastapi import HTTPException
from pymongo import UpdateOne
from pymongo.errors import DuplicateKeyError

from app.models import utcnow

DEFAULTS = {
    "gas": "Gas",
    "client_meals": "Restaurant / client expenses",
    "maintenance": "Maintenance",
    "job_expense": "Business expenses",
    "other": "Other",
}


async def ensure_categories(db):
    await db.receipt_categories.bulk_write([
        UpdateOne({"_id": key}, {"$setOnInsert": {"label": label}}, upsert=True)
        for key, label in DEFAULTS.items()
    ], ordered=False)


def category_key(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\W_]+", "_", normalized).strip("_")


async def labels(db):
    result = dict(DEFAULTS)
    async for row in db.receipt_categories.find({}, {"label": 1}).sort("label", 1):
        result[row["_id"]] = row["label"]
    return result


async def validate_category(db, key: str):
    if key in DEFAULTS:
        return
    if not re.fullmatch(r"[\w]{1,80}", key) or not await db.receipt_categories.find_one({"_id": key}, {"_id": 1}):
        raise HTTPException(422, "Select an existing receipt category or create one first.")


async def create_category(db, name: str, actor_id):
    label = " ".join(name.split())
    key = category_key(label)
    if not key:
        raise HTTPException(422, "Include at least one letter or number in the category name.")
    if len(key) > 80 or len(key.encode()) > 180:
        raise HTTPException(422, "Enter a shorter category name containing letters or numbers.")
    if key in DEFAULTS or key in {category_key(label) for label in DEFAULTS.values()}:
        raise HTTPException(409, "That category already exists. Select it from the list.")
    if re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", key):
        raise HTTPException(422, "Choose another name for this category.")
    try:
        await db.receipt_categories.insert_one({
            "_id": key, "label": label, "created_by": actor_id, "created_at": utcnow(),
        })
    except DuplicateKeyError:
        raise HTTPException(409, "That category already exists. Select it from the list.") from None
    return {"id": key, "label": label}
