import re

from django.db import transaction
from django.db.models import F

from apps.fees import services as fee_services

from .models import Asset, Item, StockMovement

QTY_RE = re.compile(r"[0-9]{1,7}")
MAX_QTY = 10_000_000
Kind = StockMovement.Kind
Status = Asset.Status


class InventoryError(Exception):
    pass


def parse_qty(raw, minimum):
    text = str(raw if raw is not None else "").strip()
    if not QTY_RE.fullmatch(text):
        raise InventoryError("Enter a whole number (digits only, at most 7 digits).")
    value = int(text)
    if value < minimum:
        raise InventoryError(f"The quantity must be at least {minimum}.")
    return value


@transaction.atomic
def record_movement(item, *, kind, quantity, note="", by=None):
    item = Item.all_objects.select_for_update().get(pk=item.pk)
    if not item.is_active:
        raise InventoryError("This item is inactive.")
    note = (note or "").strip()[:255]
    if kind == Kind.IN:
        delta = parse_qty(quantity, 1)
    elif kind == Kind.OUT:
        qty = parse_qty(quantity, 1)
        if qty > item.quantity:
            raise InventoryError(f"Only {item.quantity} {item.unit} in stock.")
        delta = -qty
    elif kind == Kind.ADJUST:
        target = parse_qty(quantity, 0)
        if not note:
            raise InventoryError("A note is required for an adjustment.")
        delta = target - item.quantity
        if delta == 0:
            raise InventoryError("The counted quantity equals the current stock.")
    else:
        raise InventoryError("Invalid movement type.")
    new = item.quantity + delta
    if new > MAX_QTY:
        raise InventoryError("The stock quantity would be too large.")
    item.quantity = new
    item.save(update_fields=["quantity", "updated_at"])
    return StockMovement.all_objects.create(
        school_id=item.school_id, item=item, kind=kind, delta=delta,
        balance_after=new, note=note, moved_by=by)


@transaction.atomic
def create_item(item, opening_stock, by):
    item.save()
    if opening_stock:
        record_movement(item, kind=Kind.IN, quantity=opening_stock, note="Opening stock", by=by)
    return item


def low_stock_items(school):
    return Item.all_objects.filter(
        school=school, is_active=True, reorder_level__gt=0, quantity__lte=F("reorder_level"))


def create_asset(asset):
    asset.tag = f"AST{fee_services.next_number(asset.school, 'asset'):06d}"
    asset.save()
    return asset


@transaction.atomic
def set_asset_status(asset, status, reason=""):
    asset = Asset.all_objects.select_for_update().get(pk=asset.pk)
    reason = (reason or "").strip()
    if asset.status == Status.DISPOSED:
        raise InventoryError("A disposed asset cannot be changed.")
    if status not in Status.values:
        raise InventoryError("Invalid status.")
    if status == asset.status:
        raise InventoryError("The asset already has this status.")
    if status == Status.DISPOSED and not reason:
        raise InventoryError("A reason is required to dispose an asset.")
    asset.status = status
    asset.status_note = reason[:255]
    asset.save(update_fields=["status", "status_note", "updated_at"])
    return asset


def dashboard_stats(school):
    return {
        "low": low_stock_items(school).count(),
        "repair": Asset.all_objects.filter(school=school, status=Status.REPAIR).count(),
    }