from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from apps.core import health

urlpatterns = [
    # path("admin/", admin.site.urls),
    path(settings.ADMIN_URL, admin.site.urls),
    path("healthz/", health.healthz, name="healthz"),
    path("accounts/", include("apps.accounts.urls")),
    path("audit/", include("apps.audit.urls")),
    path("academics/", include("apps.academics.urls")),
    path("students/", include("apps.students.urls")),
    path("", include("apps.dashboard.urls")),    
    path("attendance/", include("apps.attendance.urls")),
    path("exams/", include("apps.exams.urls")),  
    path("fees/", include("apps.fees.urls")),
    path("communication/", include("apps.communication.urls")),
    path("biometrics/", include("apps.biometrics.urls")),          
    path("hr/", include("apps.hr.urls")),
    path("exports/", include("apps.exports.urls")),    
    path("idcards/", include("apps.idcards.urls")),
    path("imports/", include("apps.imports.urls")),
    path("library/", include("apps.library.urls")),
    path("transport/", include("apps.transport.urls")),
    path("inventory/", include("apps.inventory.urls")),
    path("hostel/", include("apps.hostel.urls")),
    path("school-settings/", include("apps.schoolsettings.urls")),
    path("certificates/", include("apps.certificates.urls")),
    path("licenses/", include("apps.licensing.urls")),
    path("reports/", include("apps.reports.urls")),
]


if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)