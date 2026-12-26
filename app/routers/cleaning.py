"""Reusable house checklists and completed Airbnb visits."""
import asyncio
from typing import Annotated
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from fastapi.concurrency import run_in_threadpool
from app.services import cleaning_photos, onedrive
from app.config import get_settings
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.audit import write_audit
from app.database import get_database
from app.models import serialize, utcnow
from app.security import get_current_user, user_permissions

router = APIRouter(prefix="/cleaning", tags=["cleaning"])
# Bound memory use when opening an older house with many uncached photos.
_thumbnail_slots = asyncio.Semaphore(2)
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Task = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


RoomKind = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class RoomTypeInput(BaseModel):
    name: RoomKind


class Room(BaseModel):
    floor: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    kind: RoomKind = "other"
    washroom: int | None = Field(default=None, ge=0)
    name: Name
    tasks: list[Task] = Field(max_length=50)

    @field_validator("kind")
    @classmethod
    def normalize_kind(cls, value):
        label = " ".join(value.split())
        key = label.lower()
        if key in {"other", "other room"}:
            return "other"
        return key if key in {"bedroom", "washroom"} else label


class House(BaseModel):
    shared_tasks: list[Task] = Field(default_factory=list, max_length=50)
    name: Name
    rooms: list[Room] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def validate_checklists(self):
        if self.shared_tasks and not self.rooms:
            raise ValueError("Add a room before adding shared tasks.")
        for room in self.rooms:
            if not 1 <= len(self.shared_tasks) + len(room.tasks) <= 50:
                raise ValueError("Each room needs 1 to 50 tasks including shared tasks.")
            target = room.washroom
            if target is not None and (room.kind != "bedroom" or target >= len(self.rooms)
                                       or self.rooms[target].kind != "washroom"):
                raise ValueError("Bedrooms can only link to a washroom in this house.")
        return self


class HouseEdit(House):
    revision: int = Field(ge=0)


class Visit(BaseModel):
    revision: int = Field(default=0, ge=0)
    photos: dict[int, UUID] = Field(default_factory=dict, max_length=40)
    id: UUID
    completed: list[int] = Field(max_length=2000)


async def check(user, *grants):
    if not user.get("is_super_admin") and not set(grants).intersection(await user_permissions(user)):
        raise HTTPException(403, "You do not have access to this cleaning action.")


@router.get("/room-types")
async def room_types(user=Depends(get_current_user)):
    await check(user)
    rows = get_database().cleaning_room_types.find({}, {"name": 1}).sort("_id", 1)
    return [row["name"] async for row in rows]


@router.post("/room-types")
async def add_room_type(data: RoomTypeInput, user=Depends(get_current_user)):
    await check(user)
    name = Room.normalize_kind(data.name)
    if name in {"other", "bedroom", "washroom"}:
        return {"name": name}
    key = name.casefold()
    # Use the unique MongoDB key so concurrent additions and retries agree.
    collection = get_database().cleaning_room_types
    previous = await collection.find_one_and_update(
        {"_id": key},
        {"$setOnInsert": {"name": name, "created_by": user["_id"], "created_at": utcnow()}},
        upsert=True, return_document=ReturnDocument.BEFORE)
    if previous:
        return {"name": previous["name"]}
    await write_audit("ROOM_TYPE_CREATED", user["_id"], "cleaning_room_type", key)
    return {"name": name}


@router.get("/houses")
async def houses(user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT", "CLEANING_REVIEW")
    return [serialize(h) async for h in get_database().cleaning_houses.find().sort("name", 1)]


@router.post("/houses")
async def create_house(data: House, user=Depends(get_current_user)):
    await check(user)
    house = dict(_id=uuid4(), **data.model_dump())
    await get_database().cleaning_houses.insert_one(house)
    await write_audit("HOUSE_CREATED", user["_id"], "cleaning_house", house["_id"])
    return serialize(house)


def checklist_snapshot(house):
    return {"name": house["name"], "rooms": house["rooms"], "shared_tasks": house.get("shared_tasks", [])}


@router.patch("/houses/{house_id}")
async def edit_house(house_id: UUID, data: HouseEdit, user=Depends(get_current_user)):
    await check(user)
    db = get_database()
    house = await db.cleaning_houses.find_one({"_id": house_id})
    if not house:
        raise HTTPException(404, "House not found.")
    conflict = "House changed. Refresh and reopen it before editing."
    if house.get("revision", 0) != data.revision:
        raise HTTPException(409, conflict)
    # OneDrive references and visit photos use stable room positions.
    if len(data.rooms) < len(house["rooms"]):
        raise HTTPException(422, "Saved rooms cannot be removed.")
    changes = data.model_dump()
    changes["revision"] += 1
    for i, room in enumerate(house["rooms"]):
        if room.get("photo"):
            changes["rooms"][i]["photo"] = room["photo"]
    # Visits created before editable houses used the live template.
    if not data.revision and house["rooms"]:
        await db.cleaning_visits.update_many(
            {"house_id": house_id, "checklist": {"$exists": False}},
            {"$set": {"checklist": checklist_snapshot(house)}})
    updated = await db.cleaning_houses.find_one_and_update(
        {"_id": house_id, "revision": house.get("revision"), "rooms": house["rooms"]},
        {"$set": changes}, return_document=ReturnDocument.AFTER)
    if not updated:
        raise HTTPException(409, conflict)
    await write_audit("HOUSE_UPDATED", user["_id"], "cleaning_house", house_id)
    return serialize(updated)


@router.post("/houses/{house_id}/visits")
async def submit(house_id: UUID, data: Visit, user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT")
    db = get_database()
    house = await db.cleaning_houses.find_one({"_id": house_id})
    if not house:
        raise HTTPException(404, "House not found.")
    if not house["rooms"]:
        raise HTTPException(422, "Add a room before starting a cleaning.")
    if data.revision != house.get("revision", 0):
        raise HTTPException(409, "Checklist changed. Refresh and review the updated tasks.")
    shared_count = len(house.get("shared_tasks", []))
    count = sum(shared_count + len(room["tasks"]) for room in house["rooms"])
    if sorted(data.completed) != list(range(count)):
        raise HTTPException(422, "Complete every task before submitting.")
    photos = {}
    for index, photo_id in data.photos.items():
        photo = await db.cleaning_photos.find_one({
            "_id": photo_id, "house_id": house_id, "room": index,
            "visit": data.id, "actor": user["_id"]})
        if not photo:
            raise HTTPException(422, "Photo does not match this room and visit.")
        photos[str(index)] = str(photo_id)
    visit = dict(checklist=checklist_snapshot(house), photos=photos, _id=data.id, house_id=house_id, cleaner_id=user["_id"],
                 cleaner=user["full_name"], submitted_at=utcnow())
    try:
        await db.cleaning_visits.insert_one(visit)
    except DuplicateKeyError:
        saved = await db.cleaning_visits.find_one({
            "_id": data.id, "house_id": house_id, "cleaner_id": user["_id"]})
        if saved:
            return serialize(saved)
        raise HTTPException(409, "Submission ID already used.")
    await write_audit("CLEANING_SUBMITTED", user["_id"], "cleaning_visit", data.id)
    return serialize(visit)


@router.get("/visits")
async def visits(user=Depends(get_current_user)):
    await check(user, "CLEANING_REVIEW")
    cursor = get_database().cleaning_visits.find().sort("submitted_at", -1).limit(100)
    return [serialize(v) async for v in cursor]


@router.post("/houses/{house_id}/rooms/{index}/photo")
async def upload_photo(house_id: UUID, index: int, file: UploadFile,
                       visit: UUID | None = None, user=Depends(get_current_user),
                       job: UUID | None = None, owner: UUID | None = None,
                       previous: UUID | None = None):
    if visit:
        await check(user, "CLEANING_SUBMIT")
    else:
        await check(user)
    db = get_database()
    house = await db.cleaning_houses.find_one({"_id": house_id})
    if not house or not 0 <= index < len(house["rooms"]):
        raise HTTPException(404, "Room not found.")
    photo_id = uuid4()
    if job:
        if visit or owner != user["_id"]:
            raise HTTPException(403, "Sign in with the account that queued this room photo.")
        photo_id = uuid5(house_id, f"{owner}/{index}/{job}")
        current = house["rooms"][index].get("photo")
        if current == str(photo_id):
            return {"id": current}
        if current != (str(previous) if previous else None):
            raise HTTPException(409, "Room photo changed. Refresh and select the replacement again.")
    if visit and await db.cleaning_visits.find_one({"_id": visit}):
        raise HTTPException(409, "This visit has already been submitted.")
    limit = get_settings().max_upload_bytes
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(413, "Photo exceeds the upload limit. Choose a smaller image.")
    async with _thumbnail_slots:
        thumbnail, extension, mime = await run_in_threadpool(cleaning_photos.prepare, content)
    folders = cleaning_photos.folders(house, index)
    filename = f"{visit or 'Reference'}.{extension}"
    try:
        item = await onedrive.upload(content, filename, mime, folders, receipt_id=photo_id)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, "Room photo upload failed. Check the company OneDrive connection and retry.") from None
    metadata = dict(house_id=house_id, room=index, visit=visit, actor=user["_id"],
                    thumbnail=thumbnail, mime=mime, drive=item["drive_id"], file=item["file_id"])
    await db.cleaning_photos.update_one({"_id": photo_id}, {"$setOnInsert": metadata}, upsert=True)
    if not visit:
        field = f"rooms.{index}.photo"
        target = {"_id": house_id}
        if job:
            target[field] = {"$in": [str(previous) if previous else None, str(photo_id)]}
        result = await db.cleaning_houses.update_one(target, {"$set": {field: str(photo_id)}})
        if not result.matched_count:
            raise HTTPException(409, "Room photo changed. Refresh and select the replacement again.")
        if job and not result.modified_count:
            return {"id": str(photo_id)}
    await write_audit("ROOM_PHOTO_UPLOADED", user["_id"], "cleaning_photo", photo_id)
    return {"id": str(photo_id)}


@router.get("/photos/{photo_id}")
async def room_photo(photo_id: UUID, user=Depends(get_current_user), thumbnail: bool = False):
    await check(user, "CLEANING_SUBMIT", "CLEANING_REVIEW")
    db = get_database()
    photo = await db.cleaning_photos.find_one({"_id": photo_id})
    if not photo:
        raise HTTPException(404, "Photo not found.")
    if photo["visit"] and photo["actor"] != user["_id"]:
        await check(user, "CLEANING_REVIEW")
        if not await db.cleaning_visits.find_one({
                "_id": photo["visit"], f"photos.{photo['room']}": str(photo_id)}):
            raise HTTPException(404, "Photo not submitted.")
    if thumbnail:
        content = photo.get("thumbnail")
        if not content:
            async with _thumbnail_slots:
                # Another request may have completed the backfill while we waited.
                cached = await db.cleaning_photos.find_one({"_id": photo_id}, {"thumbnail": 1})
                content = (cached or {}).get("thumbnail")
                if not content:
                    original = await onedrive.download(photo["drive"], photo["file"])
                    content, _, _ = await run_in_threadpool(cleaning_photos.prepare, original)
                    await db.cleaning_photos.update_one({"_id": photo_id}, {"$set": {"thumbnail": content}})
    else:
        content = await onedrive.download(photo["drive"], photo["file"])
    return Response(content, media_type="image/jpeg" if thumbnail else photo["mime"],
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
