from django.contrib import admin

from .models import Book, BookCopy, LibrarySettings, Loan


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "category", "school", "is_active")
    list_filter = ("school",)


admin.site.register(BookCopy, ReadOnlyAdmin)
admin.site.register(LibrarySettings)


@admin.register(Loan)
class LoanAdmin(ReadOnlyAdmin):
    list_display = ("copy", "student", "user", "issued_on", "due_date", "closed_on", "fine_status")
    list_filter = ("school", "fine_status")