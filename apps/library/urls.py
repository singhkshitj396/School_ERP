from django.urls import path

from . import views

app_name = "library"

urlpatterns = [
    path("", views.book_list, name="book_list"),
    path("books/new/", views.book_create, name="book_create"),
    path("books/<int:pk>/", views.book_detail, name="book_detail"),
    path("books/<int:pk>/edit/", views.book_edit, name="book_edit"),
    path("books/<int:pk>/copies/add/", views.copies_add, name="copies_add"),
    path("copies/<int:pk>/action/", views.copy_action, name="copy_action"),
    path("circulation/", views.circulation, name="circulation"),
    path("circulation/issue/", views.issue, name="issue"),
    path("circulation/return/", views.return_view, name="return"),
    path("loans/", views.loans, name="loans"),
    path("loans/<int:pk>/renew/", views.renew, name="renew"),
    path("loans/<int:pk>/lost/", views.lost, name="lost"),
    path("loans/<int:pk>/fine/", views.fine, name="fine"),
    path("settings/", views.settings_edit, name="settings"),
]