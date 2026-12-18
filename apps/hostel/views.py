from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import require_school

from . import services
from .forms import AllocateForm, HostelFeeForm, HostelForm, RoomForm
from .models import Allocation, Hostel, Room


def _form_page(request, form, title, cancel, submit_label="Save"):
    return render(request, "form_page.html", {
        "form": form, "title": title, "cancel_url": cancel, "submit_label": submit_label})


@erp_permission_required("hostel.view")
def hostels(request):
    rows = services.hostel_rows(list(Hostel.objects.select_related("warden")))
    return render(request, "hostel/hostels.html", {
        "rows": rows, "can_manage": request.user.has_erp_perm("hostel.manage"),
        "can_allocate": request.user.has_erp_perm("hostel.allocate")})


@erp_permission_required("hostel.manage")
def hostel_create(request):
    school = require_school(request)
    if school is None:
        return redirect("hostel:hostels")
    form = HostelForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school = school
        obj.save()
        audit_log("HOSTEL_CREATED", request=request, school=school, object_type="Hostel",
                  object_id=obj.pk, message=f"Hostel '{obj.name}' created")
        messages.success(request, "Hostel created. Add its rooms.")
        return redirect("hostel:hostel_detail", pk=obj.pk)
    return _form_page(request, form, "Add a hostel", "hostel:hostels")


@erp_permission_required("hostel.manage")
def hostel_edit(request, pk):
    obj = get_object_or_404(Hostel.objects.select_related("school"), pk=pk)
    form = HostelForm(request.POST or None, instance=obj, school=obj.school)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("HOSTEL_UPDATED", request=request, school=obj.school, object_type="Hostel",
                  object_id=obj.pk, message=f"Hostel '{obj.name}' updated")
        messages.success(request, "Hostel saved.")
        return redirect("hostel:hostel_detail", pk=obj.pk)
    return _form_page(request, form, f"Edit {obj.name}", "hostel:hostels")


@erp_permission_required("hostel.view")
def hostel_detail(request, pk):
    hostel = get_object_or_404(Hostel.objects.select_related("warden", "school"), pk=pk)
    rooms = list(Room.all_objects.filter(hostel=hostel))
    residents = (Allocation.all_objects.filter(room__hostel=hostel, end_date__isnull=True)
                 .select_related("student", "room").order_by("room__number", "student__first_name"))
    return render(request, "hostel/hostel_detail.html", {
        "hostel": hostel, "rooms": services.room_rows(rooms), "residents": residents,
        "can_manage": request.user.has_erp_perm("hostel.manage"),
        "can_allocate": request.user.has_erp_perm("hostel.allocate")})


@erp_permission_required("hostel.manage")
def room_create(request, hostel_pk):
    hostel = get_object_or_404(Hostel.objects.select_related("school"), pk=hostel_pk)
    form = RoomForm(request.POST or None, hostel=hostel)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.school, obj.hostel = hostel.school, hostel
        obj.save()
        audit_log("ROOM_CREATED", request=request, school=hostel.school, object_type="Room",
                  object_id=obj.pk, message=f"Room {obj} created")
        messages.success(request, "Room added.")
        return redirect("hostel:hostel_detail", pk=hostel.pk)
    return _form_page(request, form, f"Add a room to {hostel.name}", "hostel:hostels")


@erp_permission_required("hostel.manage")
def room_edit(request, pk):
    room = get_object_or_404(Room.objects.select_related("hostel", "school"), pk=pk)
    form = RoomForm(request.POST or None, instance=room, hostel=room.hostel)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("ROOM_UPDATED", request=request, school=room.school, object_type="Room",
                  object_id=room.pk, message=f"Room {room} updated")
        messages.success(request, "Room saved.")
        return redirect("hostel:hostel_detail", pk=room.hostel_id)
    return _form_page(request, form, f"Edit room {room}", "hostel:hostels")


@erp_permission_required("hostel.allocate")
def allocate(request):
    school = require_school(request)
    if school is None:
        return redirect("hostel:hostels")
    initial = {}
    raw = request.GET.get("room", "")
    if raw.isdigit():
        initial["room"] = int(raw)
    form = AllocateForm(request.POST or None, school=school, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            alloc = services.allocate_student(
                school=school, admission_no=form.cleaned_data["admission_no"],
                room=form.cleaned_data["room"], by=request.user)
        except services.HostelError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("HOSTEL_ALLOCATED", request=request, school=school, object_type="Allocation",
                      object_id=alloc.pk,
                      message=f"{alloc.student.admission_no} allocated to {alloc.room}")
            messages.success(request, "Student allocated.")
            return redirect("hostel:hostel_detail", pk=alloc.room.hostel_id)
    return _form_page(request, form, "Allocate a student to a room", "hostel:allocations", "Allocate")


@erp_permission_required("hostel.allocate")
@require_POST
def vacate(request, pk):
    alloc = get_object_or_404(Allocation.objects.select_related("student", "room__hostel", "school"), pk=pk)
    try:
        services.vacate(alloc, reason=request.POST.get("reason", ""))
    except services.HostelError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("HOSTEL_VACATED", request=request, school=alloc.school, object_type="Allocation",
                  object_id=alloc.pk, message=f"{alloc.student.admission_no} vacated {alloc.room}")
        messages.success(request, "Room vacated.")
    return redirect("hostel:hostel_detail", pk=alloc.room.hostel_id)


@erp_permission_required("hostel.view")
def allocations(request):
    qs = Allocation.objects.select_related("student", "room__hostel")
    status = request.GET.get("status", "open")
    if status == "past":
        qs = qs.filter(end_date__isnull=False)
    elif status == "all":
        pass
    else:
        status = "open"
        qs = qs.filter(end_date__isnull=True)
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
                       | Q(student__admission_no__icontains=q) | Q(room__number__icontains=q)
                       | Q(room__hostel__name__icontains=q))
    page = Paginator(qs.order_by("-start_date", "-id"), 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "hostel/allocations.html", {
        "page": page, "status": status, "q": q, "qs_params": params.urlencode(),
        "can_allocate": request.user.has_erp_perm("hostel.allocate")})


@erp_permission_required("hostel.manage", "fees.manage")
def hostel_fees(request):
    school = require_school(request)
    if school is None:
        return redirect("hostel:hostels")
    form = HostelFeeForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            created, skipped = services.generate_hostel_invoices(
                school=school, fee_head=d["fee_head"], amount=d["amount"],
                title=d["title"], due_date=d["due_date"])
        except services.HostelError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("HOSTEL_FEES_GENERATED", request=request, school=school,
                      message=f"{created} hostel invoices '{d['title']}' created",
                      metadata={"created": created, "skipped": skipped})
            messages.success(request, f"{created} invoice(s) created, {skipped} skipped (already invoiced).")
            return redirect("fees:invoice_list")
    return _form_page(request, form, "Generate hostel fee invoices", "hostel:hostels", "Generate")