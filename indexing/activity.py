"""Short-lived write hints shared by web, native MCP and the index worker."""
from datetime import timedelta
import hashlib
import json

from django.core import signing
from django.db import DatabaseError, transaction
from django.utils import timezone

from wiki.actors import storage_scope
from wiki.contracts import StorageError
from wiki.policy import validate_path
from wiki.revisions import application_lock
from .models import GraphActivity


def _scope():
    return hashlib.sha256(json.dumps(storage_scope(), sort_keys=True).encode()).hexdigest()


_WINDOW = timedelta(seconds=5)
# Accessed only under the worker lease. Never block indexing on an optional cue.
_pending = {}


def _defer(scope, path, revision, observed_at):
    _pending[scope, path] = (revision, observed_at)
    if len(_pending) > 256:
        del _pending[next(iter(_pending))]


def retry_observations():
    if not _pending:
        return
    try:
        scope = _scope()
    except (DatabaseError, StorageError, OSError):
        return
    cutoff = timezone.now() - _WINDOW
    for key in list(_pending):
        revision, observed_at = _pending.pop(key)
        if key[0] == scope and observed_at >= cutoff:
            _observe(scope, key[1], revision, observed_at)


def _observe(scope, path, revision, observed_at=None):
    # Replacement can precede the save marker. Never wait for a writer
    # while holding the index transaction's database lock.
    try:
        with application_lock('note:' + path, blocking=False), transaction.atomic():
            history = GraphActivity.objects.filter(scope=scope, path=path)
            # A delayed hint gets a new cursor but must not supersede a
            # later app marker when the worker indexes that save.
            if observed_at is not None:
                if history.filter(revision=revision, created_at__gte=observed_at).exists():
                    return
                history = history.filter(created_at__lt=observed_at)
            latest = history.order_by('created_at', 'pk').last()
            if latest and latest.revision == revision:
                return
            _append(scope, path, revision, True, observed_at)
    except BlockingIOError:
        observed_at = observed_at or timezone.now()
        transaction.on_commit(lambda: _defer(scope, path, revision, observed_at))
    except (DatabaseError, StorageError, OSError):
        pass


def _append(scope, path, revision, live, observed_at=None):
    rows = GraphActivity.objects.filter(scope=scope)
    row = GraphActivity.objects.create(scope=scope, path=path, revision=revision, live=live)
    if observed_at is not None:
        rows.filter(pk=row.pk).update(created_at=observed_at)
    rows.filter(pk__in=rows.order_by('-pk').values('pk')[256:]).delete()


def record_write(path, revision, *, live=True, observed=False):
    # App saves reserve their revision before enqueue. Browser saves already
    # broadcast directly. Native saves become live only on authoritative readback.
    try:
        scope = _scope()
        if observed:
            _observe(scope, path, revision)
        else:
            with transaction.atomic():
                _append(scope, path, revision, live)
    except (DatabaseError, StorageError, OSError):
        pass  # Optional hints must never change a save or indexing outcome.


def activity_since(after, session):
    scope = _scope()
    signer = signing.Signer(salt='graph-activity:' + session + scope)
    rows = GraphActivity.objects.filter(scope=scope)
    head = rows.order_by('-pk').values_list('pk', flat=True).first() or 0
    paths = []
    if after is not None:
        try:
            start = int(signer.unsign(after))
        except signing.BadSignature:
            raise StorageError('invalid_arguments') from None
        if start < head:
            now = timezone.now()
            recent = rows.filter(pk__gt=start, pk__lte=head, live=True,
                                 created_at__range=(now - _WINDOW, now))
            for path in recent.order_by('-pk').values_list('path', flat=True):
                if path in paths:
                    continue
                try:
                    validate_path(path, 'content')
                except StorageError:
                    continue
                paths.append(path)
                if len(paths) == 64:
                    break
    return dict(cursor=signer.sign(str(head)), paths=paths)
