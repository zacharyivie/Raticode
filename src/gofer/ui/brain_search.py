"""Second Brain Library search: embedding, stored vectors, ranked search and its reply.

Each function takes the BrainLibrary first and reaches its state and other methods
through it at call time, so patches on the library (a stand-in ``_embedding`` or
``_local_model``, say) keep working. The vector cache and the model stay on the library.
"""

from __future__ import annotations

import importlib
import json
import re
import threading
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from gofer.ui.brain_folders import LOWERED
from gofer.ui.brain_library import (
    BEST_PASSAGES,
    RECENCY_WINDOW,
    TITLE_WEIGHT,
    DocumentHeaders,
    appeared_at,
    encode,
    recency_lift,
)

if TYPE_CHECKING:
    from gofer.ui.brain_library import BrainLibrary


def embed_documents(library: BrainLibrary, brain_id: str, cancel: threading.Event) -> None:
    """Embed changed documents in windows of a few hundred words, stored as float32."""
    from gofer.ui.brain_embeddings import signature
    from gofer.ui.brain_graph import pack, windows

    brain = library.brain(brain_id)
    model_signature = signature(brain["settings"])
    with library.model_lock:
        documents = library.entities("documents", brain_id)
        with library.connect() as db:
            existing = {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT doc, version FROM embeddings WHERE brain=?", (brain_id,)
                )
            }
            # Vectors stored as JSON text before windowed float32 storage; rebuilt below.
            db.execute("DELETE FROM vectors WHERE brain=?", (brain_id,))
        valid = set()
        for doc in documents:
            if doc["extraction"] != "ready" or doc.get("excluded") or doc.get("missing"):
                continue
            valid.add(doc["id"])
            vector_version = doc["version"] + ":" + model_signature
            if existing.get(doc["id"]) == vector_version:
                continue
            if cancel.is_set():
                raise InterruptedError("Embedding cancelled")
            parts = windows(doc)
            vectors = (
                library._embed_many([text for _, _, text in parts], brain, cancel) if parts else []
            )
            with library.connect() as db:
                db.execute("DELETE FROM embeddings WHERE brain=? AND doc=?", (brain_id, doc["id"]))
                for (window, blocks, _), vector in zip(parts, vectors, strict=True):
                    data = pack(vector)
                    db.execute(
                        "INSERT INTO embeddings VALUES(?,?,?,?,?,?,?)",
                        (
                            brain_id,
                            doc["id"],
                            window,
                            encode(blocks),
                            vector_version,
                            len(data) // 4,
                            data,
                        ),
                    )
        with library.connect() as db:
            for doc_id in set(existing) - valid:
                db.execute("DELETE FROM embeddings WHERE brain=? AND doc=?", (brain_id, doc_id))


def local_model(library: BrainLibrary) -> Any:
    if library.model is None:
        TextEmbedding = importlib.import_module("fastembed").TextEmbedding
        # gofer/__init__.py turns ONNX Runtime telemetry off before it loads. If another
        # library loaded it first, this still stops the events it would send.
        importlib.import_module("onnxruntime").disable_telemetry_events()
        library.model = TextEmbedding(
            model_name="BAAI/bge-small-en-v1.5",
            cache_dir=str(library.folder / "models"),
            threads=2,
        )
    return library.model


def embed_many(
    library: BrainLibrary, texts: list[str], brain: dict[str, Any], cancel: threading.Event
) -> list[list[float]]:
    current = library.brain(brain["id"])
    if current["settings"].get("embeddings") == "cloud":
        return [library._embedding(text, current, cancel) for text in texts]
    model = library._local_model()
    result: list[list[float]] = []
    for start in range(0, len(texts), 16):
        if cancel.is_set():
            raise InterruptedError("Embedding cancelled")
        result.extend(
            [float(x) for x in vector] for vector in model.embed(texts[start : start + 16])
        )
    return result


def embedding(
    library: BrainLibrary,
    text: str,
    brain: dict[str, Any],
    cancel: threading.Event,
    *,
    query: bool = False,
) -> list[float]:
    # Re-read privacy before each provider call, including a settings change during indexing.
    current = library.brain(brain["id"])
    if current["settings"].get("embeddings") == "cloud":
        from gofer.ui.brain_embeddings import cloud_embedding

        return cloud_embedding(text, current["settings"], library.folder.parent, cancel)
    model = library._local_model()
    method = model.query_embed if query else model.embed
    return list(next(iter(method([text]))).tolist())


def window_vectors(library: BrainLibrary, brain_id: str) -> dict[str, Any]:
    """Stored window vectors for current document versions, as one float32 matrix."""
    import numpy as np

    from gofer.ui.brain_embeddings import signature

    brain = library.brain(brain_id)
    model_signature = signature(brain["settings"])
    with library.connect() as db:
        count, top, low, high = db.execute(
            "SELECT COUNT(*), MAX(rowid), MIN(version), MAX(version) FROM embeddings WHERE brain=?",
            (brain_id,),
        ).fetchone()
    key = (model_signature, brain["index"]["generation"], count, top, low, high)
    cached = library._vector_cache.get(brain_id)
    if cached and cached["key"] == key:
        return dict(cached)
    documents = {
        doc["id"]: doc
        for doc in library.entities("documents", brain_id)
        if doc["extraction"] == "ready" and not doc.get("excluded") and not doc.get("missing")
    }
    rows: list[tuple[str, list[str], bytes]] = []
    dims: Counter[int] = Counter()
    with library.connect() as db:
        for doc_id, blocks, version, dim, data in db.execute(
            "SELECT doc, blocks, version, dim, data FROM embeddings WHERE brain=?"
            " ORDER BY doc, rowid",
            (brain_id,),
        ):
            doc = documents.get(doc_id)
            if doc and version == doc["version"] + ":" + model_signature:
                rows.append((doc_id, json.loads(blocks), bytes(data)))
                dims[int(dim)] += 1
    result: dict[str, Any] = {"key": key, "rowDocs": [], "rowBlocks": [], "docIds": []}
    if rows:
        dim = dims.most_common(1)[0][0]
        rows = [row for row in rows if len(row[2]) == dim * 4]
        matrix = np.frombuffer(b"".join(row[2] for row in rows), dtype=np.float32).reshape(
            len(rows), dim
        )
        row_docs = [row[0] for row in rows]
        doc_ids = list(dict.fromkeys(row_docs))
        positions = {doc_id: index for index, doc_id in enumerate(doc_ids)}
        centroids = np.zeros((len(doc_ids), dim), dtype=np.float32)
        np.add.at(centroids, [positions[doc_id] for doc_id in row_docs], matrix)
        norms = np.linalg.norm(centroids, axis=1, keepdims=True)
        norms[norms == 0] = 1
        result.update(
            matrix=matrix,
            rowDocs=row_docs,
            rowBlocks=[row[1] for row in rows],
            docIds=doc_ids,
            docMatrix=centroids / norms,
        )
    library._vector_cache[brain_id] = result
    return dict(result)


def doc_vectors(library: BrainLibrary, brain_id: str) -> dict[str, Any]:
    """Document vectors for similarity: local meaning when on, otherwise shared words."""
    from gofer.ui.brain_graph import MEANING_THRESHOLD, WORDS_THRESHOLD, word_vectors

    brain = library.brain(brain_id)
    if brain["settings"].get("semantic"):
        vectors = library._vectors(brain_id)
        if vectors["docIds"]:
            return {
                "ids": vectors["docIds"],
                "matrix": vectors["docMatrix"],
                "basis": "meaning",
                "threshold": MEANING_THRESHOLD,
                "key": ("meaning", *vectors["key"]),
            }
    key = ("words", brain["index"]["generation"])
    cached = library._vector_cache.get(brain_id + ":words")
    if cached and cached["key"] == key:
        return dict(cached)
    documents = [
        doc
        for doc in library.entities("documents", brain_id)
        if doc["extraction"] == "ready" and not doc.get("excluded") and not doc.get("missing")
    ]
    ids, matrix = word_vectors(documents, 1024 if len(documents) <= 6000 else 512)
    result = {
        "ids": ids,
        "matrix": matrix,
        "basis": "words",
        "threshold": WORDS_THRESHOLD,
        "key": key,
    }
    library._vector_cache[brain_id + ":words"] = result
    return dict(result)


def read_side_by_side(
    library: BrainLibrary, queries: list[tuple[str, tuple[Any, ...]]]
) -> list[list[Any]]:
    """Each query's rows, the queries run at the same time on connections of their own.

    A search ranks the passages three ways, each a full pass over every passage holding any
    of its words: about 0.4 s each for a chat message on a 116,000-passage library, spent
    inside SQLite, which lets other threads run. Inside ``read_snapshot`` or
    ``write_transaction`` they run in turn on that one connection, so they see its rows.
    """

    def rows(query: tuple[str, tuple[Any, ...]]) -> list[Any]:
        with library.connect() as db:
            return db.execute(*query).fetchall()

    if library.in_shared_connection():
        return [rows(query) for query in queries]
    with ThreadPoolExecutor(len(queries) - 1, "brain-search") as others:
        waiting = [others.submit(rows, query) for query in queries[1:]]
        return [rows(queries[0]), *(read.result() for read in waiting)]


def search(library: BrainLibrary, params: dict[str, Any]) -> dict[str, Any]:
    import numpy as np

    from gofer.ui.brain_queries import checked_query, plain_query, semantic_text

    brains = params.get("brainIds") or [params["brainId"]]
    for brain_id in brains:
        library.brain(brain_id)
    query = str(params.get("query", ""))[:2000]
    # The app's query syntax: plain words rank by BM25 as before, quoted phrases go
    # in as FTS5 phrases, and field clauses, phrases and -exclusions are checked
    # against each hit's document below. plain=True reads every word as a word, for
    # text nobody wrote as a query (a chat message), so syntax never refuses it.
    parsed = plain_query(query) if params.get("plain") else checked_query(query)
    filtered = bool(parsed["clauses"] or parsed["phrases"] or parsed["exclude"])
    if parsed["filters"].get("brains"):
        wanted = set(parsed["filters"]["brains"])
        brains = [
            brain_id
            for brain_id in brains
            if brain_id.casefold() in wanted or library.brain(brain_id)["name"].casefold() in wanted
        ]
    words = [word for term in parsed["terms"] for word in re.findall(r"\w+", term)][:32]
    phrases = [phrase for phrase in parsed["phrases"] if re.search(r"\w", phrase)][:8]
    plain = not (parsed["clauses"] or parsed["exclude"] or parsed["any"])
    meaning = query if plain else semantic_text(query)
    hits: dict[tuple[str, str], dict[str, Any]] = {}
    document_scores: dict[str, float] = {}
    mode = params.get("mode", "exact")
    if brains and not words and not phrases and filtered:
        return library._filter_listing(parsed, brains)
    if brains and (words or phrases) and mode != "semantic":
        clause = " OR ".join('"' + text.replace('"', '""') + '"' for text in words + phrases)
        in_brains = ",".join("?" for _ in brains)
        by_text, by_title, by_document = read_side_by_side(
            library,
            [
                # A passage is a hit only when its own text matches. Every row repeats its
                # document's title, so the title gets a weight of 0 here and is matched
                # once per document below instead.
                (
                    "SELECT doc,block,bm25(passages,0,0,0,0,1) AS score FROM passages"
                    f" WHERE passages MATCH ? AND brain IN ({in_brains})"
                    " ORDER BY score LIMIT 2000",
                    (f"content : ({clause})", *brains),
                ),
                # A title match raises its document once. A document found only by its
                # title is listed once, at its first passage (rows keep passage order).
                # bm25 can't run inside an aggregate, so a materialized step scores the
                # rows.
                (
                    "WITH matched AS MATERIALIZED (SELECT doc,block,rowid AS at,"
                    "bm25(passages,0,0,0,1,0) AS score FROM passages"
                    f" WHERE passages MATCH ? AND brain IN ({in_brains}))"
                    " SELECT doc,block,MIN(at),score FROM matched GROUP BY doc"
                    " ORDER BY score LIMIT 2000",
                    (f"title : ({clause})", *brains),
                ),
                # Documents rank by the sum of their best passages, each scored on its
                # title and text together with the title weighted 5 to 1. A document
                # with several strong passages beats one with a single lucky passage.
                # On 91 requests from Rem's own task history this lifted top-1 from
                # 0.154 to 0.242 and top-5 from 0.484 to 0.549 (scripts/brain-search-
                # test-set.py). Which passages are listed still follows the rules above.
                (
                    "WITH matched AS MATERIALIZED (SELECT doc,"
                    f"bm25(passages,0,0,0,{TITLE_WEIGHT},1.0) AS score FROM passages"
                    f" WHERE passages MATCH ? AND brain IN ({in_brains})),"
                    " ranked AS (SELECT doc,score,ROW_NUMBER() OVER"
                    " (PARTITION BY doc ORDER BY score) AS place FROM matched)"
                    " SELECT doc,SUM(score) AS total FROM ranked WHERE place <= ?"
                    " GROUP BY doc ORDER BY total LIMIT 2000",
                    (f"{{title content}} : ({clause})", *brains, BEST_PASSAGES),
                ),
            ],
        )
        for row in by_text:
            hits[(row[0], row[1])] = {
                "docId": row[0],
                "blockId": row[1],
                "score": -row[2],
                "matchKind": "content",
            }
        titles = {row[0]: (row[1], -row[3]) for row in by_title}
        document_scores = {row[0]: -row[1] for row in by_document}
        for item in hits.values():
            item["score"] += titles.get(item["docId"], ("", 0.0))[1]
        matched = {item["docId"] for item in hits.values()}
        for doc_id, (block_id, score) in titles.items():
            if doc_id not in matched:
                hits[(doc_id, block_id)] = {
                    "docId": doc_id,
                    "blockId": block_id,
                    "score": score,
                    "matchKind": "title",
                }
    meaning_order: list[str] = []
    meaning_words = re.findall(r"\w+", meaning)
    if meaning_words and mode != "exact":
        enabled = [
            brain_id for brain_id in brains if library.brain(brain_id)["settings"].get("semantic")
        ]
        lowered = {word.casefold() for word in meaning_words}
        for brain_id in enabled:
            brain = library.brain(brain_id)
            vectors = library._vectors(brain_id)
            if not vectors["rowDocs"]:
                continue
            with library.model_lock:
                query_vector = np.asarray(
                    library._embedding(meaning, brain, threading.Event(), query=True),
                    dtype=np.float32,
                )
            matrix = vectors["matrix"]
            if query_vector.shape[0] != matrix.shape[1]:
                continue
            norm = float(np.linalg.norm(query_vector)) or 1.0
            scores = matrix @ (query_vector / norm)
            top = np.argsort(-scores)[:200]
            # Decode only the documents behind the windows that can match.
            documents = library.documents(
                (vectors["rowDocs"][int(row)] for row in top if float(scores[int(row)]) >= 0.45),
                [brain_id],
            )
            for row in top:
                score = float(scores[int(row)])
                if score < 0.45:
                    break
                doc_id = vectors["rowDocs"][int(row)]
                blocks = {
                    block["id"]: block["text"]
                    for block in documents.get(doc_id, {}).get("blocks", [])
                }
                candidates = [b for b in vectors["rowBlocks"][int(row)] if b in blocks]
                if not candidates:
                    continue
                # Show the window's passage that shares most words with the question.
                block_id = max(
                    candidates,
                    key=lambda b: (
                        len(lowered & set(re.findall(r"\w+", blocks[b].casefold()))),
                        len(blocks[b]),
                    ),
                )
                meaning_order.append(doc_id)
                if (doc_id, block_id) not in hits:
                    hits[(doc_id, block_id)] = {
                        "docId": doc_id,
                        "blockId": block_id,
                        "blockIds": candidates,
                        "score": score,
                        "matchKind": "meaning",
                    }
    if filtered and hits:
        allowed = library._query_matches(parsed, {item["docId"] for item in hits.values()}, brains)
        hits = {key: item for key, item in hits.items() if item["docId"] in allowed}
        meaning_order = [doc_id for doc_id in meaning_order if doc_id in allowed]
    # Each document's passages stay together, best first, at its document's place.
    # The document ID breaks ties, so two documents with equal scores (duplicate
    # files, say) never interleave their passages.
    exact = sorted(
        (item for item in hits.values() if item["matchKind"] in {"content", "title"}),
        key=lambda item: (
            -document_scores.get(item["docId"], 0.0),
            item["docId"],
            -item["score"],
        ),
    )
    from gofer.ui.brain_series import names_date

    # A query about a date (a date in the words, or a date clause such as modified:)
    # keeps the plain score order: no recency lift, and no grouping of dated report
    # series.
    dated = bool(params.get("dated") or parsed["date"] or names_date(query))
    if exact and not dated:
        exact = library._lift_recent(exact, document_scores, brains)
    related = sorted(
        (item for item in hits.values() if item["matchKind"] == "meaning"),
        key=lambda item: -item["score"],
    )
    ordered = exact + related
    if mode == "hybrid":
        # Reciprocal rank fusion of documents (k = 60), so BM25 and cosine scales are
        # never compared directly. The word ranking is the document order above, and a
        # document's passages stay together in rank order.
        fused: dict[str, float] = {}
        sources: dict[str, set[str]] = {}
        # A passage found both ways is listed once, but its document counts in both
        # rankings, so meaning order comes from every semantic match.
        # The word ranking names how each document matched: by its passages
        # ("content"), or only by its title ("title").
        rankings = (
            [(item["docId"], item["matchKind"]) for item in exact],
            [(doc_id, "meaning") for doc_id in meaning_order],
        )
        for ranking in rankings:
            kinds = dict(ranking)
            for rank, doc_id in enumerate(kinds, start=1):
                fused[doc_id] = fused.get(doc_id, 0.0) + 1 / (60 + rank)
                sources.setdefault(doc_id, set()).add(kinds[doc_id])
        position = {id(item): index for index, item in enumerate(ordered)}
        ordered.sort(key=lambda item: (-fused[item["docId"]], position[id(item)]))
        for item in ordered:
            item["score"] = fused[item["docId"]]
            item["fusedFrom"] = sorted(sources[item["docId"]])
    return library._search_reply(ordered, brains, group=not dated)


def lift_recent(
    library: BrainLibrary,
    exact: list[dict[str, Any]],
    scores: Mapping[str, float],
    brains: Sequence[str],
) -> list[dict[str, Any]]:
    """Exact hits with their first documents ranked again for recency (recency_lift).

    Each document's passages stay together in their order.
    """
    doc_ids = list(dict.fromkeys(item["docId"] for item in exact))
    window = doc_ids[:RECENCY_WINDOW]
    if len(window) < 2:
        return exact
    with library.connect() as db:
        rows = db.execute(
            "SELECT id, json_extract(body, '$.dates.added'),"
            " json_extract(body, '$.dates.modified') FROM entities"
            " WHERE kind='documents' AND brain IN ("
            + ",".join("?" for _ in brains)
            + ") AND id IN ("
            + ",".join("?" for _ in window)
            + ")",
            (*brains, *window),
        ).fetchall()
    appeared = {row[0]: appeared_at({"added": row[1], "modified": row[2]}) for row in rows}
    place = {doc_id: index for index, doc_id in enumerate(recency_lift(doc_ids, scores, appeared))}
    position = {id(item): index for index, item in enumerate(exact)}
    return sorted(exact, key=lambda item: (place[item["docId"]], position[id(item)]))


def query_library(library: BrainLibrary, parsed: dict[str, Any]) -> dict[str, Any]:
    """The collections, citations, reports and brains a parsed query's clauses read."""
    from gofer.ui.brain_queries import needs_library

    records: dict[str, Any] = {kind: library.entities(kind) for kind in needs_library(parsed)}
    if parsed["filters"].get("brains"):
        records["brains"] = library.brains()
    return records


def passing_documents(
    library: BrainLibrary, parsed: dict[str, Any], doc_ids: Iterable[str], brains: Sequence[str]
) -> set[str]:
    """Which of these documents pass the query's fields, phrases and exclusions."""
    from gofer.ui.brain_queries import query_matches

    records = library._query_library(parsed)
    return {
        doc_id
        for doc_id, doc in library.documents(doc_ids, brains).items()
        if query_matches(doc, parsed, {}, records, words=False)
    }


def filter_listing(
    library: BrainLibrary, parsed: dict[str, Any], brains: list[str]
) -> dict[str, Any]:
    """A query with only fields and exclusions lists matching documents, newest first."""
    from gofer.ui.brain_queries import query_matches

    records = library._query_library(parsed)
    documents = [
        doc
        for brain_id in brains
        for doc in library.entities("documents", brain_id)
        if query_matches(doc, parsed, {}, records, words=False)
    ]
    documents.sort(key=lambda doc: (doc.get("dates") or {}).get("modified") or "", reverse=True)
    ordered = [
        {
            "docId": doc["id"],
            "blockId": doc["blocks"][0]["id"] if doc.get("blocks") else "",
            "score": 0.0,
            "matchKind": "filter",
        }
        for doc in documents
    ][:2000]
    return library._search_reply(ordered, brains)


def search_reply(
    library: BrainLibrary, ordered: list[dict[str, Any]], brains: list[str], *, group: bool = False
) -> dict[str, Any]:
    """Ranked hits with replaced reports and unused archive files moved after the rest.

    With ``group``, matching editions of a dated report series list together, newest
    first, at the best edition's place. Every hit in a series carries ``series``.
    """
    from gofer.ui.brain_families import ARCHIVE_SOURCE, demote_replaced, replacement_status
    from gofer.ui.brain_series import group_series, series_field

    series = library.series_index(brains)
    if group:
        ordered = group_series(ordered, series)
    # Only documents marked replaced or with a check-by date change the order or
    # carry status here, so read just their headers instead of every document.
    flagged = library.document_headers(brains, flagged=True)
    replaced = {
        doc_id for doc_id, doc in flagged.items() if (doc.get("replacedBy") or {}).get("docId")
    }
    # Unused conversation archive files rank last; headers are enough to find them.
    archived = library.unused_archive(brains)
    lowered = library.lowered_documents(brains, (item["docId"] for item in ordered))
    ordered = demote_replaced(ordered, replaced, archived, lowered)
    lookup = DocumentHeaders(library, brains, flagged)
    for item in ordered:
        doc = flagged.get(item["docId"])
        if doc:
            item.update(replacement_status(doc, lookup))
        if item["docId"] in lowered and item.get("status", "current") == "current":
            item.update(status=LOWERED, folder=lowered[item["docId"]])
        if item["docId"] in archived:
            item["source"] = ARCHIVE_SOURCE
        if item["docId"] in series:
            item["series"] = series_field(series[item["docId"]])
    return {
        "hits": ordered,
        "generation": {
            brain_id: library.brain(brain_id)["index"]["generation"] for brain_id in brains
        },
    }
