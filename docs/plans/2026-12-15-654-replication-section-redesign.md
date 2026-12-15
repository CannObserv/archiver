---
title: InfoItem detail Replication section redesign (archiver#654)
date: 2026-12-15
status: draft
---

# InfoItem detail Replication section redesign

## Problem

Section 5 of `/dashboard/info-items/{id}` does not explain itself. Nothing says
replication is automatic. Persistence sits mid-section though it is not
publishing. Fields is a standalone form that tracks the picker's selection. Each
assignment shows only its latest command, so earlier public URLs live only in the
DB. And "Add a spec" is always fully open, even on items that will never publish.
The operator's decisions are on #654; this plan covers the *how*.

## Approach

**Three blocks stay separate swap targets. None merges.** Persistence goes.

| Block | Root id (kept) | Becomes |
|---|---|---|
| Destinations (polled) | `#ii-rep-spec-assignments` | lead sentence + destinations table + row expansion |
| Path fields | `#ii-rep-fields` | one read-only group per destination, Edit/Save/Cancel; Advanced = Other fields + JSON |
| Add a destination | `#ii-rep-spec-picker` | collapsed button → pick spec → its fields inline + live path preview → Assign [+ replicate now] |
| ~~Persistence~~ | ~~`#ii-persist`~~ | removed; a per-row warning in Destinations instead |

The root ids and every route path stay as they are (`rep-spec-assignments`,
`rep-fields`, `rep-spec-picker`). Only the headings and the copy change, so the
#219 contracts, the #220 `poll_sync_violations` checks and the `#replication`
anchor keep their targets.

**Why the fields can't live inside a destination row:** the Destinations block
polls (#212) and re-renders whole. An edit inside it would be discarded by the
next tick, which is the reason #307 split Fields out. So Path fields is the
sibling block directly under the table. It has one group per destination, in the
table's order, headed by the spec. A key that two destinations need shows in
both groups. Each group's Edit saves only its own keys: the field-list PATCH
merges over the stored bag. Keys the group owns (`field_scope`) are replaced or
removed, and every other key is kept. The JSON editor still replaces the whole
bag. No assignments and no stored fields: the root renders empty, so a later
re-fetch can still fill it.

**`replicationChanged` after the change.** Each listener still skips its own source.

| Action | Answers with | Fires | Who re-fetches |
|---|---|---|---|
| Path fields save (group, Advanced, JSON) | Path fields | `fields` | Destinations (the rendered path moves), Add (readiness) |
| Assign (+ fields, + replicate now) | Add (collapsed) | `picker` | Destinations (new row, polls if it replicated), Path fields (new group) |
| Deactivate | Destinations | `assignments` | Path fields, Add |
| Replicate now (row) | Destinations | nothing (unchanged) | - |
| Org link/unlink | Org row | `org` | all three (unchanged) |
| Expand / Show more | row only, client / its own row | nothing | - |

The one new firing is that Destinations now also re-fetches on `fields`, through
its existing listener (`[detail.source!=='assignments']`), since the table now
shows the rendered path. The outside-the-table "Replicate latest revision now?"
prompt goes away. The "and replicate now" checkbox replaces it and runs in the
Assign POST, so no button outside the table swaps it any more.

**Row expansion survives the poll.** Each row has a **Details** toggle button
(`aria-expanded`, `aria-controls`, a stable `id`). It shows a full-width sub-row
listing the earlier occasions: when, revision, trigger, state + reason, public
URL. I chose a button-toggled sub-row over `<details>`, because a `<details>`
can't span a table row. The open set lives in Alpine state on `<section
id="replication">`, which no swap replaces. A swapped-in row re-reads it on init,
so a poll tick re-renders the history with fresh data and keeps it open.
htmx restores focus to the toggle by its id. History is **inline, not lazy**:
one windowed query over `ix_replication_commands_target` (`row_number() OVER
(PARTITION BY assignment ORDER BY issued_at DESC, command_id DESC) <= 11`)
serves Last run plus up to 10 earlier occasions. The list is capped at 10. Past
that, a **Show more** row GETs `…/rep-spec-assignments/{aid}/history?before=<command_id>`
(25 more, newest first) and replaces itself, synced `closest
#ii-rep-spec-assignments:drop` like every action inside the polled wrapper. A
poll tick resets an extended list to its first 10, and I'll document that. The
poll only runs while a command is open.

**Destinations columns.** Spec (link) · Destination (provider + alias badge, and
the path rendered for the latest revision, or the template + "needs …" when it
can't render) · Last run (state badge + reason, revision link, when, `automatic`
/ `manual`; nothing for a NULL trigger) · Public URL (latest + open) · Actions
(Replicate now, Deactivate, Details). The **row warning** shows under Replicate
now when the next read would be the temp copy within 24 h of its expiry, or a
skip (`persist_view.next_read`). The 24 h is mine: production's cache TTL is
about 7 d. The lead sentence lives in this block, since only assignment changes
alter it. The Destination cell names the *kind* of output (raw bytes today), so
a #408/#410/#411 output can be a row without a redesign.

**Add a destination.** It is server-state, not Alpine: `?add=1&spec=<id>` rides
the block's re-fetch URL, so a sibling's re-fetch keeps the flow open. Picking a
spec (a `<select>`) GETs the block with that spec's required fields as inputs,
prefilled from the bag. A readout route re-renders the row badges, the path
preview and the readiness out of band as the operator types. Assign posts the
spec, the fields and `replicate_now`. The checkbox is on by default when a
revision exists; with none, the flow says the spec replicates on the next one.
The server saves the fields through `set_rep_fields` (its 422/409 land inline,
and the 409 offers Save and move), then runs `assign_rep_spec` and, if asked,
`issue_for_assignment`. It commits once. A refusal rolls back and re-renders
with the operator's input. The toast combines "Assigned …" with the replicate
outcome. Focus moves to the open button on Cancel and on success, to the select
on open, and to the first needed input on pick.

**RepSpec detail page.** The "Replication" column becomes "Last run" and uses
the same macro, so it gets the revision link and automatic/manual. There is no
other redesign.

**Optional `gdrive`/`ia`:** keep them visible and disabled in the new-spec form.
#202 chose that deliberately ("so the vocabulary stays visible") and refuses
them server-side, so hiding them buys nothing. In the add flow's select they
show disabled with the reason.

## Tradeoffs / alternatives

- **Merge Fields into the polled Destinations block, pausing the poll while an editor is open** (the Watcher toggle's filter, #604). Rejected: sibling re-fetches and row actions would still discard an open edit, and it rewrites #220's rule for a layout gain of a few pixels.
- **Lazy-load history on expand.** Rejected: one windowed query costs less than a GET per expand, and a lazy body would re-fetch on every poll tick.
- **Server-rendered expansion (`?open=` on the poll URL).** Rejected: it needs `js:` `hx-vals`, or an include of fake inputs, on the wrapper, which also changes the poll attributes `poll_sync_violations` reads.
- **Keep Select → Fields for the add flow.** Rejected: #654 asks for one flow, and Select was the cross-block coupling that confused people.

## Steps

1. **Status layer:** `replication_history(session, assignment_ids, limit)` plus a `before` page in `replication_status.py`, with unit tests for ordering, cap and paging.
2. **Destinations:** builder (rows, rendered path, row warning, lead, history), templates, Details toggle, the Show-more route, and Persistence removed (template, builder, contract, tests). Tests for each state: none, one, several, requested/failed/skipped, the warning (temp near expiry, skip), and history order + cap.
3. **Path fields:** per-destination read-only groups, Edit/Save/Cancel, merge PATCH (`field_scope`), Advanced; `selected_spec` retired. Tests.
4. **Add a destination:** collapsed/open/picked states, readout + preview, Assign with fields and replicate now, the combined flash, refusals, the 409. Tests.
5. **RepSpec page wording:** Last run macro.
6. **Contracts:** `test_partial_contracts`, `poll_sync_violations` and the `htmx-poll-sync` JS test still green; new route render sites spread their builders.
7. **Browser tier:** Details keyboard (Enter/Space, `aria-expanded`, focus kept across a poll swap) and the add flow at PHONE/NARROW with no page overflow, waiting on `htmx_bound`.
8. **Docs:** INFO_ITEM_DETAIL.md §5 + partials table, INFO_ITEM_ACTIONS.md § Replication actions, HTMX.md (state across a poll), COMPONENTS.md/STYLE.md as touched, REP_SPEC_PAGES.md.
9. **Verify on 8001** with an assigned item and an unassigned one, then run the full `pytest`, `ruff` and browser tier.

## Open questions / risks

- The per-group merge save is a dashboard-only semantic change to `PATCH …/rep-fields`. It isn't under `src/api/`, so it needs no changelog.
- A shared key edited in one group moves the other destination's path too. The existing 409 lists both moves before → after, so the operator is warned.
- The diff is large (many tests rewritten). I'll keep commits per step.
