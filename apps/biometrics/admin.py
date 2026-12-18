from django.contrib import admin

from .models import FaceTemplate, RegisteredDevice


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(RegisteredDevice)
class RegisteredDeviceAdmin(ReadOnlyAdmin):
    list_display = ("name", "school", "is_active", "last_seen_at")
    exclude = ("token_hash",)


@admin.register(FaceTemplate)
class FaceTemplateAdmin(ReadOnlyAdmin):
    list_display = ("user", "school", "model_name", "dimension", "consent_given_at")
    exclude = ("embedding_enc",)