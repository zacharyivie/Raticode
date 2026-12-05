"""BrainLibrary's search and embedding methods live in brain_search.py.

Each name on the class stays as a short delegate, and the moved code reaches the
library's own methods at call time, so stand-ins set on the instance still apply.
"""

from __future__ import annotations

import ast
import threading
from pathlib import Path

from gofer.ui import brain_library, brain_search
from tests.helpers.brain_library import library as library  # noqa: F401 - fixture
from tests.helpers.brain_library import wait_idle

DELEGATES = {
    "embed": "embed_documents",
    "_local_model": "local_model",
    "_embed_many": "embed_many",
    "_embedding": "embedding",
    "_vectors": "window_vectors",
    "_doc_vectors": "doc_vectors",
    "search": "search",
    "_lift_recent": "lift_recent",
    "_query_library": "query_library",
    "_query_matches": "passing_documents",
    "_filter_listing": "filter_listing",
    "_search_reply": "search_reply",
}


def test_each_search_method_is_a_short_delegate_to_brain_search():
    # Read the source: conftest replaces _local_model on the class with a guard.
    tree = ast.parse(Path(brain_library.__file__).read_text(encoding="utf-8"))
    library_class = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "BrainLibrary"
    )
    methods = {node.name: node for node in library_class.body if isinstance(node, ast.FunctionDef)}
    for method, function in DELEGATES.items():
        node = methods[method]
        assert node.end_lineno is not None and node.end_lineno - node.lineno + 1 <= 6, method
        imports = [item for item in ast.walk(node) if isinstance(item, ast.ImportFrom)]
        assert [(item.module, [a.name for a in item.names]) for item in imports] == [
            ("gofer.ui.brain_search", [function])
        ], method
        assert callable(getattr(brain_search, function)), function


def test_moved_code_calls_library_methods_never_its_siblings():
    tree = ast.parse(Path(brain_search.__file__).read_text(encoding="utf-8"))
    siblings = set(DELEGATES.values())
    calls = [
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert not siblings & set(calls)


def test_module_search_reaches_stand_ins_set_on_the_instance(library, tmp_path, monkeypatch):
    root = tmp_path / "notes"
    root.mkdir()
    (root / "compost.md").write_text("# Compost\n\nTurn the pile weekly.\n", encoding="utf-8")
    brain = library.open({"root": str(root)})
    wait_idle(library)
    current = library.brain(brain["id"])
    current["settings"]["semantic"] = True
    library.put_brain(current)
    asked: list[str] = []

    def embedding(text, *args, **kwargs):
        asked.append(text)
        return [1.0, 0.0]

    monkeypatch.setattr(library, "_embed_many", lambda texts, *a: [[1.0, 0.0] for _ in texts])
    monkeypatch.setattr(library, "_embedding", embedding)
    brain_search.embed_documents(library, brain["id"], threading.Event())
    reply = brain_search.search(
        library, {"brainId": brain["id"], "query": "garden heap", "mode": "semantic"}
    )
    assert asked == ["garden heap"]
    assert [hit["matchKind"] for hit in reply["hits"]] == ["meaning"]
