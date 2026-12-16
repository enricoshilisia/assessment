"""Project workspace routes.

Keyed by reference (CPS-2026-0142) rather than primary key: it is what
consultants say out loud, what appears on the report, and it makes a pasted URL
self-describing.
"""

from django.urls import path

from . import project_views as views

app_name = "projects"

#: References are CPS-YYYY-NNNN. Constrained in the pattern so a stray path
#: cannot be mistaken for a project and produce a confusing 404 deep in a view.
REFERENCE = "<str:reference>"

urlpatterns = [
    path(f"{REFERENCE}/", views.ProjectScopeView.as_view(), name="detail"),
    path(f"{REFERENCE}/scope/", views.ProjectScopeView.as_view(), name="scope"),
    path(f"{REFERENCE}/connect/", views.ProjectConnectView.as_view(), name="connect"),
    path(f"{REFERENCE}/collect/", views.ProjectCollectView.as_view(), name="collect"),
    path(f"{REFERENCE}/assess/", views.ProjectAssessView.as_view(), name="assess"),
    path(f"{REFERENCE}/usage/", views.ProjectUsageView.as_view(), name="usage"),
    path(f"{REFERENCE}/report/", views.ProjectReportView.as_view(), name="report"),
    # HTMX partials
    path(f"{REFERENCE}/tabs/", views.ProjectTabStripView.as_view(), name="tab_strip"),
    path(
        f"{REFERENCE}/findings-table/",
        views.ProjectFindingsTableView.as_view(),
        name="findings_table",
    ),
]
