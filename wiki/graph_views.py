"""Thin authenticated HTML/JSON adapters to the shared saved-index service."""
from dataclasses import asdict
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.views.decorators.http import require_GET
from indexing.graph import query_graph, query_links, query_link_issues
from indexing.graph_snapshot import authorization_scope, query_snapshot
from .contracts import StorageError
from .policy import authorize_content
from .tool_views import _json, _tool


SCHEMAS = {
    'graph': {'path', 'depth', 'folder', 'tag', 'query', 'cursor', 'node_limit', 'edge_limit', 'expand', 'exploration'},
    'links': {'path', 'direction', 'cursor', 'limit'},
    'snapshot': {'folder', 'tag', 'query'},
    'diagnostics': {'folder', 'limit', 'cursor'},
    'issues': {'folder', 'issue', 'cursor', 'limit'},
}


def arguments(request, kind, *, form=False):
    if set(request.GET) - SCHEMAS[kind] or any(len(values) != 1 for _, values in request.GET.lists()):
        raise StorageError('invalid_arguments')
    result = dict(request.GET.items())
    if form and result.get('path') == '':
        result.pop('path')
    for name in ('limit', 'node_limit', 'edge_limit', 'depth'):
        if name in result:
            raw = result[name]
            if not raw.isascii() or not raw.isdecimal() or len(raw) > 3:
                raise StorageError('invalid_limit')
            result[name] = int(raw)
    if 'path' in result:
        result['path'] = authorize_content(request, result['path'], query_parameter='path')
    if 'expand' in result:
        result['expand'] = authorize_content(request, result['expand'], query_parameter='expand')
    if 'folder' in result:
        result['folder'] = authorize_content(request, result['folder'], 'folder', query_parameter='folder')
    authorize_content(request, '', 'folder')
    if kind == 'links' and not {'path', 'direction'} <= result.keys():
        raise StorageError('invalid_arguments')
    return result


@_tool
def graph(request):
    page = query_graph(**arguments(request, 'graph'))
    return _json(asdict(page), 503 if page.state == 'unavailable' else 200)


@_tool
def activity(request):
    from indexing.activity import activity_since
    authorize_content(request, '', 'folder')
    after = request.GET.get('after')
    if set(request.GET) - {'after'} or len(request.GET.getlist('after')) > 1 or len(after or '') > 512:
        raise StorageError('invalid_arguments')
    response = _json(activity_since(after, authorization_scope(request)))
    response['Cache-Control'] = 'private, no-store'
    return response


@_tool
def snapshot(request):
    from django.db import DatabaseError
    from indexing.activity import activity_since
    params = arguments(request, 'snapshot')
    scope = authorization_scope(request)
    # Anchor before rendering so a write in flight survives the first poll.
    try:
        cursor = activity_since(None, scope)['cursor']
    except (DatabaseError, StorageError, OSError):
        cursor = None  # Optional feed must not prevent graph loading.
    data = query_snapshot(scope=scope, **params)
    data['activity_cursor'] = cursor
    return _json(data, 503 if data['state'] == 'unavailable' else 200)


@_tool
def diagnostics(request):
    from indexing.graph_diagnostics import query_diagnostics
    data = query_diagnostics(scope=authorization_scope(request), **arguments(request, 'diagnostics'))
    return _json(data, 503 if data['state'] == 'unavailable' else 200)


@_tool
def links(request):
    page = query_links(**arguments(request, 'links'))
    return _json(asdict(page), 503 if page.state == 'unavailable' else 200)


@_tool
def issues(request):
    page = query_link_issues(**arguments(request, 'issues'))
    return _json(asdict(page), 503 if page.state == 'unavailable' else 200)


@login_required
@require_GET
def page(request):
    try:
        params = arguments(request, 'graph', form=True)
        result = query_graph(**params)
        next_url = '?' + urlencode({**params, 'cursor': result.next_cursor}) if result.next_cursor else None
        return render(request, 'wiki/graph.html', {'graph': result, 'graph_data': asdict(result),
                                                 'graph_params': params, 'graph_next_url': next_url})
    except StorageError as error:
        return render(request, 'wiki/status.html', {'diagnostic': error.reason_code}, status=error.status)
