"""Native literal splices use ordinary whole-note formatting; real SDK only."""
import asyncio
import hashlib
import json
import sqlite3
import tempfile

import pytest
from tests.native.test_stdio import ClientSession, stdio_client, environment, parameters


SOURCE = ('# Journal\n\n## Current\n\nStatus: PENDING.\n\n## Notes\n\n'
          'This ordinary paragraph has enough words to need reflow without changing any of its words.\n')
EXPECTED = ('# Journal\n\n## Current\n\nStatus: DONE.\n\n## Notes\n\n'
            'This ordinary paragraph has enough words\n'
            'to need reflow without changing any of\n'
            'its words.\n').encode()


def accounting(data):
    with sqlite3.connect((data / 'backstory.sqlite3').as_uri() + '?mode=ro', uri=True) as db:
        return {table: db.execute('SELECT * FROM ' + table + ' ORDER BY id').fetchall()
                for table in ('wiki_savedrevision', 'wiki_formatrecovery', 'indexing_indexjob', 'indexing_scanstate')}


def setup(tmp_path):
    wiki, data, env = environment(tmp_path)
    (wiki / '.prettierrc.json').write_text('{"printWidth":40,"proseWrap":"always"}')
    (wiki / 'n.md').write_bytes(SOURCE.encode())
    return wiki, data, env


@pytest.mark.parametrize('operation', ['preview_edit_note', 'edit_note'])
def test_sdk_whole_note_formatting(tmp_path, operation):
    wiki, data, env = setup(tmp_path)

    async def check():
        with tempfile.TemporaryFile(mode='w+') as errors:
            async with stdio_client(parameters(wiki, data, env), errlog=errors) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    async def call(name, args):
                        result = await client.call_tool(name, args)
                        return result, json.loads(result.content[0].text)
                    _, note = await call('read_note', {'path': 'n.md'})
                    raw = SOURCE.encode()
                    revision = '"' + hashlib.sha256(raw).hexdigest() + '"'
                    assert note['authoritative'] and note['source'] == SOURCE and note['revision'] == revision
                    before, info = accounting(data), (wiki / 'n.md').stat()
                    assert not before['wiki_savedrevision'] and not before['indexing_indexjob']
                    args = {'path': 'n.md', 'revision': revision, 'old_text': 'PENDING', 'new_text': 'DONE'}
                    result, value = await call(operation, args)
                    print(json.dumps({'operation': operation, 'state': value['state'],
                                      'reason': value.get('reason_code')}), flush=True)
                    if result.is_error:
                        assert (wiki / 'n.md').read_bytes() == raw and (wiki / 'n.md').stat().st_mtime_ns == info.st_mtime_ns
                        assert accounting(data) == before
                        _, reread = await call('read_note', {'path': 'n.md'})
                        assert reread['revision'] == revision and reread['source'] == SOURCE
                    assert not result.is_error, 'ordinary native edit must allow unrelated paragraph reflow'
                    assert not {'source', 'diff', 'diagnostics', 'warning', 'warnings', 'approval_required'} & value.keys()
                    if operation == 'preview_edit_note':
                        assert value['state'] == 'preview' and value['authoritative'] and value['revision'] == revision
                        # Exterior normalization cannot be represented by a bounded
                        # normalized target-only literal: return the caller text.
                        assert value['new_text'] == 'DONE' and value['indexing']['state'] == 'not_requested'
                        assert (wiki / 'n.md').read_bytes() == raw and (wiki / 'n.md').stat().st_mtime_ns == info.st_mtime_ns
                        assert accounting(data) == before
                        _, reread = await call('read_note', {'path': 'n.md'})
                        assert reread['authoritative'] and reread['revision'] == revision and reread['source'] == SOURCE
                        result, value = await call('edit_note', {**args, 'new_text': value['new_text']})
                    assert not result.is_error and value['state'] == 'saved' and value['authoritative']
                    assert not {'source', 'diff', 'diagnostics', 'warning', 'warnings', 'approval_required'} & value.keys()
                    _, reread = await call('read_note', {'path': 'n.md'})
                    new_revision = '"' + hashlib.sha256(EXPECTED).hexdigest() + '"'
                    assert value['revision'] == reread['revision'] == new_revision != revision
                    assert reread['authoritative'] and reread['source'].encode() == EXPECTED == (wiki / 'n.md').read_bytes()
                    assert 'PENDING' not in reread['source'] and reread['source'].count('DONE') == 1
                    with sqlite3.connect(data / 'backstory.sqlite3') as db:
                        backups = db.execute('SELECT path,base_revision,original FROM wiki_savedrevision').fetchall()
                        jobs = db.execute('SELECT path,revision FROM indexing_indexjob').fetchall()
                    assert backups == [('n.md', revision, raw)] and jobs == [('n.md', new_revision)]
                    assert value['indexing']['state'] == 'queued'
                    assert accounting(data)['wiki_formatrecovery'] == before['wiki_formatrecovery']
                    print(json.dumps({'operation': operation, 'independent_whole_output': True,
                        'unrelated_reflow_allowed': True, 'backup_delta': 1, 'index_job_delta': 1,
                        'preview_required_for_edit': False}), flush=True)
    asyncio.run(asyncio.wait_for(check(), timeout=60))


@pytest.mark.parametrize('operation', ['preview_edit_note', 'edit_note'])
def test_sdk_literal_guards_before_whole_note_formatting(tmp_path, operation):
    wiki, data, env = setup(tmp_path)
    # All cases otherwise have a valid bounded edit and ordinary reflow. The
    # overlapping match is in a different field, not a malformed replacement.
    source = SOURCE.replace('Status: PENDING.', 'Status: PENDING.\n\naaaa')
    raw = source.encode()
    (wiki / 'n.md').write_bytes(raw)

    async def check():
        with tempfile.TemporaryFile(mode='w+') as errors:
            async with stdio_client(parameters(wiki, data, env), errlog=errors) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    async def call(name, args):
                        result = await client.call_tool(name, args)
                        return result, json.loads(result.content[0].text)
                    _, note = await call('read_note', {'path': 'n.md'})
                    revision = note['revision']
                    args = {'path': 'n.md', 'revision': revision, 'old_text': 'PENDING', 'new_text': 'DONE'}
                    for changes, reason in [({'old_text': 'absent'}, 'edit_no_match'),
                                            ({'old_text': 'aaa'}, 'edit_ambiguous'),
                                            ({'revision': '"' + '0' * 64 + '"'}, 'revision_conflict')]:
                        before, info = accounting(data), (wiki / 'n.md').stat()
                        result, value = await call(operation, {**args, **changes})
                        assert result.is_error and value['reason_code'] == reason
                        assert not {'source', 'diff', 'old_text', 'new_text', 'diagnostics'} & value.keys()
                        assert (wiki / 'n.md').read_bytes() == raw and (wiki / 'n.md').stat().st_mtime_ns == info.st_mtime_ns
                        assert accounting(data) == before
                        _, reread = await call('read_note', {'path': 'n.md'})
                        assert reread['authoritative'] and reread['source'] == source and reread['revision'] == revision
                    print(json.dumps({'operation': operation, 'missing_overlap_stale': 'refused',
                                      'bytes_mtime_revision_backups_recovery_queue_scan': 'unchanged'}), flush=True)
    asyncio.run(asyncio.wait_for(check(), timeout=60))
