import logging
from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage, get_connection
from django.core.validators import validate_email
from django.conf import settings
from django.utils import timezone

from apps.attendance.services import staff_queryset
from apps.fees import services as fee_services
from apps.fees.models import Invoice
from apps.students.models import Enrollment, Guardian, StudentGuardian
from integrations import sms as sms_integration
from integrations.base import NotConfigured
from integrations.sms import SMSSendError

from .models import Announcement, MessageLog, Notification

logger = logging.getLogger(__name__)

CHANNELS = ("inapp", "email", "sms")
MAX_RECIPIENTS = 200
MAX_REMINDER_INVOICES = 100
REMINDER_COOLDOWN_DAYS = 3

Status = MessageLog.Status


class CommunicationError(Exception):
    pass


@dataclass
class Recipient:
    name: str
    user: object = None
    email: str = ""
    phone: str = ""


# ---------------------------------------------------------------- status ---
def channel_status():
    try:
        sms_integration.get_gateway()
        sms_ready, sms_note = True, "Configured"
    except NotConfigured as exc:
        sms_ready, sms_note = False, str(exc)
    backend = settings.EMAIL_BACKEND
    if backend.endswith("console.EmailBackend"):
        email_note = "Development mode: emails are printed in the terminal, not delivered."
    elif backend.endswith("smtp.EmailBackend"):
        email_note = "SMTP"
    else:
        email_note = backend
    return {"sms_ready": sms_ready, "sms_note": sms_note, "email_note": email_note}


# ------------------------------------------------------------ recipients ---
def _guardian_recipient(guardian):
    user = guardian.user
    return Recipient(
        name=guardian.name,
        user=user if user is not None and user.is_active else None,
        email=guardian.email or (user.email if user is not None else "") or "",
        phone=guardian.phone or "",
    )


def guardian_recipients(school, school_class=None):
    session = school.current_session
    if session is None:
        return []
    enrolled = Enrollment.all_objects.filter(
        school=school, session=session, student__status="enrolled"
    )
    if school_class is not None:
        enrolled = enrolled.filter(school_class=school_class)
    guardians = (
        Guardian.all_objects.filter(
            school=school, student_links__student_id__in=enrolled.values("student_id")
        )
        .select_related("user").distinct().order_by("name", "pk")
    )
    return [_guardian_recipient(g) for g in guardians]


def staff_recipients(school):
    return [
        Recipient(
            name=u.get_full_name() or u.get_username(), user=u,
            email=u.email or "", phone=u.phone or "",
        )
        for u in staff_queryset(school)
    ]


def resolve_audience(school, audience, school_class):
    if audience == Announcement.Audience.PARENTS_ALL:
        return guardian_recipients(school)
    if audience == Announcement.Audience.PARENTS_CLASS:
        return guardian_recipients(school, school_class)
    if audience == Announcement.Audience.STAFF_ALL:
        return staff_recipients(school)
    raise CommunicationError("Invalid audience.")


# ------------------------------------------------------------- dispatcher ---
class Dispatcher:
    """Delivers to recipients over the chosen channels and logs every attempt."""

    def __init__(self, *, school, user, channels, purpose, announcement=None):
        channels = list(channels)
        if not channels or set(channels) - set(CHANNELS):
            raise CommunicationError("Choose at least one valid channel.")
        self.school = school
        self.user = user
        self.channels = set(channels)
        self.purpose = purpose
        self.announcement = announcement
        self.counts = {"sent": 0, "failed": 0, "skipped": 0}
        self.gateway = None
        self.connection = None
        self._email_error = ""
        self._logs = []
        self._notifications = []
        if "sms" in self.channels:
            try:
                self.gateway = sms_integration.get_gateway()
            except NotConfigured:
                raise CommunicationError("SMS is not configured on this platform.")

    def __enter__(self):
        if "email" in self.channels:
            try:
                self.connection = get_connection(fail_silently=False)
                self.connection.open()
            except Exception:
                logger.exception("Could not open the email connection")
                self.connection = None
                self._email_error = "Email server unavailable."
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.connection is not None:
            try:
                self.connection.close()
            except Exception:
                logger.exception("Could not close the email connection")
        if self._logs:
            MessageLog.all_objects.bulk_create(self._logs, batch_size=200)
        if self._notifications:
            Notification.all_objects.bulk_create(self._notifications, batch_size=200)
        return False

    def _log(self, channel, recipient, address, title, body, status, error, ref):
        self.counts[status] += 1
        self._logs.append(MessageLog(
            school=self.school, channel=channel, purpose=self.purpose,
            recipient_name=recipient.name[:150], recipient_address=address[:255],
            subject=title[:200], body=body, status=status, error=error[:255], ref=ref,
            announcement=self.announcement, sent_by=self.user,
        ))

    def send(self, recipient, *, title, body, sms_text=None, ref=""):
        if "inapp" in self.channels:
            if recipient.user is not None:
                self._notifications.append(Notification(
                    school=self.school, user=recipient.user, title=title[:150],
                    body=body, announcement=self.announcement,
                ))
                self._log("inapp", recipient, recipient.user.get_username(),
                          title, body, Status.SENT, "", ref)
            else:
                self._log("inapp", recipient, "", title, body, Status.SKIPPED,
                          "No active portal login.", ref)

        if "email" in self.channels:
            address = recipient.email
            if not address:
                self._log("email", recipient, "", title, body, Status.SKIPPED,
                          "No email address.", ref)
            elif not self._valid_email(address):
                self._log("email", recipient, address, title, body, Status.SKIPPED,
                          "Invalid email address.", ref)
            elif self._email_error:
                self._log("email", recipient, address, title, body, Status.FAILED,
                          self._email_error, ref)
            else:
                try:
                    delivered = EmailMessage(
                        subject=title, body=body, to=[address], connection=self.connection
                    ).send(fail_silently=False)
                except Exception:
                    logger.exception("Email delivery failed")
                    delivered = 0
                if delivered:
                    self._log("email", recipient, address, title, body, Status.SENT, "", ref)
                else:
                    self._log("email", recipient, address, title, body, Status.FAILED,
                              "Could not send email.", ref)

        if "sms" in self.channels:
            number = recipient.phone
            text = sms_text or body
            if not number:
                self._log("sms", recipient, "", title, text, Status.SKIPPED,
                          "No phone number.", ref)
            else:
                try:
                    self.gateway.send(number, text)
                except SMSSendError as exc:
                    self._log("sms", recipient, number, title, text, Status.FAILED, str(exc), ref)
                except Exception:
                    logger.exception("SMS delivery failed")
                    self._log("sms", recipient, number, title, text, Status.FAILED,
                              "Could not send SMS.", ref)
                else:
                    self._log("sms", recipient, number, title, text, Status.SENT, "", ref)

    @staticmethod
    def _valid_email(address):
        try:
            validate_email(address)
        except ValidationError:
            return False
        return True


# ----------------------------------------------------------- announcements ---
def send_announcement(*, school, user, title, body, audience, school_class, channels):
    title = (title or "").strip()
    body = (body or "").strip()
    if not title or not body:
        raise CommunicationError("A title and a message are required.")
    if "\n" in title or "\r" in title:
        raise CommunicationError("The title must be a single line.")
    if audience not in Announcement.Audience.values:
        raise CommunicationError("Invalid audience.")
    if audience == Announcement.Audience.PARENTS_CLASS:
        if school_class is None or school_class.school_id != school.pk:
            raise CommunicationError("Choose a class of this school.")
    else:
        school_class = None

    recipients = resolve_audience(school, audience, school_class)
    if not recipients:
        raise CommunicationError("There are no recipients for this audience.")
    if len(recipients) > MAX_RECIPIENTS:
        raise CommunicationError(
            f"Too many recipients ({len(recipients)}). The limit is {MAX_RECIPIENTS} per send. "
            "Send by class instead."
        )

    dispatcher = Dispatcher(
        school=school, user=user, channels=channels, purpose=MessageLog.Purpose.ANNOUNCEMENT
    )  # raises if SMS is requested but not configured, before anything is stored
    announcement = Announcement.all_objects.create(
        school=school, title=title, body=body, audience=audience, school_class=school_class,
        channels=sorted(set(channels)), recipients_total=len(recipients), created_by=user,
    )
    dispatcher.announcement = announcement
    sms_text = f"{title}: {body}"
    with dispatcher as d:
        for recipient in recipients:
            d.send(recipient, title=title, body=body, sms_text=sms_text)
    announcement.sent_count = d.counts["sent"]
    announcement.failed_count = d.counts["failed"]
    announcement.skipped_count = d.counts["skipped"]
    announcement.save()
    return announcement


# ----------------------------------------------------------- fee reminders ---
def fee_reminder_candidates(school):
    """Overdue unpaid/partial invoices, each flagged if reminded within the cooldown."""
    today = fee_services.local_today(school)
    invoices = list(
        fee_services.with_paid(
            Invoice.all_objects.filter(
                school=school, due_date__lt=today,
                status__in=[Invoice.Status.UNPAID, Invoice.Status.PARTIAL],
            ).select_related("student")
        ).order_by("due_date", "id")
    )
    since = timezone.now() - timedelta(days=REMINDER_COOLDOWN_DAYS)
    recent = set(
        MessageLog.all_objects.filter(
            school=school, purpose=MessageLog.Purpose.FEE_REMINDER, status=Status.SENT,
            created_at__gte=since, ref__startswith="invoice:",
        ).values_list("ref", flat=True)
    )
    return [
        {"invoice": inv, "balance": inv.total_amount - inv.paid_sum,
         "recent": f"invoice:{inv.pk}" in recent}
        for inv in invoices
    ]


def send_fee_reminders(*, school, user, channels):
    rows = [r for r in fee_reminder_candidates(school) if not r["recent"]]
    rows = rows[:MAX_REMINDER_INVOICES]
    if not rows:
        raise CommunicationError("No overdue invoices need a reminder right now.")

    dispatcher = Dispatcher(
        school=school, user=user, channels=channels, purpose=MessageLog.Purpose.FEE_REMINDER
    )
    links = StudentGuardian.all_objects.filter(
        school=school, student_id__in=[r["invoice"].student_id for r in rows]
    ).select_related("guardian__user")
    guardians_by_student = {}
    for link in links:
        guardians_by_student.setdefault(link.student_id, []).append(link.guardian)

    no_guardian = 0
    with dispatcher as d:
        for row in rows:
            invoice = row["invoice"]
            guardians = guardians_by_student.get(invoice.student_id, [])
            if not guardians:
                no_guardian += 1
                continue
            text = (
                f"Fee reminder: {invoice.student.full_name} - invoice {invoice.invoice_no} "
                f"({invoice.title}), balance {row['balance']}, was due on "
                f"{invoice.due_date:%d-%m-%Y}. Please pay at the school office. "
                f"- {school.display_name}"
            )
            for guardian in guardians:
                d.send(_guardian_recipient(guardian), title="Fee reminder", body=text,
                       ref=f"invoice:{invoice.pk}")
    return {"invoices": len(rows), "no_guardian": no_guardian, "counts": dict(d.counts)}