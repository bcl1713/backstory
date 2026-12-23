from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from indexing import worker
from indexing.models import GraphActivity
from indexing.queue import request_scan
from tests.integration.test_browsing import reader
from tests.integration.test_graph_index import build_graph
from tests.integration.test_indexing import drain
from tests.integration.test_storage import wiki
from wiki.actors import local_access
from wiki.native_service import invoke
from wiki.storage import read_note


@pytest.mark.django_db(transaction=True)
def test_live_graph_writes(wiki, reader, settings):
    url = '/tools/graph/activity/'
    assert Client().get(url).status_code == 401
    assert reader.post(url).status_code == 405
    assert reader.get(url, {'after': '-1'}).status_code == 400

    def poll(after=None):
        response = reader.get(url, {} if after is None else {'after': after})
        assert response.status_code == 200
        assert 'no-store' in response['Cache-Control']
        assert set(response.json()) == {'untrusted_content', 'paths', 'cursor'}
        return response.json()

    cursor = poll()['cursor']
    build_graph(wiki, {'A.md': '# Original\n'})
    assert poll(cursor)['paths'] == []
    access = local_access()
    args = dict(path='A.md', revision=read_note('A.md').revision, source='# Private\n')
    saved = invoke(access, 'save_note', args, write=True)
    assert saved['state'] == 'saved'
    event = poll(cursor)
    assert event['paths'] == ['A.md']
    assert poll()['paths'] == []
    assert invoke(access, 'save_note', args, write=True)['state'] == 'conflict'
    args['revision'] = saved['revision']
    assert invoke(access, 'save_note', args, write=True)['state'] == 'noop'
    drain(worker)
    request_scan('verify')
    drain(worker)
    assert poll(event['cursor'])['paths'] == []
    (wiki / 'A.md').write_text('# External secret')
    request_scan('verify')
    drain(worker)
    assert poll(event['cursor'])['paths'] == ['A.md']
    settings.BACKSTORY_EXCLUSIONS = ['A.md']
    assert poll(event['cursor'])['paths'] == []
    settings.BACKSTORY_EXCLUSIONS = []
    GraphActivity.objects.update(created_at=timezone.now() - timedelta(seconds=6))
    assert poll(event['cursor'])['paths'] == []
    (wiki / '.backstory-marker').write_text('replacement')
    assert reader.get(url, {'after': event['cursor']}).status_code == 400


@pytest.mark.django_db(transaction=True)
def test_snapshot_cursor_covers_first_poll_gap(wiki, reader):
    from indexing.activity import record_write
    build_graph(wiki, {'A.md': '# Original\n'})
    snapshot = reader.get('/tools/graph/snapshot/').json()
    record_write('A.md', 'new')
    assert reader.get('/tools/graph/activity/', {'after': snapshot['activity_cursor']}).json()['paths'] == ['A.md']


@pytest.mark.django_db
def test_retention_is_per_scope(wiki, monkeypatch):
    from indexing import activity
    monkeypatch.setattr(activity, '_scope', lambda: 'a')
    activity.record_write('A.md', 'first')
    monkeypatch.setattr(activity, '_scope', lambda: 'b')
    for i in range(257):
        activity.record_write('B.md', str(i))
    assert GraphActivity.objects.filter(scope='a').count() == 1
    assert GraphActivity.objects.filter(scope='b').count() == 256


@pytest.mark.django_db(transaction=True)
def test_worker_between_browser_replace_and_enqueue(wiki, reader, monkeypatch):
    from wiki import saves
    build_graph(wiki, {'A.md': '# Original\n'})
    url = '/tools/graph/activity/'
    cursor = reader.get(url).json()['cursor']
    saved = saves._saved

    def observe_before_enqueue(*args, **kwargs):
        request_scan('verify')
        drain(worker)
        return saved(*args, **kwargs)

    monkeypatch.setattr(saves, '_saved', observe_before_enqueue)
    result = saves.save_note(local_access().actor, 'A.md', '# Updated\n', read_note('A.md').revision)
    assert result.state == 'saved'
    drain(worker)
    assert reader.get(url, {'after': cursor}).json()['paths'] == []


@pytest.mark.django_db
def test_hot_path_does_not_crowd_out_recent_paths(wiki):
    from indexing.activity import activity_since, record_write
    cursor = activity_since(None, 'session')['cursor']
    for i in range(65):
        record_write(f'{i}.md', 'first')
    for i in range(64):
        record_write('hot.md', str(i))
    assert activity_since(cursor, 'session')['paths'] == [
        'hot.md', *(f'{i}.md' for i in range(64, 1, -1))]


@pytest.mark.django_db(transaction=True)
def test_external_write_survives_busy_note_lock(wiki):
    from indexing.activity import activity_since
    from wiki.revisions import application_lock
    from wiki.saves import save_note
    build_graph(wiki, {'A.md': '# Original\n'})
    cursor = activity_since(None, 'session')['cursor']
    (wiki / 'A.md').write_text('# External\n')
    with application_lock('note:A.md'):
        request_scan('verify')
        drain(worker)
        assert activity_since(cursor, 'session')['paths'] == []
    external = read_note('A.md').revision
    saved = save_note(local_access().actor, 'A.md', '# Browser\n', external)
    assert saved.state == 'saved'
    drain(worker)
    assert activity_since(cursor, 'session')['paths'] == ['A.md']
    assert GraphActivity.objects.get(path='A.md', live=True).revision == external
