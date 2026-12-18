from django.contrib import admin

from .models import Allocation, Hostel, Room

admin.site.register(Hostel)
admin.site.register(Room)


@admin.register(Allocation)
class AllocationAdmin(admin.ModelAdmin):
    list_display = ("student", "room", "start_date", "end_date", "school")
    list_filter = ("school",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False