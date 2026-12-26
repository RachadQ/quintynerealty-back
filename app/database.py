from contextlib import suppress
from typing import Any
from uuid import uuid4

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING, IndexModel
from pymongo.errors import OperationFailure

from app.config import get_settings
from app.models import utcnow
from app.services.receipt_categories import ensure_categories
from app.services.room_types import ensure_room_types

_client: AsyncIOMotorClient[Any] | None = None
_database: AsyncIOMotorDatabase[Any] | None = None


class DatabaseUnavailableError(RuntimeError):
    """Raised when a request cannot access the required MongoDB database."""


async def connect_database() -> bool:
    global _client, _database
    settings = get_settings()
    _client = AsyncIOMotorClient(
        settings.mongodb_uri,
        uuidRepresentation="standard",
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
        maxPoolSize=50,
        minPoolSize=1,
        retryWrites=True,
    )
    try:
        await _client.admin.command("ping")
        # The database name is part of MONGODB_URI (for example, /quintyne_realty_inc).
        # Keeping one source of truth prevents connecting to the right cluster
        # while accidentally selecting the wrong database.
        _database = _client.get_default_database()
        await ensure_indexes(_database)
    except Exception:
        _client.close()
        _client = None
        _database = None
        raise
    return True


async def close_database() -> None:
    global _client, _database
    if _client:
        _client.close()
    _client = None
    _database = None


def get_database() -> AsyncIOMotorDatabase[Any]:
    if _database is None:
        raise DatabaseUnavailableError("MongoDB is unavailable")
    return _database


def database_is_available() -> bool:
    return _database is not None


async def remove_login_history(db: AsyncIOMotorDatabase[Any]) -> None:
    # Login-history removal requested by the owner. Keep business audit events and
    # token revocations; remove only authentication history and presence timestamps.
    await db.login_activity_logs.delete_many({})
    await db.audit_logs.delete_many({"action": {"$in": ["LOGIN", "LOGOUT"]}})
    await db.users.update_many({}, {"$unset": {"last_login_at": "", "last_activity_at": ""}})


async def ensure_employee_role(db: AsyncIOMotorDatabase[Any]) -> None:
    await _ensure_system_role(db, "EMPLOYEE", "Employee", "RECEIPTS_READ")
    await _ensure_system_role(db, "EMPLOYEE_CLEANER", "Employee - Cleaner", "CLEANING_SUBMIT")


async def _ensure_system_role(db: AsyncIOMotorDatabase[Any], code: str, name: str, permission: str) -> None:
    now = utcnow()
    result = await db.roles.update_one({"code": code}, {"$setOnInsert": {
        "_id": uuid4(), "name": name, "permissions": [permission],
        "is_active": True, "is_system_role": True, "created_by": None,
        "created_at": now, "updated_at": now,
    }}, upsert=True)
    if result.upserted_id is not None:
        await db.audit_logs.insert_one({
            "action": "ROLE_CREATED", "actor_id": None, "resource": "role",
            "resource_id": str(result.upserted_id), "changes": {},
            "metadata": {"code": code}, "created_at": now,
        })


async def ensure_indexes(db: AsyncIOMotorDatabase[Any]) -> None:
    await db.users.create_indexes([
        IndexModel([("email", ASCENDING)], unique=True),
        IndexModel([("is_active", ASCENDING), ("deleted_at", ASCENDING)]),
    ])
    await db.roles.create_indexes([
        IndexModel([("code", ASCENDING)], unique=True),
        IndexModel([("is_active", ASCENDING)]),
    ])
    await db.audit_logs.create_index([("created_at", DESCENDING)])
    await remove_login_history(db)
    await db.onedrive_callbacks.create_index("expires_at", expireAfterSeconds=0)
    await db.revoked_tokens.create_index("expires_at", expireAfterSeconds=0)
    await ensure_employee_role(db)
    await ensure_categories(db)
    await ensure_room_types(db)
    await db.cleaning_visits.create_indexes([
        IndexModel([("cleaner_id", ASCENDING), ("house_id", ASCENDING)], unique=True,
                   partialFilterExpression={"status": "in_progress"}),
        IndexModel([("members", ASCENDING), ("house_id", ASCENDING)], unique=True,
                   partialFilterExpression={"status": "in_progress", "members": {"$exists": True}}),
        IndexModel([("status", ASCENDING), ("started_at", -1)]),
        IndexModel([("submitted_at", -1)]),
    ])
    await db.receipts.create_indexes([
        IndexModel([("created_by", ASCENDING), ("deleted_at", ASCENDING), ("document_type", ASCENDING),
                    ("incurred_at", DESCENDING)]),
        IndexModel([("created_by", ASCENDING), ("deleted_at", ASCENDING), ("document_type", ASCENDING),
                    ("updated_at", DESCENDING)]),
        IndexModel([("deleted_at", ASCENDING), ("document_type", ASCENDING), ("updated_at", DESCENDING)]),
        IndexModel([("outbox_cleanup", ASCENDING)], sparse=True),
        IndexModel([("onedrive_pending", ASCENDING), ("deleted_at", ASCENDING), ("sync_after", ASCENDING)]),
        IndexModel([("deleted_at", ASCENDING), ("incurred_at", DESCENDING)]),
        IndexModel([("deleted_at", ASCENDING), ("document_type", ASCENDING), ("category", ASCENDING),
                    ("incurred_at", DESCENDING)]),
        IndexModel([("deleted_at", ASCENDING), ("link_type", ASCENDING), ("link_id", ASCENDING),
                    ("incurred_at", DESCENDING)]),
        IndexModel([("created_by", ASCENDING), ("created_at", DESCENDING)]),
        IndexModel([("vehicle_id", ASCENDING), ("deleted_at", ASCENDING), ("document_type", ASCENDING),
                    ("category", ASCENDING)]),
        IndexModel([("deleted_at", ASCENDING), ("document_type", ASCENDING), ("incurred_at", DESCENDING),
                    ("currency", ASCENDING)]),
    ])
    await db.receipts.create_index([("deleted_at", ASCENDING), ("document_type", ASCENDING),
                                    ("business_activity", ASCENDING), ("incurred_at", DESCENDING)])
    await db.vending_products.create_index([("deleted_at", ASCENDING), ("name", ASCENDING)])
    await db.vending_machines.create_index([("deleted_at", ASCENDING), ("name", ASCENDING)])
    await db.vehicles.create_indexes([
        IndexModel([("deleted_at", ASCENDING), ("name", ASCENDING)]),
        IndexModel([("deleted_at", ASCENDING), ("is_default", ASCENDING)]),
    ])
    await db.vehicle_trips.create_index([("vehicle_id", ASCENDING), ("deleted_at", ASCENDING), ("occurred_at", DESCENDING)])
    await db.vehicle_trips.create_index([("deleted_at", ASCENDING), ("occurred_at", DESCENDING),
                                         ("created_at", DESCENDING), ("_id", DESCENDING)])
    await db.vehicle_trips.create_index([("deleted_at", ASCENDING), ("start_location", ASCENDING), ("end_location", ASCENDING)])
    # Cleanup must remove both GridFS files and chunks, so application code owns
    # expiration instead of MongoDB's document-only TTL deletion.
    preview_indexes = await db.ocr_preview_jobs.index_information()
    if "expireAfterSeconds" in preview_indexes.get("expires_at_1", {}):
        with suppress(OperationFailure):
            await db.ocr_preview_jobs.drop_index("expires_at_1")
    await db.ocr_preview_jobs.create_indexes([
        IndexModel([("status", ASCENDING), ("created_at", ASCENDING)]),
        IndexModel([("created_by", ASCENDING), ("created_at", DESCENDING)]),
        IndexModel([("expires_at", ASCENDING)]),
    ])
    with suppress(Exception):
        await db.receipts.update_many({"currency": "CHF"}, {"$set": {"currency": "CAD"}})
        await db.jobs.update_many({"budget_currency": "CHF"}, {"$set": {"budget_currency": "CAD"}})
