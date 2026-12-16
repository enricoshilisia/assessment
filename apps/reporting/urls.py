from django.urls import path

from . import views

app_name = "reporting"

urlpatterns = [
    path("", views.ReportListView.as_view(), name="list"),
    path("new/<int:engagement_pk>/", views.create_report, name="create"),
    path("<int:pk>/", views.ReportDetailView.as_view(), name="detail"),
    path("<int:pk>/progress/", views.report_progress, name="progress"),
    path("<int:pk>/submit/", views.submit_for_review, name="submit_for_review"),
    path("<int:pk>/approve/", views.approve, name="approve"),
    path("<int:pk>/issue/", views.issue, name="issue"),
    path("<int:pk>/ai-reviewed/", views.mark_ai_reviewed, name="mark_ai_reviewed"),
    path("<int:pk>/download/<str:fmt>/", views.download, name="download"),
    path("shared/<str:token>/", views.shared_report, name="shared"),
]
