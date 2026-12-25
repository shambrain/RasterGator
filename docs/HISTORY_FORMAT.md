# Persistent History Format — v1.3

**Status:** implemented in RasterGator 1.3.0  
**Base checkpoint:** ed9ff12001201c7260e4700841103c7d8c1c3011 (merged v1.2 / PR #11)  
**Related:** https://github.com/shambrain/RasterGator/issues/3

This document defines the on-disk contract and recovery protocol for persistent project revisions and named snapshots. It is an implementation contract, not a statement that the feature is already shipped.

## 1. Design invariants

1. project.json remains the authoritative current editable project document.
2. The original upload and existing asset/mask files are never modified by revision capture, restoration, retention or compaction.
3. A revision is an immutable snapshot of editable project state, not a rendered export.
4. Every revision records its parent and the operation that produced it.
5. Named snapshots pin revisions; they do not duplicate image or mask data.
6. A restore creates a new revision whose state equals the selected historical state. It never rewrites or removes newer revisions.
7. A history transaction must either be committed and discoverable after recovery, or recognised as uncommitted and ignored.
8. Missing/corrupt history data must not make the current project unopenable.
9. Asset/mask garbage collection is out of scope. Old dependencies remain on disk.
10. No claim of multi-process editing support is made. Mutations are serialised per project within the supported single-process server.

## 2. Project directory layout

    data/projects/<project-id>/
      project.json
      thumb.jpg
      assets/
      masks/
      history/
        index.json
        revisions/
          <revision-id>.json.gz
        snapshots/
          index.json
        pending/
          <transaction-id>.json

- index.json contains ordered revision metadata and the current history head.
- revisions/*.json.gz contains immutable full editable-state snapshots.
- snapshots/index.json contains named-snapshot records referencing revision IDs.
- pending/*.json is a small transaction journal used to recover interrupted commits.
- Temporary files are created beside the target file before atomic replacement.

History files are versioned independently from project.json. Unknown future schema versions must fail safely with a clear diagnostic; they must not be overwritten by an older application.

## 3. Revision manifest

Initial index shape:

    {
      "schema_version": 1,
      "project_id": "16-hex-project-id",
      "head_revision_id": "rev_<uuid>",
      "revision_count": 2,
      "retention": {
        "max_unpinned_revisions": 100,
        "max_named_snapshots": 100,
        "budget_bytes": 52428800
      },
      "revisions": [
        {
          "revision_id": "rev_<uuid>",
          "sequence": 2,
          "parent_revision_id": "rev_<uuid>",
          "created_at": "2026-12-19T13:00:00Z",
          "label": "Exposure adjusted",
          "operation": "adjustment",
          "state_hash": "sha256-hex",
          "snapshot_file": "revisions/rev_<uuid>.json.gz",
          "snapshot_sha256": "sha256-hex",
          "compressed_bytes": 4812,
          "asset_refs": ["source.png"],
          "mask_refs": ["sky_abc123"],
          "restored_from_revision_id": null,
          "operation_id": "client-operation-uuid"
        }
      ],
      "updated_at": "2026-12-19T13:00:00Z"
    }

The example is illustrative. IDs must be generated internally using a cryptographically strong random source and validated against a strict safe identifier pattern. User-provided labels must never become filenames.

Revision ordering is by monotonically increasing per-project sequence, not filesystem enumeration or lexicographic UUID order. API responses may expose newest-first pagination while retaining chronological parent links.

## 4. Immutable snapshot envelope

A compressed snapshot contains a JSON envelope with:

- schema_version
- project_id
- revision_id
- sequence
- parent_revision_id
- created_at
- label
- operation
- operation_id
- state_hash
- restored_from_revision_id
- asset_refs
- mask_refs
- state

The state payload captures every editable field required to restore the project exactly: name, layer order and properties, all adjustment values, masks, asset references, base asset, selected layer, transforms/crop, Auto Enhance metadata and other persisted editing settings.

Do not include ephemeral UI state such as zoom, pan, open panels, cursor position, current hover, temporary detections or unsaved dialogs.

Do not include full rendered image buffers or duplicate the original upload.

### Canonical hash and integrity

- Canonicalise JSON with UTF-8 (ensure_ascii=false), sorted object keys, deterministic separators (,, :), llow_nan=false, and Python JSON shortest round-trip float formatting; equivalent states hash identically across runs/platforms for the same Python float values.
- Compute state_hash over the canonical editable state only.
- Compute snapshot_sha256 over the exact compressed snapshot file bytes.
- Validate both the compressed-file checksum and decompressed envelope/state hash before exposing or restoring a revision.
- A gzip writer should use a fixed timestamp (for example mtime=0) and stable compression settings so identical snapshot input can yield deterministic bytes where the runtime permits.
- A checksum mismatch marks that revision unavailable; it must not poison unrelated revisions or the current project.

## 5. Transaction journal and recovery

A project file and a separate revision index cannot be atomically replaced as one filesystem operation. Use a small write-ahead transaction record to make the two-file update recoverable.

A pending journal record contains:

- schema_version, transaction_id and project_id
- expected_previous_state_hash and new_state_hash
- previous_head_revision_id and new_revision_id
- staged_snapshot_path and final snapshot path
- snapshot_sha256
- stage and creation timestamp

The current project document carries a small internal history commit marker:

    {
      "_history": {
        "schema_version": 1,
        "head_revision_id": "rev_<uuid>",
        "last_transaction_id": "txn_<uuid>",
        "state_hash": "sha256-hex"
      }
    }

The marker is storage metadata, not an editable layer. API schemas must preserve it internally without allowing clients to supply arbitrary values.

### Commit protocol

1. Acquire the per-project history mutation lock.
2. Read and validate the current project and its history head.
3. Canonicalise the proposed new editable state and calculate its hash.
4. If its hash equals the current committed state hash, do not create a duplicate revision.
5. Validate all referenced assets and masks before preparing the revision.
6. Write the compressed snapshot to a same-directory temporary file; flush and fsync where supported; validate it; atomically rename it to its immutable final filename.
7. Atomically write the pending journal record at stage snapshot_prepared.
8. Atomically save the new project document with the new _history marker.
9. Atomically replace the revision index to include the new revision and head.
10. Remove the pending journal and stale temporary files; flush the containing directory where supported.

All code paths that mutate project state must use the same transaction coordinator. A direct ProjectStore.save() must not silently create a project revision outside that coordinator, except for defined bootstrap/migration operations.

### Recovery cases

| Crash point | Recovery action |
|---|---|
| Before journal exists | Ignore/delete incomplete temporary files; current project remains authoritative. |
| Snapshot prepared and journal exists, project marker still points to previous transaction | Treat the new snapshot as uncommitted; remove the orphan snapshot/journal after validation and retain the old head. |
| Project marker points to new transaction, index still has old head | Validate the snapshot and roll the index forward to the new revision. |
| Index includes new revision and journal remains | Verify project marker and index agree, then remove the stale journal. |
| Project marker/index/snapshot disagree in an unrecognised way | Preserve all files; mark history degraded and report a recoverable diagnostic. Never guess and overwrite the current project. |

Recovery must be idempotent. Running it repeatedly must converge on the same valid state.

The project remains readable when history recovery is degraded. Users should still be able to open/export the current project and see a clear history warning.

## 6. Initial history and migration

New projects get an initial import revision representing the first editable project state.

Existing v1.0/v1.1/v1.2 projects without a history directory get exactly one history_started baseline revision when history is first initialised.

- Preserve the original created_at as project metadata.
- Record the baseline's actual creation time separately.
- Clearly label it as a migration baseline.
- Do not invent earlier edits or timestamps.
- Preserve Auto Enhance layers and metadata exactly.
- Preserve original source checksums, masks, assets, transforms and retouch base references.
- Migration must be idempotent and safe under an interrupted first run.

## 7. Named snapshots

Initial named-snapshot index shape:

    {
      "schema_version": 1,
      "project_id": "16-hex-project-id",
      "snapshots": [
        {
          "snapshot_id": "snap_<uuid>",
          "name": "Before sky replacement",
          "created_at": "2026-12-19T13:00:00Z",
          "updated_at": "2026-12-19T13:00:00Z",
          "revision_id": "rev_<uuid>"
        }
      ]
    }

A named snapshot is a pointer to an immutable revision. Renaming changes only the snapshot index. Deleting removes only that pointer. A pinned revision is excluded from ordinary retention cleanup.

- Duplicate names are allowed.
- Names are trimmed, non-empty, length-bounded and HTML-escaped on display.
- Snapshot IDs are generated internally and path-safe.
- Limit: 100 named snapshots per project initially.
- Restoring a named snapshot creates a new revision with operation=snapshot_restore and restored_from_revision_id set to the pinned revision.

## 8. Revision semantics

A revision is a committed editable state. Its label and operation are descriptions, not a command log that must be replayed.

Initial operation vocabulary:

import, history_started, adjustment, preset, auto_enhance, layer_add, layer_delete, layer_reorder, mask_create, mask_edit, sky_replace, reference_match, overlay_add, retouch, crop, rotate, flip, white_balance_pick, undo, redo, revision_restore, snapshot_restore, recovery, other.

Unknown future operation strings remain readable and render with a safe generic label.

Every logical edit has an operation/group ID. Repeated autosaves inside one logical edit group must be coalesced. A meaningful final state must still be captured on flush, project switch, application close or operation completion. A failed save must never be presented as a committed revision.

## 9. Retention and compaction

Initial defaults:

- Keep the newest 100 unpinned revisions.
- Retain all revisions referenced by named snapshots.
- Keep no more than 100 named snapshots.
- Set a 50 MiB revision-data budget per project initially.
- Never delete the current head.
- Never delete an active/pending transaction dependency.
- Never perform asset/mask garbage collection as part of history compaction.

Compaction removes eligible revision snapshot files and their index entries atomically through its own journalled operation. Retained revisions may refer to a parent that was pruned; represent that as a truncated lineage boundary rather than fabricating a parent.

If pinned revisions alone exceed the storage budget, report the over-budget state and require user action. Never silently delete a named snapshot or the last recoverable state to meet a quota.

## 10. API and conflict rules

Implement explicit Pydantic schemas and project-scoped endpoints for:

- Listing revisions with pagination.
- Fetching revision details.
- Restoring a revision.
- Listing named snapshots.
- Creating, renaming, restoring and deleting named snapshots.

Restoration validates:

- Project ID and revision/snapshot ID.
- Snapshot envelope and checksum.
- State schema version.
- Current project concurrency/head precondition.
- Every referenced asset and mask.
- Layer IDs and project invariants.
- That the resulting state can be rendered before committing.

Use a server-side expected-head precondition. A stale browser tab must receive HTTP 409 rather than overwriting a more recent committed revision.

A restore is a new transaction and revision. The selected historical snapshot remains immutable.

## 11. Asset dependencies

Each revision records referenced asset and mask IDs found in its editable state.

Before restore, validate required files and decode them where appropriate. Return an actionable error listing missing dependencies without mutating the project.

No garbage collection is included in v1.3. Asset/mask cleanup must be a separately designed, user-visible and independently verified future operation.

## 12. Verification matrix

Tests must cover:

- Deterministic canonical state hashes.
- Snapshot gzip/checksum round trips.
- Sequence and parent ordering.
- Duplicate-state suppression.
- Transaction failures at every write boundary.
- Idempotent crash recovery at every journal stage.
- Index corruption and single-revision corruption isolation.
- Current project remains openable when history is degraded.
- Import baseline and legacy migration.
- Every mutation category, including Auto Enhance, masks, WB picker, retouch and transforms.
- Grouped slider edits and autosave coalescing.
- Undo/redo after reload and revision restore.
- Named snapshot lifecycle and pinning.
- Retention, compaction, pinned revisions and quota overrun.
- Missing asset/mask refusal without project mutation.
- Stale-head 409 conflicts from two clients.
- Backend restart and browser reload.
- Windows and Ubuntu filesystem behaviour.
- Desktop and mobile Playwright history workflows.

The release gate includes a process-restart test, not just recreating an app object in the same process.

## 13. Implementation boundary

Keep the initial design deliberately simple:

- Immutable compressed full-state snapshots.
- One small manifest.
- One small snapshot index.
- One transaction journal per in-flight mutation.
- One per-project lock.
- Existing ProjectStore remains responsible for project/asset/mask paths and safe atomic project writes.
- A focused history service owns revision transactions.
- Frontend undo/redo stays fast and in memory, while committed states are persisted in the revision timeline.

Do not introduce a database, distributed event bus, collaborative editing, cloud sync, image copies per revision or JSON-patch replay in this milestone.


## 14. Implementation notes (v1.3.0)

- **Module:** `rastergator/history.py` (`HistoryManager`, `editable_state()`, canonical state hashing, gzip envelope/checksum validation, per-project `RLock`, transaction/recovery, snapshots, retention). `rastergator/store.py` keeps project/assets/masks and writes `project.json` through a unique temporary file + fsync + `os.replace`. `rastergator/app.py` routes every mutating operation through `HistoryManager.commit_state()` and exposes history/snapshot endpoints with explicit Pydantic models in `rastergator/models.py`.
- **Captured editable state:** name, layer order and full layer properties (including visibility/opacity/blend/filters/sky/reference/overlay fields), selected layer, transform/crop, base asset, original asset reference, Auto Enhance metadata, retouched flag. Transient UI state (zoom/pan/cursor/modals/temporary detections) and rendered image buffers are excluded. Each revision records referenced asset filenames and mask IDs; restoration validates existence, decodes assets and masks, checks layer invariants and performs a small render smoke test before committing.
- **Commit protocol actually implemented:** canonicalize + state hash → no-op dedupe (or finalize metadata) → validate dependencies → gzip (`mtime=0`, level 6) to temp and validate checksum/state hash → move opaque snapshot into place (or keep staged for a coalesced active revision) → atomic `pending/<txn>.json` journal → atomic `project.json` save with `_history` marker → atomic `index.json` replace with `.bak` → remove journal. Recovery is idempotent and preserves unrecognised files as degraded diagnostics. A failed index write surfaces HTTP 500 while the project marker + journal remain recoverable on the next startup/read.
- **Logical grouping:** PUT accepts `operation`, `label`, `operation_id`, `finalize` and `expected_head_revision_id` (or the `X-RasterGator-Expected-Head` / `X-RasterGator-Operation-Id` headers). Repeated saves with the same unfinalized operation ID coalesce into the active revision snapshot; finalization or a new operation ID closes the group. Identical states are deduplicated regardless of operation ID. Unknown valid operation strings are preserved verbatim; UI maps unknown operations to a safe generic label.
- **Named snapshots:** `snapshots/index.json` contains only pointers (`snapshot_id`, trimmed 1-80 char `name`, timestamps, `revision_id`). Duplicate names are allowed; malformed records are rejected/isolated; max 100 per project (configurable). Rename edits only the pointer record; delete removes only the pointer; repeated delete returns `deleted:false`. Pinned revisions are excluded from retention. Snapshot restore creates a new revision with `operation=snapshot_restore` and `restored_from_revision_id` set.
- **Retention defaults / environment:** latest 100 unpinned revisions (`RASTERGATOR_HISTORY_MAX_REVISIONS`), max 100 named snapshots (`RASTERGATOR_HISTORY_MAX_SNAPSHOTS`), 50 MiB revision-data budget per project (`RASTERGATOR_HISTORY_BUDGET_BYTES`). Unpinned old revisions are trimmed oldest-first only; pinned revisions, pinned snapshot records, the active head and pending transaction dependencies are never pruned. If protected data alone exceeds the budget, commits are rejected with 409 `history_quota` and history responses expose `over_budget`; snapshots are never silently deleted. Compaction uses its own journal and only removes eligible revision snapshot files — assets and masks are untouched. Retained revisions whose parent was pruned expose `truncated_before: true` in API responses while preserving original parent IDs.
- **HTTP contract implemented:** `GET /api/projects/{pid}/history?limit&offset`, `GET /api/projects/{pid}/history/{revision_id}`, `POST /api/projects/{pid}/history/{revision_id}/restore`, `GET/POST /api/projects/{pid}/snapshots`, `PATCH/DELETE /api/projects/{pid}/snapshots/{snapshot_id}`, `POST /api/projects/{pid}/snapshots/{snapshot_id}/restore`. IDs use strict patterns (`rev_`/`snap_` + 32 lowercase hex, project 8–32 hex); labels max 80 chars and are never filenames. 404 unknown IDs/missing project, 422 malformed IDs/names/bodies, 409 `stale_head`, `revision_unavailable`, `missing_dependencies`, `history_quota` or `unsupported_history_schema` with structured detail. Browsers automatically send the current head precondition on all project mutations; older API clients without it remain compatible.
- **Migration:** API-created projects receive an `import` baseline (`Imported photo`) immediately. Existing v1.0–v1.2 projects without `history/` receive exactly one `history_started` baseline (`History started`) on first open/history access, capturing current layers, masks, transforms and Auto Enhance metadata without fabricating prior operations; source bytes remain untouched. Migration is idempotent.
- **UI:** right-inspector History card + modal timeline (newest-first, 50 per page with Load older) and named-snapshots section; snapshot create/rename dialog, explicit restore/delete confirmation, ARIA labels, focus trap/restoration, Escape dismissal, responsive 390 px layout, reduced-motion compatibility and `Ctrl+K` commands (Open Revision History, Create Named Snapshot, Restore Previous Revision). Autosave coalesces drag operations and flushes/finalizes before snapshot/restore/history actions and all server-backed mutations (Auto Enhance, WB picker, masks, brush, retouch, sky/reference/overlay); failed pending saves block them.
- **Measured performance** (`scripts/benchmark_history.py`, Windows host, Python 3.11 fallback, synthetic 800×600 project with 5 layers, 3 masks, Auto Enhance/reference/overlay metadata and 15 commits, latest run):
  - revision capture (including atomic project save + thumbnail refresh): median **79.7 ms**, min 72.8 ms, max 89.9 ms;
  - snapshot envelope compression: median **0.12 ms** (max 0.25 ms);
  - history list (17 revisions): median **3.3 ms** (max 7.7 ms);
  - named snapshot create: median **9.0 ms**; snapshot restore: median **49.4 ms** (max 126.3 ms);
  - startup recovery scan/load: **2.2 ms** (no issues);
  - history disk growth over 15 commits: **15,014 bytes** (~1.0 KB/revision on this small layered project; no full-resolution image copies);
  - memory to list 200 revisions: **42.7 KB** current / **67.7 KB** peak traced by `tracemalloc`.
- **Verification:** `tests/test_history.py` (22 tests) and `tests/test_history_api.py` (11 tests) cover deterministic hashing/compression, dedupe, grouped coalescing, A→B→C→restore→D history, stale-head 409, missing mask/retouch asset refusal, corrupt index rebuild, corrupt single-revision isolation, journal/save/index/cleanup failure injection, orphan cleanup, retention/pinned/quota overrun, migration, snapshot validation/limits/duplicates/rename/delete, server mutation categories, app restart persistence, interrupted-index recovery via a new app instance and future-schema project readability without overwriting. Playwright adds the desktop/mobile full history scenario including backend restart. `docs/PROGRESS.md` records final suite counts and CI state.

## v1.4 state additions (backward-compatible)

- `editable_state()` now also captures `canvas` (already present since v1.3), `alpha`, `background`, `depth`, `studio_last_plan` and `ai` (last-restoration provenance). Missing values are stored as `null` and removed from `project.json` when restoring a revision that predates them, so stale AI/background/depth metadata never survives a restore.
- `editable_asset_names()` / `editable_mask_ids()` include the alpha matte mask, depth mask and uploaded background image asset in addition to layer/base assets and masks. Restoring a v1.4 revision validates those dependencies before mutating the project; deleting an asset still referenced by a retained revision is refused as before.
- v1.4 operation strings (`background_remove`, `object_remove`, `heal_clone`, `denoise`, `upscale`, `face_restore`, `depth_mask`, `depth_blur`, `auto_enhance_v2`, `studio_restore`) are recorded verbatim and mapped to readable labels in the History UI. Older v1.3 readers treat unknown operations generically; v1.4 reads v1.3 snapshots without migration (missing fields mean no alpha/background/depth/AI state).
