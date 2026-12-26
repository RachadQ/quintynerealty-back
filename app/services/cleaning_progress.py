"""Server-owned cleaning progress and permission-filtered visit responses."""
from app.models import serialize


async def show_times(db, user, reviewer):
    if user.get("is_super_admin"):
        return True
    return reviewer and bool(await db.roles.find_one({
        "_id": {"$in": user.get("role_ids", [])}, "is_active": True,
        "code": {"$in": ["ADMIN", "OWNER"]},
    }, {"_id": 1}))


def present(ticket, user, times=False):
    result = serialize(ticket)
    result["mine"] = ticket["cleaner_id"] == user["_id"]
    result.pop("cleaner_id", None)
    if "checked_at" in result:
        result["completed"] = sorted(int(n) for n in result["checked_at"])
    if not times:
        result.pop("checked_at", None)
        result.pop("started_at", None)
    return result


def task_count(house):
    shared = len(house.get("shared_tasks", []))
    return sum(shared + len(room["tasks"]) for room in house["rooms"])
