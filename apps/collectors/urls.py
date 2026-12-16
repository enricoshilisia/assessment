from django.urls import path

from . import views

app_name = "collectors"

urlpatterns = [
    path("", views.RunListView.as_view(), name="run_list"),
    path("catalogue/", views.CollectorCatalogueView.as_view(), name="catalogue"),
    path("<int:pk>/", views.RunDetailView.as_view(), name="run_detail"),
    path("<int:pk>/progress/", views.run_progress, name="run_progress"),
    path("<int:pk>/data/", views.RunDataView.as_view(), name="run_data"),
    path("<int:pk>/export.xlsx", views.export_run_xlsx, name="export_run_xlsx"),
    path("<int:pk>/rerun/", views.rerun_scoped, name="rerun_scoped"),
    path(
        "<int:pk>/control/<str:action>/",
        views.run_control,
        name="run_control",
    ),
    path("<int:pk>/delete/", views.run_delete, name="run_delete"),
]
