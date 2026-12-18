from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.decorators import erp_permission_required
from apps.audit.services import log as audit_log
from apps.core.http import flash_form_errors, require_school

from . import services
from .forms import BookForm, SettingsForm
from .models import Book, BookCopy, Loan

Fine = Loan.FineStatus


def _name(loan):
    if loan.student_id:
        return loan.student.full_name
    return loan.user.get_full_name() or loan.user.get_username()


# ------------------------------------------------------------------ books ---
@erp_permission_required("library.view")
def book_list(request):
    qs = Book.objects.annotate(
        total=Count("copies", filter=~Q(copies__status="withdrawn")),
        available=Count("copies", filter=Q(copies__status="available")),
    )
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(author__icontains=q)
                       | Q(isbn__icontains=q) | Q(category__icontains=q))
    page = Paginator(qs.order_by("title", "id"), 25).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "library/book_list.html", {
        "page": page, "q": q, "qs_params": params.urlencode(),
        "can_manage": request.user.has_erp_perm("library.manage"),
    })


@erp_permission_required("library.manage")
def book_create(request):
    school = require_school(request)
    if school is None:
        return redirect("library:book_list")
    form = BookForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        book = form.save(commit=False)
        book.school = school
        book.save()
        count = form.cleaned_data["copies"]
        if count:
            services.add_copies(book, count)
        audit_log("BOOK_CREATED", request=request, school=school, object_type="Book",
                  object_id=book.pk, message=f"Book '{book.title}' added with {count} copies")
        messages.success(request, f"Book added with {count} copy(ies).")
        return redirect("library:book_detail", pk=book.pk)
    return render(request, "form_page.html", {
        "form": form, "title": "Add a book", "cancel_url": "library:book_list"})


@erp_permission_required("library.manage")
def book_edit(request, pk):
    book = get_object_or_404(Book.objects.select_related("school"), pk=pk)
    form = BookForm(request.POST or None, instance=book, with_copies=False)
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("BOOK_UPDATED", request=request, school=book.school, object_type="Book",
                  object_id=book.pk, message=f"Book '{book.title}' updated")
        messages.success(request, "Book saved.")
        return redirect("library:book_detail", pk=book.pk)
    return render(request, "form_page.html", {
        "form": form, "title": f"Edit {book.title}", "cancel_url": "library:book_list"})


@erp_permission_required("library.view")
def book_detail(request, pk):
    book = get_object_or_404(Book.objects.select_related("school"), pk=pk)
    loans = list(Loan.all_objects.filter(copy__book=book)
                 .select_related("copy", "student", "user")[:30])
    for loan in loans:
        loan.borrower_name = _name(loan)
    return render(request, "library/book_detail.html", {
        "book": book, "copies": BookCopy.all_objects.filter(book=book),
        "loans": loans, "can_manage": request.user.has_erp_perm("library.manage"),
    })


@erp_permission_required("library.manage")
@require_POST
def copies_add(request, pk):
    book = get_object_or_404(Book.objects.select_related("school"), pk=pk)
    raw = request.POST.get("count", "")
    try:
        added = services.add_copies(book, int(raw))
    except (ValueError, services.LibraryError) as exc:
        messages.error(request, str(exc) if isinstance(exc, services.LibraryError)
                       else "Enter a whole number of copies.")
    else:
        audit_log("COPIES_ADDED", request=request, school=book.school, object_type="Book",
                  object_id=book.pk, message=f"{len(added)} copies added to '{book.title}'")
        messages.success(request, f"{len(added)} copy(ies) added.")
    return redirect("library:book_detail", pk=book.pk)


@erp_permission_required("library.manage")
@require_POST
def copy_action(request, pk):
    copy = get_object_or_404(BookCopy.objects.select_related("book", "school"), pk=pk)
    action = request.POST.get("action", "")
    try:
        services.set_copy_status(copy, action)
    except services.LibraryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("COPY_STATUS_CHANGED", request=request, school=copy.school,
                  object_type="BookCopy", object_id=copy.pk,
                  message=f"Copy {copy.accession_no}: {action}")
        messages.success(request, "Copy updated.")
    return redirect("library:book_detail", pk=copy.book_id)


# ------------------------------------------------------------ circulation ---
@erp_permission_required("library.circulate")
def circulation(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    overdue = services.overdue_loans(school)
    for loan in overdue:
        loan.borrower_name = _name(loan)
    return render(request, "library/circulation.html", {
        "overdue": overdue[:10], "overdue_total": len(overdue),
        "cfg": services.get_settings(school),
        "can_manage": request.user.has_erp_perm("library.manage"),
    })


@erp_permission_required("library.circulate")
@require_POST
def issue(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    try:
        loan = services.issue_book(
            school=school, accession_no=request.POST.get("accession", ""),
            kind=request.POST.get("kind", ""), ident=request.POST.get("ident", ""), by=request.user)
    except services.LibraryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("BOOK_ISSUED", request=request, school=school, object_type="Loan",
                  object_id=loan.pk, message=f"{loan.copy.accession_no} issued to {_name(loan)}")
        messages.success(request, f"Issued to {_name(loan)}. Due on {loan.due_date}.")
    return redirect("library:circulation")


@erp_permission_required("library.circulate")
@require_POST
def return_view(request):
    school = require_school(request)
    if school is None:
        return redirect("dashboard:home")
    try:
        loan = services.return_book(
            school=school, accession_no=request.POST.get("accession", ""), by=request.user)
    except services.LibraryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("BOOK_RETURNED", request=request, school=school, object_type="Loan",
                  object_id=loan.pk, message=f"{loan.copy.accession_no} returned by {_name(loan)}")
        text = f"Returned by {_name(loan)}."
        if loan.fine_status == Fine.DUE:
            text += f" Late fine due: {loan.fine_amount}."
        messages.success(request, text)
    return redirect("library:circulation")


@erp_permission_required("library.circulate")
@require_POST
def renew(request, pk):
    loan = get_object_or_404(Loan.objects.select_related("school", "copy"), pk=pk)
    try:
        services.renew_loan(loan)
    except services.LibraryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("LOAN_RENEWED", request=request, school=loan.school, object_type="Loan",
                  object_id=loan.pk, message=f"Loan of {loan.copy.accession_no} renewed")
        messages.success(request, "Loan renewed.")
    return redirect("library:loans")


@erp_permission_required("library.circulate")
@require_POST
def lost(request, pk):
    loan = get_object_or_404(Loan.objects.select_related("school", "copy"), pk=pk)
    try:
        services.mark_lost(loan, cost=request.POST.get("cost", "0"), note=request.POST.get("note", ""))
    except services.LibraryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("BOOK_LOST", request=request, school=loan.school, object_type="Loan",
                  object_id=loan.pk, message=f"{loan.copy.accession_no} reported lost")
        messages.success(request, "Marked as lost. The replacement cost is now a fine due.")
    return redirect("library:loans")


@erp_permission_required("library.circulate")
@require_POST
def fine(request, pk):
    loan = get_object_or_404(Loan.objects.select_related("school", "copy"), pk=pk)
    action = request.POST.get("action", "")
    try:
        services.settle_fine(loan, action=action, note=request.POST.get("note", ""))
    except services.LibraryError as exc:
        messages.error(request, str(exc))
    else:
        audit_log("LIBRARY_FINE_SETTLED", request=request, school=loan.school,
                  object_type="Loan", object_id=loan.pk,
                  message=f"Fine of loan {loan.pk} marked {action}")
        messages.success(request, "Fine updated.")
    return redirect("library:loans")


# ------------------------------------------------------------------ loans ---
@erp_permission_required("library.view")
def loans(request):
    school = request.school
    today = services.local_today(school) if school else timezone.localdate()
    qs = Loan.objects.select_related("copy__book", "student", "user")
    status = request.GET.get("status", "open")
    if status == "overdue":
        qs = qs.filter(closed_on__isnull=True, due_date__lt=today)
    elif status == "returned":
        qs = qs.filter(outcome=Loan.Outcome.RETURNED)
    elif status == "lost":
        qs = qs.filter(outcome=Loan.Outcome.LOST)
    elif status == "fines":
        qs = qs.filter(fine_status=Fine.DUE)
    elif status == "all":
        pass
    else:
        status = "open"
        qs = qs.filter(closed_on__isnull=True)
    q = request.GET.get("q", "").strip()[:100]
    if q:
        qs = qs.filter(
            Q(copy__accession_no__icontains=q) | Q(copy__book__title__icontains=q)
            | Q(student__first_name__icontains=q) | Q(student__last_name__icontains=q)
            | Q(student__admission_no__icontains=q) | Q(user__username__icontains=q)
            | Q(user__first_name__icontains=q))
    page = Paginator(qs.order_by("due_date", "id") if status in ("open", "overdue") else qs,
                     25).get_page(request.GET.get("page"))
    page.object_list = list(page.object_list)
    for loan in page.object_list:
        loan.borrower_name = _name(loan)
        loan.days_late = (today - loan.due_date).days if loan.is_open and loan.due_date < today else 0
    params = request.GET.copy()
    params.pop("page", None)
    return render(request, "library/loans.html", {
        "page": page, "status": status, "q": q, "qs_params": urlencode(params),
        "statuses": [("open", "Out now"), ("overdue", "Overdue"), ("fines", "Fines due"),
                     ("returned", "Returned"), ("lost", "Lost"), ("all", "All")],
        "can_circulate": request.user.has_erp_perm("library.circulate"),
    })


@erp_permission_required("library.manage")
def settings_edit(request):
    school = require_school(request)
    if school is None:
        return redirect("library:circulation")
    form = SettingsForm(request.POST or None, instance=services.get_settings(school))
    if request.method == "POST" and form.is_valid():
        form.save()
        audit_log("LIBRARY_SETTINGS_CHANGED", request=request, school=school,
                  message="Library settings changed")
        messages.success(request, "Settings saved.")
        return redirect("library:circulation")
    if request.method == "POST":
        flash_form_errors(request, form)
    return render(request, "form_page.html", {
        "form": form, "title": "Library settings", "cancel_url": "library:circulation"})