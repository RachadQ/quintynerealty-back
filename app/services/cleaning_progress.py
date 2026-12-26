"""Server-owned cleaning progress and permission-filtered visit responses."""
from app.models import serialize


async def show_times(db, user, reviewer):
    if user.get("is_super_admin"):
        return True
    return reviewer and bool(await db.roles.find_one({
        "_id": {"$in": user.get("role_ids", [])}, "is_active": True,
        "code": {"$in": ["ADMIN", "OWNER"]},
    }, {"_id": 1}))


def membership(user):
    # Older single-cleaner visits only stored cleaner_id.
    return {"$or": [{"cleaner_id": user["_id"]}, {"members": user["_id"]}]}


async def eligible_cleaners(db, user):
    roles = db.roles.find({"is_active": True, "permissions": "CLEANING_SUBMIT"}, {"_id": 1})
    query = {"deleted_at": None, "is_active": True, "_id": {"$ne": user["_id"]},
             "role_ids": {"$in": [role["_id"] async for role in roles]}}
    return [serialize(row) async for row in db.users.find(query, {"full_name": 1}).sort("full_name", 1)]


def present(ticket, user, times=False):
    result = serialize(ticket)
    members = ticket.get("members", [ticket["cleaner_id"]])
    result["mine"] = user["_id"] in members
    result["team_size"] = len(members)
    result.pop("members", None)
    result.pop("cleaner_id", None)
    if "checked_at" in result:
        result["completed"] = sorted(int(n) for n in result["checked_at"])
    if not times:
        result.pop("checked_at", None)
        result.pop("started_at", None)
    return result


def task_count(house):
    def count(tasks):
        return sum(1 if isinstance(task, str) else len(task["items"]) for task in tasks)

    shared = count(house.get("shared_tasks", []))
    general = count(house.get("general_tasks", []))
    return general + sum(shared + count(room["tasks"]) for room in house["rooms"])
