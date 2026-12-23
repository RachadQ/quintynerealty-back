"""Shared business types for receipts and reporting."""
import re

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app.models import utcnow
from app.services.receipt_categories import category_key

DEFAULTS = {
    "vending_machine": "Vending machines",
    "third_party_sales": "Third-party sales",
    "rentals": "Rentals",
    "other": "Other",
}


async def choices(db):
    rows = [{"id": key, "label": label} for key, label in DEFAULTS.items()]
    async for row in db.business_activities.find({}, {"label": 1}).sort("_id", 1):
        rows.append({"id": row["_id"], "label": row["label"]})
    return rows


async def validate(db, key: str):
    if key in DEFAULTS:
        return
    if not re.fullmatch(r"custom_\w{1,80}", key) or not await db.business_activities.find_one({"_id": key}, {"_id": 1}):
        raise HTTPException(422, "Select an existing business type.")


async def create(db, name: str, actor_id):
    label = " ".join(name.split())
    slug = category_key(label)
    if not slug or len(slug) > 80:
        raise HTTPException(422, "Use a short business name with letters or numbers.")
    duplicate = "That business type already exists. Select it from the list."
    if slug in DEFAULTS or slug in {category_key(value) for value in DEFAULTS.values()}:
        raise HTTPException(409, duplicate)
    # The unique _id index also prevents concurrent duplicate creates.
    key = "custom_" + slug
    try:
        await db.business_activities.insert_one({
            "_id": key, "label": label, "created_by": actor_id, "created_at": utcnow(),
        })
    except DuplicateKeyError:
        raise HTTPException(409, duplicate) from None
    return {"id": key, "label": label}
