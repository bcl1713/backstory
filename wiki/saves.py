"""One guarded path for formatted saves and explicit source recovery.

Application flock coordinates web processes. External writers do not participate;
final hashes narrow that residual race but cannot promise filesystem CAS.
"""
from .actors import require_actor
import errno
import difflib
import hashlib
import os
import re
import secrets
import stat

from django.conf import settings
from django.core.exceptions import PermissionDenied

from .contracts import Diagnostic, FormatResult, PathDenied, SaveResult, StorageError
from .formatting import FormatFailure, format_source, snapshot_config
from .policy import validate_path
from .revisions import application_lock, get_recovery, issue_recovery, store_required_backup
from .staging import finish_stage, register_stage
from .metadata import MetadataError
from .save_metadata import literal_edit_with_modified, prepare_save_metadata, wiki_date
from .storage import _os_error, open_directory, read_note, require_ready
from .relocations import wiki_write_lock


def validate_save(actor, path, source):
    require_actor(actor)
    validate_path(path, "content")
    if not path.lower().endswith(".md"):
        raise PathDenied()
    try:
        if not isinstance(source, str):
            raise ValueError
        raw = source.encode("utf-8", errors="strict")
    except (ValueError, UnicodeError):
        raise StorageError("invalid_save_request") from None
    if len(raw) > settings.BACKSTORY_NOTE_MAX_BYTES:
        raise StorageError("note_too_large", 413)
    require_ready()
    return raw


def parse_precondition(if_match, if_none_match):
    if if_match is None and if_none_match is None:
        raise StorageError("precondition_required", 428)
    if if_none_match == "*" and if_match is None:
        return None
    if if_none_match is not None or not isinstance(if_match, str) or not re.fullmatch(r'"[0-9a-f]{64}"', if_match):
        raise StorageError("invalid_precondition")
    return if_match


def _current(path):
    try:
        return read_note(path)
    except StorageError as error:
        if error.reason_code == "not_found":
            return None
        raise


def _check_base(current, base, source):
    if (current.revision if current else None) != base:
        return SaveResult("conflict", source, current.revision if current else None, reason_code="revision_conflict", status=412)
    return None


def failed_format(actor, path, source, base, result):
    token = issue_recovery(actor, path, base, source, result)
    return SaveResult("format_failed", source, base, result.diagnostics, result.diff, token, "format_failed", 422)


def format_with_recovery(actor, path, source, base):
    """Explicit Format with original precondition can enable safe source recovery."""
    validate_save(actor, path, source)
    try:
        with wiki_write_lock(), application_lock("note:" + path):
            current = _current(path)
            conflict = _check_base(current, base, source)
            if conflict:
                return conflict
            result = format_source(path, source, current)
            conflict = _check_base(_current(path), base, source)
            if conflict:
                return conflict
            token = issue_recovery(actor, path, base, source, result) if result.outcome == "failed" else None
            return result, token
    except OSError:
        raise StorageError("storage_io_error", 503) from None


def enqueue_note(path, revision):
    from indexing.queue import enqueue_note as persist
    persist(path, revision)
    return True


def _saved(source, revision, diagnostics, diff, mode, *, uncertain=False, path):
    from indexing.activity import record_write
    record_write(path, revision, live=False)
    try:
        queued = enqueue_note(path, revision)
    except Exception as error:
        from indexing.diagnostics import record_failure
        record_failure("enqueue", error)
        queued = False
    state = "saved_source" if mode == "source_recovery" else "saved"
    if not queued:
        state += "_index_delayed"
    if uncertain:
        diagnostics += (Diagnostic("durability_uncertain", "Saved bytes were re-read; durability could not be confirmed.", "warning"),)
    return SaveResult(state, source, revision, diagnostics, diff)


def _literal_arguments(old_text, new_text, revision):
    for text, minimum in ((old_text, 1), (new_text, 0)):
        try:
            if not isinstance(text, str) or not minimum <= len(text.encode('utf-8')) <= 4096:
                raise ValueError
        except (ValueError, UnicodeError):
            raise StorageError('invalid_arguments') from None
    return parse_precondition(revision, None)


def _literal_submission(current, old_text, new_text):
    start = current.source.find(old_text)
    if start < 0:
        raise StorageError('edit_no_match', 412)
    if current.source.find(old_text, start + 1) >= 0:
        raise StorageError('edit_ambiguous', 412)
    return current.source[:start] + new_text + current.source[start + len(old_text):], start


def _prepare_formatted(path, source, current, today, *, literal_edit=None):
    prepared = prepare_save_metadata(source, current.source if current else None, today)
    # Retain literal-edit metadata/identity policy independently of formatting.
    # Ordinary destination formatting may normalize any part of the note.
    if literal_edit is not None:
        start, old_text, new_text = literal_edit
        if not _literal_matches(current, start, old_text, new_text, source, prepared, today):
            raise StorageError('edit_would_change_other_content', 422)
    return format_source(path, prepared, current)


def _literal_matches(current, start, old_text, new_text, submitted, candidate, today):
    if candidate == submitted:
        return True
    try:
        expected = literal_edit_with_modified(current.source, start, start + len(old_text), new_text, today)
    except MetadataError:
        expected = None
    return candidate == expected


def edit_note(actor, path, old_text, new_text, revision):
    """One bounded literal span; construction and normal save share the same locks."""
    base = _literal_arguments(old_text, new_text, revision)
    return save_note(actor, path, '', base, literal_edit=(old_text, new_text))


def save_note(actor, path, submitted_source, base_revision, mode="formatted", recovery_token=None, *, restore_bom=None, restore_revision_id=None, literal_edit=None):
    submitted = validate_save(actor, path, submitted_source)
    if base_revision is not None and not re.fullmatch(r'"[0-9a-f]{64}"', base_revision):
        raise StorageError("invalid_precondition")
    if not isinstance(mode, str) or mode not in {"formatted", "source_recovery"}:
        raise StorageError("invalid_save_mode")
    if literal_edit is not None and (base_revision is None or mode != 'formatted'
            or recovery_token is not None or restore_bom is not None or restore_revision_id is not None):
        raise StorageError('invalid_save_mode')
    try:
        with wiki_write_lock(), application_lock("note:" + path):
            if restore_revision_id is not None:
                from .models import SavedRevision
                if not SavedRevision.objects.filter(pk=restore_revision_id, path=path).exists():
                    raise StorageError('history_revision_changed', 412)
            recovery = get_recovery(actor, path, base_revision, submitted_source, recovery_token) if mode == "source_recovery" else None
            current = _current(path)
            conflict = _check_base(current, base_revision, submitted_source)
            if conflict:
                return conflict
            if literal_edit is not None:
                old_text, new_text = literal_edit
                submitted_source, start = _literal_submission(current, old_text, new_text)
                submitted = validate_save(actor, path, submitted_source)
            if recovery is not None:
                candidate, diagnostics, diff = submitted_source, recovery[0], recovery[1]
                result = None
            else:
                try:
                    today = wiki_date()
                    context = {'literal_edit': (start, old_text, new_text)} if literal_edit is not None else {}
                    result = _prepare_formatted(path, submitted_source, current, today, **context)
                except StorageError as error:
                    if literal_edit is not None and error.reason_code == 'edit_would_change_other_content':
                        return SaveResult('refused', '', base_revision, reason_code=error.reason_code, status=422)
                    raise
                except MetadataError as error:
                    if literal_edit is not None:
                        return SaveResult('refused', '', base_revision, reason_code='edit_format_unavailable', status=422)
                    failure = FormatResult(submitted_source, (error.diagnostic,), "", "failed", "")
                    return failed_format(actor, path, submitted_source, base_revision, failure)
                if result.outcome == "failed":
                    if literal_edit is not None:
                        return SaveResult('refused', '', base_revision, reason_code='edit_format_unavailable', status=422)
                    return failed_format(actor, path, submitted_source, base_revision, result)
                candidate, diagnostics = result.source, result.diagnostics
                diff = "".join(difflib.unified_diff(submitted_source.splitlines(keepends=True),
                    candidate.splitlines(keepends=True), fromfile="submitted", tofile="saved"))
            # NoteSnapshot separates the encoding BOM; every source character
            # (including a leading U+FEFF) remains editable content.
            source = candidate
            output_bom = restore_bom if restore_bom is not None else bool(current and current.bom)
            output = (b"\xef\xbb\xbf" if output_bom else b"") + source.encode("utf-8")
            if len(output) > settings.BACKSTORY_NOTE_MAX_BYTES:
                raise StorageError("note_too_large", 413)
            original = current.raw_bytes if current else b""
            parent, _, name = path.rpartition("/")
            with open_directory(parent) as directory:
                temporary = ".backstory-tmp-" + secrets.token_hex(16)
                register_stage(path, temporary)
                descriptor = None
                attempted = False
                try:
                    # Stage first. Every final check happens after temp fsync.
                    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=directory)
                    if current:
                        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                        if not stat.S_ISREG(info.st_mode):
                            raise PathDenied()
                        os.fchmod(descriptor, stat.S_IMODE(info.st_mode) & 0o777)
                    with os.fdopen(descriptor, "wb") as staged:
                        descriptor = None
                        staged.write(output)
                        staged.flush()
                        os.fsync(staged.fileno())
                    if literal_edit is None and (output != original or current is None):
                        store_required_backup(actor, path, base_revision, original, submitted)
                    require_ready()
                    if result is not None:
                        try:
                            digest = snapshot_config(path).digest
                        except FormatFailure:
                            digest = None
                        if digest != result.config_digest:
                            if literal_edit is not None:
                                return SaveResult('refused', '', base_revision, reason_code='edit_config_changed', status=412)
                            failure = FormatResult(submitted_source, diagnostics + (Diagnostic("config_changed", "Formatting configuration changed. Retry formatting or recover the submitted source."),), diff, "failed", result.config_digest)
                            return failed_format(actor, path, submitted_source, base_revision, failure)
                    conflict = _check_base(_current(path), base_revision, submitted_source)
                    if conflict:
                        return conflict
                    # Refuse a parent swap rather than publish into an old folder.
                    with open_directory(parent) as fresh:
                        if (os.fstat(fresh).st_dev, os.fstat(fresh).st_ino) != (os.fstat(directory).st_dev, os.fstat(directory).st_ino):
                            raise StorageError("parent_changed", 503)
                    if current and output == original:
                        return SaveResult("noop", source, current.revision, diagnostics, diff)
                    if literal_edit is not None:
                        # Known stale/config/parent refusals above create no
                        # backup. Cooperative locks remain held through publish.
                        store_required_backup(actor, path, base_revision, original, submitted)
                    attempted = True
                    if current is None:
                        # Atomic publication cannot overwrite an existing name.
                        os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                    else:
                        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
                    os.fsync(directory)
                    revision = '"' + hashlib.sha256(output).hexdigest() + '"'
                    return _saved(source, revision, diagnostics, diff, mode, path=path)
                except OSError as error:
                    if attempted:
                        # A lost acknowledgement is not permission to replay.
                        try:
                            observed = _current(path)
                        except StorageError:
                            return SaveResult("uncertain", submitted_source, None, diagnostics, diff, reason_code="write_uncertain", status=503)
                        if current is None and error.errno == errno.EEXIST and observed:
                            # A competing creator owns this name even when its
                            # bytes happen to equal ours. Never acknowledge its
                            # publication as this request's successful create.
                            return _check_base(observed, base_revision, submitted_source)
                        if observed and observed.raw_bytes == output:
                            return _saved(source, observed.revision, diagnostics, diff, mode, uncertain=True, path=path)
                        conflict = _check_base(observed, base_revision, submitted_source)
                        if conflict:
                            return conflict
                        return SaveResult("current", submitted_source, observed.revision if observed else None, diagnostics, diff, reason_code="create_link_unsupported" if current is None and error.errno in {errno.EOPNOTSUPP, errno.ENOTSUP, errno.EXDEV, errno.EPERM} else "write_not_confirmed", status=503)
                    if error.errno in {errno.EACCES, errno.EPERM}:
                        raise StorageError("wiki_write_denied", 503) from None
                    raise _os_error(error) from None
                finally:
                    if descriptor is not None:
                        os.close(descriptor)
                    try:
                        os.unlink(temporary, dir_fd=directory)
                    except FileNotFoundError:
                        finish_stage(path)
                    except OSError:
                        pass  # Registered outside wiki for startup cleanup.
                    else:
                        finish_stage(path)
    except OSError:
        raise StorageError("storage_io_error", 503) from None
