from django.conf import settings
from django.db import models


class AuditQuerySet(models.QuerySet):
    def update(self, **kw):
        raise PermissionError("Audit records are immutable.")

    def delete(self):
        raise PermissionError("Audit records cannot be deleted.")


class AuditLog(models.Model):
    """Append-only audit trail (PDF section 24). Update/delete is blocked at model and queryset level."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs")
    username = models.CharField(max_length=150, blank=True)
    role = models.CharField(max_length=20, blank=True)
    module = models.CharField(max_length=50, db_index=True)
    action = models.CharField(max_length=80, db_index=True)
    record_ref = models.CharField(max_length=100, blank=True, db_index=True)
    previous_values = models.JSONField(null=True, blank=True)
    updated_values = models.JSONField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    remarks = models.CharField(max_length=300, blank=True)

    objects = AuditQuerySet.as_manager()

    class Meta:
        ordering = ["-timestamp", "-pk"]

    def save(self, *a, **kw):
        if not self._state.adding:
            raise PermissionError("Audit records are immutable.")
        super().save(*a, **kw)

    def delete(self, *a, **kw):
        raise PermissionError("Audit records cannot be deleted.")

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M} {self.module}.{self.action}"
