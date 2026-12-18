from django.contrib import admin

from .models import AcademicSession, School, SchoolSettings, SubscriptionPlan


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "max_students", "max_staff", "price_monthly", "is_active")


class SchoolSettingsInline(admin.StackedInline):
    model = SchoolSettings
    can_delete = False


@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "plan", "city", "is_active", "subscription_end")
    list_filter = ("is_active", "plan")
    search_fields = ("name", "code", "city")
    inlines = [SchoolSettingsInline]


@admin.register(AcademicSession)
class AcademicSessionAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "start_date", "end_date", "is_current")
    list_filter = ("school", "is_current")