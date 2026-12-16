from django.urls import path

from . import views

app_name = "connections"

urlpatterns = [
    path("consent/callback/", views.consent_callback, name="consent_callback"),
    path("lookup-tenant/", views.lookup_tenant, name="lookup_tenant"),
    path("tenant/<int:pk>/", views.tenant_detail, name="tenant_detail"),
    path("tenant/<int:pk>/health-check/", views.run_health_check, name="run_health_check"),
    path("tenant/<int:pk>/revoke/", views.revoke_consent, name="revoke_consent"),
    path(
        "engagement/<int:engagement_pk>/tenant/<int:tenant_pk>/consent-link/",
        views.generate_consent_link,
        name="generate_consent_link",
    ),
]
