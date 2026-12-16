from django.urls import path

from . import views

app_name = "usage"

urlpatterns = [
    path("", views.UsageRunListView.as_view(), name="run_list"),
    path("<int:pk>/", views.UsageRunDetailView.as_view(), name="run_detail"),
    path("<int:pk>/users/", views.UserUsageTableView.as_view(), name="user_table"),
    path("<int:pk>/workbook/", views.UsageWorkbookView.as_view(), name="workbook"),
    path("<int:pk>/report/", views.UsageReportView.as_view(), name="report"),
]
