"""RepSpec validation: envelope, alias name, per-provider object_options sub-schema, template.

The alias rule is co-core's (``co_core.pure.util.aliases``), shared with
Replicator, which refuses a non-conforming binding when it loads its alias
table. Checking it here makes a bad name fail when the RepSpec is saved rather
than as ``alias_unknown`` on the first replication (archiver#276). Only the
write paths, the ``validate-rep-spec`` dry run, and a *new* assignment
(archiver#334: where a draft freezes) call this, so an assigned RepSpec whose
document is frozen (#83) is never re-judged by a rule added after it froze; such
a document only stops gaining assignments.

The template checks live in ``src.core.replication.template`` rather than here
because the *renderer* enforces the same rules from the same parser
(archiver#168) — a document that validates has to be one that renders, and
``document`` freezes on assignment (#83), so the two drifting apart produces a
RepSpec nobody can fix.

Tightening this schema (archiver#164): stored documents are validated on write
only, so the PR ships a data migration or the stored-document sweep's "0 affected"
(docs/CONVENTIONS.md § Schema tightenings). An assigned document
is frozen (#83), so a migration may rewrite drafts only; that section has the
carve-out.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import TypedDict

from co_core.pure.util.aliases import REPLICATION_PROVIDERS, alias_provider
from jsonschema import Draft202012Validator

from src.core.replication.template import PURPOSE_MEDIA, document_purpose, validate_path_template

ENVELOPE_PATH = Path(__file__).resolve().parent / "v1.json"
PROVIDERS_DIR = Path(__file__).resolve().parent / "providers"


class ValidationError(TypedDict):
    path: str
    message: str


@lru_cache
def _envelope() -> Draft202012Validator:
    return Draft202012Validator(json.loads(ENVELOPE_PATH.read_text()))


@lru_cache
def _provider_validator(provider: str) -> Draft202012Validator | None:
    candidate = PROVIDERS_DIR / provider / "v1.json"
    if not candidate.is_file():
        return None
    return Draft202012Validator(json.loads(candidate.read_text()))


def validate_rep_spec(doc: object) -> tuple[bool, list[ValidationError]]:
    """Validate a RepSpec document against the envelope and provider sub-schema.

    Returns a (ok, errors) tuple where ok is True iff the document is valid,
    and errors is a list of ValidationError dicts with path and message keys.
    Never raises on a malformed document (archiver#386): every check past the
    envelope runs only on fields of the type it reads, so a wrong type reports
    once, as the envelope's finding, rather than as a 500 from the lookup.
    """
    errors: list[ValidationError] = []
    for err in _envelope().iter_errors(doc):
        errors.append(
            {
                "path": "/" + "/".join(str(p) for p in err.absolute_path),
                "message": err.message,
            }
        )
    if not isinstance(doc, dict):
        return (False, errors)

    # Run whenever the two fields the template rules read are themselves sound.
    # Suppressing on *any* envelope error would cost an author a round trip —
    # fix the alias, resubmit, learn the template is wrong too (CR #8) — while
    # reporting "no discriminator" about an absent path_template would describe
    # a document nobody wrote. Hence the narrow gate: the fields' own errors, not
    # the document's.
    template = doc.get("path_template")
    required_fields = doc.get("required_fields")
    template_field_errors = [
        e for e in errors if e["path"] in ("/path_template", "/required_fields")
    ]
    if (
        not template_field_errors
        and isinstance(template, str)
        and isinstance(required_fields, list)
        and all(isinstance(f, str) for f in required_fields)
    ):
        errors.extend(
            validate_path_template(
                template, required_fields=required_fields, purpose=document_purpose(doc)
            )
        )

    errors.extend(_purpose_errors(doc, envelope_errors=errors))

    errors.extend(_alias_errors(doc, envelope_errors=errors))

    # A non-string provider is the envelope's enum finding already; the lookup
    # below would raise on it (a Path operand, an lru_cache key).
    provider = doc.get("provider")
    if isinstance(provider, str) and provider:
        sub = _provider_validator(provider)
        if sub is None:
            errors.append(
                {
                    "path": "/provider",
                    "message": f"unknown provider: {provider!r}",
                }
            )
        else:
            for err in sub.iter_errors(doc.get("object_options", {})):
                errors.append(
                    {
                        "path": "/object_options/" + "/".join(str(p) for p in err.absolute_path),
                        "message": err.message,
                    }
                )

    return (len(errors) == 0, errors)


def _purpose_errors(doc: dict, *, envelope_errors: list[ValidationError]) -> list[ValidationError]:
    """A media document writes to GCS only (archiver#662, #410 §4).

    Replicator refuses any other provider for ``content.media`` with
    ``provider_disabled``, asynchronously; this refuses it when the RepSpec is
    saved. Skipped when the envelope already refused ``provider``.
    """
    if document_purpose(doc) != PURPOSE_MEDIA:
        return []
    provider = doc.get("provider")
    if (
        not isinstance(provider, str)
        or provider == "gcs"
        or any(e["path"] == "/provider" for e in envelope_errors)
    ):
        return []
    return [
        {
            "path": "/purpose",
            "message": f"a media RepSpec must use provider 'gcs', not {provider!r}",
        }
    ]


def _alias_errors(doc: dict, *, envelope_errors: list[ValidationError]) -> list[ValidationError]:
    """Check ``credentials_alias`` against the shared name rule and ``provider``.

    Skipped when the envelope already refused the alias (absent, empty, not a
    string), so one fault reports once. The prefix check needs a known provider:
    comparing against ``'ftp'``, or against ``None`` when the field is missing
    (whose error sits at ``/``, not ``/provider``), would describe a mismatch with
    a value that is itself the error.
    """
    alias = doc.get("credentials_alias")
    if not isinstance(alias, str) or any(
        e["path"] == "/credentials_alias" for e in envelope_errors
    ):
        return []
    provider = doc.get("provider")

    try:
        named = alias_provider(alias)
    except ValueError as e:
        return [{"path": "/credentials_alias", "message": str(e)}]

    if provider in REPLICATION_PROVIDERS and named != provider:
        return [
            {
                "path": "/credentials_alias",
                "message": (
                    f"credentials_alias {alias!r} names provider {named!r}, "
                    f"but the RepSpec's provider is {provider!r}."
                ),
            }
        ]
    return []
