from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import require_school

from . import services
from .forms import AssetForm, ItemForm
from .models import Asset, Item, StockMovement


def _form_page(request, form, title, cancel):
    return render(request, "form_page.html", {"form": form, "title": title, "cancel_url": cancel})


@erp_permission_required("inventory.view")
def items(request):
    qs = Item.objects.all()
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q) | Q(category__icontains=q))
    low = request.GET.get("low") == "1"
    if low:
        qs = qs.filter(is_active=True, reorder_level__gt=0, quantity__lte=F("reorder_level"))
    page = Paginator(qs.order_by("name", "id"), 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "inventory/items.html", {
        "page": page, "q": q, "low": low, "qs_params": params.urlencode(),
        "can_manage": request.user.has_erp_perm("inventory.manage")})


@erp_permission_required("inventory.manage")
def item_create(request):
    school = require_school(request)
    if school is None:
        return redirect("inventory:items")
    form = ItemForm(request.POST or None, school=school, creating=True)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.school = school
        try:
            services.create_item(item, form.cleaned_data["opening_stock"], request.user)
        except services.InventoryError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("ITEM_CREATED", request=request, school=school, object_type="Item",
                      object_id=item.pk, message=f"Item {item.code} created")
            messages.success(request, "Item added.")
            return redirect("inventory:item_detail", pk=item.pk)
    return _form_page(request, form, "Add a stock item", "inventory:items")


@erp_permission_required("inventory.manage")
def item_edit(request, pk):
    item = get_object_or_404(Item.objects.select_related("school"), pk=pk)
    form = ItemForm(request.POST or None, instance=item, school=item.school)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("ITEM_UPDATED", request=request, school=item.school, object_type="Item",
                  object_id=item.pk, message=f"Item {item.code} updated")
        messages.success(request, "Item saved. Stock quantity is changed only by movements.")
        return redirect("inventory:item_detail", pk=item.pk)
    return _form_page(request, form, f"Edit {item.name}", "inventory:items")


@erp_permission_required("inventory.view")
def item_detail(request, pk):
    item = get_object_or_404(Item.objects.select_related("school"), pk=pk)
    return render(request, "inventory/item_detail.html", {
        "item": item,
        "movements": StockMovement.all_objects.filter(item=item).select_related("moved_by")[:50],
        "can_manage": request.user.has_erp_perm("inventory.manage"),
        "can_stock": request.user.has_erp_perm("inventory.stock")})


@erp_permission_required("inventory.stock")
@require_POST
def item_move(request, pk):
    item = get_object_or_404(Item.objects.select_related("school"), pk=pk)
    kind = request.POST.get("kind", "")
    try:
        move = services.record_movement(
            item, kind=kind, quantity=request.POST.get("quantity", ""),
            note=request.POST.get("note", ""), by=request.user)
    except services.InventoryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("STOCK_MOVED", request=request, school=item.school, object_type="Item",
                  object_id=item.pk,
                  message=f"{item.code}: {move.get_kind_display()} {move.delta:+d}, balance {move.balance_after}")
        messages.success(request, f"Recorded. Stock is now {move.balance_after} {item.unit}.")
    return redirect("inventory:item_detail", pk=item.pk)


@erp_permission_required("inventory.view")
def assets(request):
    qs = Asset.objects.all()
    status = request.GET.get("status", "").strip()
    if status in Asset.Status.values:
        qs = qs.filter(status=status)
    else:
        status = ""
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(tag__icontains=q) | Q(name__icontains=q) | Q(location__icontains=q)
                       | Q(category__icontains=q))
    page = Paginator(qs.order_by("tag"), 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "inventory/assets.html", {
        "page": page, "q": q, "status": status, "qs_params": params.urlencode(),
        "statuses": Asset.Status.choices, "can_manage": request.user.has_erp_perm("inventory.manage")})


@erp_permission_required("inventory.manage")
def asset_create(request):
    school = require_school(request)
    if school is None:
        return redirect("inventory:assets")
    form = AssetForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        asset = form.save(commit=False)
        asset.school = school
        services.create_asset(asset)
        audit_log("ASSET_CREATED", request=request, school=school, object_type="Asset",
                  object_id=asset.pk, message=f"Asset {asset.tag} created")
        messages.success(request, f"Asset created with tag {asset.tag}.")
        return redirect("inventory:assets")
    return _form_page(request, form, "Add an asset", "inventory:assets")


@erp_permission_required("inventory.manage")
def asset_edit(request, pk):
    asset = get_object_or_404(Asset.objects.select_related("school"), pk=pk)
    form = AssetForm(request.POST or None, instance=asset, school=asset.school)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("ASSET_UPDATED", request=request, school=asset.school, object_type="Asset",
                  object_id=asset.pk, message=f"Asset {asset.tag} updated")
        messages.success(request, "Asset saved.")
        return redirect("inventory:assets")
    return _form_page(request, form, f"Edit {asset.tag}", "inventory:assets")


@erp_permission_required("inventory.manage")
@require_POST
def asset_status(request, pk):
    asset = get_object_or_404(Asset.objects.select_related("school"), pk=pk)
    try:
        services.set_asset_status(asset, request.POST.get("status", ""), request.POST.get("reason", ""))
    except services.InventoryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("ASSET_STATUS_CHANGED", request=request, school=asset.school, object_type="Asset",
                  object_id=asset.pk, message=f"Asset {asset.tag} set to {request.POST.get('status')}")
        messages.success(request, "Status updated.")
    return redirect("inventory:assets")