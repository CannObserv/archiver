"""Renaming an InfoItem (archiver#474): the name rule and the locked write.

**The rule** is the API's create limit, read off the ``info_items.name`` column
(``String(200)``) so nothing restates it: the name is stripped, then must be
non-blank, at most 200 characters, and free of control characters.
``InfoItemCreate`` declares the same length limit; a test pins the two
together. The control-character refusal is stricter than the API's create: a
NUL is refused by Postgres (the error layer's generic 422/400, archiver#650),
and a newline or tab breaks the heading, the page title and a notice's
subject (the tag rule's precedent, #362).

**The write** (the caller commits) locks the row ``FOR NO KEY UPDATE`` - the tag
service's lock - so the old name it reports is the one it actually replaced:
two tabs saving at once serialize, the last write wins, and each audit line
names its own old → new. A save of the stored name writes nothing, so
``updated_at`` (ORM ``onupdate``) does not move.

**What a rename does not touch:** the rep bag's ``info_item.name`` is stored
separately (the Fields block only suggests it from the name), ``info.registry``
carries no name, and nothing announces. Notifications read the name when they
are composed. Allowed on an archived item: archive is watch-only (#361).
"""

import unicodedata
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import InfoItem

MAX_NAME_LENGTH: int = InfoItem.__table__.c.name.type.length


class InfoItemNameError(ValueError):
    """The name breaks the rule; nothing was stored."""


class InfoItemNotFoundError(LookupError):
    """No InfoItem has that id."""


@dataclass(frozen=True)
class Rename:
    """A rename that stored: the item, and the name it replaced."""

    item: InfoItem
    old_name: str
    new_name: str


def normalize_name(raw: str) -> str:
    """The stored form of ``raw``: stripped; ``InfoItemNameError`` if blank, too long or
    holding a control character."""
    name = raw.strip()
    if not name:
        raise InfoItemNameError("the name is blank")
    if len(name) > MAX_NAME_LENGTH:
        raise InfoItemNameError(f"the name is over {MAX_NAME_LENGTH} characters")
    if any(unicodedata.category(c) == "Cc" for c in name):
        raise InfoItemNameError("the name holds a control character")
    return name


async def rename_info_item(session: AsyncSession, info_item_id: ULID, name: str) -> Rename | None:
    """Store ``name`` on the item under the row lock; ``None`` when it is already the name.

    Validated before the item is read, so a refusal takes no lock.
    """
    new_name = normalize_name(name)
    stmt = (
        select(InfoItem)
        .where(InfoItem.info_item_id == info_item_id)
        # FOR NO KEY UPDATE; the session may hold a stale copy, so the lock's read wins.
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    item = (await session.execute(stmt)).scalar_one_or_none()
    if item is None:
        raise InfoItemNotFoundError(str(info_item_id))
    old_name = item.name
    if new_name == old_name:
        return None
    item.name = new_name
    await session.flush()
    return Rename(item=item, old_name=old_name, new_name=new_name)
