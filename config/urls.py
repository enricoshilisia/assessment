from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

admin.site.site_header = "CPS Assess administration"
admin.site.site_title = "CPS Assess"
admin.site.index_title = "Platform content and configuration"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="analytics:dashboard", permanent=False)),
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("oidc/", include("mozilla_django_oidc.urls")),
    path("customers/", include("apps.customers.urls")),
    path("catalog/", include("apps.catalog.urls")),
    path("taxonomy/", include("apps.taxonomy.urls")),
    path("jurisdictions/", include("apps.jurisdictions.urls")),
    path("engagements/", include("apps.engagements.urls")),
    # The project workspace: one place per project, six phase tabs.
    path("projects/", include("apps.engagements.project_urls")),
    path("connections/", include("apps.connections.urls")),
    path("collections/", include("apps.collectors.urls")),
    path("findings/", include("apps.findings.urls")),
    path("reports/", include("apps.reporting.urls")),
    path("dashboard/", include("apps.analytics.urls")),
    path("usage/", include("apps.usage.urls")),
    path("audit/", include("apps.audit.urls")),
    path("health/", include("apps.core.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    try:
        import debug_toolbar  # noqa: F401

        urlpatterns += [path("__debug__/", include("debug_toolbar.urls"))]
    except ImportError:
        pass
