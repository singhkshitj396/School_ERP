# core/permissions.py
from functools import wraps
from django.core.exceptions import PermissionDenied

ROLE_PERMISSIONS_MAP = {
    'SUPER_ADMIN': ['*'],
    'SCHOOL_ADMIN': [
        'view_dashboard', 'view_reports', 'view_students', 'add_student', 'change_student', 'delete_student',
        'export_students', 'import_students', 'view_staff', 'add_staff', 'change_staff', 'delete_staff',
        'view_fees', 'collect_fee', 'manage_fee_structure', 'delete_fee_receipt', 'view_expenses',
        'view_academics', 'manage_timetable', 'view_exams', 'entry_marks', 'publish_results',
        'view_backup', 'manage_backup', 'restore_backup', 'view_activity_logs', 'manage_sessions'
    ],
    'PRINCIPAL': [
        'view_dashboard', 'view_reports', 'view_students', 'change_student', 'export_students',
        'view_staff', 'approve_leaves', 'view_fees', 'view_academics', 'manage_timetable',
        'view_exams', 'publish_results', 'view_activity_logs'
    ],
    'FINANCE_ADMIN': [
        'view_dashboard', 'view_reports', 'view_fees', 'collect_fee', 'manage_fee_structure',
        'delete_fee_receipt', 'view_expenses', 'manage_expenses', 'view_payroll'
    ],
    'ACCOUNTANT': ['view_dashboard', 'view_fees', 'collect_fee', 'print_receipt', 'view_expenses', 'add_expense'],
    'TEACHER': ['view_dashboard', 'view_students', 'view_academics', 'view_timetable', 'mark_attendance', 'view_exams', 'entry_marks'],
    'PARENT': ['view_dashboard', 'view_my_student', 'view_my_attendance', 'view_my_fees', 'pay_fee_online', 'view_my_results'],
    'STUDENT': ['view_dashboard', 'view_my_profile', 'view_my_timetable', 'view_my_attendance', 'view_my_results'],
}

def has_role(user, allowed_roles):
    if not user or not user.is_authenticated: return False
    if getattr(user, 'is_superuser', False) or getattr(user, 'role', None) == 'SUPER_ADMIN': return True
    return getattr(user, 'role', None) in allowed_roles

def has_permission(user, perm_name):
    if not user or not user.is_authenticated: return False
    if getattr(user, 'is_superuser', False): return True
    role = getattr(user, 'role', None)
    if not role: return False
    perms = ROLE_PERMISSIONS_MAP.get(role, [])
    return '*' in perms or perm_name in perms

def role_required(allowed_roles=None):
    if allowed_roles is None: allowed_roles = []
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login
                return redirect_to_login(request.get_full_path())
            if has_role(request.user, allowed_roles):
                return view_func(request, *args, **kwargs)
            raise PermissionDenied(f"Access Denied: Lacks role privilege for {allowed_roles}.")
        return _wrapped
    return decorator

def permission_required(perm_name):
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login
                return redirect_to_login(request.get_full_path())
            if has_permission(request.user, perm_name):
                return view_func(request, *args, **kwargs)
            raise PermissionDenied(f"Access Denied: Missing permission '{perm_name}'.")
        return _wrapped
    return decorator