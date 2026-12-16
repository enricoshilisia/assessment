"""The run page shows live progress from its first render."""

from django.urls import reverse

from apps.collectors.models import CollectionRun, RunStatus


def test_a_running_run_renders_numbers_and_starts_polling(client, admin_user, tenant):
    client.force_login(admin_user)
    run = CollectionRun.objects.create(
        tenant=tenant, triggered_by=admin_user, status=RunStatus.RUNNING
    )

    response = client.get(reverse("collectors:run_detail", args=[run.pk]))
    body = response.content.decode()

    assert response.status_code == 200
    assert response.context["is_live"] is True
    assert response.context["total"] > 0
    assert 'hx-trigger="every 2s"' in body
    assert f"0 of {response.context['total']} collectors" in body
