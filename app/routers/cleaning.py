"""Reusable house checklists and completed Airbnb visits."""
import asyncio
from typing import Annotated
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from fastapi.concurrency import run_in_threadpool
from app.services import cleaning_progress as progress, cleaning_photos, onedrive, room_types as catalog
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


class TaskGroup(BaseModel):
    title: Task
    items: list[Task] = Field(min_length=1, max_length=50)


ChecklistTask = Task | TaskGroup


class RoomTypeInput(BaseModel):
    name: RoomKind


class Room(BaseModel):
    floor: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = ""
    kind: RoomKind = "other"
    washroom: int | None = Field(default=None, ge=0)
    name: Name
    tasks: list[ChecklistTask] = Field(max_length=50)
    # Keep the complete checklist readable by existing clients and visit snapshots.
    type_task_count: int = Field(default=0, ge=0, le=50)

    @field_validator("kind")
    @classmethod
    def normalize_kind(cls, value):
        label = " ".join(value.split())
        key = label.lower()
        if key in {"other", "other room"}:
            return "other"
        return key if key in {"bedroom", "washroom"} else label


class House(BaseModel):
    general_tasks: list[ChecklistTask] = Field(default_factory=list, max_length=50)
    shared_tasks: list[ChecklistTask] = Field(default_factory=list, max_length=50)
    name: Name
    rooms: list[Room] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def validate_checklists(self):
        if self.shared_tasks and not self.rooms:
            raise ValueError("Add a room before adding shared tasks.")
        if progress.task_count(self.model_dump()) > 2000:
            raise ValueError("A house can have up to 2,000 checkboxes across all rooms.")
        by_type = {}
        for room in self.rooms:
            scoped = room.tasks[:room.type_task_count]
            if len(scoped) != room.type_task_count or by_type.setdefault(room.kind.casefold(), scoped) != scoped:
                raise ValueError("Rooms of the same type must have matching type tasks.")
            if not 1 <= len(self.shared_tasks) + len(room.tasks) <= 50:
                raise ValueError("Each room needs 1 to 50 tasks including shared tasks.")
            target = room.washroom
            if target is not None and (room.kind != "bedroom" or target >= len(self.rooms)
                                       or self.rooms[target].kind != "washroom"):
                raise ValueError("Bedrooms can only link to a washroom in this house.")
        return self


class HouseEdit(House):
    revision: int = Field(ge=0)
    removed_photos: list[int] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def validate_removed_photos(self):
        if len(set(self.removed_photos)) != len(self.removed_photos):
            raise ValueError("A room photo can only be removed once.")
        if any(index < 0 or index >= len(self.rooms) for index in self.removed_photos):
            raise ValueError("Room photo does not match this house.")
        return self


class Visit(BaseModel):
    revision: int = Field(default=0, ge=0)
    photos: dict[int, UUID] = Field(default_factory=dict, max_length=40)
    id: UUID
    completed: list[int] = Field(max_length=2000)


async def check(user, *grants):
    if not user.get("is_super_admin") and not set(grants).intersection(await user_permissions(user)):
        raise HTTPException(403, "You do not have access to this cleaning action.")


@router.get("/room-types")
async def room_types(user=Depends(get_current_user), include_defaults: bool = False):
    await check(user)
    rows = get_database().cleaning_room_types.find({"deleted_at": None}).sort("key", 1)
    defaults = dict.fromkeys(catalog.DEFAULT_LABELS)
    names = []
    async for row in rows:
        if row.get("system"):
            defaults[row["_id"]] = row["name"]
        else:
            names.append(row["name"])
    return {"defaults": defaults, "names": names} if include_defaults else names


@router.post("/room-types")
async def add_room_type(data: RoomTypeInput, user=Depends(get_current_user)):
    await check(user)
    name = Room.normalize_kind(data.name)
    if name in catalog.BUILT_INS:
        row, restored = await catalog.restore_default(get_database(), name, user["_id"])
        if restored:
            await write_audit("ROOM_TYPE_RESTORED", user["_id"], "cleaning_room_type", name)
        return {"name": name, "label": row["name"]}
    row, created = await catalog.create(get_database(), name, user["_id"])
    if row.get("system"):
        return {"name": row["_id"], "label": row["name"]}
    if created:
        await write_audit("ROOM_TYPE_CREATED", user["_id"], "cleaning_room_type", row["_id"])
    return {"name": row["name"]}


@router.patch("/room-types")
async def rename_room_type(current: RoomKind, data: RoomTypeInput, user=Depends(get_current_user)):
    await check(user)
    name = " ".join(data.name.split())
    row = await catalog.change(get_database(), Room.normalize_kind(current), name, user["_id"])
    await write_audit("ROOM_TYPE_RENAMED", user["_id"], "cleaning_room_type", row["_id"],
                      changes={"from": current, "to": name})
    return {"name": row["_id"], "label": row["name"]} if row.get("system") else {"name": row["name"]}


@router.delete("/room-types")
async def delete_room_type(current: RoomKind, user=Depends(get_current_user)):
    await check(user)
    row = await catalog.change(get_database(), Room.normalize_kind(current), None, user["_id"])
    await write_audit("ROOM_TYPE_DELETED", user["_id"], "cleaning_room_type", row["_id"],
                      metadata={"name": row["name"]})
    return {"name": row["_id"], "label": None} if row.get("system") else {"name": "other"}


def save_token(user, job, owner):
    if not job:
        return None
    if owner != user["_id"]:
        raise HTTPException(403, "Sign in with the account that queued this house.")
    return uuid5(owner, f"house-save/{job}")


async def house_result(db, house):
    result = serialize(house)
    result.pop("_save_job", None)
    await catalog.resolve_rooms(db, [result])
    return result


@router.get("/houses")
async def houses(user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT", "CLEANING_REVIEW")
    db = get_database()
    items = [serialize(h) async for h in db.cleaning_houses.find({}, {"_save_job": 0}).sort("name", 1)]
    await catalog.resolve_rooms(db, items)
    return items


@router.post("/houses")
async def create_house(data: House, user=Depends(get_current_user),
                       job: UUID | None = None, owner: UUID | None = None):
    await check(user)
    db = get_database()
    token = save_token(user, job, owner)
    house = dict(_id=token or uuid4(), **data.model_dump())
    if token:
        house["_save_job"] = token
    await catalog.bind_rooms(db, house["rooms"])
    try:
        await db.cleaning_houses.insert_one(house)
    except DuplicateKeyError:
        if token:
            existing = await db.cleaning_houses.find_one({"_id": token, "_save_job": token})
            if existing:
                return await house_result(db, existing)
        raise HTTPException(409, "House already saved and changed. Refresh to review it.") from None
    await write_audit("HOUSE_CREATED", user["_id"], "cleaning_house", house["_id"])
    return await house_result(db, house)


def checklist_snapshot(house):
    return {"name": house["name"], "rooms": house["rooms"], "shared_tasks": house.get("shared_tasks", []),
            "general_tasks": house.get("general_tasks", [])}


@router.patch("/houses/{house_id}")
async def edit_house(house_id: UUID, data: HouseEdit, user=Depends(get_current_user),
                     job: UUID | None = None, owner: UUID | None = None):
    await check(user)
    db = get_database()
    house = await db.cleaning_houses.find_one({"_id": house_id})
    if not house:
        raise HTTPException(404, "House not found.")
    token = save_token(user, job, owner)
    if token and house.get("_save_job") == token:
        return await house_result(db, house)
    conflict = "House changed. Refresh and reopen it before editing."
    if house.get("revision", 0) != data.revision:
        raise HTTPException(409, conflict)
    # OneDrive references and visit photos use stable room positions.
    if len(data.rooms) < len(house["rooms"]):
        raise HTTPException(422, "Saved rooms cannot be removed.")
    changes = data.model_dump(exclude={"removed_photos"})
    if "general_tasks" not in data.model_fields_set:
        changes["general_tasks"] = house.get("general_tasks", [])
        if progress.task_count(changes) > 2000:
            raise HTTPException(422, "A house can have up to 2,000 checkboxes.")
    changes["_save_job"] = token
    await catalog.bind_rooms(db, changes["rooms"])
    changes["revision"] += 1
    removed_photos = set(data.removed_photos)
    for i, room in enumerate(house["rooms"]):
        if i not in removed_photos and room.get("photo"):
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
        if token:
            saved = await db.cleaning_houses.find_one({"_id": house_id, "_save_job": token})
            if saved:
                return await house_result(db, saved)
        raise HTTPException(409, conflict)
    await write_audit("HOUSE_UPDATED", user["_id"], "cleaning_house", house_id)
    return await house_result(db, updated)


@router.get("/progress")
async def active_cleanings(user=Depends(get_current_user)):
    await check(user, "CLEANING_REVIEW", "CLEANING_SUBMIT")
    db = get_database()
    reviewer = user.get("is_super_admin") or "CLEANING_REVIEW" in await user_permissions(user)
    times = await progress.show_times(db, user, reviewer)
    query = {"status": "in_progress"}
    if not reviewer:
        query.update(progress.membership(user))
    rows = db.cleaning_visits.find(query).sort("started_at", -1)
    return [progress.present(row, user, times) async for row in rows]


class CleaningTeam(BaseModel):
    cleaners: list[UUID] = Field(default_factory=list)


@router.get("/cleaners")
async def list_cleaners(user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT")
    return await progress.eligible_cleaners(get_database(), user)


@router.get("/progress/{visit_id}")
async def read_ticket(visit_id: UUID, user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT")
    db = get_database()
    ticket = await db.cleaning_visits.find_one({"_id": visit_id, **progress.membership(user)})
    if not ticket:
        raise HTTPException(404, "Cleaning ticket unavailable.")
    return progress.present(ticket, user, await progress.show_times(
        db, user, "CLEANING_REVIEW" in await user_permissions(user)))


@router.post("/houses/{house_id}/start")
async def start_cleaning(house_id: UUID, data: CleaningTeam | None = None, user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT")
    db = get_database()
    query = {"house_id": house_id, **progress.membership(user), "status": "in_progress"}
    ticket = await db.cleaning_visits.find_one(query)
    selected = list(dict.fromkeys(data.cleaners if data else []))
    members = [user["_id"], *selected]
    if not ticket:
        names = [user["full_name"]]
        if selected:
            eligible = {row["id"]: row["full_name"] for row in await progress.eligible_cleaners(db, user)}
            if any(str(uid) not in eligible for uid in selected):
                raise HTTPException(422, "Choose active cleaners from the list.")
            if await db.cleaning_visits.find_one({"house_id": house_id, "status": "in_progress",
                                                 "cleaner_id": {"$in": selected}}):
                raise HTTPException(409, "A selected cleaner already has a ticket at this house.")
            names.extend(eligible[str(uid)] for uid in selected)
        house = await db.cleaning_houses.find_one({"_id": house_id})
        if not house or not progress.task_count(house):
            raise HTTPException(404, "No checklist available for this house.")
        await catalog.resolve_rooms(db, [house])
        ticket = dict(house_id=house_id, cleaner_id=user["_id"], members=members, status="in_progress",
                      _id=uuid4(), started_at=utcnow(), cleaner=", ".join(names),
                      revision=house.get("revision", 0), checklist=checklist_snapshot(house),
                      checked_at={}, photos={}, total=progress.task_count(house))
        try:
            await db.cleaning_visits.insert_one(ticket)
        except DuplicateKeyError:
            ticket = await db.cleaning_visits.find_one(query)
            if not ticket:
                raise HTTPException(409, "A selected cleaner already has a ticket at this house.")
        else:
            await write_audit("CLEANING_STARTED", user["_id"], "cleaning_visit", ticket["_id"])
    if selected and set(ticket.get("members", [])) != set(members):
        raise HTTPException(409, "A cleaning is already in progress. Refresh to resume it.")
    return progress.present(ticket, user, await progress.show_times(
        db, user, "CLEANING_REVIEW" in await user_permissions(user)))


class TaskUpdate(BaseModel):
    checked: bool


@router.patch("/progress/{visit_id}/tasks/{index}")
async def update_task(visit_id: UUID, index: int, data: TaskUpdate, user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT")
    db = get_database()
    if index < 0:
        raise HTTPException(422, "Invalid task.")
    query = {"_id": visit_id, **progress.membership(user), "status": "in_progress",
             "total": {"$gt": index}}
    field = f"checked_at.{index}"
    change = {"$currentDate": {field: True}} if data.checked else {"$unset": {field: ""}}
    result = await db.cleaning_visits.find_one_and_update(
        {**query, field: {"$exists": not data.checked}}, change,
        projection={"checked_at": 1, "cleaner_id": 1, "members": 1, "photos": 1}, return_document=ReturnDocument.AFTER)
    if not result:
        result = await db.cleaning_visits.find_one(query, {"checked_at": 1, "cleaner_id": 1, "members": 1, "photos": 1})
        if not result:
            raise HTTPException(409, "Cleaning unavailable. Refresh your checklists.")
    else:
        await write_audit("CLEANING_UPDATED", user["_id"], "cleaning_visit", visit_id)
    return progress.present(result, user, await progress.show_times(
        db, user, "CLEANING_REVIEW" in await user_permissions(user)))


@router.post("/houses/{house_id}/visits")
async def submit(house_id: UUID, data: Visit, user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT")
    db = get_database()
    query = {"_id": data.id, "house_id": house_id, **progress.membership(user)}
    ticket = await db.cleaning_visits.find_one(query)
    if not ticket:
        raise HTTPException(409, "Start or resume a cleaning before submitting.")
    times = await progress.show_times(db, user, "CLEANING_REVIEW" in await user_permissions(user))
    if ticket.get("submitted_at"):
        return progress.present(ticket, user, times)
    if (sorted(data.completed) != list(range(ticket["total"])) or
            len(ticket["checked_at"]) != ticket["total"]):
        raise HTTPException(422, "Complete every task before submitting.")
    visit = await db.cleaning_visits.find_one_and_update(
        {**query, "status": "in_progress", "checked_at": ticket["checked_at"]},
        {"$set": {"status": "completed", "submitted_at": utcnow()}},
        return_document=ReturnDocument.AFTER)
    if not visit:
        raise HTTPException(409, "Cleaning changed. Refresh and review the checklist.")
    await write_audit("CLEANING_SUBMITTED", user["_id"], "cleaning_visit", data.id)
    return progress.present(visit, user, times)


@router.get("/visits")
async def visits(user=Depends(get_current_user)):
    await check(user, "CLEANING_SUBMIT", "CLEANING_REVIEW")
    db = get_database()
    reviewer = user.get("is_super_admin") or "CLEANING_REVIEW" in await user_permissions(user)
    times = await progress.show_times(db, user, reviewer)
    query = {"submitted_at": {"$exists": True}}
    if not reviewer:
        query.update(progress.membership(user))
    cursor = db.cleaning_visits.find(query).sort("submitted_at", -1).limit(100)
    return [progress.present(v, user, times) async for v in cursor]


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
    if visit:
        active = {"_id": visit, "house_id": house_id, **progress.membership(user),
                  "status": "in_progress", f"checklist.rooms.{index}": {"$exists": True}}
        if not await db.cleaning_visits.find_one(active):
            raise HTTPException(409, "Start or resume this cleaning before uploading.")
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
    if visit:
        updated = await db.cleaning_visits.update_one(active, {"$set": {f"photos.{index}": str(photo_id)}})
        if not updated.matched_count:
            raise HTTPException(409, "Cleaning closed before the photo could be attached.")
    else:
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
        query = {"_id": photo["visit"], f"photos.{photo['room']}": str(photo_id)}
        if not user.get("is_super_admin") and "CLEANING_REVIEW" not in await user_permissions(user):
            query.update(progress.membership(user))
        if not await db.cleaning_visits.find_one(query):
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
