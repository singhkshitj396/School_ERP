from django import forms
from django.contrib import admin, messages

from . import services
from .models import License


class AddLicenseForm(forms.ModelForm):
    class Meta:
        model = License
        fields = ["plan", "duration_days", "school", "redeem_by", "note"]

    def clean(self):
        cleaned = super().clean()
        if not self.errors:
            try:
                services.validate_fields(cleaned.get("plan"), cleaned.get("duration_days"),
                                         cleaned.get("school"), cleaned.get("redeem_by"))
            except services.LicenseError as exc:
                raise forms.ValidationError(str(exc))
        return cleaned


@admin.register(License)
class LicenseAdmin(admin.ModelAdmin):
    list_display = ("label", "plan", "duration_days", "school", "status", "redeem_by",
                    "redeemed_school", "redeemed_at", "created_at")
    list_filter = ("status", "plan")
    search_fields = ("key_hint", "note", "school__name", "redeemed_school__name")
    actions = ["revoke_selected"]
    CHANGE_FIELDS = ["label", "status", "plan", "duration_days", "school", "redeem_by", "note", "created_by",
                     "created_at", "redeemed_school", "redeemed_by", "redeemed_at", "period_start",
                     "period_end", "revoked_at", "revoked_reason"]

    @admin.display(description="Key")
    def label(self, obj):
        return obj.label

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = AddLicenseForm
        return super().get_form(request, obj, **kwargs)

    def get_fields(self, request, obj=None):
        return ["plan", "duration_days", "school", "redeem_by", "note"] if obj is None else self.CHANGE_FIELDS

    def get_readonly_fields(self, request, obj=None):
        return [] if obj is None else [f for f in self.CHANGE_FIELDS if f != "note"]

    def save_model(self, request, obj, form, change):
        if change:
            obj.save(update_fields=["note", "updated_at"])
            return
        raw = services.issue_instance(obj, by=request.user)
        self.message_user(
            request, f"License key: {raw}   (copy it now. It is shown only once and cannot be recovered.)",
            level=messages.WARNING)

    @admin.action(description="Revoke selected unused licenses")
    def revoke_selected(self, request, queryset):
        done = skipped = 0
        for lic in queryset:
            try:
                services.revoke_license(lic, "Revoked from the admin panel", by=request.user)
                done += 1
            except services.LicenseError:
                skipped += 1
        self.message_user(request, f"{done} revoked, {skipped} skipped (already used or revoked).")

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False