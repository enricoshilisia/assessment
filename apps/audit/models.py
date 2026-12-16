"""Append-only audit log. BUILD_PLAN §4, §9 Phase 0.

Append-only is enforced in the model, not by convention: ``save()`` refuses to
update an existing row and ``delete()`` raises. Corrections are new events.
"""

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models


class AuditEventQuerySet(models.QuerySet):
    def delete(self):
        raise PermissionError("The audit log is append-only; events cannot be deleted.")

    def update(self, **kwargs):
        raise PermissionError("The audit log is append-only; events cannot be modified.")


class AuditEvent(models.Model):
    at = models.DateTimeField(auto_now_add=True, db_index=True)

    # Null for unauthenticated events such as a failed sign-in or an anonymous
    # share-link access. SET_NULL rather than CASCADE: deleting a user must not
    # erase what they did.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_events",
    )
    actor_label = models.CharField(
        max_length=200,
        blank=True,
        help_text="Actor rendered at write time, so the record survives account deletion.",
    )

    action = models.CharField(max_length=100, db_index=True)

    target_type = models.ForeignKey(ContentType, on_delete=models.SET_NULL, null=True, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    target = GenericForeignKey("target_type", "target_id")
    target_label = models.CharField(max_length=300, blank=True)

    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)

    objects = AuditEventQuerySet.as_manager()

    class Meta:
        ordering = ["-at"]
        indexes = [
            models.Index(fields=["action", "-at"]),
            models.Index(fields=["target_type", "target_id"]),
            models.Index(fields=["actor", "-at"]),
        ]
        verbose_name = "audit event"

    def __str__(self):
        return f"{self.at:%Y-%m-%d %H:%M} {self.actor_label or 'system'} {self.action}"

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise PermissionError("The audit log is append-only; events cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("The audit log is append-only; events cannot be deleted.")
