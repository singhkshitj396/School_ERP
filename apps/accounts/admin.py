from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import OneTimeCode, Role, User


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ("username", "email", "phone", "school", "role", "is_staff", "is_active")
    list_filter = ("school", "role", "is_staff", "is_superuser", "is_active")
    search_fields = ("username", "email", "phone")
    fieldsets = UserAdmin.fieldsets + (
        ("School", {"fields": ("school", "phone", "role")}),
        ("Lockout", {"fields": ("failed_login_count", "locked_until")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("School", {"fields": ("school", "phone", "role")}),
    )


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "school", "is_system")
    list_filter = ("school", "is_system")


@admin.register(OneTimeCode)
class OneTimeCodeAdmin(admin.ModelAdmin):
    list_display = ("user", "channel", "created_at", "expires_at", "attempts", "consumed_at")
    readonly_fields = ("user", "channel", "code_hash", "expires_at", "attempts", "consumed_at")

    def has_add_permission(self, request):
        return False