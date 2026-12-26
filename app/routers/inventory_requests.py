"""Supply requests for Airbnb houses, independent of financial records."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.audit import write_audit
from app.database import get_database
from app.models import serialize, utcnow
from app.security import get_current_user, user_permissions

router = APIRouter(prefix="/airbnb/inventory-requests", tags=["Airbnb"])


class InventoryRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    id: UUID
    house_id: UUID
    room: int | None = Field(default=None, ge=0)
    item: str = Field(min_length=1, max_length=120)
    quantity: int = Field(ge=1, le=9999, strict=True)
    notes: str = Field(default="", max_length=500)


@router.get("")
async def list_requests(user=Depends(get_current_user)):
    grants = await user_permissions(user)
    scope = {}
    if not user.get("is_super_admin") and "CLEANING_REVIEW" not in grants:
        if "CLEANING_SUBMIT" not in grants:
            raise HTTPException(403, "You cannot view inventory requests.")
        scope["requested_by"] = user["_id"]
    requests = get_database().inventory_requests
    pending = requests.find({**scope, "status": "pending"}).sort("created_at", -1)
    recent = requests.find({**scope, "status": "fulfilled"}).sort("fulfilled_at", -1).limit(100)
    return [serialize(row) async for row in pending] + [serialize(row) async for row in recent]


@router.post("")
async def request_item(data: InventoryRequest, user=Depends(get_current_user)):
    if not user.get("is_super_admin") and "CLEANING_SUBMIT" not in await user_permissions(user):
        raise HTTPException(403, "You cannot request inventory items.")
    db = get_database()
    house = await db.cleaning_houses.find_one({"_id": data.house_id})
    if not house:
        raise HTTPException(404, "House not found. Refresh the house list.")
    room = {}
    if data.room is not None:
        if data.room >= len(house["rooms"]):
            raise HTTPException(422, "Choose a room in this house.")
        room = house["rooms"][data.room]
    row = dict(_id=data.id, **data.model_dump(exclude={"id"}), house_name=house["name"],
               room_name=room.get("name"), floor=room.get("floor"),
               requested_by=user["_id"], requester=user["full_name"],
               status="pending", created_at=utcnow())
    try:
        await db.inventory_requests.insert_one(row)
    except DuplicateKeyError:
        existing = await db.inventory_requests.find_one({
            "_id": data.id, "requested_by": user["_id"], **data.model_dump(exclude={"id"})})
        if existing:
            return serialize(existing)
        raise HTTPException(409, "Request already saved. Refresh to check the details.")
    await write_audit("INVENTORY_REQUESTED", user["_id"], "inventory_request", data.id)
    return serialize(row)


@router.post("/{request_id}/fulfill")
async def fulfill_request(request_id: UUID, user=Depends(get_current_user)):
    if not user.get("is_super_admin"):
        raise HTTPException(403, "Only a super administrator can mark an item supplied.")
    requests = get_database().inventory_requests
    row = await requests.find_one_and_update(
        {"_id": request_id, "status": "pending"},
        {"$set": {"status": "fulfilled", "fulfilled_at": utcnow(), "fulfilled_by": user["_id"]}},
        return_document=ReturnDocument.AFTER)
    if not row:
        raise HTTPException(409, "Request is no longer pending. Refresh the list.")
    await write_audit("INVENTORY_FULFILLED", user["_id"], "inventory_request", request_id)
    return serialize(row)
