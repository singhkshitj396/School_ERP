from django.contrib import admin

from .models import (
    Concession, FeeHead, FeeSettings, FeeStructure, Invoice, InvoiceLine, Payment, PaymentOrder,
)


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(FeeHead)
class FeeHeadAdmin(admin.ModelAdmin):
    list_display = ("name", "school", "is_active")
    list_filter = ("school",)


@admin.register(FeeStructure)
class FeeStructureAdmin(admin.ModelAdmin):
    list_display = ("session", "school_class", "fee_head", "amount", "school")
    list_filter = ("school",)


admin.site.register(FeeSettings)
admin.site.register(Concession)


@admin.register(Invoice)
class InvoiceAdmin(ReadOnlyAdmin):
    list_display = ("invoice_no", "student", "title", "total_amount", "status", "due_date", "school")
    list_filter = ("school", "status")
    search_fields = ("invoice_no",)


admin.site.register(InvoiceLine, ReadOnlyAdmin)


@admin.register(Payment)
class PaymentAdmin(ReadOnlyAdmin):
    list_display = ("receipt_no", "invoice", "amount", "method", "paid_on", "voided_at", "school")
    list_filter = ("school", "method")

@admin.register(PaymentOrder)
class PaymentOrderAdmin(ReadOnlyAdmin):
    list_display = ("razorpay_order_id", "invoice", "amount", "status", "school")
    list_filter = ("school", "status")