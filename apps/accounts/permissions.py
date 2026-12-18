"""
Permission catalog. Later phases ADD their own entries here.
Codenames use "module.action".
"""

PERMISSION_CATALOG = {
    "Biometrics": [
        ("biometrics.view", "View kiosk devices and enrolled faces"),
        ("biometrics.manage", "Register kiosks, enroll and delete face templates"),
        ("biometrics.reports", "View the face-punch anomaly report"),
    ],
    "Settings": [
        ("settings.manage", "Edit the school profile (contact details, logo, colours, timezone)"),
    ],
    "Export": [
        ("exports.students", "Export student lists (CSV/Excel)"),
        ("exports.staff", "Export staff lists, no salary or ID numbers (CSV/Excel)"),
        ("exports.results", "Export exam toppers (CSV/Excel)"),
    ],
    "Import": [
        ("imports.students", "Import students from CSV (adds new records only)"),
        ("imports.staff", "Import staff from CSV (creates logins, adds new records only)"),
    ],
    "Certificates": [
        ("certificates.view", "View and print certificates"),
        ("certificates.issue", "Issue and revoke certificates"),
    ],
    "Reports": [
        ("reports.attendance", "View attendance registers and the low-attendance list"),
    ],
    "Users & Roles": [
        ("accounts.view_users", "View users"),
        ("accounts.manage_users", "Create and edit users"),
        ("accounts.manage_roles", "Manage roles and permissions"),
    ],
    "Transport": [
        ("transport.view", "View vehicles, routes, trips and alerts"),
        ("transport.manage", "Manage vehicles, routes, stops, assignments and driver tokens"),
        ("transport.drive", "Use the driver page: start and end trips, mark boarding, send location and SOS"),
    ],
    "Audit": [
        ("audit.view", "View audit log"),
    ],
    "Academics": [
        ("academics.view", "View classes, sections and sessions"),
        ("academics.manage", "Manage classes, sections and sessions"),
    ],
    "Students": [
        ("students.view", "View students"),
        ("students.manage", "Admit, edit and promote students"),
        ("students.change_status", "Change student status (transfer, withdraw, alumni)"),
        ("students.view_personal", "View student/guardian personal records and documents"),
        ("students.reveal_ids", "Reveal full student/guardian Aadhaar/PAN (password required, audited)"),
    ],
    "ID cards": [
        ("idcards.view", "View and print ID cards (shows phone numbers on the printout)"),
        ("idcards.manage", "Issue, reissue and revoke ID cards"),
    ],
    "Admissions": [
        ("admissions.view", "View admission applications"),
        ("admissions.manage", "Manage admission applications"),
    ],
    "Attendance": [
        ("attendance.punch", "Punch own attendance (staff)"),
        ("attendance.mark_students", "Mark student attendance"),
        ("attendance.view_staff", "View staff attendance and punch log"),
        ("attendance.manage", "Manage zones, settings and manual punches"),
    ],
    "Examinations": [
        ("exams.view", "View exams, results and report cards"),
        ("exams.manage", "Manage exams, exam subjects and grade scale"),
        ("exams.enter_marks", "Enter marks"),
        ("exams.publish", "Publish and unpublish results"),
    ],
    "Fees": [
        ("fees.view", "View fees, invoices and receipts"),
        ("fees.manage", "Manage fee heads, structure, concessions, settings and invoices"),
        ("fees.collect", "Record payments and apply late fees"),
        ("fees.void", "Void payments and cancel invoices"),
    ],
    "Communication": [
        ("communication.view", "View announcements and the message log"),
        ("communication.announce", "Send announcements"),
        ("communication.fee_reminders", "Send fee reminders"),
    ],
    "HR": [
        ("hr.self", "Apply for own leave and view own payslips"),
        ("hr.view", "View staff directory, holidays and leave types"),
        ("hr.manage", "Manage staff profiles (incl. salary), holidays and leave types"),
        ("hr.approve_leave", "Approve or reject leave requests"),
        ("hr.payroll", "Generate, finalize and pay payroll; see all payslips"),
        ("hr.reveal_ids", "Reveal full Aadhaar/PAN/bank numbers (password required, audited)"),
    ],
    "Library": [
        ("library.view", "View catalogue, loans and library dashboard"),
        ("library.manage", "Manage books, copies and library settings"),
        ("library.circulate", "Issue, return and renew books; handle fines"),
    ],
    "Inventory": [
        ("inventory.view", "View stock items, movements and assets"),
        ("inventory.manage", "Manage items and assets, change asset status"),
        ("inventory.stock", "Record stock in, out and adjustments"),
    ],
    "Hostel": [
        ("hostel.view", "View hostels, rooms, residents and the hostel dashboard"),
        ("hostel.manage", "Manage hostels and rooms, generate hostel fees"),
        ("hostel.allocate", "Allocate and vacate residents"),
    ],
    "Parent portal": [
        ("portal.view_children", "View own children (parents)"),
    ],
}

ALL_PERMISSIONS = {
    code for items in PERMISSION_CATALOG.values() for code, _label in items
}

# (code, name, permissions)  "*" = everything, always (cannot be edited)
DEFAULT_ROLES = [
    ("school_admin", "School Admin", "*"),
    ("principal", "Principal", [
        "accounts.view_users", "audit.view", "academics.view",
        "students.view", "admissions.view", "attendance.view_staff",
        "exams.view", "exams.publish", "fees.view",
        "communication.view", "communication.announce",
        "hr.self", "hr.view", "hr.approve_leave", "hr.view_personal", "hr.reveal_ids",
        "students.view_personal", "students.reveal_ids",
        "exports.students", "exports.staff", "exports.results",
        "idcards.view", "idcards.manage", "library.view", "transport.view",
        "inventory.view", "hostel.view",        
        "certificates.view", "certificates.issue","biometrics.reports","reports.attendance",
        
    ]),
    ("hr_manager", "HR Manager", [
        "attendance.punch", "attendance.view_staff", "communication.view",
        "hr.self", "hr.view", "hr.manage", "hr.approve_leave",
        "hr.view_personal", "hr.reveal_ids", "exports.staff",
    ]),
    ("teacher", "Teacher", [
        "academics.view", "students.view",
        "attendance.punch", "attendance.mark_students",
        "exams.view", "exams.enter_marks", "hr.self",
    ]),
    ("accountant", "Accountant", [
        "attendance.punch", "fees.view", "fees.manage", "fees.collect",
        "communication.view", "communication.fee_reminders",
        "hr.self", "hr.view", "hr.payroll", "exports.students",
    ]),
    ("librarian", "Librarian", [
        "attendance.punch", "hr.self",
        "library.view", "library.manage", "library.circulate",
    ]),
    ("transport_manager", "Transport Manager", [
        "attendance.punch", "hr.self", "transport.view", "transport.manage",
    ]),
    ("warden", "Warden", [
        "attendance.punch", "hr.self", "hostel.view", "hostel.allocate",
    ]),
    ("student", "Student", []),
    ("parent", "Parent", ["portal.view_children"]),
    ("driver", "Driver", ["attendance.punch", "hr.self", "transport.drive"]),
]