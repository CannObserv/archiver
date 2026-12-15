"""The latest revision's persist reading, as a pure view model (archiver#299).

``persist_view`` turns one revision and its digest's ledger rows (newest first,
the revisions' store only) into the reading InfoItem detail's Persisted column
renders. Boundaries live here; the page tests seed each state end to end.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ulid import ULID

from src.core.models import PersistCommand, SourceRevision
from src.core.replication.permanent_store import permanent_blob_uri
from src.core.services.persist_issuance import DEFAULT_REAP_HORIZON, MAX_REISSUES
from src.core.services.replication_issuance import SKIP_BLOB_ABSENT, SKIP_BLOB_EXPIRED
from src.core.services.replication_issuance import _source_blob_uri as source_blob_uri
from src.dashboard.persist_view import (
    EXPIRY_WARNING,
    ReadWarning,
    persist_view,
    replicate_read_warning,
)

# A fixed instant, passed to every predicate that takes one: no wall clock here.
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
DIGEST = "c" * 64
TEMP = f"gs://co-gcs-blobs/temp/{DIGEST}.bin"


def _revision(**fields) -> SourceRevision:
    values = dict(
        source_revision_id=ULID(),
        info_source_id=ULID(),
        content_fingerprint="sha256:" + "d" * 64,
        captured_at=NOW - timedelta(hours=1),
        blob_fingerprint=DIGEST,
        content_cache_uri=TEMP,
        content_cache_expires_at=NOW + timedelta(days=6),
        persisted_at=None,
    )
    values.update(fields)
    return SourceRevision(**values)


def _command(state="requested", *, ago=timedelta(seconds=5), **fields) -> PersistCommand:
    values = dict(
        command_id=str(ULID()),
        content_fingerprint=DIGEST,
        blob_uri=TEMP,
        media_type="text/html",
        state=state,
        issued_at=NOW - ago,
        closed_at=None if state == "requested" else NOW - ago + timedelta(seconds=1),
    )
    values.update(fields)
    return PersistCommand(**values)


def test_persisted_reads_from_the_revision_and_needs_no_ledger_row():
    kept = NOW - timedelta(days=2)
    view = persist_view(_revision(persisted_at=kept), [], now=NOW)
    assert view.reading == "persisted"
    assert view.persisted_at == kept
    assert view.next_read == "permanent"


def test_no_digest_is_nothing_to_persist_not_a_fault():
    view = persist_view(_revision(blob_fingerprint=None), [], now=NOW)
    assert view.reading == "no_blob"
    assert view.next_read == "temp"


def test_no_cache_uri_is_nothing_to_persist_and_nothing_to_read():
    view = persist_view(_revision(content_cache_uri=None), [], now=NOW)
    assert view.reading == "no_blob"
    assert view.next_read == "skip"


def test_a_digest_with_no_command_is_not_issued():
    view = persist_view(_revision(), [], now=NOW)
    assert view.reading == "not_issued"
    assert view.command is None


def test_an_expired_temp_copy_is_a_skip_for_the_next_replicate():
    view = persist_view(_revision(content_cache_expires_at=NOW - timedelta(minutes=1)), [], now=NOW)
    assert view.next_read == "skip"


def test_an_open_command_inside_the_horizon_is_requested():
    view = persist_view(
        _revision(), [_command(ago=DEFAULT_REAP_HORIZON - timedelta(seconds=1))], now=NOW
    )
    assert view.reading == "requested"


def test_an_open_command_at_the_horizon_is_the_reapers_case():
    """``reap_open_persists`` takes ``issued_at <= now - horizon``: the boundary is its."""
    view = persist_view(_revision(), [_command(ago=DEFAULT_REAP_HORIZON)], now=NOW)
    assert view.reading == "stalled"


def test_a_non_terminal_failure_reads_as_retrying():
    command = _command(reason="store_unavailable", terminal=False)
    view = persist_view(_revision(), [command], now=NOW)
    assert view.reading == "retrying"
    assert view.command.reason == "store_unavailable"


def test_a_terminal_failure_reads_failed():
    view = persist_view(
        _revision(), [_command("failed", reason="blob_expired", terminal=True)], now=NOW
    )
    assert view.reading == "failed"


def test_the_newest_row_decides_the_reading():
    newest = _command(ago=timedelta(seconds=3))
    older = _command("failed", ago=timedelta(hours=2), reason="blob_expired", terminal=True)
    view = persist_view(_revision(), [newest, older], now=NOW)
    assert view.reading == "requested"
    assert view.command is newest


def _abandoned(n: int) -> list[PersistCommand]:
    return [_command("abandoned", ago=timedelta(hours=7 * (i + 1))) for i in range(n)]


def test_attempts_count_the_digests_abandoned_rows():
    view = persist_view(_revision(), _abandoned(2), now=NOW)
    assert view.reading == "abandoned"
    assert view.attempts == 2
    assert view.max_attempts == 1 + MAX_REISSUES


def test_max_reissues_abandons_is_still_inside_the_cap():
    """The reaper re-issues while ``abandoned <= MAX_REISSUES``."""
    view = persist_view(_revision(), _abandoned(MAX_REISSUES), now=NOW)
    assert view.reading == "abandoned"


def test_one_past_max_reissues_is_the_cap():
    view = persist_view(_revision(), _abandoned(MAX_REISSUES + 1), now=NOW)
    assert view.reading == "capped"
    assert view.attempts == MAX_REISSUES + 1


def test_a_re_observation_after_the_cap_reads_requested_with_its_history():
    rows = [_command(ago=timedelta(seconds=2)), *_abandoned(MAX_REISSUES + 1)]
    view = persist_view(_revision(), rows, now=NOW)
    assert view.reading == "requested"
    assert view.attempts == MAX_REISSUES + 1


def test_next_read_agrees_with_what_replication_sends():
    """``next_read`` uses ``replication_issuance``'s own predicates, not a copy of them."""
    persisted = _revision(persisted_at=NOW - timedelta(days=1))
    assert persist_view(persisted, [], now=NOW).next_read == "permanent"
    assert source_blob_uri(persisted) == permanent_blob_uri(DIGEST)
    unpersisted = _revision()
    assert persist_view(unpersisted, [], now=NOW).next_read == "temp"
    assert source_blob_uri(unpersisted) == TEMP


def test_a_kept_digest_on_an_unstamped_revision_is_its_own_reading():
    """Writeback stamps every carrier, so this needs a revision issuance never saw.

    It must not read "persisted": replication still sends the temp URI for it.
    """
    view = persist_view(_revision(), [_command("persisted")], now=NOW)
    assert view.reading == "unstamped"
    assert view.next_read == "temp"


# ---------------------------------------------------------------------------
# The Destinations row warning (archiver#654): what *Replicate now* would read,
# said only when it is worth a look - the temp copy near expiry, or a skip.
# ---------------------------------------------------------------------------


def test_a_persisted_revision_needs_no_warning():
    assert replicate_read_warning(_revision(persisted_at=NOW), now=NOW) is None


def test_a_temp_copy_far_from_expiry_needs_no_warning():
    assert replicate_read_warning(_revision(), now=NOW) is None


def test_a_temp_copy_with_no_known_expiry_needs_no_warning():
    """NULL is "unknown", which blob_skip_reason does not skip on either."""
    assert replicate_read_warning(_revision(content_cache_expires_at=None), now=NOW) is None


def test_a_temp_copy_inside_the_window_warns_with_its_expiry():
    expires = NOW + EXPIRY_WARNING - timedelta(minutes=1)
    warning = replicate_read_warning(_revision(content_cache_expires_at=expires), now=NOW)
    assert warning == ReadWarning(kind="temp", expires_at=expires, skip_reason=None)


def test_the_window_edge_is_outside_it():
    expires = NOW + EXPIRY_WARNING
    assert replicate_read_warning(_revision(content_cache_expires_at=expires), now=NOW) is None


def test_a_skip_warns_with_the_skip_token():
    expired = _revision(content_cache_expires_at=NOW - timedelta(seconds=1))
    absent = _revision(content_cache_uri=None)
    assert replicate_read_warning(expired, now=NOW) == ReadWarning(
        kind="skip", expires_at=expired.content_cache_expires_at, skip_reason=SKIP_BLOB_EXPIRED
    )
    assert replicate_read_warning(absent, now=NOW).skip_reason == SKIP_BLOB_ABSENT
