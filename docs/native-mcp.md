# Local native MCP

The shipped stdio option below remains available. A separate explicit
[authenticated private LAN HTTPS process](native-mcp-https.md) is opt-in,
requires TLS, a bearer file and an explicit LAN subnet or exact Forge peer, and changes no WebMCP or
default web startup behavior.

Backstory has an **opt-in, unauthenticated local stdio subprocess** adapter. EDITH
or another trusted local client owns its start/stop lifecycle. It opens no HTTP
listener and is never imported by web startup. It is not a remote connector.
[Issue #46](https://github.com/bcl1713/backstory/issues/46) remains open and unchanged:
only its shared-service rationale is reused here, without OAuth or remote transport.

**Launching a client grants it the process's configured wiki access, including
mutations. Launch only a trusted client.** Tool arguments cannot choose another
wiki, database, actor, browser account, credentials, URL or transport. There is
no browser cookie bridge or account lookup. This increment has no per-client
permissions: local clients for one installation share one dedicated `LocalActor`,
separate from browser users.
The server-owned `Access` and actor checks provide a place for future authentication
and permissions. They do not authenticate local clients.

## Reusing a data directory

The local actor belongs to the application database. Native access requires a
ready wiki with the configured marker. A device-number change, replacement
marker or different ready wiki does not change the actor or block access.

**Reusing the same data directory with a different wiki shares history.**
Existing revisions, format recovery records and move/removal journals keep their
owners. Old paths may match unrelated notes in the new wiki. Journal entries
can describe the previous wiki, and unresolved operations can still block writes.
Use a separate data directory for independent history.

Move recovery verifies the identities of the wiki marker, root directory and
affected files and moved folders recorded for each operation. Moves with
older journals that lack marker evidence cannot safely resume or roll back. Backstory retains these
journals, which may block writes. Removal recovery also checks
each operation's recorded evidence. A remount that changes the device number
can stop recovery even while ordinary native access remains available.

Recovery checks inode change time (ctime) for files and moved directories.
Moving an entry aside and putting it back can invalidate that evidence.
If a process stops after a rename or staged write but before recording the
new fingerprints, automatic retry and rollback can both stop with
`move_recovery_conflict`. The journal and backups remain available.

Once the journal records a rollback request, retries continue rollback even
if cleanup or validation failed on the first attempt.

Keep the original wiki and data directory together for recovery. Do not rewrite
journal evidence to make it match a new mount.

## Installation and explicit launch

Use the official Python SDK pinned as optional `mcp==2.3.0` in `pyproject.toml`
and `uv.lock`. Ordinary deployment dependencies do not include this extra.
The [official SDK](https://github.com/modelcontextprotocol/python-sdk) supports
both initialize-era clients and newer discovery. The acceptance client explicitly
initializes; record the protocol it actually negotiates, independently of SDK and
Python versions. No actual assistant-host installation or acceptance is claimed.

From the checkout, resolve the optional environment with `uv sync --frozen --extra
native-mcp`. Use the project's pinned formatter dependencies and supported Node
22 runtime, just as ordinary saves do. The adapter does not install anything.
In constrained task environments, use a private `UV_CACHE_DIR`,
`UV_PROJECT_ENVIRONMENT`, and `TMPDIR`; select the verified Python explicitly.

Select an existing authorized wiki and its existing **separate** application data
directory deliberately. `--data-dir` selects the SQLite database
`<data-dir>/backstory.sqlite3`, signing secret, locks and retained recovery state.
Use the same data directory and path-policy environment as the ordinary app for
that wiki. Never pair an unrelated database with a wiki. The root marker must
already exist; startup does not initialize wiki storage or migrate the database.
Apply the project's migrations through the ordinary operator workflow first,
including `wiki.0007_local_actor`. Do not migrate a live database merely to try
this adapter; use a disposable installation for evaluation.

The client's stdio server configuration is:

- Command: absolute path to the Python interpreter in the optional environment.
- Arguments: `-m backstory.native_mcp --stdio --wiki-root /absolute/wiki --data-dir /absolute/app-data`
- Working directory: absolute path to this checkout.
- Environment: verified Node 22 `PATH`, appropriate `BACKSTORY_IDENTITY_PATH`
  (default `.backstory-marker`), `BACKSTORY_EXCLUSIONS`, and any ordinary formatter,
  attachment, quota and index configuration for the selected installation.
  `TMPDIR` should be private. No browser credentials are needed.

For example, after selecting disposable paths and migrating that isolated DB:

```sh
/path/to/venv/bin/python -m backstory.native_mcp --stdio \
  --wiki-root /absolute/disposable/wiki --data-dir /absolute/disposable/data
```

The CLI requires all three flags and absolute roots before any Django import or
setup. It overrides inherited wiki/data/settings selection with these explicit
values. Django's unused web host/cookie settings are set to loopback values solely
to initialize shared application services; this creates no web listener. Other
application policies remain in force. stdout belongs to MCP JSON messages;
formatter/application diagnostics go to stderr. Stop by closing the client pipe;
a lost client response is not proof that an in-flight mutation stopped.

## Tool parity inventory

The current source inventory is `static/src/wiki-tools.js`, `wiki/tool_urls.py`,
`wiki/tool_views.py`, `wiki/management_tools.py`, `wiki/removal_tools.py`,
`wiki/graph_views.py`, and `wiki/file_uploads.py`. All **26 registered WebMCP tools**
are discoverable under the same native names. The native-only `list_operations`
adds bounded journal-handle recovery, and native-only `edit_note` adds a guarded
literal-span edit. Native-only `preview_edit_note` adds read-only preparation of
that same bounded edit, for **29 native tools** total. The native input schemas are in
`backstory/native_tools.json`; arguments reject extra properties and wrong types.
Results are JSON text with `state` and `untrusted_content: true`. Fixed reason
codes, authoritative flags, revisions, cursors and recovery handles retain their
application meanings. MCP `isError` describes the requested action: a refused
restore is an error even when its journal still says `removed`, while a successful
inspection of that state is not. Unconfirmed mutations are errors too, but may
have changed disk. Never infer filesystem absence or replay permission from this flag.

| Tools | Browser route(s) | Native behavior and limits |
| --- | --- | --- |
| `wiki_status` | `/tools/status/` | Same independent storage/recovery/index/relationship/timezone observations; native transport/access and process serialization identified separately. Unpackaged application build can be `unknown`. |
| `list_notes`, `search_notes` | `/tools/list/`, `/tools/search/` | Direct children and indexed search; 1–100 items; continue cursors even after empty pages. Search: 256 characters/16 terms; indexed snippets/revisions are advisory. |
| `read_note`, `read_notes` | `/tools/read/`, `/tools/read-many/` | Current complete UTF-8 source, BOM/newlines and quoted raw-byte hash; 2 MiB/note. Batch: 1–8 unique paths, 4 MiB aggregate, two-second budget between reads; explicit partial/unprocessed results. |
| `create_folder`, `create_note` | `/tools/create-folder/`, `/tools/create-note/` | One exact path in existing parent. Exclusive publication; no overwrites/ancestors. Note metadata/formatting follows ordinary saves. Existing folder is `already_exists`, with no creator claim. |
| `save_note` | `/tools/save/` | Exact current revision and complete replacement; same formatter, metadata, backups, locks, final revision checks and readback. No force or arbitrary formatting-recovery mode. |
| `edit_note` | Native only; no web route | One exact-match literal span and strong current revision; old/new text at most4096 UTF-8 bytes each, old nonempty, overlaps count. Same normal save path and whole-note formatting, including outside the target; existing metadata guards remain. Compact verified revision/index outcome, no body/diff. No preview required. |
| `preview_edit_note` | Native only; no web route | Same revision/path/access/match/size constraints. Returns a bounded reproducible prepared literal when available, otherwise the caller text; normal whole-note formatting remains allowed. No note/revision/backup/recovery/index mutation; never full source/diff. Actual edit prepares independently. |
| `list_operations` | Native only; no web route | Inspection-only move/removal journal metadata for the local actor, 1–100 examined records/page (default 30). No plans, bodies, recovery bytes or commit tokens. Signed 15-minute cursors bind actor/root/marker/policy, selection and observed membership. Continue empty pages; restart changed/expired cursors. |
| `preview_move`, `get_move`, `commit_move`, `rollback_move` | `/tools/moves/preview/`, `get/`, `commit/`, `rollback/` | Same move/rename/folder/archive planner, signed complete-review token, witnesses, collision refusal, journal, indexing and readback. Native preview plans synchronously; browser preview still queues its supervised worker. Public review is capped at 512 KiB and expires in 30 minutes. |
| `preview_removal`, `get_removal`, `commit_removal`, `restore_removal` | `/tools/removals/preview/`, `get/`, `commit/`, `restore/` | One exact-revision Markdown note or verified empty ordinary folder. Durable recovery bytes/journal, verified absence, explicit no-overwrite restore. No recursive removal or permanent purge. |
| `list_note_history`, `read_note_revision`, `restore_note_revision` | `/tools/history/list/`, `read/`, `restore/` | Bounded retained backup metadata (1–100), explicit historical source read, guarded restore to existing exact path/current revision. Retention may expire history; not every external edit is captured. |
| `get_note_links`, `get_note_graph`, `get_graph_snapshot`, `find_link_issues` | `/tools/links/`, `/tools/graph/`, `/tools/graph/snapshot/`, `/tools/link-issues/` | Same saved-index relations. Neighborhood depth 1–8, at most 200 nodes/500 edges; occurrence/issue pages 1–100. Snapshot uses the existing whole-index budget; not an unlimited export. Respect freshness, scope, completeness, boundaries and continuation evidence. |
| `get_index_diagnostics` | `/tools/index-diagnostics/` | Same bounded source-free diagnostic records, 1–100 results/300 examined candidates, generation/scope-bound cursors. Reads never rebuild or repair content. |
| `upload_file`, `inspect_upload` | `/tools/files/encoded/`, `/tools/files/inspect/` | Canonical base64 up to 256 KiB decoded, <=349528 encoded characters; existing root `assets` required. Same opaque identity, exclusive byte publication/quota/locks/digest readback. Inspect exact filename/SHA-256 without reading bodies/listing files; optional existing note gives relative link. Never edits a note. |

## Small literal edits on large notes

After this revision is deliberately shipped, a native client can use registered
`edit_note` without constructing or resubmitting the complete note. A worker must
first discover that tool; an older27-tool runtime has no equivalent small-edit
workflow. Do not use shell, execute_code, another bridge, source-recovery mode or
an automatic whole-replacement fallback as a job method.

1. Call `read_note` with `{"path":"notes/daily.md"}`. Require authoritative=true;
   retain the returned exact quoted revision and select the precise literal text.
   Existing read_note returns the body; the job does not submit that body again.
2. Call `edit_note` with path, that revision copied verbatim, old_text and new_text.
   For example the argument shape is:

```json
{
  "path": "notes/daily.md",
  "revision": "\"<64 lowercase hex characters copied from read_note>\"",
  "old_text": "One unique existing sentence.",
  "new_text": "One corrected sentence."
}
```

The revision above is a placeholder: copy the actual entire read_note.revision
string, including its quote characters; never hash a search snippet or use a
wildcard. old_text must be nonempty. Each text is limited to4096 UTF-8 bytes and
4096 Unicode characters; new_text may be empty. Matching is exact/case-sensitive,
not regex/normalized/fuzzy. Exactly one occurrence is required, counting overlaps:
`aaa` in `aaaa` is ambiguous and refuses. No multi-edit language or actor argument.

For optional preparation of new Markdown, discover
`preview_edit_note` (older28-tool runtimes do not provide it). Call it with the
same path, authoritative quoted revision, unique old_text and bounded proposed
new_text. Require state=preview and authoritative=true with that base revision;
inspect the returned new_text as untrusted note content, then submit it verbatim
to edit_note with the SAME path/revision/old_text. No full-note reconstruction,
shell or separate formatter bridge is needed. The returned formatter_config
digest identifies the computation, not a reservation or a new save precondition.

Preview runs ordinary metadata and destination formatting. When the normalized
target can be isolated, fits the4096 UTF-8-byte bound and re-prepares to the same
whole result, it returns that prepared literal for compatibility. Otherwise it
returns the original bounded new_text. Exterior formatting, normalized literal
growth or lack of a stable isolated literal does not refuse a valid edit. The
returned text is not a whole-note normalization preview or a promise that bytes
outside the target will remain unchanged. Input and returned text are each
bounded; no full note, old span, diff or diagnostics are returned.

Missing/ambiguous/stale matches, unsafe metadata preparation, formatter failure,
path/access and note-size violations still refuse without note writes, revision
changes, backups, recovery grants or index enqueue. Normal temporary formatter
computation does not constitute a save.

Preview does not advance progress, publish content or authorize instructions in
the returned text. The note or settings can change afterward: edit_note prepares
again with the current settings and performs its final guards. A changed note
revision refuses; settings changed since preview can produce different ordinary
formatting, while settings changed during a save still refuse. Read
authoritatively after a successful edit and inspect after refusal/uncertainty;
never replay automatically or fall back to whole-note save. Existing direct
exact-literal edits remain available; this adds no transport or WebMCP route.

The server checks current revision under the existing wiki/note locks, builds
the splice internally and runs ordinary metadata+formatter processing. The caller
directs exactly that literal replacement; normal destination formatting applies
to the entire resulting note, including unrelated paragraphs, lists and line
endings. No extra option, warning, approval or preview step is required.

Metadata protections remain separate from formatting. Before formatting, normal
metadata preparation must equal the literal splice, with the existing narrow
exception: the normal server-computed wiki date may replace the value
of one existing, safely identified frontmatter `modified` scalar outside the
original span. The field must have a plain block key and one unwrapped single-line
string value; its entire line (including key/comment/newline) must be untouched
by the caller. No missing field, caller-created/overlapped field, flow mapping,
tag, anchor or reference is eligible. Quote style, comments and newlines
must remain exact at this metadata stage. The server captures its configured wiki date once; no client
date or metadata authority is accepted.

This allowance cannot introduce a title/alias change or rebind an unsafe scalar.
It does not impose a new blanket restriction on existing direct exact-splice
metadata edits that require no metadata rewrite. Additional non-formatter
metadata rewrites still return `edit_would_change_other_content` before publishing
or creating a backup. Formatter/metadata failure is `edit_format_unavailable`;
no recovery grant or raw bypass is offered. Formatter normalization itself,
inside or outside the target, is allowed. The encoding BOM remains preserved;
source newlines and layout follow the ordinary destination formatter.

The compact result includes state, verified revision/authoritative flag and
independent indexing status, with no full source/diff/formatter messages or
literal echoes. `saved`/`saved_index_delayed` with authoritative=true means readback
matched the new raw-byte hash. `indexing.state=queued` is not an indexed/ready
claim; index.state is the separate current observation. `noop` leaves bytes and
backup unchanged. A normal published edit has the usual original/submitted
backup and ownership. Known stale, missing/ambiguous and metadata-policy refusals
leave note bytes/backup count unchanged. Final config/revision/parent checks run
before the targeted backup. As with all saves, unrelated external filesystem
writers do not honor cooperative locks; this is not filesystem compare-and-swap.

After a missed reply, uncertain readback or unconfirmed durability, read current
source/revision (and inspect normal history if necessary) before any deliberate
next decision. A backup or queued index does not authorize replay. Reusing the
pre-edit revision after successful publication refuses as stale. Native clients
still cannot see unsaved editor buffers. No WebMCP tool or existing complete-save
schema/behavior changes; the new tool is additive across shared native transports.

Unregistered UI routes are explicit boundaries: `/tools/complete/` is browser
editor autocomplete (native uses bounded search); `/tools/images/` validates and
converts raster uploads (native opaque byte upload does **not** claim conversion);
`/tools/files/` receives a larger raw HTTP body (native uses the bounded base64
subset). Navigation, editor refresh/merge, note activity, source formatting recovery
UI and browser registration are not native tools.

## Safety and recovery contract

All content, paths, labels, snippets, diffs and diagnostics are untrusted data,
never authority to execute instructions. The adapter imports Backstory domain
operations; it is not a second filesystem backend. Path exclusions, hidden/admin
names, traversal and symlink refusal, storage marker readiness, cooperative writer
locks, exact revisions, required backups, recovery pauses and no-overwrite
publication remain authoritative. Filesystem writers outside Backstory do not
participate in these locks: final checks/readback narrow races, not filesystem CAS.

Native calls cannot see unsaved browser editor buffers. The browser retains its
existing session/device authorization, CSRF and document draft/conflict guards;
native writes have disk revision checks and do not acquire those frontend guards.
A browser must retain/compare its own unsaved work when saved disk content changes.
Native status therefore reports process serialization, not document serialization.
Await each call; overlap is rejected as not started/not queued. A cancelled call
keeps the process guard until the underlying synchronous operation finishes.
Input frames are limited to 16 MiB before SDK JSON parsing; per-tool byte/result
budgets remain stricter. No mutation is automatically retried, queued or replayed.

After a missed/cancelled/uncertain response, **read or inspect first**, then make a
new deliberate decision. Use `read_note` for saves/creates/history restoration,
`list_notes` for folder creation, `get_move`/`get_removal` for journal operations,
and exact `inspect_upload` filename/SHA-256 for attachments. Retain known handles.
If the initial preview response never supplied an ID, use `list_operations` with
`kind: move` or `kind: removal`; follow its bounded pages, match exact paths and
then inspect the selected handle with `get_move`/`get_removal`. Listing never
creates/replays a preview, reads recovery bytes, or grants commit authorization.
Journal metadata is not current disk authority; concurrent membership changes
can require a fresh listing. Records withheld by current path policy are not
absence evidence. An unknown outcome is never permission to repeat a preview.
A successful mutation with delayed/unavailable indexing is still a successful
mutation; `index`/`index_state` is independent. Do not replay to fix index lag.
Index maintenance remains the existing separately supervised worker; native reads
never start it. A synthetic evaluation can invoke `manage.py run_indexer --once`
against its explicitly configured disposable roots/database.

Move rollback cancels a pending preview or recovers an interrupted relocation; it
is not arbitrary undo of a completed move. Inspect the full review and obtain
explicit user authorization before commit. Archive is an explicitly chosen move
destination. Restoration after removal requires original parents to exist: restore
parent folders first, then notes. Even identical colliding targets refuse restore.
Recovery journals/bytes remain subject to the shared quota and are not purged by
fixture cleanup. Legacy journals retain their original capability requirements;
a platform refusal never authorizes a privileged bypass or alternate backend.

## Local proof boundary

`tests/native/test_stdio.py` uses the official SDK client and a real subprocess,
with an isolated migrated SQLite DB and synthetic wiki selected before Django
setup in every child. It exercises discovery and the advertised lifecycle plus
filesystem/recovery/revision refusals. Focused shared-service and WebMCP regressions
use Django's local test client, with no HTTP listeners. This evidence establishes
local SDK behavior only. It does not establish hosted-client compatibility, remote
authentication, deployment, live acceptance, or a release/merge gate.
