from django.urls import path

from . import project_views, quickstart, views

app_name = "engagements"

urlpatterns = [
    path("", views.EngagementListView.as_view(), name="list"),
    path("start/", quickstart.quick_start, name="quick_start"),
    path("new/", views.EngagementCreateView.as_view(), name="create"),
    # The detail page moved to the project workspace. Kept as a redirect because
    # bookmarks and links pasted into Teams outlive a restructure.
    path("<int:pk>/", project_views.project_redirect, name="detail"),
    path(
        "<int:pk>/assessments/new/", views.AssessmentCreateView.as_view(), name="assessment_create"
    ),
    path("<int:pk>/assertions/", views.save_assertion, name="save_assertion"),
    path("<int:pk>/collect/", views.start_collection, name="start_collection"),
    path("<int:pk>/score/", views.score_now, name="score_now"),
]
