from django.contrib import admin

from .models import BoardingMark, DriverToken, Route, SosAlert, Stop, StudentTransport, Trip, Vehicle, LocationPing, ReminderLog

admin.site.register(Vehicle)
admin.site.register(Route)
admin.site.register(Stop)
admin.site.register(StudentTransport)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DriverToken)
class DriverTokenAdmin(ReadOnlyAdmin):
    #exclude = ("token_hash",)
    include = ("token_hash",)


admin.site.register(Trip, ReadOnlyAdmin)
admin.site.register(BoardingMark, ReadOnlyAdmin)
admin.site.register(SosAlert, ReadOnlyAdmin)
admin.site.register(LocationPing, ReadOnlyAdmin)
admin.site.register(ReminderLog, ReadOnlyAdmin)