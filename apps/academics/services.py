from django.db import transaction

from apps.accounts.models import User

from .models import GRID_DAYS, WEEKDAYS, TimetableEntry

DAY_NAMES = dict(WEEKDAYS)
VALID_GRID_DAYS = {d for d, _ in GRID_DAYS}


class TimetableError(Exception):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def teacher_queryset(school):
    """Active users of this school whose role code is 'teacher'."""
    return User.objects.filter(
        school=school, is_active=True, role__code="teacher"
    ).order_by("first_name", "username")


def teacher_label(user):
    return user.get_full_name() or user.get_username()


def find_teacher_clash(school, teacher_id, day, period_id, exclude_section_id=None):
    qs = TimetableEntry.all_objects.filter(
        school=school, assignment__teacher_id=teacher_id, day=day, period_id=period_id
    )
    if exclude_section_id is not None:
        qs = qs.exclude(section_id=exclude_section_id)
    return qs.select_related("section__school_class").first()


@transaction.atomic
def save_section_timetable(section, cells):
    """
    cells: {(day, Period): SubjectAssignment or None}
    None clears the slot. Slots not present in `cells` are left untouched.
    All cells are validated first; nothing is written if any is invalid.
    """
    errors = []
    for (day, period), assignment in cells.items():
        slot = f"{DAY_NAMES.get(day, day)} {period.name}"
        if day not in VALID_GRID_DAYS:
            errors.append(f"{slot}: invalid day.")
            continue
        if period.school_id != section.school_id or period.is_break:
            errors.append(f"{slot}: this period cannot hold a lesson.")
            continue
        if assignment is None:
            continue
        if assignment.section_id != section.pk:
            errors.append(f"{slot}: the subject is not assigned to this section.")
            continue
        if assignment.teacher_id:
            clash = find_teacher_clash(
                section.school_id, assignment.teacher_id, day, period.pk, section.pk
            )
            if clash:
                errors.append(
                    f"{slot}: {teacher_label(assignment.teacher)} already teaches "
                    f"{clash.section} at that time."
                )
    if errors:
        raise TimetableError(errors)

    existing = {
        (e.day, e.period_id): e
        for e in TimetableEntry.all_objects.filter(school=section.school, section=section)
    }
    for (day, period), assignment in cells.items():
        entry = existing.get((day, period.pk))
        if assignment is None:
            if entry is not None:
                entry.delete()
        elif entry is None:
            TimetableEntry.all_objects.create(
                school=section.school, section=section, day=day,
                period=period, assignment=assignment,
            )
        elif entry.assignment_id != assignment.pk:
            entry.assignment = assignment
            entry.save(update_fields=["assignment", "updated_at"])


@transaction.atomic
def set_assignment_teacher(assignment, teacher):
    """Change (or clear) the teacher, refusing if it would double-book them."""
    if teacher is not None:
        if teacher.school_id != assignment.school_id:
            raise TimetableError(["The teacher must belong to this school."])
        errors = []
        entries = TimetableEntry.all_objects.filter(assignment=assignment).select_related("period")
        for entry in entries:
            clash = find_teacher_clash(
                assignment.school_id, teacher.pk, entry.day, entry.period_id, assignment.section_id
            )
            if clash:
                errors.append(
                    f"{DAY_NAMES.get(entry.day)} {entry.period.name}: "
                    f"{teacher_label(teacher)} already teaches {clash.section}."
                )
        if errors:
            raise TimetableError(errors)
    assignment.teacher = teacher
    assignment.save(update_fields=["teacher", "updated_at"])
    return assignment


def build_grid(periods, entries):
    by_key = {(e.day, e.period_id): e for e in entries}
    rows = []
    for period in periods:
        cells = []
        if not period.is_break:
            cells = [
                {"day": d, "entry": by_key.get((d, period.pk))} for d, _name in GRID_DAYS
            ]
        rows.append({"period": period, "cells": cells})
    return rows