from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("", views.FrameworkListView.as_view(), name="list"),
    path("import/", views.import_yaml, name="import_yaml"),
    path("<int:pk>/", views.FrameworkDetailView.as_view(), name="detail"),
    path("<int:pk>/publish/", views.publish, name="publish"),
    path("<int:pk>/new-version/", views.new_version, name="new_version"),
    path("<int:pk>/export/", views.export_yaml, name="export_yaml"),
]
