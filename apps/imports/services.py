import csv
import io
import logging
import re
from datetime import date, datetime, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction

from apps.academics.models import SchoolClass, Section
from apps.accounts.backends import normalize_phone, phone_candidates
from apps.accounts.models import Role, User
from apps.attendance import services as attendance_services
from apps.hr import services as hr_services
from apps.hr.models import StaffProfile
from apps.students import services as student_services
from apps.students.models import Student, StudentGuardian

logger = logging.getLogger(__name__)

MAX_BYTES = 1_000_000
MAX_ROWS = 2000
PHONE_RE = re.compile(r"\+?\d{10,15}")
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y")
GENDERS = {"m": "M", "male": "M", "f": "F", "female": "F", "o": "O", "other": "O"}
EXCLUDED_ROLE_CODES = ("school_admin", "parent", "student")

COLUMNS = {
    "students": [
        "first_name", "last_name", "date_of_birth", "gender", "class", "section", "roll_number",
        "admission_no", "admission_date", "blood_group", "address", "guardian_name",
        "guardian_relation", "guardian_phone", "guardian_email",
    ],
    "staff": [
        "employee_code", "first_name", "last_name", "username", "email", "phone", "role",
        "designation", "department", "joining_date",
    ],
}
REQUIRED = {
    "students": ["first_name", "date_of_birth", "gender", "class", "section"],
    "staff": ["employee_code", "first_name", "username", "role", "joining_date"],
}
SAMPLE_ROW = {
    "students": ["Asha", "Verma", "2016-05-20", "F", "Class 1", "A", "1", "", "", "O+",
                 "12 Main Road", "Rajesh Verma", "father", "9876543210", "rajesh@example.com"],
    "staff": ["E100", "Meena", "Rao", "meena.rao", "meena@example.com", "9876543211",
              "teacher", "Teacher", "Science", "2025-04-01"],
}


class ImportFileError(Exception):
    pass


# ---------------------------------------------------------------- parsing ---
def _norm(header):
    return re.sub(r"\s+", "_", (header or "").strip().lower())


def parse_csv(raw, kind):
    """Returns (rows, ignored_columns). Raises ImportFileError."""
    if len(raw) > MAX_BYTES:
        raise ImportFileError("The file is too large.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportFileError("The file must be saved as CSV UTF-8.")
    if "\x00" in text:
        raise ImportFileError("This does not look like a CSV file.")
    allowed = set(COLUMNS[kind])
    try:
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        if not header:
            raise ImportFileError("The file is empty.")
        cols = [_norm(h) for h in header]
        named = [c for c in cols if c]
        if len(set(named)) != len(named):
            raise ImportFileError("The header row has a repeated column name.")
        missing = [c for c in REQUIRED[kind] if c not in cols]
        if missing:
            raise ImportFileError("Missing required column(s): " + ", ".join(missing))
        rows = []
        for line_no, cells in enumerate(reader, start=2):
            if not any(c.strip() for c in cells):
                continue
            if len(rows) >= MAX_ROWS:
                raise ImportFileError(f"More than {MAX_ROWS} rows. Split the file.")
            row = {"_line": line_no}
            for col, value in zip(cols, cells):
                if col in allowed:
                    row[col] = value.strip()[:300]
            rows.append(row)
    except csv.Error:
        raise ImportFileError("The file could not be read as CSV.")
    if not rows:
        raise ImportFileError("The file has no data rows.")
    return rows, [c for c in named if c not in allowed]


def _cell(row, key):
    return (row.get(key) or "").strip()


def parse_date(value):
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _limit(results, room, message):
    for r in results:
        if r["status"] != "ok":
            continue
        if room <= 0:
            r["status"] = "error"
            r["messages"].append(message)
        else:
            room -= 1


def counts(results):
    out = {"ok": 0, "skip": 0, "error": 0}
    for r in results:
        out[r["status"]] += 1
    return out


# --------------------------------------------------------------- students ---
def validate_students(school, rows):
    today = attendance_services.local_today(school)
    classes = {c.name.lower(): c for c in SchoolClass.all_objects.filter(school=school)}
    sections = {(s.school_class_id, s.name.lower()): s for s in Section.all_objects.filter(school=school)}
    existing = Student.all_objects.filter(school=school)
    existing_adm = {a.lower() for a in existing.values_list("admission_no", flat=True)}
    existing_people = {
        (f.lower(), l.lower(), d)
        for f, l, d in existing.values_list("first_name", "last_name", "date_of_birth")
    }
    seen_adm, seen_people = set(), set()
    results = []
    for row in rows:
        errors = []
        first, last = _cell(row, "first_name"), _cell(row, "last_name")
        if not first:
            errors.append("First name is required.")
        if len(first) > 100 or len(last) > 100:
            errors.append("Names can have at most 100 characters.")

        dob = parse_date(_cell(row, "date_of_birth"))
        if dob is None:
            errors.append("Date of birth must look like 2016-05-20 or 20/05/2016.")
        elif dob > today or dob.year < 1980:
            errors.append("Date of birth is not plausible.")

        gender = GENDERS.get(_cell(row, "gender").lower())
        if gender is None:
            errors.append("Gender must be M, F or O (or male, female, other).")

        school_class = classes.get(_cell(row, "class").lower())
        section = None
        if school_class is None:
            errors.append(f"Class '{_cell(row, 'class')}' does not exist in this school.")
        else:
            section = sections.get((school_class.pk, _cell(row, "section").lower()))
            if section is None:
                errors.append(f"Section '{_cell(row, 'section')}' does not exist in {school_class.name}.")

        roll = None
        raw_roll = _cell(row, "roll_number")
        if raw_roll:
            if raw_roll.isdigit() and 1 <= int(raw_roll) <= 100000:
                roll = int(raw_roll)
            else:
                errors.append("Roll number must be a positive whole number.")

        adm = _cell(row, "admission_no")
        if adm:
            if len(adm) > 30:
                errors.append("Admission number can have at most 30 characters.")
            elif adm.lower() in existing_adm or adm.lower() in seen_adm:
                errors.append(f"Admission number '{adm}' is already used.")

        admission_date = today
        raw_date = _cell(row, "admission_date")
        if raw_date:
            admission_date = parse_date(raw_date)
            if admission_date is None or admission_date > today:
                errors.append("Admission date is invalid or in the future.")
                admission_date = today

        blood = _cell(row, "blood_group")
        if len(blood) > 5:
            errors.append("Blood group can have at most 5 characters.")

        g_name, g_phone = _cell(row, "guardian_name"), _cell(row, "guardian_phone")
        g_email, g_rel = _cell(row, "guardian_email"), _cell(row, "guardian_relation").lower() or "guardian"
        if g_name or g_phone:
            if not (g_name and g_phone):
                errors.append("Guardian name and phone must be given together.")
            else:
                g_phone = normalize_phone(g_phone)
                if not PHONE_RE.fullmatch(g_phone):
                    errors.append("Guardian phone must be 10 to 15 digits.")
                if len(g_name) > 150:
                    errors.append("Guardian name can have at most 150 characters.")
            if g_rel not in StudentGuardian.Relation.values:
                errors.append("Guardian relation must be father, mother, guardian or other.")
            if g_email:
                try:
                    validate_email(g_email)
                except ValidationError:
                    errors.append("Guardian email is invalid.")

        status, label = "ok", f"{first} {last}".strip() or "(no name)"
        if not errors and dob is not None:
            key = (first.lower(), last.lower(), dob)
            if key in existing_people or key in seen_people:
                status = "skip"
                errors.append("Looks like an existing student (same name and date of birth).")
            else:
                seen_people.add(key)
                if adm:
                    seen_adm.add(adm.lower())
        elif errors:
            status = "error"
        results.append({
            "line": row["_line"], "label": label, "status": status, "messages": errors,
            "data": {
                "first_name": first, "last_name": last, "dob": dob, "gender": gender,
                "school_class": school_class, "section": section, "roll": roll,
                "admission_no": adm, "admission_date": admission_date, "blood_group": blood,
                "address": _cell(row, "address"), "g_name": g_name, "g_phone": g_phone,
                "g_email": g_email, "g_relation": g_rel,
            },
        })
    room = school.plan.max_students - student_services.active_student_count(school)
    _limit(results, room, f"Plan student limit of {school.plan.max_students} reached.")
    return results


def _create_student(school, d, user):
    student = Student(
        school=school, admission_no=d["admission_no"], first_name=d["first_name"],
        last_name=d["last_name"], date_of_birth=d["dob"], gender=d["gender"],
        blood_group=d["blood_group"], address=d["address"], admission_date=d["admission_date"],
    )
    student_services.admit_student(
        student=student, school_class=d["school_class"], section=d["section"],
        roll_number=d["roll"], user=user,
    )
    if d["g_phone"]:
        student_services.add_guardian(
            student, name=d["g_name"], relation=d["g_relation"], phone=d["g_phone"],
            email=d["g_email"], is_primary=True,
        )


# ------------------------------------------------------------------ staff ---
def validate_staff(school, rows):
    today = attendance_services.local_today(school)
    roles = {}
    for role in Role.all_objects.filter(school=school).exclude(code__in=EXCLUDED_ROLE_CODES):
        roles[role.code.lower()] = role
    for role in Role.all_objects.filter(school=school).exclude(code__in=EXCLUDED_ROLE_CODES):
        roles.setdefault(role.name.lower(), role)
    existing_codes = {
        c.lower() for c in StaffProfile.all_objects.filter(school=school)
        .values_list("employee_code", flat=True)
    }
    seen_codes, seen_users, seen_emails, seen_phones = set(), set(), set(), set()
    username_field = User._meta.get_field("username")
    results = []
    for row in rows:
        errors = []
        code = _cell(row, "employee_code")
        if not code or len(code) > 30:
            errors.append("Employee code is required (30 characters at most).")
        elif code.lower() in existing_codes or code.lower() in seen_codes:
            errors.append(f"Employee code '{code}' is already used.")

        first, last = _cell(row, "first_name"), _cell(row, "last_name")
        if not first:
            errors.append("First name is required.")
        if len(first) > 150 or len(last) > 150:
            errors.append("Names can have at most 150 characters.")

        username = _cell(row, "username")
        try:
            if not username:
                raise ValidationError("empty")
            username_field.run_validators(username)
        except ValidationError:
            errors.append("Username is missing or has invalid characters.")
        else:
            if username.lower() in seen_users or User.objects.filter(username__iexact=username).exists():
                errors.append(f"Username '{username}' is already taken.")

        email = _cell(row, "email")
        if email:
            try:
                validate_email(email)
            except ValidationError:
                errors.append("Email is invalid.")
            else:
                if email.lower() in seen_emails or User.objects.filter(email__iexact=email).exists():
                    errors.append(f"Email '{email}' is already used.")

        phone = normalize_phone(_cell(row, "phone"))
        if phone:
            if not PHONE_RE.fullmatch(phone):
                errors.append("Phone must be 10 to 15 digits.")
            else:
                candidates = phone_candidates(phone)
                if candidates & seen_phones or User.objects.filter(phone__in=candidates).exists():
                    errors.append(f"Phone '{phone}' is already used.")

        role = roles.get(_cell(row, "role").lower())
        if role is None:
            errors.append(f"Role '{_cell(row, 'role')}' is not available for import.")

        joined = parse_date(_cell(row, "joining_date"))
        if joined is None:
            errors.append("Joining date must look like 2025-04-01 or 01/04/2025.")
        elif joined.year < 1980 or joined > today + timedelta(days=365):
            errors.append("Joining date is not plausible.")

        designation, department = _cell(row, "designation"), _cell(row, "department")
        if len(designation) > 100 or len(department) > 100:
            errors.append("Designation and department can have at most 100 characters.")

        if not errors:
            seen_codes.add(code.lower())
            seen_users.add(username.lower())
            if email:
                seen_emails.add(email.lower())
            if phone:
                seen_phones |= phone_candidates(phone)
        results.append({
            "line": row["_line"], "label": f"{username or '(no username)'} / {code or '-'}",
            "status": "error" if errors else "ok", "messages": errors,
            "data": {
                "employee_code": code, "first_name": first, "last_name": last,
                "username": username, "email": email, "phone": phone, "role": role,
                "designation": designation, "department": department, "joined": joined,
            },
        })
    room = school.plan.max_staff - StaffProfile.all_objects.filter(school=school, is_active=True).count()
    _limit(results, room, f"Plan staff limit of {school.plan.max_staff} reached.")
    return results


def _create_staff(school, d, user):
    hr_services.check_staff_capacity(school)
    account = User(
        username=d["username"], first_name=d["first_name"], last_name=d["last_name"],
        email=d["email"], phone=d["phone"] or None, school=school, role=d["role"],
    )
    account.set_unusable_password()
    account.save()
    StaffProfile.all_objects.create(
        school=school, user=account, employee_code=d["employee_code"],
        designation=d["designation"], department=d["department"], joining_date=d["joined"],
    )


# ------------------------------------------------------------------ batch ---
def validate(batch):
    if batch.kind == "students":
        return validate_students(batch.school, batch.rows)
    return validate_staff(batch.school, batch.rows)


def run_import(batch, user, results):
    """Each valid row is saved on its own. Unexpected row problems never stop the others."""
    school = batch.school
    create = _create_student if batch.kind == "students" else _create_staff
    created, failed = 0, []
    for r in results:
        if r["status"] != "ok":
            continue
        try:
            with transaction.atomic():
                create(school, r["data"], user)
        except (student_services.StudentServiceError, hr_services.HRError) as exc:
            failed.append([r["line"], str(exc)])
        except IntegrityError:
            failed.append([r["line"], "Conflicts with an existing record."])
        except Exception:
            logger.exception("Import row %s failed", r["line"])
            failed.append([r["line"], "Unexpected error."])
        else:
            created += 1
    summary = counts(results)
    return {
        "created": created, "skipped": summary["skip"], "errors": summary["error"],
        "failed": failed[:50], "failed_total": len(failed),
    }