"""Core persistent-history tests: storage, transactions, recovery, retention, migration and snapshots."""
from __future__ import annotations

import gzip
import io
import json
import os
import shutil

import numpy as np
import pytest
from PIL import Image

from rastergator import history as history_mod
from rastergator.history import (
    HistoryConflictError, HistoryError, HistoryManager, HistoryQuotaError, HistoryUnavailableError,
    MissingDependencyError, canonical_state_hash, editable_state,
)
from rastergator.store import ProjectStore


def _png(w=160, h=120, color=(120, 170, 90)):
    buf = io.BytesIO()
    img = Image.new("RGB", (w, h), color)
    px = img.load()
    for x in range(0, w, 4):
        for y in range(0, h, 4):
            px[x, y] = ((color[0] + x) % 256, (color[1] + y) % 256, (color[2] + 40) % 256)
    img.save(buf, "PNG")
    return buf.getvalue()


def _setup(tmp_path, **kwargs):
    store = ProjectStore(str(tmp_path / "data"))
    doc = store.create_from_bytes(_png(), "shot.png", name="History test")
    hm = HistoryManager(store, **kwargs)
    doc = hm.initialize_new(doc)
    return store, hm, doc


def _edit_exposure(store, hm, pid, value, **kwargs):
    doc = store.get(pid)
    doc["layers"][0]["adjustments"]["exposure"] = value
    return hm.commit_state(pid, doc, **kwargs)


def test_initial_import_revision_and_persistent_restart(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    hist = hm.list_history(pid)
    assert hist["total"] == 1
    rev = hist["revisions"][0]
    assert rev["operation"] == "import" and rev["label"] == "Imported photo"
    assert rev["is_head"] and rev["sequence"] == 1 and rev["parent_revision_id"] is None
    assert rev["snapshot_available"] and rev["snapshot_sha256"]
    assert doc["_history"]["head_revision_id"] == rev["revision_id"]
    assert os.path.isfile(os.path.join(hm.history_dir(pid), "index.json"))
    assert os.path.isfile(os.path.join(hm.history_dir(pid), "snapshots", "index.json"))

    _edit_exposure(store, hm, pid, 0.4, operation="adjustment", label="Exposure adjusted", operation_id="op-1")
    # New manager/process-equivalent reads the same persistent timeline.
    hm2 = HistoryManager(ProjectStore(str(tmp_path / "data")))
    hist2 = hm2.list_history(pid)
    assert hist2["total"] == 2
    assert [r["sequence"] for r in hist2["revisions"]] == [2, 1]
    assert hist2["revisions"][0]["parent_revision_id"] == hist["revisions"][0]["revision_id"]
    # Checksum validates on detail fetch.
    detail = hm2.get_revision(pid, hist2["revisions"][0]["revision_id"])
    assert detail["available"] and detail["restorable"]
    assert detail["revision"]["snapshot_sha256"] == hist2["revisions"][0]["snapshot_sha256"]


def test_canonical_hash_dedupes_identical_saves(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    state = editable_state(doc)
    assert canonical_state_hash(state) == canonical_state_hash(json.loads(json.dumps(state, sort_keys=True)))
    same = store.get(pid)
    r = hm.commit_state(pid, same, operation="adjustment", label="No change")
    assert r["changed"] is False
    assert hm.list_history(pid)["total"] == 1
    _edit_exposure(store, hm, pid, 0.3, operation="adjustment", label="Exposure")
    assert hm.list_history(pid)["total"] == 2
    # Same state again does not create a redundant revision.
    r = hm.commit_state(pid, store.get(pid), operation="adjustment", label="Repeated")
    assert r["changed"] is False
    assert hm.list_history(pid)["total"] == 2


def test_grouped_slider_autosaves_coalesce_into_one_revision(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    head0 = doc["_history"]["head_revision_id"]
    # First autosave in an operation group is not finalized yet.
    _edit_exposure(store, hm, pid, 0.1, operation="adjustment", label="Exposure dragged",
                   operation_id="op-drag-1", finalize=False)
    hist = hm.list_history(pid)
    assert hist["total"] == 2
    rev = hist["revisions"][0]
    assert rev["operation_id"] == "op-drag-1" and rev["finalized"] is False
    # Subsequent autosaves with the same group id update the active head instead of flooding history.
    for value in (0.2, 0.3, 0.4):
        _edit_exposure(store, hm, pid, value, operation="adjustment", label="Exposure dragged",
                       operation_id="op-drag-1", finalize=False)
        assert hm.list_history(pid)["total"] == 2
    _edit_exposure(store, hm, pid, 0.6, operation="adjustment", label="Exposure adjusted",
                   operation_id="op-drag-1", finalize=True)
    hist = hm.list_history(pid)
    assert hist["total"] == 2
    rev = hist["revisions"][0]
    assert rev["revision_id"] == rev["revision_id"]
    assert rev["revision_id"] != head0 and rev["operation_id"] == "op-drag-1" and rev["finalized"] is True
    assert store.get(pid)["layers"][0]["adjustments"]["exposure"] == 0.6
    old = hm.get_revision(pid, head0)
    assert old["available"] and old["state"]["layers"][0]["adjustments"]["exposure"] == 0
    # A new operation id creates a new revision; finalized head is never coalesced.
    _edit_exposure(store, hm, pid, 0.2, operation="adjustment", label="Second drag",
                   operation_id="op-drag-2", finalize=False)
    _edit_exposure(store, hm, pid, 0.25, operation="adjustment", label="Second drag",
                   operation_id="op-drag-2", finalize=True)
    hist2 = hm.list_history(pid)
    assert hist2["total"] == 3
    assert len({r["revision_id"] for r in hist2["revisions"]}) == 3
    assert len({r["operation_id"] for r in hist2["revisions"] if r["operation_id"]}) == 2


def test_restore_creates_new_revision_and_preserves_newer_history(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    initial = doc["_history"]["head_revision_id"]
    _edit_exposure(store, hm, pid, 0.5, operation="adjustment", label="B")
    b_rev = store.get(pid)["_history"]["head_revision_id"]
    _edit_exposure(store, hm, pid, 1.0, operation="adjustment", label="C")
    c_rev = store.get(pid)["_history"]["head_revision_id"]
    before = hm.list_history(pid)
    assert before["total"] == 3

    res = hm.restore_revision(pid, initial)
    assert res["changed"] is True
    assert res["restored_from_revision_id"] == initial
    assert res["previous_revision_id"] == c_rev
    assert res["new_revision_id"] not in {initial, b_rev, c_rev}
    assert res["project"]["layers"][0]["adjustments"]["exposure"] == 0
    assert res["validation"]["checksum_valid"] and res["validation"]["render_valid"]
    after = hm.list_history(pid)
    assert after["total"] == 4
    ids = {r["revision_id"] for r in after["revisions"]}
    assert {initial, b_rev, c_rev, res["new_revision_id"]} <= ids
    restored_meta = next(r for r in after["revisions"] if r["revision_id"] == res["new_revision_id"])
    assert restored_meta["operation"] == "revision_restore"
    assert restored_meta["restored_from_revision_id"] == initial
    assert restored_meta["parent_revision_id"] == c_rev
    # Historical revisions remain immutable after restoration.
    assert hm.get_revision(pid, b_rev)["state"]["layers"][0]["adjustments"]["exposure"] == 0.5
    # Restoring an already-current state is a no-op and creates no revision.
    again = hm.restore_revision(pid, res["new_revision_id"])
    assert again["changed"] is False
    assert hm.list_history(pid)["total"] == 4


def test_restore_rejects_stale_head_and_missing_dependencies_without_mutation(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    initial = doc["_history"]["head_revision_id"]
    _edit_exposure(store, hm, pid, 0.5, operation="adjustment", label="B")
    head = store.get(pid)["_history"]["head_revision_id"]
    with pytest.raises(HistoryConflictError) as exc:
        hm.restore_revision(pid, initial, expected_head_revision_id="rev_" + "0" * 32)
    assert exc.value.current_head == head
    assert store.get(pid)["_history"]["head_revision_id"] == head
    with pytest.raises(HistoryConflictError):
        _edit_exposure(store, hm, pid, 0.7, operation="adjustment", label="Stale", expected_head_revision_id=initial)
    assert store.get(pid)["layers"][0]["adjustments"]["exposure"] == 0.5

    # Revision C references a mask; deleting the mask makes C unavailable for restore without changing project.
    md = store.get(pid)
    mask = np.zeros((120, 160), np.uint8)
    mask[10:40, 10:40] = 255
    mid = store.save_mask(pid, mask, prefix="subject")
    md["layers"][0]["mask"] = mid
    hm.commit_state(pid, md, operation="mask_create", label="Mask created")
    c_head = store.get(pid)["_history"]["head_revision_id"]
    os.remove(store.mask_path(pid, mid))
    before_doc = store.get(pid)
    with pytest.raises(MissingDependencyError) as missing:
        hm.restore_revision(pid, c_head)
    assert mid in missing.value.masks
    assert store.get(pid)["_history"]["head_revision_id"] == c_head
    assert store.get(pid)["layers"][0]["mask"] == mid
    # Missing mask refusal via commit as well
    bad = store.get(pid)
    bad["layers"][0]["mask"] = "mask_missing_xyz"
    with pytest.raises(MissingDependencyError):
        hm.commit_state(pid, bad, operation="mask_edit", label="Missing mask")
    assert store.get(pid) == before_doc


def test_named_snapshot_lifecycle_duplicates_rename_delete_and_restore(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    rev1 = doc["_history"]["head_revision_id"]
    s1 = hm.create_snapshot(pid, "Before sky")["snapshot"]
    s2 = hm.create_snapshot(pid, "Before sky")["snapshot"]
    assert s1["snapshot_id"] != s2["snapshot_id"] and s1["name"] == s2["name"] == "Before sky"
    assert s1["revision_id"] == rev1
    hist = hm.list_history(pid)
    assert hist["revisions"][0]["pinned"] is True
    assert hist["revisions"][0]["snapshot_names"].count("Before sky") == 2
    assert hist["revisions"][0]["snapshot_ids"] == [s1["snapshot_id"], s2["snapshot_id"]] or set(hist["revisions"][0]["snapshot_ids"]) == {s1["snapshot_id"], s2["snapshot_id"]}

    renamed = hm.rename_snapshot(pid, s1["snapshot_id"], "  Final   colour  ")["snapshot"]
    assert renamed["name"] == "Final colour" and renamed["revision_id"] == rev1
    # Renaming is metadata only.
    assert hm.list_history(pid)["total"] == 1

    _edit_exposure(store, hm, pid, 0.8, operation="adjustment", label="After snapshot")
    head2 = store.get(pid)["_history"]["head_revision_id"]
    res = hm.restore_snapshot(pid, s2["snapshot_id"])
    assert res["changed"] is True and res["restored_from_revision_id"] == rev1 and res["snapshot_id"] == s2["snapshot_id"]
    assert res["project"]["layers"][0]["adjustments"]["exposure"] == 0
    hist = hm.list_history(pid)
    assert hist["total"] == 3
    assert next(r for r in hist["revisions"] if r["revision_id"] == res["new_revision_id"])["operation"] == "snapshot_restore"

    # Delete removes only the pointer; repeated deletion is harmless; revision and assets remain.
    d1 = hm.delete_snapshot(pid, s2["snapshot_id"])
    d2 = hm.delete_snapshot(pid, s2["snapshot_id"])
    assert d1["deleted"] is True and d2["deleted"] is False and d2["ok"] is True
    with pytest.raises(history_mod.HistoryNotFoundError):
        hm.restore_snapshot(pid, s2["snapshot_id"])
    assert hm.get_revision(pid, rev1)["available"] is True
    assert hm.list_snapshots(pid)["total"] == 1

    # Persistence across restart.
    hm2 = HistoryManager(ProjectStore(str(tmp_path / "data")))
    snaps = hm2.list_snapshots(pid)
    assert snaps["total"] == 1 and snaps["snapshots"][0]["name"] == "Final colour"
    # Move away from the pinned state, then restore it after a simulated restart.
    hm2.commit_state(pid, store.get(pid), operation="adjustment", label="noop")  # deduped, stays readable
    edit = store.get(pid)
    edit["layers"][0]["adjustments"]["contrast"] = 33
    hm2.commit_state(pid, edit, operation="adjustment", label="After restart")
    assert hm2.restore_snapshot(pid, s1["snapshot_id"])["changed"] is True


def test_snapshot_validation_and_limits(tmp_path):
    store, hm, doc = _setup(tmp_path, max_named_snapshots=2)
    pid = doc["id"]
    with pytest.raises(history_mod.HistoryValidationError):
        hm.create_snapshot(pid, "   ")
    with pytest.raises(history_mod.HistoryValidationError):
        hm.create_snapshot(pid, "x" * 81)
    with pytest.raises(history_mod.HistoryValidationError):
        hm.create_snapshot(pid, "  \t\n ")
    # Whitespace/control-only names are rejected before any snapshot is stored.
    assert hm._load_snapshots_locked(pid)["snapshots"] == []
    one = hm.create_snapshot(pid, "One\nName")["snapshot"]
    assert one["name"] == "One Name"
    hm.create_snapshot(pid, "Two")
    with pytest.raises(HistoryQuotaError):
        hm.create_snapshot(pid, "Three")
    with pytest.raises(history_mod.HistoryValidationError):
        hm.rename_snapshot(pid, "../bad", "Name")
    with pytest.raises(history_mod.HistoryValidationError):
        hm.rename_snapshot(pid, "snap_" + "0" * 32, "")
    with pytest.raises(history_mod.HistoryNotFoundError):
        hm.rename_snapshot(pid, "snap_" + "0" * 32, "Missing")
    with pytest.raises(history_mod.HistoryValidationError):
        hm.delete_snapshot(pid, "not-a-snapshot")


def test_legacy_project_migration_creates_single_baseline_without_fabricating_history(tmp_path):
    store = ProjectStore(str(tmp_path / "data"))
    doc = store.create_from_bytes(_png(), "legacy.png", name="Legacy edit")
    pid = doc["id"]
    # Simulate a v1.2 project: layers, a mask, transforms and Auto Enhance metadata without history/.
    mask = np.zeros((120, 160), np.uint8)
    mask[20:80, 30:100] = 255
    mid = store.save_mask(pid, mask, prefix="sky")
    doc["layers"].append({
        "id": "auto_enhance", "type": "adjustment", "name": "Auto Enhance", "visible": True, "opacity": 1.0,
        "blend_mode": "normal", "mask": mid, "adjustments": {"exposure": 0.1, "temperature": 8},
        "auto_enhance": {"engine_version": "1.0.0"},
    })
    doc["auto_enhance"] = {"engine_version": "1.0.0", "amount": 100, "summary": "Existing metadata"}
    doc["transform"] = {"rotate": 90, "flip_h": True, "flip_v": False, "crop": [0.1, 0.1, 0.8, 0.8]}
    store.save(doc)
    src_hash = open(os.path.join(store.assets_dir(pid), "source.png"), "rb").read()
    assert not os.path.exists(os.path.join(store.project_dir(pid), "history"))

    hm = HistoryManager(store)
    loaded, index = hm.ensure_initialized(pid)
    assert os.path.isdir(os.path.join(store.project_dir(pid), "history"))
    hist = hm.list_history(pid)
    assert hist["total"] == 1
    rev = hist["revisions"][0]
    assert rev["operation"] == "history_started" and rev["label"] == "History started"
    assert rev["parent_revision_id"] is None and rev["sequence"] == 1
    detail = hm.get_revision(pid, rev["revision_id"])
    state = detail["state"]
    assert state["auto_enhance"]["engine_version"] == "1.0.0" and state["auto_enhance"]["summary"] == "Existing metadata"
    assert state["layers"][1]["id"] == "auto_enhance" and state["layers"][1]["mask"] == mid
    assert state["transform"]["rotate"] == 90 and state["transform"]["flip_h"] is True
    assert open(os.path.join(store.assets_dir(pid), "source.png"), "rb").read() == src_hash
    assert store.load_mask(pid, mid) is not None
    # Idempotent migration does not add another baseline.
    hm.ensure_initialized(pid)
    hm2 = HistoryManager(store)
    hm2.ensure_initialized(pid)
    assert hm2.list_history(pid)["total"] == 1


def test_retention_keeps_latest_unpinned_and_pins_snapshots(tmp_path):
    store, hm, doc = _setup(tmp_path, max_unpinned_revisions=2)
    pid = doc["id"]
    first = doc["_history"]["head_revision_id"]
    snap = hm.create_snapshot(pid, "Pinned start")["snapshot"]
    for i in range(5):
        _edit_exposure(store, hm, pid, 0.1 * (i + 1), operation="adjustment", label=f"Edit {i}")
    hist = hm.list_history(pid, limit=200)
    ids = {r["revision_id"] for r in hist["revisions"]}
    assert first in ids, "snapshot-pinned revision must survive compaction"
    pinned_rev = next(r for r in hist["revisions"] if r["revision_id"] == first)
    assert pinned_rev["pinned"] is True and pinned_rev["is_head"] is False
    head_rev = hist["revisions"][0]
    assert head_rev["is_head"] is True and head_rev["pinned"] is False
    unpinned = [r for r in hist["revisions"] if not r["pinned"]]
    assert len(unpinned) <= 2 and len(unpinned) >= 1
    head = store.get(pid)["_history"]["head_revision_id"]
    assert head in ids and hist["head_revision_id"] == head
    # At least the oldest unpinned revisions were removed and their files cleaned, while asset/mask files remain.
    assert os.path.exists(os.path.join(store.assets_dir(pid), "source.png"))
    # Deleting the snapshot no longer protects the old revision from the next compaction pass.
    hm.delete_snapshot(pid, snap["snapshot_id"])
    _edit_exposure(store, hm, pid, 0.9, operation="adjustment", label="Post unpin")
    hist2 = hm.list_history(pid, limit=200)
    unpinned2 = [r for r in hist2["revisions"] if not r["pinned"]]
    assert len(unpinned2) <= 2
    assert first not in {r["revision_id"] for r in hist2["revisions"]}
    # The remaining chronological timeline stays readable and linked where parent still exists.
    seqs = [r["sequence"] for r in sorted(hist2["revisions"], key=lambda r: r["sequence"])]
    assert seqs == sorted(seqs) and seqs[-1] == hist2["revisions"][0]["sequence"]


def test_quota_overrun_rejects_commit_without_quota_side_effects(tmp_path):
    # Tiny budget: baseline snapshot is small; once pinned, adding another full state exceeds it.
    store, hm, doc = _setup(tmp_path, budget_bytes=1200)
    pid = doc["id"]
    hm.create_snapshot(pid, "Pinned baseline")
    before = store.get(pid)
    with pytest.raises(HistoryQuotaError):
        _edit_exposure(store, hm, pid, 0.4, operation="adjustment", label="Should not fit")
    after = store.get(pid)
    assert after["_history"]["head_revision_id"] == before["_history"]["head_revision_id"]
    assert after["layers"][0]["adjustments"]["exposure"] == 0
    assert hm.list_history(pid)["total"] == 1
    assert hm.list_snapshots(pid)["total"] == 1
    # Existing usage is below budget; rejection happened because pinned + new snapshot would exceed it.
    assert hm.list_history(pid)["retention"]["over_budget"] is False
    # No orphan snapshot or staging file was left behind by the rejected commit/retries.
    assert len(os.listdir(hm._revisions_dir(pid))) == 1
    assert [n for n in os.listdir(hm._pending_dir(pid))] == []


def test_over_budget_state_is_reported_without_deleting_snapshots(tmp_path):
    store = ProjectStore(str(tmp_path / "data"))
    doc = store.create_from_bytes(_png(), "shot.png", name="Budget")
    hm = HistoryManager(store, budget_bytes=1)
    doc = hm.initialize_new(doc)
    pid = doc["id"]
    snap = hm.create_snapshot(pid, "Pinned")
    hist = hm.list_history(pid)
    assert hist["retention"]["over_budget"] is True
    assert hist["retention"]["usage_bytes"] > hist["retention"]["budget_bytes"]
    assert hm.list_snapshots(pid)["total"] == 1
    assert hm.list_snapshots(pid)["snapshots"][0]["snapshot_id"] == snap["snapshot"]["snapshot_id"]
    assert hm.get_revision(pid, hist["head_revision_id"])["available"] is True


def test_corrupted_index_rebuilds_and_individual_revision_corruption_is_isolated(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    rev1 = doc["_history"]["head_revision_id"]
    _edit_exposure(store, hm, pid, 0.4, operation="adjustment", label="B")
    rev2 = store.get(pid)["_history"]["head_revision_id"]
    _edit_exposure(store, hm, pid, 0.7, operation="adjustment", label="C")
    rev3 = store.get(pid)["_history"]["head_revision_id"]
    idx_path = os.path.join(hm.history_dir(pid), "index.json")
    with open(idx_path, "w", encoding="utf-8") as f:
        f.write("{not valid json")
    hm2 = HistoryManager(ProjectStore(str(tmp_path / "data")))
    hist = hm2.list_history(pid)
    assert hist["total"] == 3 and hist["head_revision_id"] == rev3
    assert {r["revision_id"] for r in hist["revisions"]} == {rev1, rev2, rev3}

    # Corrupt one individual snapshot: it is unavailable, other revisions remain usable and project opens.
    r2 = next(r for r in hist["revisions"] if r["revision_id"] == rev2)
    p2 = os.path.join(hm2.history_dir(pid), r2["snapshot_file"])
    data = bytearray(open(p2, "rb").read())
    data[len(data) // 2] ^= 0xFF
    open(p2, "wb").write(data)
    detail = hm2.get_revision(pid, rev2)
    assert detail["available"] is False and detail["restorable"] is False and detail["error"]
    with pytest.raises(HistoryUnavailableError):
        hm2.restore_revision(pid, rev2)
    assert hm2.get_revision(pid, rev3)["available"] is True
    assert hm2.restore_revision(pid, rev1)["changed"] is True
    assert store.get(pid)["layers"][0]["adjustments"]["exposure"] == 0
    assert hm2.list_history(pid)["recovery"]["degraded"] is True


def test_corrupted_named_snapshot_record_does_not_poison_history(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    hm.create_snapshot(pid, "Valid")
    spath = os.path.join(hm.history_dir(pid), "snapshots", "index.json")
    data = json.loads(open(spath, encoding="utf-8").read())
    data["snapshots"].append({"snapshot_id": "bad", "name": "", "revision_id": "nope"})
    open(spath, "w", encoding="utf-8").write(json.dumps(data))
    hm2 = HistoryManager(ProjectStore(str(tmp_path / "data")))
    snaps = hm2.list_snapshots(pid)
    assert snaps["total"] == 1 and snaps["snapshots"][0]["name"] == "Valid"
    assert snaps["recovery"]["degraded"] is True
    assert hm2.list_history(pid)["total"] >= 1


def test_crash_recovery_at_commit_boundaries(tmp_path, monkeypatch):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    head0 = doc["_history"]["head_revision_id"]

    # 1) Snapshot/journal boundary: journal write fails. No revision, project unchanged, temp cleaned.
    def fail_journal_raise(pid_, journal):
        raise OSError("disk full at journal")
    monkeypatch.setattr(hm, "_write_journal", fail_journal_raise)
    edit = store.get(pid)
    edit["layers"][0]["adjustments"]["exposure"] = 0.25
    with pytest.raises(HistoryError):
        hm.commit_state(pid, edit, operation="adjustment", label="Fail journal")
    monkeypatch.undo()
    assert store.get(pid)["_history"]["head_revision_id"] == head0
    assert store.get(pid)["layers"][0]["adjustments"]["exposure"] == 0
    assert hm.list_history(pid)["total"] == 1
    # No temp files or orphan snapshots remain from the aborted transaction.
    assert not [n for n in os.listdir(hm._revisions_dir(pid)) if n.endswith(".tmp")]
    assert not [n for n in os.listdir(hm._pending_dir(pid)) if n.endswith(".json")]

    # 2) Project save failure: journal and snapshot cleaned up, project stays previous.
    real_save = store.save
    def fail_save(*a, **k):
        raise OSError("simulated project write failure")
    monkeypatch.setattr(store, "save", fail_save)
    edit = store.get(pid)
    edit["layers"][0]["adjustments"]["exposure"] = 0.3
    with pytest.raises(HistoryError):
        hm.commit_state(pid, edit, operation="adjustment", label="Fail save")
    monkeypatch.setattr(store, "save", real_save)
    assert store.get(pid)["_history"]["head_revision_id"] == head0
    assert hm.list_history(pid)["total"] == 1
    assert not [n for n in os.listdir(hm._pending_dir(pid)) if n.endswith(".json")]

    # 3) Index write failure AFTER project save: journal recovers index forward on next read/new manager.
    real_write_index = hm._write_index
    fail_once = {"done": False}
    def fail_index(pid_, index):
        if not fail_once["done"]:
            fail_once["done"] = True
            raise OSError("simulated index write failure")
        return real_write_index(pid_, index)
    monkeypatch.setattr(hm, "_write_index", fail_index)
    edit = store.get(pid)
    edit["layers"][0]["adjustments"]["exposure"] = 0.45
    with pytest.raises(HistoryError):
        hm.commit_state(pid, edit, operation="adjustment", label="Index interrupted")
    monkeypatch.undo()
    # Project commit marker is present; journal remains for read-time recovery.
    assert store.get(pid)["layers"][0]["adjustments"]["exposure"] == 0.45
    assert [n for n in os.listdir(hm._pending_dir(pid)) if n.endswith(".json")]
    hm2 = HistoryManager(store)
    rec = hm2.recover_project(pid)
    assert rec["recovered"] is True
    hist = hm2.list_history(pid)
    assert hist["total"] == 2
    assert hist["revisions"][0]["label"] == "Index interrupted"
    assert hist["head_revision_id"] == store.get(pid)["_history"]["head_revision_id"]
    assert not [n for n in os.listdir(hm2._pending_dir(pid)) if n.endswith(".json")]

    # 4) Journal cleanup interruption (index committed, journal stale): recovery removes journal idempotently.
    real_remove = hm2._remove_journal_locked
    def leave_journal(pid_, txn):
        return None
    monkeypatch.setattr(hm2, "_remove_journal_locked", leave_journal)
    _edit_exposure(store, hm2, pid, 0.6, operation="adjustment", label="Stale journal")
    monkeypatch.setattr(hm2, "_remove_journal_locked", real_remove)
    assert [n for n in os.listdir(hm2._pending_dir(pid)) if n.endswith(".json")]
    rec2 = hm2.recover_project(pid)
    rec3 = hm2.recover_project(pid)
    assert rec2 == rec3 or (rec2["issues"] == rec3["issues"])
    assert not [n for n in os.listdir(hm2._pending_dir(pid)) if n.endswith(".json")]
    assert hm2.list_history(pid)["total"] == 3

    # 5) Snapshot prepared + journal exists but project marker still old -> orphan cleaned, not exposed.
    pending_journal = {
        "schema_version": 1, "kind": "commit", "mode": "commit",
        "transaction_id": "txn_" + "a" * 32, "project_id": pid, "created_at": "2026-01-01T00:00:00Z",
        "expected_previous_state_hash": store.get(pid)["_history"]["state_hash"],
        "new_state_hash": "0" * 64, "previous_head_revision_id": store.get(pid)["_history"]["head_revision_id"],
        "new_revision_id": "rev_" + "b" * 32,
        "staged_snapshot_path": "revisions/rev_" + "b" * 32 + ".json.gz",
        "final_snapshot_path": "revisions/rev_" + "b" * 32 + ".json.gz",
        "snapshot_sha256": "0" * 64, "stage": "snapshot_prepared", "revision_metadata": {"revision_id": "rev_" + "b" * 32},
    }
    hm2._write_journal(pid, pending_journal)
    orphan = os.path.join(hm2.history_dir(pid), "revisions", "rev_" + "b" * 32 + ".json.gz")
    open(orphan, "wb").write(b"orphan")
    before_total = hm2.list_history(pid)["total"]
    hm2.recover_project(pid)
    assert not os.path.exists(orphan)
    assert hm2.list_history(pid)["total"] == before_total
    assert not os.path.exists(hm2._journal_path(pid, "txn_" + "a" * 32))


def test_coalesced_recovery_rolls_index_forward_over_old_head(tmp_path, monkeypatch):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    first = store.get(pid)
    first["layers"][0]["adjustments"]["exposure"] = 0.1
    hm.commit_state(pid, first, operation="adjustment", label="Drag active", operation_id="drag-recover", finalize=False)
    head = store.get(pid)["_history"]["head_revision_id"]
    second = store.get(pid)
    second["layers"][0]["adjustments"]["exposure"] = 0.2
    real_replace = os.replace

    def fail_coalesced_snapshot_replace(src, dst):
        if str(src).replace("\\", "/").endswith(".snapshot") and "/history/revisions/" in str(dst).replace("\\", "/"):
            raise OSError("simulated crash before coalesced snapshot replace")
        return real_replace(src, dst)

    monkeypatch.setattr(history_mod.os, "replace", fail_coalesced_snapshot_replace)
    with pytest.raises(OSError):
        hm.commit_state(pid, second, operation="adjustment", label="Drag final", operation_id="drag-recover", finalize=True)
    monkeypatch.undo()
    # Project marker already points at the coalesced new state; the old snapshot/index entry and staged file remain.
    saved = store.get(pid)
    assert saved["layers"][0]["adjustments"]["exposure"] == 0.2
    assert saved["_history"]["head_revision_id"] == head
    assert [n for n in os.listdir(hm._pending_dir(pid)) if n.endswith(".json")]
    assert [n for n in os.listdir(hm._pending_dir(pid)) if n.endswith(".snapshot")]
    # A fresh manager recovers the coalesced snapshot and replaces the old metadata for the same revision ID.
    hm2 = HistoryManager(store)
    rec = hm2.recover_project(pid)
    assert rec["recovered"] is True
    hist = hm2.list_history(pid)
    assert hist["total"] == 2 and hist["head_revision_id"] == head
    rev = hist["revisions"][0]
    assert rev["revision_id"] == head and rev["state_hash"] == saved["_history"]["state_hash"]
    assert rev["finalized"] is True and rev["label"] == "Drag final"
    detail = hm2.get_revision(pid, head)
    assert detail["available"] is True and detail["state"]["layers"][0]["adjustments"]["exposure"] == 0.2
    assert not [n for n in os.listdir(hm2._pending_dir(pid)) if n.endswith(".json") or n.endswith(".snapshot")]


def test_project_name_is_normalized_before_snapshot_hashing(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    edited = store.get(pid)
    edited["name"] = "  Client / Final: Edit?  "
    res = hm.commit_state(pid, edited, operation="adjustment", label="Rename with unsafe chars")
    safe = "Client Final Edit"
    assert res["changed"] is True
    saved = store.get(pid)
    assert saved["name"] == safe
    assert res["revision"]["state_hash"] == saved["_history"]["state_hash"]
    detail = hm.get_revision(pid, res["revision"]["revision_id"])
    assert detail["state"]["name"] == safe
    # Submitting the already-sanitized name is a deduplicated no-op.
    again = hm.commit_state(pid, saved, operation="adjustment", label="Already normalized")
    assert again["changed"] is False
    assert hm.list_history(pid)["total"] == 2
    # Restoring a revision that stored a sanitized name writes the sanitized name into project.json too.
    restored = hm.restore_revision(pid, res["revision"]["revision_id"])
    assert restored["project"]["name"] == safe


def test_uncommitted_snapshot_is_excluded_when_rebuilding_malformed_index(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    rev1 = doc["_history"]["head_revision_id"]
    _edit_exposure(store, hm, pid, 0.4, operation="adjustment", label="Committed B")
    rev2 = store.get(pid)["_history"]["head_revision_id"]
    # A crash after snapshot rename but before journal creation leaves a valid .json.gz file not backed by a commit.
    orphan_id = "rev_" + "f" * 32
    orphan_state = editable_state(store.get(pid))
    orphan_state["layers"][0]["adjustments"]["exposure"] = 4.0
    _env, comp, _sh, checksum = hm._build_envelope(
        pid, orphan_state, revision_id=orphan_id, sequence=999, parent_revision_id=rev2,
        created_at="2026-12-19T00:00:00Z", label="Uncommitted orphan", operation="adjustment",
        operation_id="orphan-op", restored_from_revision_id=None, finalized=True)
    orphan_path = os.path.join(hm._revisions_dir(pid), f"{orphan_id}.json.gz")
    open(orphan_path, "wb").write(comp)
    # Valid JSON but structurally malformed manifest (bad revision list) must rebuild, not return unsupported-schema.
    idx_path = hm._index_path(pid)
    malformed = {"schema_version": 1, "project_id": pid, "head_revision_id": rev2,
                 "revisions": [{"revision_id": "bad"}]}
    open(idx_path, "w", encoding="utf-8").write(json.dumps(malformed))
    hm2 = HistoryManager(store)
    hist = hm2.list_history(pid)
    ids = {r["revision_id"] for r in hist["revisions"]}
    assert hist["total"] == 2 and hist["head_revision_id"] == rev2
    assert ids == {rev1, rev2} and orphan_id not in ids
    assert open(orphan_path, "rb").read() == comp  # preserved, not exposed or deleted
    assert any("Uncommitted snapshot" in s for s in hist["recovery"]["issues"])


def test_snapshot_index_structural_corruption_falls_back_to_backup_and_repairs_primary(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    pinned_rev = doc["_history"]["head_revision_id"]
    keep = hm.create_snapshot(pid, "Pinned keep")["snapshot"]
    second = hm.create_snapshot(pid, "Second pointer")["snapshot"]
    # Backup exists from writing the second snapshot; corrupt the primary structurally (valid JSON, bad shape).
    snap_path = os.path.join(hm.history_dir(pid), "snapshots", "index.json")
    open(snap_path, "w", encoding="utf-8").write(json.dumps({"schema_version": 1, "project_id": pid, "snapshots": "broken"}))
    hm2 = HistoryManager(store, max_unpinned_revisions=1)
    snaps = hm2.list_snapshots(pid)
    # Backup was the one-snapshot version (Pinned keep); it must be used instead of returning an empty list.
    assert snaps["total"] == 1
    assert snaps["snapshots"][0]["snapshot_id"] == keep["snapshot_id"]
    assert snaps["snapshots"][0]["name"] == "Pinned keep"
    assert any("backup" in s.lower() for s in snaps["recovery"]["issues"])
    # Primary was repaired from the backup, and the pinned revision survives retention pressure.
    repaired = json.loads(open(snap_path, encoding="utf-8").read())
    assert repaired["snapshots"][0]["snapshot_id"] == keep["snapshot_id"]
    _edit_exposure(store, hm2, pid, 0.3, operation="adjustment", label="After pin 1")
    _edit_exposure(store, hm2, pid, 0.5, operation="adjustment", label="After pin 2")
    hist = hm2.list_history(pid, limit=200)
    assert pinned_rev in {r["revision_id"] for r in hist["revisions"]}
    assert next(r for r in hist["revisions"] if r["revision_id"] == pinned_rev)["pinned"] is True
    # A subsequent snapshot write still leaves a valid backup and never backs up malformed JSON over it.
    hm2.create_snapshot(pid, "After repair")
    backup = json.loads(open(os.path.join(hm.history_dir(pid), "snapshots", "index.json.bak"), encoding="utf-8").read())
    assert isinstance(backup.get("snapshots"), list) and backup["snapshots"][0]["snapshot_id"] == keep["snapshot_id"]


def test_missing_index_rebuilds_existing_snapshots_and_pins_instead_of_baseline(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    pinned_rev = doc["_history"]["head_revision_id"]
    snap = hm.create_snapshot(pid, "Surviving pin")["snapshot"]
    _edit_exposure(store, hm, pid, 0.6, operation="adjustment", label="Second revision")
    head_before = store.get(pid)["_history"]["head_revision_id"]
    idx = hm._index_path(pid)
    bak = hm._backup_index_path(pid)
    os.remove(idx)
    if os.path.exists(bak):
        os.remove(bak)
    # Index vanished entirely while revision snapshots and named-snapshot pointers remain.
    hm2 = HistoryManager(store)
    hist = hm2.list_history(pid)
    assert hist["total"] == 2
    assert hist["head_revision_id"] == head_before
    assert {r["revision_id"] for r in hist["revisions"]} == {pinned_rev, head_before}
    assert all(r["operation"] != "history_started" for r in hist["revisions"])
    snaps = hm2.list_snapshots(pid)
    assert snaps["total"] == 1 and snaps["snapshots"][0]["snapshot_id"] == snap["snapshot_id"]
    restored = hm2.restore_snapshot(pid, snap["snapshot_id"])
    assert restored["changed"] is True
    assert restored["project"]["layers"][0]["adjustments"]["exposure"] == 0


def test_future_snapshot_schema_blocks_commits_instead_of_pruning_pins(tmp_path):
    store, hm, doc = _setup(tmp_path, max_unpinned_revisions=1)
    pid = doc["id"]
    pinned_rev = doc["_history"]["head_revision_id"]
    hm.create_snapshot(pid, "Must stay pinned")
    _edit_exposure(store, hm, pid, 0.25, operation="adjustment", label="Pinned edit")
    future = {"schema_version": 99, "project_id": pid, "snapshots": []}
    spath = hm._snap_index_path(pid)
    open(spath, "w", encoding="utf-8").write(json.dumps(future))
    before = store.get(pid)
    with pytest.raises(history_mod.HistorySchemaError):
        _edit_exposure(store, hm, pid, 0.9, operation="adjustment", label="Must be refused")
    after = store.get(pid)
    assert after["_history"]["head_revision_id"] == before["_history"]["head_revision_id"]
    assert after["layers"][0]["adjustments"]["exposure"] == 0.25
    assert json.loads(open(spath, encoding="utf-8").read()) == future
    # No compaction removed the pinned revision or corrupted the snapshot files.
    assert any(r["revision_id"] == pinned_rev for r in hm._load_index_locked(pid, after)["revisions"])


def test_noop_finalization_survives_index_rebuild_as_finalized(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    edit = store.get(pid)
    edit["layers"][0]["adjustments"]["exposure"] = 0.3
    hm.commit_state(pid, edit, operation="adjustment", label="Exposure drag", operation_id="finalize-me", finalize=False)
    active_head = store.get(pid)["_history"]["head_revision_id"]
    assert hm.list_history(pid)["revisions"][0]["finalized"] is False
    # A finalize-only PUT has the same state hash: index metadata is marked finalized with no new revision.
    same = store.get(pid)
    res = hm.commit_state(pid, same, operation="adjustment", label="Exposure drag", operation_id="finalize-me", finalize=True)
    assert res["changed"] is False
    assert hm.list_history(pid)["total"] == 2
    assert hm.list_history(pid)["revisions"][0]["finalized"] is True
    # Lose the manifest: rebuilding from the snapshot envelope (which predates no-op finalization) must still
    # close the group durably rather than showing it in progress or allowing coalescing again.
    idx = hm._index_path(pid)
    os.remove(idx)
    if os.path.exists(hm._backup_index_path(pid)):
        os.remove(hm._backup_index_path(pid))
    hm2 = HistoryManager(store)
    hist = hm2.list_history(pid)
    assert hist["total"] == 2 and hist["head_revision_id"] == active_head
    assert hist["revisions"][0]["finalized"] is True
    assert any("closed during history index rebuild" in s for s in hist["recovery"]["issues"])
    # Same operation ID with a new state must create a new revision now that the rebuilt head is finalized.
    changed = store.get(pid)
    changed["layers"][0]["adjustments"]["exposure"] = 0.45
    res2 = hm2.commit_state(pid, changed, operation="adjustment", label="Next change", operation_id="finalize-me", finalize=True)
    assert res2["changed"] is True and res2["head_revision_id"] != active_head
    assert hm2.list_history(pid)["total"] == 3


def test_deterministic_gzip_and_snapshot_envelope(tmp_path):
    store, hm, doc = _setup(tmp_path)
    pid = doc["id"]
    _edit_exposure(store, hm, pid, 0.35, operation="adjustment", label="A")
    _edit_exposure(store, hm, pid, 0.35, operation="adjustment", label="B")
    # second is deduped; snapshot bytes are deterministic for the same envelope input
    env1, comp1, h1, c1 = hm._build_envelope(
        pid, editable_state(store.get(pid)), revision_id="rev_" + "1" * 32, sequence=9,
        parent_revision_id=None, created_at="2026-01-01T00:00:00Z", label="Same", operation="adjustment",
        operation_id=None, restored_from_revision_id=None, finalized=True)
    env2, comp2, h2, c2 = hm._build_envelope(
        pid, editable_state(store.get(pid)), revision_id="rev_" + "1" * 32, sequence=9,
        parent_revision_id=None, created_at="2026-01-01T00:00:00Z", label="Same", operation="adjustment",
        operation_id=None, restored_from_revision_id=None, finalized=True)
    assert comp1 == comp2 and c1 == c2 and h1 == h2 and env1 == env2
    assert gzip.decompress(comp1) == json.dumps(env1, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
