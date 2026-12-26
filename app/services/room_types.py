"""Stable identities for shared Airbnb room types across renames and soft deletion."""
from uuid import uuid4

from fastapi import HTTPException
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.models import utcnow

DEFAULT_LABELS = {"other": "Other room", "bedroom": "Bedroom", "washroom": "Washroom"}
BUILT_INS = set(DEFAULT_LABELS)


async def ensure_room_types(db):
    # Older rows used the original case-folded name as their immutable Mongo ID.
    types = db.cleaning_room_types
    await types.create_index("key", unique=True, partialFilterExpression={"key": {"$type": "string"}})
    await types.update_many({"key": {"$exists": False}, "deleted_at": None},
                            [{"$set": {"key": "$_id"}}])
    # Default codes carry link semantics. Only their visible names and availability change.
    for code, label in DEFAULT_LABELS.items():
        await types.update_one({"_id": code}, {"$setOnInsert": {
            "system": True, "name": label, "key": label.casefold()}}, upsert=True)
    # Some houses predate the shared picker. Never revive deleted or renamed rows.
    legacy = db.cleaning_houses.aggregate([
        {"$unwind": "$rooms"},
        {"$match": {"rooms.kind_id": {"$exists": False}, "rooms.kind": {"$nin": list(BUILT_INS)}}},
        {"$group": {"_id": "$rooms.kind"}},
    ])
    async for item in legacy:
        name = item["_id"]
        if not name or name in BUILT_INS:
            continue
        key = name.casefold()
        if not await types.find_one({"key": key}):
            await types.update_one({"_id": key}, {"$setOnInsert": {"name": name, "key": key}}, upsert=True)


async def create(db, name, actor):
    key = name.casefold()
    row = {"_id": str(uuid4()), "name": name, "key": key, "created_by": actor, "created_at": utcnow()}
    try:
        await db.cleaning_room_types.insert_one(row)
        return row, True
    except DuplicateKeyError:
        existing = await db.cleaning_room_types.find_one({"key": key})
        if not existing:
            raise HTTPException(409, "Room types changed. Refresh and try again.")
        return existing, False


async def change(db, current, replacement, actor):
    if replacement:
        reserved = replacement.casefold()
        if reserved == "other room":
            reserved = "other"
        if reserved in BUILT_INS and reserved != current:
            raise HTTPException(409, "That name belongs to a built-in room type.")
    target = {"key": current.casefold(), "name": current}
    if current in BUILT_INS:
        target = {"_id": current, "system": True, "deleted_at": None}
    changes = {"updated_by": actor, "updated_at": utcnow()}
    if replacement:
        changes.update(name=replacement, key=replacement.casefold())
    else:
        changes.update(deleted_at=utcnow(), key=None)
    try:
        row = await db.cleaning_room_types.find_one_and_update(
            target, {"$set": changes},
            return_document=ReturnDocument.AFTER)
    except DuplicateKeyError:
        raise HTTPException(409, "That room type already exists.") from None
    if not row:
        raise HTTPException(409, "Room type changed. Refresh and try again.")
    return row


async def restore_default(db, code, actor):
    label = DEFAULT_LABELS[code]
    row = await db.cleaning_room_types.find_one_and_update(
        {"_id": code, "system": True, "deleted_at": {"$ne": None}},
        {"$set": {"key": label.casefold(), "name": label, "updated_by": actor, "updated_at": utcnow()},
         "$unset": {"deleted_at": ""}}, return_document=ReturnDocument.AFTER)
    if row:
        return row, True
    row = await db.cleaning_room_types.find_one({"_id": code, "system": True})
    if not row:
        raise HTTPException(409, "Room types unavailable. Refresh and try again.")
    return row, False


async def bind_rooms(db, rooms):
    custom = [room for room in rooms if room["kind"] not in BUILT_INS]
    if not custom:
        return
    keys = list({room["kind"].casefold() for room in custom})
    rows = db.cleaning_room_types.find({"key": {"$in": keys}})
    by_key = {row["key"]: row async for row in rows}
    for room in custom:
        row = by_key.get(room["kind"].casefold())
        if not row:
            raise HTTPException(409, "Room type changed. Refresh and choose a current type.")
        room["kind_id"] = row["_id"]
        room["kind"] = row["name"]


async def resolve_rooms(db, houses):
    """Resolve current labels on reads. Completed visit snapshots stay unchanged."""
    rooms = [room for house in houses for room in house["rooms"]
             if room.get("kind", "other") not in BUILT_INS]
    if not rooms:
        return
    pairs = [(room, room.pop("kind_id", room["kind"].casefold())) for room in rooms]
    ids = list({key for _, key in pairs})
    rows = db.cleaning_room_types.find({"_id": {"$in": ids}, "deleted_at": None})
    labels = {row["_id"]: row["name"] async for row in rows}
    for room, key in pairs:
        if key not in labels:
            # Preserve deleted types' tasks locally without sharing them with unrelated rooms.
            room["type_task_count"] = 0
        room["kind"] = labels.get(key, "other")
