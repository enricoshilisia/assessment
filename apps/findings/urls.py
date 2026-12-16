from django.urls import path

from . import views

app_name = "findings"

urlpatterns = [
    path("", views.FindingListView.as_view(), name="list"),
    path("latent/", views.LatentFindingListView.as_view(), name="latent_list"),
    path("<int:pk>/override/", views.override_score, name="override_score"),
    path("latent/<int:pk>/dismiss/", views.dismiss_latent, name="dismiss_latent"),
]
