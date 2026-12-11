from __future__ import annotations

import atexit
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock, RLock
from typing import Callable, Optional

import faiss
import numpy as np

from smos.memory.bm25_index import BM25Index
from smos.memory.embeddings import embed, embed_batch
from smos.memory.entity_extractor import extract_entities
from smos.memory.graph_store import GraphStore
from smos.memory.schemas import MemoryObject
from smos.memory.tagfilter import Eligible, TagFilter
from smos.storage.migrations import STORE_MIGRATIONS, run_migrations

_DEFAULT_DB_PATH = Path.home() / ".smos" / "data"
_EMBEDDING_DIM = 384  # all-MiniLM-L6-v2 output dimension
_REBUILD_BATCH = 256  # rows per embed batch during crash-recovery rebuild


class VectorStore:
    """Thread-safe persistent vector store (FAISS cosine similarity + SQLite metadata)."""

    def __init__(
        self,
        persist_path: Optional[Path] = None,
        lifecycle_callback: Optional[Callable[[int], None]] = None,
        save_interval: int = 50,
    ) -> None:
        self._path = persist_path or _DEFAULT_DB_PATH
        self._path.mkdir(parents=True, exist_ok=True)
        self._index_file = self._path / "faiss.index"
        self._db_file = self._path / "metadata.db"
        self._lock = RLock()  # guards self._db and the FAISS index; GraphStore uses it too (same connection)
        self._new_ids_lock = Lock()
        self._lifecycle_callback = lifecycle_callback
        self._closed = False
        self._insert_count = 0
        self._save_interval = save_interval
        self._new_ids: list[str] = []
        self._stats_lock = Lock()
        self._stats_conn: Optional[sqlite3.Connection] = None
        self._doc_locks: dict[str, list] = {}  # doc_id -> [lock, holders+waiters]
        self._doc_locks_guard = Lock()
        self._tag_generation = 0  # bumped by every insert/delete; keys the resolved-scope cache
        self._eligible_cache: dict[TagFilter, tuple[int, Eligible]] = {}

        self._index: faiss.IndexIDMap = self._load_or_create_index()
        self._db: sqlite3.Connection = self._init_db()
        self._rebuild_index_if_stale()
        self.bm25 = BM25Index()
        self._seed_bm25()
        self.graph = GraphStore(self._db, lock=self._lock)
        atexit.register(self._atexit_save)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_or_create_index(self) -> faiss.IndexIDMap:
        flat = faiss.IndexFlatIP(_EMBEDDING_DIM)
        id_map = faiss.IndexIDMap(flat)
        if self._index_file.exists():
            try:
                id_map = faiss.read_index(str(self._index_file))
            except Exception:
                pass  # corrupted index — _rebuild_index_if_stale will recover
        return id_map

    def _init_db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_file), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        run_migrations(conn, STORE_MIGRATIONS, self._db_file)
        conn.commit()
        return conn

    def _rebuild_index_if_stale(self) -> None:
        """Re-embed all SQLite rows into a fresh FAISS index when counts diverge."""
        db_count = self._db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        if self._index.ntotal == db_count:
            return
        flat = faiss.IndexFlatIP(_EMBEDDING_DIM)
        self._index = faiss.IndexIDMap(flat)
        rows = self._db.execute(
            "SELECT row_id, content FROM memories ORDER BY row_id"
        ).fetchall()
        if not rows:
            return
        row_ids = np.array([r[0] for r in rows], dtype=np.int64)
        contents = [r[1] for r in rows]
        all_vecs: list[list[float]] = []
        for i in range(0, len(contents), _REBUILD_BATCH):
            all_vecs.extend(embed_batch(contents[i : i + _REBUILD_BATCH]))
        arr = np.array(all_vecs, dtype=np.float32)
        faiss.normalize_L2(arr)
        self._index.add_with_ids(arr, row_ids)
        self._save_index()

    def _seed_bm25(self) -> None:
        """Build BM25 index from all memories in SQLite."""
        rows = self._db.execute(
            "SELECT uuid, content FROM memories ORDER BY row_id"
        ).fetchall()
        self.bm25.build([(r[0], r[1]) for r in rows])

    def _update_graph(self, memory_id: str, content: str) -> None:
        """Extract entities from content and wire them into the graph.

        Best-effort, additive only. Does not seed from pre-existing memories
        on startup — only new store()/store_batch() calls populate the graph
        (see docs/HANDOFF.md for the backfill caveat).
        """
        self.graph.add_node(memory_id, "memory", memory_id[:8])
        for entity in extract_entities(content):
            entity_id = f"entity:{entity.name}"
            self.graph.add_node(entity_id, "entity", entity.name, metadata={"kind": entity.kind})
            self.graph.add_edge(memory_id, entity_id, "references")

    def _insert_memory_row(self, memory: MemoryObject) -> int:
        """Insert one `memories` row and its `memory_tags` rows; the caller holds `_lock` and commits.
        The only place a memory row is created, so the tag index cannot miss one."""
        cursor = self._db.execute(
            "INSERT INTO memories (uuid, type, content, timestamp, tags, tier, source_ids, confidence, "
            "doc_id, ordinal, char_start, char_end) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                memory.id,
                memory.type,
                memory.content,
                memory.timestamp.isoformat(),
                ",".join(memory.tags),
                memory.tier,
                ",".join(memory.source_ids),
                memory.confidence,
                memory.doc_id,
                memory.ordinal,
                memory.char_start,
                memory.char_end,
            ),
        )
        row_id = int(cursor.lastrowid)
        self._tag_generation += 1
        tags = {t for t in memory.tags if t.strip()}
        if tags:
            self._db.executemany(
                "INSERT OR IGNORE INTO memory_tags (row_id, tag) VALUES (?,?)", [(row_id, t) for t in tags]
            )
        return row_id

    def _save_index(self) -> None:
        faiss.write_index(self._index, str(self._index_file))

    def _atexit_save(self) -> None:
        if self._closed:  # a closed store must never write over whatever now lives at its path
            return
        try:
            with self._lock:
                self._save_index()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def store(self, memory: MemoryObject) -> str:
        with self._lock:
            vector = np.array([embed(memory.content)], dtype=np.float32)
            faiss.normalize_L2(vector)

            row_id = self._insert_memory_row(memory)
            self._db.commit()

            self._index.add_with_ids(vector, np.array([row_id], dtype=np.int64))
            self.bm25.update(memory.id, memory.content)
            self._update_graph(memory.id, memory.content)
            self._insert_count += 1
            count = self._insert_count
            if count % self._save_interval == 0:
                self._save_index()

        with self._new_ids_lock:
            self._new_ids.append(memory.id)

        if self._lifecycle_callback and count % 50 == 0:
            self._lifecycle_callback(count)

        return memory.id

    def _drain_new_ids(self) -> list[str]:
        with self._new_ids_lock:
            ids = self._new_ids[:]
            self._new_ids.clear()
        return ids

    def query(self, query_text: str, k: int = 5) -> list[dict]:
        return self._query_internal(query_text, k)

    def query_domain(
        self,
        query_text: str,
        k: int = 20,
        domain_tags: Optional[list[str]] = None,
        eligible: Optional[Eligible] = None,
    ) -> list[dict]:
        """Nearest `k` memories. A tag scope (`eligible`, or `domain_tags` = any-of) restricts the search
        itself, so the top-k comes from in-scope memories only."""
        if eligible is None and domain_tags:
            eligible = self.resolve_tag_filter(TagFilter.make(any=domain_tags))
        return self._query_internal(query_text, k, eligible=eligible)

    def _search(self, vector: np.ndarray, n: int, row_ids: Optional[np.ndarray]) -> list[tuple[float, int]]:
        """(score, row_id) pairs, best first, ties by row_id; the caller holds `_lock`."""
        if row_ids is not None:
            if len(row_ids) == 0:
                return []
            params = faiss.SearchParameters()
            params.sel = faiss.IDSelectorBatch(row_ids)
            scores, ids = self._index.search(vector, min(n, len(row_ids)), params=params)
        else:
            scores, ids = self._index.search(vector, n)
        hits = [(float(score), int(row_id)) for score, row_id in zip(scores[0], ids[0]) if row_id != -1]
        hits.sort(key=lambda h: (-h[0], h[1]))
        return hits

    def cosine_scores(self, query_text: str, uuids: list[str]) -> dict[str, float]:
        """Exact cosine similarity of the query to the stored vectors of `uuids` (keyword-only hits have none)."""
        wanted = list(dict.fromkeys(uuids))
        if not wanted:
            return {}
        vector = np.array([embed(query_text)], dtype=np.float32)
        faiss.normalize_L2(vector)
        with self._lock:
            by_row: dict[int, str] = {}
            for start in range(0, len(wanted), self._SQL_VARIABLE_CHUNK):
                chunk = wanted[start:start + self._SQL_VARIABLE_CHUNK]
                marks = ",".join("?" for _ in chunk)
                for row_id, uuid_ in self._db.execute(
                    f"SELECT row_id, uuid FROM memories WHERE uuid IN ({marks})", chunk
                ).fetchall():
                    by_row[int(row_id)] = uuid_
            hits = self._search(vector, len(by_row), np.array(list(by_row), dtype=np.int64)) if by_row else []
        return {by_row[row_id]: score for score, row_id in hits}

    def _query_internal(
        self,
        query_text: str,
        k: int,
        eligible: Optional[Eligible] = None,
    ) -> list[dict]:
        with self._lock:
            total = self._index.ntotal
            if total == 0:
                return []

            vector = np.array([embed(query_text)], dtype=np.float32)
            faiss.normalize_L2(vector)

            hits = self._search(vector, min(k, total), eligible.row_ids if eligible is not None else None)
            rows = self._rows_by_row_id([row_id for _score, row_id in hits])

            results: list[dict] = []
            for score, row_id in hits:
                row = rows.get(row_id)
                if row is None:
                    continue
                (_row_id, uuid_, type_, content, timestamp, tags, tier, source_ids, confidence,
                 doc_id, ordinal, char_start, char_end) = row

                results.append({
                    "id": uuid_,
                    "content": content,
                    "metadata": {
                        "type": type_,
                        "timestamp": timestamp,
                        "tags": tags,
                        "tier": tier,
                        "source_ids": [s for s in source_ids.split(",") if s] if source_ids else [],
                        "confidence": confidence,
                        "doc_id": doc_id,
                        "ordinal": ordinal,
                        "char_start": char_start,
                        "char_end": char_end,
                    },
                    "distance": float(1.0 - score),
                    "score": float(score),
                })
        return results

    _SQL_VARIABLE_CHUNK = 500  # well under SQLite's default limit of 999 host parameters

    def _rows_by_row_id(self, row_ids: list[int]) -> dict[int, tuple]:
        """One SELECT per chunk instead of one per hit; the caller holds `_lock`."""
        rows: dict[int, tuple] = {}
        for start in range(0, len(row_ids), self._SQL_VARIABLE_CHUNK):
            chunk = row_ids[start:start + self._SQL_VARIABLE_CHUNK]
            placeholders = ",".join("?" for _ in chunk)
            for row in self._db.execute(
                "SELECT row_id, uuid, type, content, timestamp, tags, tier, source_ids, confidence, "
                "doc_id, ordinal, char_start, char_end "
                f"FROM memories WHERE row_id IN ({placeholders})",
                chunk,
            ).fetchall():
                rows[int(row[0])] = row
        return rows

    def delete(self, uuid: str) -> bool:
        with self._lock:
            row = self._db.execute(
                "SELECT row_id FROM memories WHERE uuid = ?", (uuid,)
            ).fetchone()
            if row is None:
                return False
            row_id = int(row[0])
            self._tag_generation += 1
            self._index.remove_ids(np.array([row_id], dtype=np.int64))
            self._db.execute("DELETE FROM memories WHERE uuid = ?", (uuid,))
            self._db.execute("DELETE FROM summaries WHERE node_id = ?", (uuid,))
            self._db.commit()
            self.bm25.remove(uuid)
            self.graph.remove_node(uuid)
            self._save_index()
        return True

    def delete_batch(self, uuids: list[str]) -> int:
        if not uuids:
            return 0
        with self._lock:
            self._tag_generation += 1
            row_ids: list[int] = []
            for uuid in uuids:
                row = self._db.execute(
                    "SELECT row_id FROM memories WHERE uuid = ?", (uuid,)
                ).fetchone()
                if row is None:
                    continue
                row_ids.append(int(row[0]))
                self._db.execute("DELETE FROM memories WHERE uuid = ?", (uuid,))
                self._db.execute("DELETE FROM summaries WHERE node_id = ?", (uuid,))
            self.bm25.remove_batch(uuids)
            for uuid_to_unlink in uuids:
                self.graph.remove_node(uuid_to_unlink)
            if row_ids:
                self._index.remove_ids(np.array(row_ids, dtype=np.int64))
                self._db.commit()
                self._save_index()
        return len(row_ids)

    # ------------------------------------------------------------------
    # Tag scope (memory_tags)
    # ------------------------------------------------------------------

    _ELIGIBLE_CACHE_SIZE = 8

    def resolve_tag_filter(self, f: TagFilter) -> Optional[Eligible]:
        """Memories that pass the filter, resolved by index before any ranking. None = no filter.
        A broad scope costs ~100 ms to resolve at 100k segments and a pipeline repeats the same scope per query,
        so the result is cached until any memory is inserted or deleted (the entry is read-only, share it)."""
        if f.is_empty:
            return None
        with self._lock:
            cached = self._eligible_cache.get(f)
            if cached is not None and cached[0] == self._tag_generation:
                return cached[1]
        params: list[str] = []
        terms: list[str] = []
        if f.any:
            terms.append("SELECT row_id FROM memory_tags WHERE tag IN (%s)" % ",".join("?" for _ in f.any))
            params.extend(f.any)
        for tag in f.all:
            terms.append("SELECT row_id FROM memory_tags WHERE tag = ?")
            params.append(tag)
        if not terms:
            terms.append("SELECT row_id FROM memories")
        compound = " INTERSECT ".join(terms)
        if f.none:
            compound += " EXCEPT SELECT row_id FROM memory_tags WHERE tag IN (%s)" % ",".join("?" for _ in f.none)
            params.extend(f.none)
        with self._lock:
            rows = self._db.execute(
                f"SELECT row_id, uuid FROM memories WHERE row_id IN ({compound}) ORDER BY row_id", params
            ).fetchall()
            eligible = Eligible(
                row_ids=np.array([r[0] for r in rows], dtype=np.int64),
                uuids=frozenset(r[1] for r in rows),
            )
            if len(self._eligible_cache) >= self._ELIGIBLE_CACHE_SIZE:
                self._eligible_cache.pop(next(iter(self._eligible_cache)))
            self._eligible_cache[f] = (self._tag_generation, eligible)
        return eligible

    def unknown_tags(self, tags: list[str]) -> list[str]:
        """Names with no item at all (typo, or not ingested), in input order, without duplicates."""
        unknown: list[str] = []
        with self._lock:
            for tag in dict.fromkeys(t for t in tags if t and t.strip()):
                if self._db.execute("SELECT 1 FROM memory_tags WHERE tag = ? LIMIT 1", (tag,)).fetchone() is None:
                    unknown.append(tag)
        return unknown

    def tag_counts(self, prefix: str = "", limit: int = 1000, offset: int = 0) -> tuple[int, list[dict]]:
        """(distinct tag count, [{tag, count}] sorted by tag) for tags starting with `prefix`."""
        where, params = "", []
        if prefix:
            where, params = "WHERE tag >= ? AND tag < ?", [prefix, prefix + chr(0x10FFFF)]
        with self._lock:
            total = self._db.execute(
                f"SELECT COUNT(DISTINCT tag) FROM memory_tags {where}", params
            ).fetchone()[0]
            rows = self._db.execute(
                f"SELECT tag, COUNT(*) FROM memory_tags {where} GROUP BY tag ORDER BY tag LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return int(total), [{"tag": t, "count": int(c)} for t, c in rows]

    def list_documents(
        self, system: str = "", tags: tuple[str, ...] = (), limit: int = 100, offset: int = 0
    ) -> tuple[int, list[dict]]:
        """(total matching, one page) of ingested documents sorted by id. Placeholder nodes (link targets
        not ingested yet) are not documents. `tags` must all be present on the document: its
        domain_tags plus `doctype:<type>`, the same set its segments carry."""
        with self._lock:
            rows = self._db.execute(
                "SELECT n.id, n.metadata, c.total_leaves, c.updated_at, c.content_hash "
                "FROM graph_nodes n LEFT JOIN ingest_checkpoints c ON c.doc_id = n.id "
                "WHERE n.type = 'document' ORDER BY n.id"
            ).fetchall()
        matched: list[dict] = []
        for doc_id, raw_meta, leaves, updated_at, content_hash in rows:
            meta = json.loads(raw_meta) if raw_meta else {}
            if meta.get("placeholder"):
                continue
            if system and meta.get("system") != system:
                continue
            doc_type = meta.get("doc_type")
            doc_tags = list(meta.get("domain_tags") or []) + ([f"doctype:{doc_type}"] if doc_type else [])
            if any(t not in doc_tags for t in tags):
                continue
            matched.append({
                "id": doc_id,
                "external_handle": {
                    "system": meta.get("system"), "native_id": meta.get("native_id"),
                    "version": meta.get("version"), "deep_link": meta.get("deep_link"),
                },
                "doc_type": doc_type,
                "tags": doc_tags,
                "segment_count": leaves,
                "updated_at": updated_at,
                "document_hash": content_hash,
            })
        return len(matched), matched[offset:offset + limit]

    def list_missing_documents(
        self, tags: tuple[str, ...] = (), edge_type: str = "", limit: int = 100, offset: int = 0
    ) -> tuple[int, list[dict]]:
        """(total, one page) of documents that were linked to but never ingested: placeholder `document` nodes with
        at least one incoming edge, most cited first. A citation counts only when its citing document is ingested, carries
        every tag in `tags` (its domain_tags plus `doctype:<type>`, as in `list_documents`) and, when `edge_type` is set,
        the edge has that type; a row with no counted citation is dropped."""
        with self._lock:
            rows = self._db.execute("SELECT id, name, metadata FROM graph_nodes WHERE type = 'document'").fetchall()
        nodes = {doc_id: (name, json.loads(raw) if raw else {}) for doc_id, name, raw in rows}
        missing: list[dict] = []
        for doc_id, (name, meta) in nodes.items():
            if not meta.get("placeholder"):
                continue
            cited_by = []
            for edge in self.graph.get_edges(doc_id, "in", [edge_type] if edge_type else None):
                citing = nodes.get(edge["source_id"])
                if citing is None or citing[1].get("placeholder"):
                    continue
                citing_type = citing[1].get("doc_type")
                citing_tags = list(citing[1].get("domain_tags") or []) + ([f"doctype:{citing_type}"] if citing_type else [])
                if any(t not in citing_tags for t in tags):
                    continue
                cited_by.append({
                    "doc_id": edge["source_id"], "doc_name": citing[0], "edge_type": edge["edge_type"],
                    "clause": (edge["metadata"] or {}).get("clause"),
                })
            if cited_by:
                missing.append({
                    "external_handle": {"system": meta.get("system"), "native_id": meta.get("native_id") or name},
                    "name": name, "cite_count": len(cited_by), "cited_by": cited_by,
                })
        missing.sort(key=lambda row: (-row["cite_count"], str(row["external_handle"]["native_id"]),
                                      str(row["external_handle"]["system"])))
        return len(missing), missing[offset:offset + limit]

    def get_document_hashes(self, doc_ids: list[str]) -> dict[str, str]:
        """Ingest content hash per document id (the version marker offsets are valid for)."""
        wanted = list(dict.fromkeys(doc_ids))
        hashes: dict[str, str] = {}
        with self._lock:
            for start in range(0, len(wanted), self._SQL_VARIABLE_CHUNK):
                chunk = wanted[start:start + self._SQL_VARIABLE_CHUNK]
                marks = ",".join("?" for _ in chunk)
                for doc_id, content_hash in self._db.execute(
                    f"SELECT doc_id, content_hash FROM ingest_checkpoints WHERE doc_id IN ({marks})", chunk
                ).fetchall():
                    hashes[doc_id] = content_hash
        return hashes

    # ------------------------------------------------------------------
    # Stored parser blocks (document_blocks)
    # ------------------------------------------------------------------

    def save_blocks(self, doc_id: str, blocks: list[dict]) -> None:
        """Replace the stored blocks of `doc_id`; ordinal = list index. Each dict has `char_start`, `char_end`,
        `block_type` and optionally `clause`, `heading_path`, `role`, `quality`, `derived`, `details`."""
        rows = [
            (
                doc_id, i, b["char_start"], b["char_end"], b["block_type"], b.get("clause"),
                json.dumps(b.get("heading_path") or [], ensure_ascii=False),
                b.get("role"),
                json.dumps(b.get("quality") or [], ensure_ascii=False),
                1 if b.get("derived") else 0,
                json.dumps(b["details"], ensure_ascii=False) if b.get("details") is not None else None,
            )
            for i, b in enumerate(blocks)
        ]
        with self._lock:
            self._db.execute("DELETE FROM document_blocks WHERE doc_id = ?", (doc_id,))
            self._db.execute("DELETE FROM block_refs WHERE doc_id = ?", (doc_id,))
            self._db.executemany(
                "INSERT INTO document_blocks (doc_id, ordinal, char_start, char_end, block_type, clause, "
                "heading_path, role, quality, derived, details) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                rows,
            )
            self._db.commit()

    def delete_blocks(self, doc_id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM document_blocks WHERE doc_id = ?", (doc_id,))
            self._db.execute("DELETE FROM block_refs WHERE doc_id = ?", (doc_id,))
            self._db.commit()

    def save_block_refs(self, doc_id: str, refs: list[dict]) -> None:
        """Replace the resolved references of `doc_id` (rows as `resolve_refs` returns them)."""
        with self._lock:
            self._db.execute("DELETE FROM block_refs WHERE doc_id = ?", (doc_id,))
            self._db.executemany(
                "INSERT INTO block_refs (doc_id, ordinal, seq, label, target_clause, status, target_ordinal) "
                "VALUES (?,?,?,?,?,?,?)",
                [(doc_id, r["ordinal"], r["seq"], r["label"], r["target_clause"], r["status"], r["target_ordinal"])
                 for r in refs],
            )
            self._db.commit()

    def get_block_refs(self, doc_id: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT ordinal, seq, label, target_clause, status, target_ordinal FROM block_refs "
                "WHERE doc_id = ? ORDER BY ordinal, seq, target_ordinal", (doc_id,)
            ).fetchall()
        return [{"ordinal": r[0], "seq": r[1], "label": r[2], "target_clause": r[3], "status": r[4], "target_ordinal": r[5]}
                for r in rows]

    _BLOCK_COLUMNS = "ordinal, char_start, char_end, block_type, clause, heading_path, role, quality, derived"

    @staticmethod
    def _block_row(row: tuple) -> dict:
        """Row of `_BLOCK_COLUMNS` (+ optional `details`). Null columns mean the block predates version 6."""
        block = {
            "ordinal": row[0], "char_start": row[1], "char_end": row[2], "block_type": row[3],
            "clause": row[4],
            "heading_path": json.loads(row[5]) if row[5] is not None else None,
            "role": row[6],
            "quality": json.loads(row[7]) if row[7] is not None else None,
            "derived": bool(row[8]) if row[8] is not None else None,
        }
        if len(row) > 9:
            block["details"] = json.loads(row[9]) if row[9] is not None else None
        return block

    def get_blocks(self, doc_id: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                f"SELECT {self._BLOCK_COLUMNS}, details FROM document_blocks WHERE doc_id = ? ORDER BY ordinal",
                (doc_id,),
            ).fetchall()
        return [self._block_row(r) for r in rows]

    def block_containing(self, doc_id: str, pos: int) -> Optional[dict]:
        """The stored block with char_start <= pos < char_end, or None (unknown document, no blocks, past the end).
        Scalar fields only: the table/equation/figure details stay out of hits."""
        with self._lock:
            row = self._db.execute(
                f"SELECT {self._BLOCK_COLUMNS} FROM document_blocks "
                "WHERE doc_id = ? AND char_start <= ? AND char_end > ? ORDER BY ordinal LIMIT 1",
                (doc_id, pos, pos),
            ).fetchone()
        return self._block_row(row) if row else None

    def update_tier(self, uuid: str, tier: str) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE memories SET tier = ? WHERE uuid = ?", (tier, uuid)
            )
            self._db.commit()

    def update_tiers_batch(self, updates: list[tuple[str, str]]) -> None:
        if not updates:
            return
        with self._lock:
            self._db.executemany(
                "UPDATE memories SET tier = ? WHERE uuid = ?",
                [(tier, uuid) for uuid, tier in updates],
            )
            self._db.commit()

    def bump_recall(self, uuids: list[str]) -> None:
        if not uuids:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._db.executemany(
                "UPDATE memories SET recall_count = recall_count + 1, last_recalled = ? WHERE uuid = ?",
                [(now, uuid) for uuid in uuids],
            )
            self._db.commit()

    def recompute_tiers_by_frequency(self) -> None:
        now = datetime.now(timezone.utc)
        hot_cutoff = (now - timedelta(days=7)).isoformat()
        warm_cutoff = (now - timedelta(days=30)).isoformat()
        with self._lock:
            self._db.execute(
                """
                UPDATE memories SET tier = CASE
                    WHEN last_recalled >= ? OR recall_count > 10 THEN 'hot'
                    WHEN last_recalled >= ? OR recall_count > 3 THEN 'warm'
                    ELSE 'cold'
                END
                """,
                (hot_cutoff, warm_cutoff),
            )
            self._db.commit()

    def get_all_uuids(self) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT uuid FROM memories ORDER BY row_id"
            ).fetchall()
        return [r[0] for r in rows]

    _RECORD_COLUMNS = (
        "uuid, type, content, timestamp, tags, tier, source_ids, confidence, "
        "doc_id, ordinal, char_start, char_end"
    )

    @staticmethod
    def _record_from_row(row: tuple) -> dict:
        (uuid_, type_, content, timestamp, tags, tier, source_ids, confidence,
         doc_id, ordinal, char_start, char_end) = row
        return {
            "id": uuid_,
            "content": content,
            "metadata": {
                "type": type_,
                "timestamp": timestamp,
                "tags": tags,
                "tier": tier,
                "source_ids": [s for s in source_ids.split(",") if s] if source_ids else [],
                "confidence": confidence,
                "doc_id": doc_id,
                "ordinal": ordinal,
                "char_start": char_start,
                "char_end": char_end,
            },
        }

    def get_by_uuid(self, uuid: str) -> Optional[dict]:
        return self.get_many([uuid]).get(uuid)

    def get_many(self, uuids: list[str]) -> dict[str, dict]:
        """Records for the given ids (missing ids are absent from the result), one SELECT per chunk."""
        wanted = list(dict.fromkeys(uuids))
        records: dict[str, dict] = {}
        with self._lock:
            for start in range(0, len(wanted), self._SQL_VARIABLE_CHUNK):
                chunk = wanted[start:start + self._SQL_VARIABLE_CHUNK]
                placeholders = ",".join("?" for _ in chunk)
                for row in self._db.execute(
                    f"SELECT {self._RECORD_COLUMNS} FROM memories WHERE uuid IN ({placeholders})", chunk
                ).fetchall():
                    records[row[0]] = self._record_from_row(row)
        return records

    @contextmanager
    def document_lock(self, doc_id: str):
        """Serialize work on one document id (concurrent ingests of the same document
        run one after the other). The lock entry is reference-counted and removed when
        the last holder or waiter leaves, so the map never outgrows the work in flight."""
        with self._doc_locks_guard:
            entry = self._doc_locks.setdefault(doc_id, [Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._doc_locks_guard:
                entry[1] -= 1
                if entry[1] == 0:
                    del self._doc_locks[doc_id]

    def set_summary(self, node_id: str, summary: str, source: str = "") -> None:
        """Attach caller-supplied summary text to any node id (memory uuid,
        document or section). SMOS never generates summaries itself."""
        with self._lock:
            self._db.execute(
                "INSERT INTO summaries (node_id, summary, source, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(node_id) DO UPDATE SET summary=excluded.summary, "
                "source=excluded.source, updated_at=excluded.updated_at",
                (node_id, summary, source, datetime.utcnow().isoformat()),
            )
            self._db.commit()

    def delete_summary(self, node_id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM summaries WHERE node_id = ?", (node_id,))
            self._db.commit()

    def get_summaries(self, node_ids: list[str]) -> dict[str, dict]:
        if not node_ids:
            return {}
        placeholders = ",".join("?" for _ in node_ids)
        with self._lock:
            rows = self._db.execute(
                f"SELECT node_id, summary, source FROM summaries WHERE node_id IN ({placeholders})",
                list(node_ids),
            ).fetchall()
        return {nid: {"summary": s, "source": src} for nid, s, src in rows}

    def get_by_timestamp_range(self, since: str = "", until: str = "") -> list[dict]:
        sql = "SELECT uuid, content FROM memories WHERE 1=1"
        params: list[str] = []
        if since:
            sql += " AND timestamp >= ?"
            params.append(since)
        if until:
            sql += " AND timestamp <= ?"
            params.append(until)
        with self._lock:
            rows = self._db.execute(sql, params).fetchall()
        return [{"id": r[0], "content": r[1]} for r in rows]

    def _reader(self) -> sqlite3.Connection:
        """A separate read-only connection (WAL lets it read while the main connection writes),
        so counting never waits for, or holds up, `_lock`."""
        if self._stats_conn is None:
            uri = f"{self._db_file.resolve().as_uri()}?mode=ro"
            self._stats_conn = sqlite3.connect(uri, uri=True, check_same_thread=False, timeout=10)
        return self._stats_conn

    def stats(self) -> dict:
        """Cheap counts for the dashboard: documents (placeholders excluded), segments, all memories."""
        with self._stats_lock:
            conn = self._reader()
            documents = conn.execute(
                "SELECT COUNT(*) FROM graph_nodes WHERE type = 'document' "
                "AND COALESCE(json_extract(metadata, '$.placeholder'), 0) = 0"
            ).fetchone()[0]
            segments = conn.execute("SELECT COUNT(*) FROM memories WHERE type = 'segment'").fetchone()[0]
            memories = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        return {"documents": documents, "segments": segments, "memories": memories}

    def file_sizes(self) -> dict:
        """On-disk bytes of the metadata database (with its WAL) and the search index."""

        def size(path: Path) -> int:
            return path.stat().st_size if path.exists() else 0

        wal = self._db_file.with_name(self._db_file.name + "-wal")
        return {"store_db": size(self._db_file) + size(wal), "index": size(self._index_file)}

    def count(self) -> int:
        with self._lock:
            return self._index.ntotal

    def store_verbatim(self, content: str, label: str = "") -> str:
        """Store content without compression or embedding. Returns the retrieval key."""
        key = str(uuid.uuid4())
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO verbatim (key, content, label, timestamp) VALUES (?,?,?,?)",
                (key, content, label, ts),
            )
            self._db.commit()
        return key

    def retrieve_verbatim(self, key: str) -> Optional[dict]:
        """Return the exact content stored under key, or None if not found."""
        with self._lock:
            row = self._db.execute(
                "SELECT key, content, label, timestamp FROM verbatim WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        return {"key": row[0], "content": row[1], "label": row[2], "timestamp": row[3]}

    def store_batch(
        self,
        memories: list[MemoryObject],
        batch_size: int = 256,
    ) -> list[str]:
        """Batch-store memories with a single embedding call per batch.

        Embeds outside the lock (fixes the known lock-contention issue for the write path).
        Uses one SQLite commit per batch chunk instead of N individual transactions.
        """
        if not memories:
            return []

        all_ids: list[str] = []

        for start in range(0, len(memories), batch_size):
            chunk = memories[start : start + batch_size]

            # Embed outside the lock — CPU-bound and safe to do concurrently with reads
            vecs = embed_batch([m.content for m in chunk])
            arr = np.array(vecs, dtype=np.float32)
            faiss.normalize_L2(arr)

            with self._lock:
                row_ids: list[int] = []
                for memory in chunk:
                    row_ids.append(self._insert_memory_row(memory))
                self._db.commit()

                id_arr = np.array(row_ids, dtype=np.int64)
                self._index.add_with_ids(arr, id_arr)
                self.bm25.add_batch([(m.id, m.content) for m in chunk])
                for memory in chunk:
                    self._update_graph(memory.id, memory.content)
                self._insert_count += len(chunk)

            with self._new_ids_lock:
                self._new_ids.extend(m.id for m in chunk)

            all_ids.extend(m.id for m in chunk)

        with self._lock:
            self._save_index()

        if self._lifecycle_callback:
            self._lifecycle_callback(self._insert_count)

        return all_ids

    # ------------------------------------------------------------------
    # File-ingestion tracking helpers
    # ------------------------------------------------------------------

    def save_quarantine(
        self, key: str, system: str, native_id: str, raw_payload: str, errors: str
    ) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._db.execute(
                "INSERT INTO ingest_quarantine (key, system, native_id, raw_payload, errors, quarantined_at) "
                "VALUES (?,?,?,?,?,?)",
                (key, system, native_id, raw_payload, errors, ts),
            )
            self._db.commit()

    def get_quarantine(self, key: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(
                "SELECT key, system, native_id, raw_payload, errors, quarantined_at "
                "FROM ingest_quarantine WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        return {
            "key": row[0], "system": row[1], "native_id": row[2],
            "raw_payload": row[3], "errors": row[4], "quarantined_at": row[5],
        }

    def get_segment_ids_by_doc(self, doc_id: str) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT uuid FROM memories WHERE doc_id = ? ORDER BY ordinal", (doc_id,)
            ).fetchall()
        return [r[0] for r in rows]

    def get_segment_by_ordinal(self, doc_id: str, ordinal: int) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(
                "SELECT uuid FROM memories WHERE doc_id = ? AND ordinal = ?",
                (doc_id, ordinal),
            ).fetchone()
        if row is None:
            return None
        return self.get_by_uuid(row[0])

    def get_checkpoint(self, doc_id: str) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(
                "SELECT doc_id, content_hash, total_leaves, next_leaf_index, segment_ids, status, updated_at "
                "FROM ingest_checkpoints WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "doc_id": row[0],
            "content_hash": row[1],
            "total_leaves": row[2],
            "next_leaf_index": row[3],
            "segment_ids": [s for s in row[4].split(",") if s] if row[4] else [],
            "status": row[5],
            "updated_at": row[6],
        }

    def save_checkpoint(
        self,
        doc_id: str,
        content_hash: str,
        total_leaves: int,
        next_leaf_index: int,
        segment_ids: list[str],
        status: str,
    ) -> None:
        ts = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._db.execute(
                "INSERT INTO ingest_checkpoints "
                "(doc_id, content_hash, total_leaves, next_leaf_index, segment_ids, status, updated_at) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(doc_id) DO UPDATE SET "
                "content_hash=excluded.content_hash, total_leaves=excluded.total_leaves, "
                "next_leaf_index=excluded.next_leaf_index, segment_ids=excluded.segment_ids, "
                "status=excluded.status, updated_at=excluded.updated_at",
                (doc_id, content_hash, total_leaves, next_leaf_index, ",".join(segment_ids), status, ts),
            )
            self._db.commit()

    def delete_checkpoint(self, doc_id: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM ingest_checkpoints WHERE doc_id = ?", (doc_id,))
            self._db.commit()

    def health_check(self) -> None:
        """Raises RuntimeError unless the database passes its integrity check and the search index
        holds exactly one vector per stored item."""
        with self._lock:
            if self._db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("the store database failed its integrity check")
            memories = self._db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            if self._index.ntotal != memories:
                raise RuntimeError(f"{memories} stored items but {self._index.ntotal} index entries")

    def write_snapshot(self, dest_dir: Path) -> None:
        """A consistent copy of the store for a backup: metadata.db (SQLite backup API, one file) and
        faiss.index, both taken under the store lock so the pair matches."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._db.commit()
            target = sqlite3.connect(str(dest_dir / "metadata.db"))
            try:
                self._db.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
                target.commit()
            finally:
                target.close()
            faiss.write_index(self._index, str(dest_dir / "faiss.index"))

    def close(self) -> None:
        if self._closed:
            return
        with self._stats_lock:
            if self._stats_conn is not None:
                self._stats_conn.close()
                self._stats_conn = None
        with self._lock:
            self._save_index()
            self._db.close()
            self._closed = True
        atexit.unregister(self._atexit_save)
