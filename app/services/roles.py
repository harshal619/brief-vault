"""Role checks.

Destructive and administrative actions are role-gated even though reads
are not — that is not a contradiction, it restricts a write rather than
hiding a row. The check lives here, in the service layer, so a router or
an interface can never be the only thing standing in the way.
"""

from app.exceptions import NotPermitted
from app.models import User, UserRole


def require_admin(user: User) -> None:
    if user.role != UserRole.admin:
        raise NotPermitted
