"""Saved vending machine locations, using the shared Canadian address lookup."""
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo import ReturnDocument

from app.audit import write_audit
from app.database import get_database
from app.models import serialize, utcnow
from app.security import require_permission
from app.services import vending_lookup
from app.services.vending_stock import apply_history, product_index, stock_line
from app.routers.vehicles import _client, _geocode, place_suggestions

router = APIRouter(prefix="/vending-machines", tags=["vending-machines"])


class MachineInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    address: str = Field(min_length=5, max_length=200)
    notes: str = Field(default="", max_length=1000)
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)

    @model_validator(mode="after")
    def coordinate_pair(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Latitude and longitude must be supplied together")
        return self


class StockDecision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    key: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision: str | None = Field(None, max_length=36)
    state: Literal["confirmed", "rejected"]
    name: str | None = Field(None, min_length=1, max_length=120)
    barcode: str | None = Field(None, pattern=r"^[0-9]{8,14}$")


class StockLookup(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=2, max_length=120)
    use_ai: bool = False


# The existing receipt activity/date index covers this filter and newest-first sort.
_STOCK_FILTER = {
    "deleted_at": None, "document_type": "receipt", "business_activity": "vending_machine",
    "transaction_type": "expense", "currency": {"$in": ["CAD", None, ""]},
    "line_items.0": {"$exists": True},
}
_STOCK_FIELDS = {"vendor": 1, "incurred_at": 1, "line_items": 1, "currency": 1,
                 "hst_rate_bps": 1, "vending_reviews": 1}


@router.get("/stock-review")
async def list_stock_lines(_: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    db = get_database()
    products = product_index([row["name"] async for row in db.vending_products.find(
        {"deleted_at": None}, {"name": 1})])
    rows = []
    async for receipt in db.receipts.find(_STOCK_FILTER, _STOCK_FIELDS).sort("incurred_at", -1):
        for index in range(len(receipt["line_items"])):
            line = stock_line(receipt, index, products)
            if line:
                rows.append({**line, "receipt_id": str(receipt["_id"]), "vendor": receipt.get("vendor"),
                             "date": receipt.get("incurred_at")})
    apply_history(rows)
    return rows


@router.post("/stock-review/lookup")
async def lookup_stock(payload: StockLookup, _: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    return await vending_lookup.lookup(payload.name, payload.use_ai)


@router.put("/stock-review/{receipt_id}/{index}")
async def review_stock(receipt_id: UUID, index: int, payload: StockDecision,
                       actor: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    db = get_database()
    query = {**_STOCK_FILTER, "_id": receipt_id}
    receipt = await db.receipts.find_one(query, _STOCK_FIELDS)
    if not receipt:
        raise HTTPException(404, "This vending purchase is no longer available.")
    line = stock_line(receipt, index)
    if not line or line["key"] != payload.key or line["revision"] != payload.revision:
        raise HTTPException(409, "This receipt or decision changed. Refresh the list and review it again.")
    confirmed = payload.state == "confirmed"
    if confirmed and not payload.name:
        raise HTTPException(422, "Enter the product name to confirm stock.")
    decision = {"key": line["key"], "state": payload.state, "revision": str(uuid4()),
                "name": payload.name if confirmed else None, "barcode": payload.barcode if confirmed else None,
                "reviewed_by": str(actor["_id"]), "reviewed_at": utcnow()}
    # Check the original line and previous decision atomically. Different rows can be reviewed independently.
    path = f"vending_reviews.{index}"
    query[f"line_items.{index}"] = receipt["line_items"][index]
    query[path] = receipt.get("vending_reviews", {}).get(str(index))
    result = await db.receipts.update_one(query, {"$set": {path: decision}})
    if not result.matched_count:
        raise HTTPException(409, "This receipt or decision changed. Refresh the list and review it again.")
    await write_audit("VENDING_STOCK_REVIEWED", actor["_id"], "receipt", receipt_id,
                      {"line_index": index, "state": payload.state, "previous": line["state"]})
    return {key: decision[key] for key in ("state", "name", "barcode", "revision")}


class ProductInput(BaseModel):
    """Store pricing assumptions in cents and basis points, not rounded results."""
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    machine_id: UUID | None = None
    pack_cents: int = Field(strict=True, ge=1, le=100000000)
    units: int = Field(strict=True, ge=1, le=10000)
    purchase_tax_bps: int = Field(strict=True, ge=0, le=10000)
    sale_tax_bps: int = Field(strict=True, ge=0, le=10000)
    recover_tax: bool = Field(strict=True)
    extra_cents: int = Field(strict=True, ge=0, le=1000000)
    margin_bps: int = Field(strict=True, ge=0, le=9900)
    price_cents: int | None = Field(None, strict=True, ge=1, le=100000000)


async def product_fields(payload: ProductInput) -> dict:
    if payload.machine_id and not await get_database().vending_machines.find_one(
        {"_id": payload.machine_id, "deleted_at": None}, {"_id": 1}
    ):
        raise HTTPException(422, "Select an available machine or choose All machines.")
    return {**payload.model_dump(), "updated_at": utcnow()}


@router.get("/products")
async def list_products(_: dict = Depends(require_permission("RECEIPTS_READ"))):
    return [serialize(row) async for row in get_database().vending_products.find(
        {"deleted_at": None}).sort("name", 1)]


@router.post("/products", status_code=201)
async def create_product(payload: ProductInput, actor: dict = Depends(require_permission("RECEIPTS_CREATE"))):
    row = {"_id": uuid4(), **await product_fields(payload), "created_at": utcnow(),
           "created_by": actor["_id"], "deleted_at": None}
    await get_database().vending_products.insert_one(row)
    await write_audit("VENDING_PRODUCT_CREATED", actor["_id"], "vending_product", row["_id"])
    return serialize(row)


@router.put("/products/{product_id}")
async def update_product(product_id: UUID, payload: ProductInput,
                         actor: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    fields = await product_fields(payload)
    row = await get_database().vending_products.find_one_and_update(
        {"_id": product_id, "deleted_at": None}, {"$set": fields}, return_document=ReturnDocument.AFTER)
    if not row:
        raise HTTPException(404, "Vending product not found")
    await write_audit("VENDING_PRODUCT_UPDATED", actor["_id"], "vending_product", product_id)
    return serialize(row)


@router.delete("/products/{product_id}", status_code=204)
async def delete_product(product_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_DELETE"))):
    result = await get_database().vending_products.update_one(
        {"_id": product_id, "deleted_at": None}, {"$set": {"deleted_at": utcnow(), "updated_at": utcnow()}})
    if not result.matched_count:
        raise HTTPException(404, "Vending product not found")
    await write_audit("VENDING_PRODUCT_DELETED", actor["_id"], "vending_product", product_id)


@router.get("")
async def list_machines(_: dict = Depends(require_permission("RECEIPTS_READ"))):
    return [serialize(item) async for item in get_database().vending_machines.find(
        {"deleted_at": None}).sort("name", 1)]


@router.get("/locations")
async def lookup_address(q: str = Query(min_length=3, max_length=200),
                         actor: dict = Depends(require_permission("RECEIPTS_READ"))):
    return await place_suggestions(q, actor)


async def location_fields(payload: MachineInput) -> dict:
    fields = {**payload.model_dump(), "updated_at": utcnow()}
    if payload.latitude is not None and payload.longitude is not None:
        return {**fields, "resolved_address": payload.address, "location_status": "manual"}
    try:
        longitude, latitude, label = await _geocode(_client(), payload.address)
    except HTTPException as exc:
        if exc.status_code != 422:
            raise
        # A geocoder's missing coverage must not prevent saving a real machine.
        return {**fields, "latitude": None, "longitude": None,
                "resolved_address": None, "location_status": "needs_pin"}
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return {**fields, "latitude": None, "longitude": None,
                "resolved_address": None, "location_status": "needs_pin"}
    return {**fields, "latitude": latitude, "longitude": longitude,
            "resolved_address": label, "location_status": "matched"}


@router.post("", status_code=201)
async def create_machine(payload: MachineInput, actor: dict = Depends(require_permission("RECEIPTS_CREATE"))):
    fields = await location_fields(payload)
    document = {"_id": uuid4(), **fields, "created_at": utcnow(),
                "created_by": actor["_id"], "deleted_at": None}
    await get_database().vending_machines.insert_one(document)
    await write_audit("VENDING_MACHINE_CREATED", actor["_id"], "vending_machine", document["_id"])
    return serialize(document)


@router.put("/{machine_id}")
async def update_machine(machine_id: UUID, payload: MachineInput,
                         actor: dict = Depends(require_permission("RECEIPTS_UPDATE"))):
    collection = get_database().vending_machines
    if await collection.find_one({"_id": machine_id, "deleted_at": None}) is None:
        raise HTTPException(404, "Vending machine not found")
    fields = await location_fields(payload)
    document = await collection.find_one_and_update(
        {"_id": machine_id, "deleted_at": None}, {"$set": fields}, return_document=ReturnDocument.AFTER)
    if document is None:
        raise HTTPException(404, "Vending machine not found")
    await write_audit("VENDING_MACHINE_UPDATED", actor["_id"], "vending_machine", machine_id)
    return serialize(document)


@router.delete("/{machine_id}", status_code=204)
async def delete_machine(machine_id: UUID, actor: dict = Depends(require_permission("RECEIPTS_DELETE"))):
    result = await get_database().vending_machines.update_one(
        {"_id": machine_id, "deleted_at": None}, {"$set": {"deleted_at": utcnow(), "updated_at": utcnow()}})
    if not result.matched_count:
        raise HTTPException(404, "Vending machine not found")
    await write_audit("VENDING_MACHINE_DELETED", actor["_id"], "vending_machine", machine_id)
