import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.services import log as audit_log
from apps.core.http import require_school
from apps.exports.services import to_csv_bytes

from . import services
from .models import ImportBatch

PERM = {"students": "imports.students", "staff": "imports.staff"}
Status = ImportBatch.Status


def _check_kind(request, kind):
    if kind not in PERM:
        raise Http404
    if not request.user.has_erp_perm(PERM[kind]):
        raise PermissionDenied


def _own_batch(request, pk):
    batch = get_object_or_404(ImportBatch.objects.filter(created_by=request.user), pk=pk)
    if not request.user.has_erp_perm(PERM[batch.kind]):
        raise PermissionDenied
    return batch


def _wipe(batch, status, result=None):
    batch.status = status
    batch.rows = []
    if result is not None:
        batch.result = result
    batch.save(update_fields=["status", "rows", "result", "updated_at"])


@login_required
def home(request):
    can = {kind: request.user.has_erp_perm(perm) for kind, perm in PERM.items()}
    if not any(can.values()):
        raise PermissionDenied
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    return render(request, "imports/home.html", {
        "can_students": can["students"], "can_staff": can["staff"],
        "student_required": services.REQUIRED["students"],
        "student_optional": [c for c in services.COLUMNS["students"] if c not in services.REQUIRED["students"]],
        "staff_required": services.REQUIRED["staff"],
        "staff_optional": [c for c in services.COLUMNS["staff"] if c not in services.REQUIRED["staff"]],
        "recent": ImportBatch.objects.filter(created_by=request.user)[:10],
        "max_rows": services.MAX_ROWS,
    })


@login_required
def sample(request, kind):
    _check_kind(request, kind)
    content = to_csv_bytes(services.COLUMNS[kind], [services.SAMPLE_ROW[kind]])
    response = HttpResponse(content, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="import_{kind}_sample.csv"'
    return response


@login_required
@require_POST
def upload(request, kind):
    _check_kind(request, kind)
    school = require_school(request)
    if school is None:
        return redirect("imports:home")
    back = redirect("imports:home")
    upload_file = request.FILES.get("file")
    if upload_file is None:
        messages.error(request, "Choose a CSV file.")
        return back
    if not upload_file.name.lower().endswith(".csv"):
        messages.error(request, "Only .csv files are accepted. In Excel use Save As, CSV UTF-8.")
        return back
    if upload_file.size > services.MAX_BYTES:
        messages.error(request, "The file is too large.")
        return back
    if kind == "students" and school.current_session is None:
        messages.error(request, "Set a current academic session first.")
        return back
    try:
        rows, ignored = services.parse_csv(upload_file.read(services.MAX_BYTES + 1), kind)
    except services.ImportFileError as exc:
        messages.error(request, str(exc))
        return back
    batch = ImportBatch.all_objects.create(
        school=school, kind=kind, filename=os.path.basename(upload_file.name)[:150],
        rows=rows, row_count=len(rows), created_by=request.user,
    )
    audit_log("IMPORT_UPLOADED", request=request, school=school, object_type="ImportBatch",
              object_id=batch.pk, message=f"{kind} import file uploaded ({len(rows)} rows)")
    if ignored:
        messages.info(request, "Ignored unknown columns: " + ", ".join(ignored))
    return redirect("imports:batch", pk=batch.pk)


@login_required
def batch(request, pk):
    batch = _own_batch(request, pk)
    context = {"batch": batch}
    if batch.status == Status.PENDING:
        results = services.validate(batch)
        problems = [r for r in results if r["status"] != "ok"]
        context.update(
            counts=services.counts(results), problems=problems[:100],
            more_problems=max(0, len(problems) - 100),
            sample=[r for r in results if r["status"] == "ok"][:20],
        )
    return render(request, "imports/preview.html", context)


@login_required
@require_POST
def confirm(request, pk):
    batch = _own_batch(request, pk)
    if batch.status == Status.PENDING and batch.expired:
        messages.error(request, "This upload expired. Upload the file again.")
        return redirect("imports:batch", pk=batch.pk)
    claimed = ImportBatch.all_objects.filter(pk=batch.pk, status=Status.PENDING).update(status=Status.RUNNING)
    if not claimed:
        messages.error(request, "This import was already processed.")
        return redirect("imports:batch", pk=batch.pk)
    batch.refresh_from_db()
    try:
        results = services.validate(batch)
    except Exception:
        ImportBatch.all_objects.filter(pk=batch.pk).update(status=Status.PENDING)
        raise
    result = services.run_import(batch, request.user, results)
    _wipe(batch, Status.DONE, result)
    audit_log(
        "IMPORT_STUDENTS" if batch.kind == "students" else "IMPORT_STAFF",
        request=request, school=batch.school, object_type="ImportBatch", object_id=batch.pk,
        message=f"{result['created']} {batch.kind} records imported",
        metadata={k: result[k] for k in ("created", "skipped", "errors", "failed_total")},
    )
    messages.success(request, f"{result['created']} imported, {result['skipped']} skipped, "
                              f"{result['errors'] + result['failed_total']} not imported.")
    return redirect("imports:batch", pk=batch.pk)


@login_required
@require_POST
def cancel(request, pk):
    batch = _own_batch(request, pk)
    if batch.status == Status.PENDING:
        _wipe(batch, Status.CANCELLED)
        messages.success(request, "Import cancelled and the uploaded data deleted.")
    return redirect("imports:home")