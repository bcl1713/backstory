"""Server-owned access seam; local process authority is never a browser account."""
from dataclasses import dataclass
from typing import Callable

from django.core.exceptions import PermissionDenied

from .policy import validate_path


def require_actor(actor):
    from .models import LocalActor
    if isinstance(actor, LocalActor):
        from .storage import require_ready
        if actor.pk != 1 or not LocalActor.objects.filter(pk=1, enabled=True).exists():
            raise PermissionDenied
        require_ready()
    elif not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied


def owner_fields(actor):
    from .models import LocalActor
    require_actor(actor)
    return {'actor': None, 'local_actor': actor} if isinstance(actor, LocalActor) else {'actor': actor, 'local_actor': None}


def record_owner(record):
    return {'actor_id': record.actor_id, 'local_actor_id': record.local_actor_id}


def actor_key(actor):
    from .models import LocalActor
    require_actor(actor)
    return ('local:' if isinstance(actor, LocalActor) else '') + str(actor.pk)


@dataclass(frozen=True)
class Access:
    actor: object
    authorize: Callable

    @property
    def key(self):
        return actor_key(self.actor)


def local_access():
    """Explicit native transports only; no user lookup or client actor input."""
    from .models import LocalActor
    actor, _ = LocalActor.objects.get_or_create(pk=1)
    require_actor(actor)

    def authorize(path, purpose='content'):
        require_actor(actor)
        return validate_path(path, purpose)
    return Access(actor, authorize)
