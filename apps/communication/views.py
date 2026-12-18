from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import require_school

from . import services
from .forms import AnnouncementForm, ReminderForm
from .models import Announcement, MessageLog, Notification


# ------------------------------------------------------------------ inbox ---
@login_required
def inbox(request):
    qs = Notification.all_objects.filter(user=request.user).order_by("-created_at", "-id")
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "communication/inbox.html", {"page": page})


@login_required
@require_POST
def mark_read(request, pk):
    note = get_object_or_404(Notification.all_objects.filter(user=request.user), pk=pk)
    if note.read_at is None:
        note.read_at = timezone.now()
        note.save(update_fields=["read_at", "updated_at"])
    return redirect("communication:inbox")


@login_required
@require_POST
def mark_all_read(request):
    Notification.all_objects.filter(user=request.user, read_at__isnull=True).update(
        read_at=timezone.now()
    )
    return redirect("communication:inbox")


# ---------------------------------------------------------- announcements ---
@erp_permission_required("communication.view")
def announcement_list(request):
    qs = Announcement.objects.select_related("school", "created_by", "school_class")
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    return render(request, "communication/announcement_list.html", {"page": page})


@erp_permission_required("communication.announce")
def announce(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    form = AnnouncementForm(request.POST or None, school=school)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            announcement = services.send_announcement(
                school=school, user=request.user, title=d["title"], body=d["body"],
                audience=d["audience"], school_class=d["school_class"], channels=form.channels(),
            )
        except services.CommunicationError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("ANNOUNCEMENT_SENT", request=request, school=school,
                      object_type="Announcement", object_id=announcement.pk,
                      message=f"Announcement '{announcement.title}' to {announcement.audience}",
                      metadata={"sent": announcement.sent_count, "failed": announcement.failed_count,
                                "skipped": announcement.skipped_count})
            messages.success(
                request,
                f"Announcement processed: {announcement.sent_count} sent, "
                f"{announcement.failed_count} failed, {announcement.skipped_count} skipped.",
            )
            return redirect("communication:announcements")
    return render(request, "communication/announce.html", {
        "form": form, "channel_status": services.channel_status(),
    })


# -------------------------------------------------------------------- log ---
@erp_permission_required("communication.view")
def message_log(request):
    qs = MessageLog.objects.select_related("sent_by")
    selected = {}
    for key, choices in (("channel", MessageLog.Channel), ("status", MessageLog.Status),
                         ("purpose", MessageLog.Purpose)):
        value = request.GET.get(key, "").strip()
        if value in choices.values:
            qs = qs.filter(**{key: value})
        else:
            value = ""
        selected[key] = value
    page = Paginator(qs, 50).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "communication/message_log.html", {
        "page": page, "selected": selected, "qs_params": urlencode(params),
        "channel_choices": MessageLog.Channel.choices,
        "status_choices": MessageLog.Status.choices,
        "purpose_choices": MessageLog.Purpose.choices,
    })


# ---------------------------------------------------------- fee reminders ---
@erp_permission_required("communication.fee_reminders")
def fee_reminders(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    form = ReminderForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            result = services.send_fee_reminders(
                school=school, user=request.user, channels=form.channels()
            )
        except services.CommunicationError as exc:
            messages.error(request, str(exc))
        else:
            counts = result["counts"]
            audit_log("FEE_REMINDERS_SENT", request=request, school=school,
                      message=f"Fee reminders processed for {result['invoices']} invoices",
                      metadata={"counts": counts, "no_guardian": result["no_guardian"]})
            text = (f"Reminders processed for {result['invoices']} invoices: {counts['sent']} sent, "
                    f"{counts['failed']} failed, {counts['skipped']} skipped.")
            if result["no_guardian"]:
                text += f" {result['no_guardian']} invoice(s) have no guardian linked."
            messages.success(request, text)
            return redirect("communication:fee_reminders")
    rows = services.fee_reminder_candidates(school)
    return render(request, "communication/fee_reminders.html", {
        "form": form, "rows": rows[:300], "total": len(rows),
        "waiting": sum(1 for r in rows if not r["recent"]),
        "channel_status": services.channel_status(),
        "cooldown_days": services.REMINDER_COOLDOWN_DAYS,
        "batch_limit": services.MAX_REMINDER_INVOICES,
    })