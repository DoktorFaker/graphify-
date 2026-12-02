"""A file whose extraction fails keeps its last good graph on rebuild.

extract() blanks a failed file's payload (it lands in ``failed_sources``).
_reconcile_existing_graph used to treat that file as rebuilt anyway and evict
its previous AST nodes. _check_shrink only catches lost nodes from failed
files when the graph shrinks overall, so if another file grew by at least as
many nodes the write went through and the failed file vanished from the graph
with no warning. The reconcile now keeps a failed file's AST layer until a
later run extracts it successfully.
"""
from __future__ import annotations

import json
from pathlib import Path

import graphify.extract as extract_mod
from graphify.watch import _rebuild_code


def _labels(root: Path) -> set[str]:
    graph = json.loads((root / "graphify-out" / "graph.json").read_text(encoding="utf-8"))
    return {node["label"] for node in graph["nodes"]}


def _fail_b(monkeypatch) -> None:
    real = extract_mod._safe_extract_with_xaml_root

    def failing(extractor, path, root):
        if Path(path).name == "b.py":
            return {"nodes": [], "edges": [], "error": "simulated parse failure"}
        return real(extractor, path, root)

    monkeypatch.setattr(extract_mod, "_safe_extract_with_xaml_root", failing)


def _project(tmp_path: Path) -> Path:
    (tmp_path / "a.py").write_text("def a1(): pass\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def b1(): pass\ndef b2(): pass\n", encoding="utf-8")
    assert _rebuild_code(tmp_path, force=True, acquire_lock=False)
    assert {"b1()", "b2()"} <= _labels(tmp_path)
    return tmp_path


def test_failed_file_keeps_nodes_when_other_files_grow(tmp_path, monkeypatch):
    root = _project(tmp_path)
    # a.py grows by more nodes than b.py holds, so a net-count check alone
    # would wave the loss of b.py through.
    (root / "a.py").write_text(
        "def a1(): pass\ndef a2(): pass\ndef a3(): pass\ndef a4(): pass\n",
        encoding="utf-8",
    )
    (root / "b.py").write_text("def b1(): pass\ndef b2(): pass\n# edited\n", encoding="utf-8")
    _fail_b(monkeypatch)

    assert _rebuild_code(
        root, changed_paths=[root / "a.py", root / "b.py"], acquire_lock=False
    )

    labels = _labels(root)
    assert {"a2()", "a3()", "a4()"} <= labels  # the successful file updated
    assert {"b.py", "b1()", "b2()"} <= labels  # the failed file kept its last good graph


def test_failed_file_is_replaced_once_it_extracts_again(tmp_path, monkeypatch):
    root = _project(tmp_path)
    (root / "b.py").write_text("def b1(): pass\ndef b2(): pass\n# edited\n", encoding="utf-8")
    _fail_b(monkeypatch)
    assert _rebuild_code(root, changed_paths=[root / "b.py"], acquire_lock=False)
    assert {"b1()", "b2()"} <= _labels(root)

    # The fix must not pin stale nodes: once b.py parses again, its new
    # symbol set replaces the preserved one, including a removed function.
    monkeypatch.undo()
    (root / "b.py").write_text("def b1(): pass\ndef b3(): pass\n", encoding="utf-8")
    assert _rebuild_code(root, changed_paths=[root / "b.py"], acquire_lock=False)

    labels = _labels(root)
    assert {"b1()", "b3()"} <= labels
    assert "b2()" not in labels
