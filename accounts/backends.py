from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

from .models import User


def find_user(identifier):
    ident = (identifier or "").strip()
    if not ident:
        return None
    qs = User.objects.filter(Q(username__iexact=ident) | Q(email__iexact=ident) | Q(mobile=ident))
    return qs.first() if qs.count() == 1 else None


class IdentifierBackend(ModelBackend):
    """Log in with username, email or mobile number."""
    def authenticate(self, request, username=None, password=None, **kwargs):
        user = find_user(username)
        if user and user.check_password(password or "") and self.user_can_authenticate(user):
            return user
        return None
