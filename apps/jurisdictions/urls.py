from django.urls import path

from . import views

app_name = "jurisdictions"

urlpatterns = [
    path("", views.RegulationListView.as_view(), name="list"),
]
