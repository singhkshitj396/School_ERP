import os
from urllib.parse import urlencode
from .forms import DesignForm
from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from apps.academics.models import SchoolClass
from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core import uploads
from apps.core.http import private_file_response, require_school
from apps.hr.models import StaffProfile
from apps.students.models import Student

from . import services
from .models import IDCard

KINDS = IDCard.Kind


def _kind(raw):
    return raw if raw in KINDS.values else KINDS.STUDENT.value


def _class(school, raw):
    raw = (raw or "").strip()
    if raw.isdigit():
        return SchoolClass.all_objects.filter(school=school, pk=int(raw)).first()
    return None


def _list_url(kind, cls="", q=""):
    params = {"kind": kind}
    if (cls or "").isdigit():
        params["cls"] = cls
    if q:
        params["q"] = q[:100]
    return f"{reverse('idcards:list')}?{urlencode(params)}"


def _back(request, kind):
    return redirect(_list_url(kind, request.POST.get("cls", ""), request.POST.get("q", "")))


def _serve_photo(card):
    field = services.card_photo(card)
    if not field:
        raise Http404
    content_type = uploads.CONTENT_TYPES.get(os.path.splitext(field.name)[1].lower())
    if content_type is None:
        raise Http404
    try:
        handle = field.storage.open(field.name, "rb")
    except OSError:
        raise Http404
    return private_file_response(handle, content_type)


# ------------------------------------------------------------------- list ---
@erp_permission_required("idcards.view")
def card_list(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    kind = _kind(request.GET.get("kind", ""))
    q = request.GET.get("q", "").strip()[:100]
    school_class = _class(school, request.GET.get("cls")) if kind == KINDS.STUDENT else None
    if kind == KINDS.STUDENT:
        people = services.student_people(
            school, class_id=school_class.pk if school_class else None, q=q)
    else:
        people = services.staff_people(school, q=q)
    page = Paginator(people, 25).get_page(request.GET.get("page"))
    rows = services.list_rows(school, kind, list(page.object_list))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "idcards/card_list.html", {
        "page": page, "rows": rows, "kind": kind, "q": q, "school_class": school_class,
        "classes": SchoolClass.all_objects.filter(school=school),
        "qs_params": params.urlencode(),
        "can_manage": request.user.has_erp_perm("idcards.manage"),
    })


# ---------------------------------------------------------------- actions ---
@erp_permission_required("idcards.manage")
@require_POST
def card_issue(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    kind = _kind(request.POST.get("kind", ""))
    raw = request.POST.get("person_id", "")
    if not raw.isdigit():
        raise Http404
    if kind == KINDS.STUDENT:
        person = get_object_or_404(Student.objects.all(), pk=int(raw))
    else:
        person = get_object_or_404(StaffProfile.objects.all(), user_id=int(raw))
    try:
        card = services.issue_card(school=school, kind=kind, person=person, by=request.user)
    except services.CardError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("ID_CARD_ISSUED", request=request, school=school, object_type="IDCard",
                  object_id=card.pk, message=f"ID card {card.card_no} issued ({kind})")
        messages.success(request, f"Card {card.card_no} issued, valid until {card.valid_until}.")
    return _back(request, kind)


@erp_permission_required("idcards.manage")
@require_POST
def card_issue_missing(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    kind = _kind(request.POST.get("kind", ""))
    school_class = _class(school, request.POST.get("cls")) if kind == KINDS.STUDENT else None
    result = services.issue_missing(
        school=school, kind=kind, class_id=school_class.pk if school_class else None, by=request.user)
    audit_log("ID_CARDS_BULK_ISSUED", request=request, school=school,
              message=f"{result['created']} {kind} ID cards issued", metadata=result)
    text = f"{result['created']} card(s) issued, {result['already']} already had a valid card."
    if result["remaining"]:
        text += f" {result['remaining']} more are waiting. Run it again."
    messages.success(request, text)
    return _back(request, kind)


@erp_permission_required("idcards.manage")
@require_POST
def card_reissue(request, pk):
    card = get_object_or_404(IDCard.objects.all(), pk=pk)
    try:
        new = services.reissue_card(card, reason=request.POST.get("reason", ""), by=request.user)
    except services.CardError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("ID_CARD_REISSUED", request=request, school=card.school, object_type="IDCard",
                  object_id=new.pk, message=f"ID card {card.card_no} replaced by {new.card_no}")
        messages.success(request, f"Old card revoked. New card {new.card_no} issued.")
    return _back(request, card.kind)


@erp_permission_required("idcards.manage")
@require_POST
def card_revoke(request, pk):
    card = get_object_or_404(IDCard.objects.all(), pk=pk)
    try:
        services.revoke_card(card, reason=request.POST.get("reason", ""))
    except services.CardError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("ID_CARD_REVOKED", request=request, school=card.school, object_type="IDCard",
                  object_id=card.pk, message=f"ID card {card.card_no} revoked")
        messages.success(request, "Card revoked. Its QR no longer verifies.")
    return _back(request, card.kind)


# ------------------------------------------------------------------ print ---
# def _print_page(request, school, cards, note=""):
#     data = services.build_cards(school, cards, services.public_base(request))
#     audit_log("ID_CARDS_PRINTED", request=request, school=school,
#               message=f"{len(data)} ID card(s) opened for printing")
#     return render(request, "idcards/card_print.html", {
#         "cards": data, "school": school, "accent": services.accent_color(school),
#         "note": note, "back_url": reverse("idcards:list"),
#     })
def _print_context(school, design, data, note, back_url):
    return {
        "cards": data, "school": school, "design": design, "note": note, "back_url": back_url,
        "accent": design.header_color or services.accent_color(school),
        "fs": services.FONT_PT[design.font_size],
    }


def _print_page(request, school, cards, note=""):
    design = services.get_design(school)
    data = services.build_cards(school, cards, services.public_base(request), design)
    audit_log("ID_CARDS_PRINTED", request=request, school=school,
              message=f"{len(data)} ID card(s) opened for printing")
    return render(request, "idcards/card_print.html",
                  _print_context(school, design, data, note, reverse("idcards:list")))


@erp_permission_required("idcards.manage")
def design_edit(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    form = DesignForm(request.POST or None, instance=services.get_design(school))
    if request.method == "POST" and form.is_valid():
        changed = list(form.changed_data)
        form.save()
        audit_log("ID_CARD_DESIGN_CHANGED", request=request, school=school,
                  message="ID card design changed", metadata={"fields": changed})
        messages.success(request, "Card design saved. Use the previews to check it.")
        return redirect("idcards:design")
    return render(request, "idcards/design.html", {"form": form})


@erp_permission_required("idcards.manage")
def design_preview(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    design = services.get_design(school)
    student, staff = services.sample_cards(school, design, services.public_base(request))
    data = [staff] if request.GET.get("kind") == "staff" else [student]
    return render(request, "idcards/card_print.html", _print_context(
        school, design, data, "Sample data. This is only a preview of the saved design.",
        reverse("idcards:design")))

@erp_permission_required("idcards.view")
def card_print(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    kind = _kind(request.GET.get("kind", ""))
    today = services.local_today(school)
    qs = IDCard.objects.filter(
        kind=kind, revoked_at__isnull=True, valid_until__gte=today
    ).select_related("student", "user")
    if kind == KINDS.STUDENT:
        qs = qs.filter(student__status="enrolled")
        school_class = _class(school, request.GET.get("cls"))
        if school_class:
            ids = list(services.student_people(school, class_id=school_class.pk)
                       .values_list("pk", flat=True))
            qs = qs.filter(student_id__in=ids)
        qs = qs.order_by("student__first_name", "student__last_name", "id")
    else:
        qs = qs.filter(user__is_active=True).order_by("user__first_name", "user__username", "id")
    total = qs.count()
    cards = list(qs[:services.MAX_PRINT])
    if not cards:
        messages.error(request, "There are no valid cards to print for this selection. Issue cards first.")
        return redirect(_list_url(kind, request.GET.get("cls", "")))
    note = ""
    if total > services.MAX_PRINT:
        note = (f"Showing the first {services.MAX_PRINT} of {total} cards. "
                "Filter by class to print the rest.")
    return _print_page(request, school, cards, note)


@erp_permission_required("idcards.view")
def card_print_one(request, pk):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    card = get_object_or_404(IDCard.objects.select_related("student", "user"), pk=pk)
    if card.status_on(services.local_today(school)) != "valid" or not services.person_active(card):
        messages.error(request, "Only valid cards of current students or staff can be printed.")
        return redirect(_list_url(card.kind))
    return _print_page(request, school, [card])


@erp_permission_required("idcards.view")
def card_photo(request, pk):
    card = get_object_or_404(IDCard.objects.select_related("student", "user"), pk=pk)
    return _serve_photo(card)


# ----------------------------------------------------- public verification ---
def _public_headers(response):
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex"
    return response


def _find(token):
    return (
        IDCard.all_objects.select_related("school", "student", "user")
        .filter(token=token).first()
    )


@require_safe
def verify(request, token):
    card = _find(token)
    context = {"token": token, "full_url": None}
    if card is None:
        context["state"] = "unknown"
        return _public_headers(render(request, "idcards/verify.html", context, status=404))
    state = services.verification_state(card)
    context.update(state=state, card=card, card_school=card.school)
    if state == "valid":
        context["details"] = services.public_details(card)
    user = request.user
    if user.is_authenticated and (user.is_superuser or user.school_id == card.school_id):
        if card.kind == KINDS.STUDENT and user.has_erp_perm("students.view"):
            context["full_url"] = reverse("students:detail", args=[card.student_id])
        elif card.kind == KINDS.STAFF and user.has_erp_perm("hr.view_personal"):
            context["full_url"] = reverse("hr:staff_detail", args=[card.user_id])
    return _public_headers(render(request, "idcards/verify.html", context))


@require_safe
def verify_photo(request, token):
    card = _find(token)
    if card is None or services.verification_state(card) != "valid":
        raise Http404
    return _public_headers(_serve_photo(card))