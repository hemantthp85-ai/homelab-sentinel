"""
Hybrid RAG for HomeLab Sentinel v2:
  - Runbooks: SQLite FTS5 (BM25/keyword) + sqlite-vec (dense) fused with RRF.
  - Episodic memory: past verified incidents stored and retrieved by similarity.
"""
import sqlite3
import struct
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import sqlite_vec
from fastembed import TextEmbedding

DB_PATH = Path("index/runbooks.db")
RUNBOOKS_DIR = Path("runbooks")
MODEL_NAME = "BAAI/bge-small-en-v1.5"

_embedder: TextEmbedding | None = None


def get_embedder() -> TextEmbedding:
    global _embedder
    if _embedder is None:
        _embedder = TextEmbedding(model_name=MODEL_NAME)
    return _embedder


def embed(text: str) -> list[float]:
    vec = next(iter(get_embedder().embed([text])))
    return [float(x) for x in vec]


def _pack(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def init_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DB_PATH))
    db.enable_load_extension(True)
    sqlite_vec.load(db)
    db.enable_load_extension(False)

    # Dense chunks table
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT,
            title TEXT,
            heading TEXT,
            text TEXT,
            embedding BLOB
        )
        """
    )

    # Keyword FTS5 table
    db.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            title,
            heading,
            text,
            content='chunks',
            content_rowid='id'
        )
        """
    )

    # Episodic incident memory table
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS incidents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT,
            trigger_question TEXT,
            symptoms TEXT,
            diagnosis_json TEXT,
            resolution TEXT,
            resolved INTEGER DEFAULT 0,
            embedding BLOB
        )
        """
    )
    return db


def chunk_markdown(md: str) -> Iterator[dict]:
    lines = md.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    current_heading = "intro"
    buf: list[str] = []
    for line in lines:
        if line.startswith("## "):
            if buf and any(b.strip() for b in buf):
                yield {"heading": current_heading, "text": "\n".join(buf).strip()}
            current_heading = line[3:].strip()
            buf = [line]
        else:
            buf.append(line)
    if buf and any(b.strip() for b in buf):
        yield {"heading": current_heading, "text": "\n".join(buf).strip()}


def build_index() -> int:
    """Re-create chunks, FTS5, and dense vectors from runbooks/*.md."""
    db = init_db()
    db.execute("DELETE FROM chunks")
    db.execute("DELETE FROM chunks_fts")
    count = 0

    for md_file in sorted(RUNBOOKS_DIR.glob("*.md")):
        text = md_file.read_text(encoding="utf-8-sig")
        for chunk in chunk_markdown(text):
            title_prefix = f"{md_file.stem}: {chunk['heading']}\n"
            vec = embed(title_prefix + chunk["text"])
            cur = db.execute(
                "INSERT INTO chunks (doc_id, title, heading, text, embedding) "
                "VALUES (?, ?, ?, ?, ?)",
                (md_file.stem, md_file.stem, chunk["heading"], chunk["text"], _pack(vec)),
            )
            rowid = cur.lastrowid
            db.execute(
                "INSERT INTO chunks_fts (rowid, title, heading, text) VALUES (?, ?, ?, ?)",
                (rowid, md_file.stem, chunk["heading"], chunk["text"]),
            )
            count += 1

    db.commit()
    db.close()
    return count


def _vector_search(db: sqlite3.Connection, query: str, limit: int = 10) -> list[dict]:
    q = _pack(embed(query))
    rows = db.execute(
        """
        SELECT id, doc_id, title, heading, text,
               1.0 - vec_distance_cosine(embedding, ?) AS score
        FROM chunks
        ORDER BY vec_distance_cosine(embedding, ?)
        LIMIT ?
        """,
        (q, q, limit),
    ).fetchall()
    return [
        {"id": r[0], "doc_id": r[1], "title": r[2], "heading": r[3],
         "text": r[4], "score": float(r[5])}
        for r in rows
    ]


def _keyword_search(db: sqlite3.Connection, query: str, limit: int = 10) -> list[dict]:
    # Escape double quotes for FTS5
    safe_q = query.replace('"', '""')
    try:
        rows = db.execute(
            """
            SELECT c.id, c.doc_id, c.title, c.heading, c.text,
                   bm25(chunks_fts) AS bm25_score
            FROM chunks_fts
            JOIN chunks c ON c.id = chunks_fts.rowid
            WHERE chunks_fts MATCH ?
            ORDER BY bm25_score
            LIMIT ?
            """,
            (f'"{safe_q}"', limit),
        ).fetchall()
    except sqlite3.OperationalError:
        # Fallback for multi-word queries: OR terms
        terms = [t for t in safe_q.split() if len(t) > 1]
        if not terms:
            return []
        match_expr = " OR ".join(f'"{t}"' for t in terms)
        try:
            rows = db.execute(
                """
                SELECT c.id, c.doc_id, c.title, c.heading, c.text,
                       bm25(chunks_fts) AS bm25_score
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                WHERE chunks_fts MATCH ?
                ORDER BY bm25_score
                LIMIT ?
                """,
                (match_expr, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []

    return [
        {"id": r[0], "doc_id": r[1], "title": r[2], "heading": r[3],
         "text": r[4], "bm25_score": float(r[5])}
        for r in rows
    ]


def _rrf_fuse(vec_hits: list[dict], kw_hits: list[dict], k: int = 60) -> list[dict]:
    """Reciprocal Rank Fusion of vector and keyword results."""
    scores: dict[int, float] = {}
    by_id: dict[int, dict] = {}

    for rank, h in enumerate(vec_hits, start=1):
        cid = h["id"]
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
        by_id[cid] = h

    for rank, h in enumerate(kw_hits, start=1):
        cid = h["id"]
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
        if cid not in by_id:
            by_id[cid] = {**h, "score": 0.0}

    fused = []
    for cid, rrf_score in sorted(scores.items(), key=lambda x: x[1], reverse=True):
        item = dict(by_id[cid])
        item["rrf_score"] = rrf_score
        fused.append(item)
    return fused


def retrieve(query: str, k: int = 4) -> list[dict]:
    """Hybrid retrieval (BM25 + dense) with RRF fusion."""
    db = init_db()
    vec_hits = _vector_search(db, query, limit=10)
    kw_hits = _keyword_search(db, query, limit=10)
    db.close()

    if not kw_hits:
        return vec_hits[:k]

    fused = _rrf_fuse(vec_hits, kw_hits)
    return fused[:k]


def save_incident(
    trigger_question: str,
    symptoms: str,
    diagnosis_json: str,
    resolution: str = "",
    resolved: bool = False,
) -> int:
    db = init_db()
    now = datetime.now(timezone.utc).isoformat()
    text_for_embed = f"{trigger_question}\n{symptoms}\n{diagnosis_json}\n{resolution}"
    vec = embed(text_for_embed)
    cur = db.execute(
        """
        INSERT INTO incidents (created_at, trigger_question, symptoms, diagnosis_json, resolution, resolved, embedding)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (now, trigger_question, symptoms, diagnosis_json, resolution, 1 if resolved else 0, _pack(vec)),
    )
    db.commit()
    inc_id = cur.lastrowid
    db.close()
    return inc_id


def retrieve_incidents(query: str, k: int = 2, min_score: float = 0.70) -> list[dict]:
    db = init_db()
    q = _pack(embed(query))
    rows = db.execute(
        """
        SELECT id, created_at, trigger_question, symptoms, diagnosis_json,
               resolution, resolved,
               1.0 - vec_distance_cosine(embedding, ?) AS score
        FROM incidents
        ORDER BY vec_distance_cosine(embedding, ?)
        LIMIT ?
        """,
        (q, q, k),
    ).fetchall()
    db.close()
    results = []
    for r in rows:
        score = float(r[7])
        if score >= min_score:
            results.append({
                "id": r[0],
                "created_at": r[1],
                "trigger_question": r[2],
                "symptoms": r[3],
                "diagnosis_json": r[4],
                "resolution": r[5],
                "resolved": bool(r[6]),
                "score": score,
            })
    return results


if __name__ == "__main__":
    n = build_index()
    print(f"Indexed {n} chunks (FTS5 + dense vectors)")
    print("\nHybrid retrieval test: 'my service will not start'")
    for hit in retrieve("my service will not start"):
        print(f"  [rrf={hit.get('rrf_score', hit['score']):.4f}] {hit['title']}#{hit['heading']}")
