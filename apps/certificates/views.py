from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import require_school
from apps.idcards import services as card_services

from . import services
from .forms import IssueForm
from .models import Certificate


@erp_permission_required("certificates.view")
def certificate_list(request):
    qs = Certificate.objects.select_related("student")
    kind = request.GET.get("kind", "")
    if kind in Certificate.Kind.values:
        qs = qs.filter(kind=kind)
    else:
        kind = ""
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
                       | Q(student__admission_no__icontains=q) | Q(serial_no__icontains=q))
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "certificates/list.html", {
        "page": page, "kind": kind, "q": q, "kinds": Certificate.Kind.choices,
        "qs_params": params.urlencode(), "can_issue": request.user.has_erp_perm("certificates.issue")})


@erp_permission_required("certificates.issue")
def certificate_issue(request):
    school = require_school(request)
    if school is None:
        return redirect("certificates:list")
    form = IssueForm(request.POST or None, initial={"kind": request.GET.get("kind", "bonafide")})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            cert = services.issue_certificate(
                school=school, kind=d["kind"], admission_no=d["admission_no"], by=request.user,
                purpose=d["purpose"], conduct=d["conduct"], leaving_date=d["leaving_date"],
                leaving_reason=d["leaving_reason"], remarks=d["remarks"])
        except services.CertificateError as exc:
            form.add_error(None, str(exc))
        else:
            audit_log("CERTIFICATE_ISSUED", request=request, school=school, object_type="Certificate",
                      object_id=cert.pk, message=f"{cert.serial_no} issued ({cert.kind})")
            messages.success(request, f"{cert.get_kind_display()} {cert.serial_no} issued. Use Print to open it.")
            return redirect("certificates:list")
    return render(request, "form_page.html", {
        "form": form, "title": "Issue a certificate", "cancel_url": "certificates:list"})


@erp_permission_required("certificates.view")
def certificate_print(request, pk):
    cert = get_object_or_404(Certificate.objects.select_related("school", "student"), pk=pk)
    if cert.revoked_at is not None:
        messages.error(request, "A revoked certificate cannot be printed.")
        return redirect("certificates:list")
    duplicate = cert.copies_printed > 0
    Certificate.all_objects.filter(pk=cert.pk).update(copies_printed=F("copies_printed") + 1)
    audit_log("CERTIFICATE_PRINTED", request=request, school=cert.school, object_type="Certificate",
              object_id=cert.pk, message=f"{cert.serial_no} opened for printing" + (" (duplicate)" if duplicate else ""))
    verify_url = card_services.public_base(request) + reverse("certificates:verify", args=[cert.token])
    return render(request, "certificates/print.html", {
        "cert": cert, "c": services.display_context(cert), "school": cert.school,
        "duplicate": duplicate, "qr": card_services.qr_data_uri(verify_url), "verify_url": verify_url})


@erp_permission_required("certificates.issue")
@require_POST
def certificate_revoke(request, pk):
    cert = get_object_or_404(Certificate.objects.select_related("school"), pk=pk)
    try:
        services.revoke_certificate(cert, reason=request.POST.get("reason", ""))
    except services.CertificateError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("CERTIFICATE_REVOKED", request=request, school=cert.school, object_type="Certificate",
                  object_id=cert.pk, message=f"{cert.serial_no} revoked")
        messages.success(request, "Certificate revoked. Its QR code no longer verifies.")
    return redirect("certificates:list")


@require_safe
def verify(request, token):
    cert = Certificate.all_objects.select_related("school").filter(token=token).first()
    context = {"state": "unknown"}
    status = 404
    if cert is not None:
        status = 200
        context = {"state": "revoked" if cert.revoked_at else "valid", "cert": cert,
                   "card_school": cert.school, "student_name": cert.data.get("name", "")}
    response = render(request, "certificates/verify.html", context, status=status)
    response["Cache-Control"] = "no-store"
    response["Referrer-Policy"] = "no-referrer"
    response["X-Robots-Tag"] = "noindex"
    return response