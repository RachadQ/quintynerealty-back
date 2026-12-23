"""Project saved vending purchases into stock candidates without changing receipt math."""
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
import hashlib
import json
import re


def normalized(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


# Common Canadian vending products provide offline suggestions before the first saved product.
COMMON_NAMES = (
    "KitKat Chunky", "KitKat", "Coffee Crisp", "Oh Henry!", "Reese's Peanut Butter Cups",
    "Snickers", "Mars", "Twix", "Aero", "Smarties", "Skittles", "Twizzlers Strawberry",
    "Munchies Peanuts", "Cheetos Crunchy", "Cheetos Puffs", "Ruffles All Dressed",
    "Ruffles Sour Cream & Onion", "Lay's Classic", "Doritos Nacho Cheese", "Doritos Cool Ranch",
    "Miss Vickie's All Dressed", "Miss Vickie's Salt & Vinegar", "SunChips Harvest Cheddar",
    "Canada Dry Ginger Ale", "Coca-Cola", "Coca-Cola Zero Sugar", "Diet Coke", "Pepsi Cola",
    "Diet Pepsi", "Sprite", "7UP", "Mountain Dew", "Red Bull Energy Drink", "Monster Energy",
)


def product_index(names):
    return [(normalized(name), name) for name in names if name]


COMMON_PRODUCTS = product_index(COMMON_NAMES)


ABBREVIATIONS = {
    "cd": "canada dry", "chnk": "chunky", "pnuts": "peanuts", "pnut": "peanuts",
    "str": "strawberry", "choc": "chocolate", "enrgydk": "energy drink", "dres": "dressed",
    "sing": "", "nstl": "", "pk": "", "can": "", "btl": "", "ct": "",
}


def search_terms(description: str) -> str:
    return " ".join(ABBREVIATIONS.get(word, word) for word in normalized(description).split()
                    if not word.isdigit() or len(word) < 5).strip()


def apply_history(rows: list[dict]) -> None:
    # A vendor's exact receipt wording beats fuzzy matching. Conflicting decisions need review.
    history = {}
    for row in rows:
        if row["state"] == "confirmed" and row["vendor"]:
            pair = (normalized(row["vendor"]), normalized(row["description"]))
            history.setdefault(pair, set()).add((row["name"], row["barcode"]))
    for row in rows:
        if row["state"] != "pending" or not row["vendor"]:
            continue
        matches = history.get((normalized(row["vendor"]), normalized(row["description"])))
        if matches and len(matches) == 1:
            row["suggestion"], row["barcode"] = next(iter(matches))
            row["learned"] = True
        elif matches:
            row["suggestion"] = None
            row["conflict"] = True


def saved_match(description: str, products: list[tuple[str, str]]) -> str | None:
    query = re.sub(r"\b[0-9]{5,}\b", "", normalized(description)).strip()
    if not query:
        return None
    best, score = None, 0.78
    for key, name in products:
        if key == query:
            return name
        if len(query) < 5:
            continue
        similarity = SequenceMatcher(None, query.replace(" ", ""), key.replace(" ", "")).ratio()
        if similarity > score:
            best, score = name, similarity
    return best


def stock_line(receipt: dict, index: int, products=()) -> dict | None:
    lines = receipt.get("line_items") or []
    if not 0 <= index < len(lines):
        return None
    item = lines[index]
    if item.get("removed") or not item.get("included", True) or not item.get("description"):
        return None
    cents = int((Decimal(str(item.get("amount") or 0)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if cents <= 0:
        return None
    # A changed line at the same position requires a fresh decision.
    identity = json.dumps([index, item, receipt.get("currency")], sort_keys=True)
    key = hashlib.sha256(identity.encode()).hexdigest()
    review = receipt.get("vending_reviews", {}).get(str(index), {})
    if review.get("key") != key:
        review = {}
    description = item["description"].strip()
    suggestion = saved_match(description, products) if not review else None
    common = saved_match(search_terms(description), COMMON_PRODUCTS) if not review and not suggestion else None
    return {
        "index": index, "key": key, "description": description, "pack_cents": cents,
        "tax_bps": receipt.get("hst_rate_bps") if item.get("taxable", True) else 0,
        "state": review.get("state", "pending"), "name": review.get("name"),
        "revision": review.get("revision"), "barcode": review.get("barcode"),
        "suggestion": suggestion or common, "common": bool(common),
    }
