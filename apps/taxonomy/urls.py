from django.urls import path

from . import views

app_name = "taxonomy"

urlpatterns = [
    path("", views.CanonicalControlListView.as_view(), name="list"),
    path("coverage/", views.CoverageReportView.as_view(), name="coverage"),
]
