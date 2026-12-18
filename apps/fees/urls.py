from django.urls import path

from . import views, views_online

app_name = "fees"

urlpatterns = [
    path("", views.invoice_list, name="invoice_list"),
    path("generate/", views.invoice_generate, name="invoice_generate"),
    path("invoices/<int:pk>/", views.invoice_detail, name="invoice_detail"),
    path("invoices/<int:pk>/pay/", views.payment_create, name="payment_create"),
    path("invoices/<int:pk>/cancel/", views.invoice_cancel, name="invoice_cancel"),
    path("invoices/<int:pk>/late-fee/", views.late_fee_apply, name="late_fee_apply"),
    path("payments/<int:pk>/void/", views.payment_void, name="payment_void"),
    path("receipts/<int:pk>/", views.receipt, name="receipt"),
    path("heads/", views.head_list, name="head_list"),
    path("heads/new/", views.head_create, name="head_create"),
    path("heads/<int:pk>/delete/", views.head_delete, name="head_delete"),
    path("structure/", views.structure_list, name="structure_list"),
    path("structure/add/", views.structure_add, name="structure_add"),
    path("structure/<int:pk>/delete/", views.structure_delete, name="structure_delete"),
    path("concessions/", views.concession_list, name="concession_list"),
    path("concessions/add/", views.concession_add, name="concession_add"),
    path("concessions/<int:pk>/delete/", views.concession_delete, name="concession_delete"),
    path("settings/", views.settings_edit, name="settings"),
    path("portal/<int:student_pk>/", views.portal_fees, name="portal_fees"),
    path("portal/<int:student_pk>/receipt/<int:payment_pk>/", views.portal_receipt, name="portal_receipt"),
    path("online/", views_online.online_list, name="online_list"),
    path("online/<int:pk>/resolve/", views_online.online_resolve, name="online_resolve"),
    path("online/webhook/", views_online.webhook, name="online_webhook"),
    path("online/callback/", views_online.callback, name="online_callback"),
    path("portal/<int:student_pk>/invoice/<int:invoice_pk>/pay/", views_online.portal_pay, name="portal_pay"),

]