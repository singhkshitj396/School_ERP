from django.urls import path

from . import views

app_name = "imports"

urlpatterns = [
    path("", views.home, name="home"),
    path("upload/<slug:kind>/", views.upload, name="upload"),
    path("sample/<slug:kind>/", views.sample, name="sample"),
    path("batch/<int:pk>/", views.batch, name="batch"),
    path("batch/<int:pk>/confirm/", views.confirm, name="confirm"),
    path("batch/<int:pk>/cancel/", views.cancel, name="cancel"),
]