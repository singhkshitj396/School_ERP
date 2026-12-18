from django.contrib import admin

from .models import IDCard


@admin.register(IDCard)
class IDCardAdmin(admin.ModelAdmin):
    list_display = ("card_no", "kind", "school", "issued_on", "valid_until", "revoked_at")
    list_filter = ("school", "kind")
    exclude = ("token",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False