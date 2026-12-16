from django.conf import settings

#: URL namespace → the sidebar entry that should read as selected.
#:
#: Derived from the resolved route rather than set per view: a view that forgets
#: to declare it would otherwise leave the whole rail unhighlighted, and nobody
#: notices until a consultant is lost in the navigation.
_NAV_BY_NAMESPACE = {
    "analytics": "dashboard",
    "customers": "customers",
    "connections": "customers",
    "engagements": "projects",
    # The project workspace holds usage, findings and reports as tabs, so every
    # one of its routes highlights Projects rather than a rail entry of its own.
    "projects": "projects",
    "collectors": "runs",
    "usage": "projects",
    "findings": "findings",
    "reporting": "reports",
    "catalog": "frameworks",
    "taxonomy": "taxonomy",
    "jurisdictions": "regulations",
    "accounts": "users",
    "audit": "audit",
}

#: Routes that need a finer-grained answer than their namespace gives.
_NAV_BY_URL_NAME = {
    "analytics:connection_health": "connection_health",
    "collectors:catalogue": "catalogue",
    "findings:latent_list": "latent",
    "audit:log": "audit",
}


def platform_context(request):
    """Values every template needs, without each view having to supply them."""
    user = getattr(request, "user", None)
    # Exposed as a set so templates can write `{% if "approve_report" in can %}`
    # rather than duplicating the §5.1 role matrix in markup.
    capabilities = user.capabilities if (user and user.is_authenticated) else set()

    nav_item = ""
    match = getattr(request, "resolver_match", None)
    if match is not None:
        nav_item = _NAV_BY_URL_NAME.get(match.view_name, _NAV_BY_NAMESPACE.get(match.namespace, ""))

    return {
        "PLATFORM_NAME": settings.PLATFORM_NAME,
        "PLATFORM_ORG": settings.PLATFORM_ORG,
        "can": capabilities,
        "nav_item": nav_item,
        "nav_section": nav_item,
    }
