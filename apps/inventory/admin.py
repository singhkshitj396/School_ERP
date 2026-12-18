from django.contrib import admin

from .models import Asset, Item, StockMovement

admin.site.register(Item)
admin.site.register(Asset)


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = ("item", "kind", "delta", "balance_after", "school", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False