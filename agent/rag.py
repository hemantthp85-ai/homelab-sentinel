"""Minimal RAG: chunk markdown runbooks by ## headings, embed with FastEmbed,
store in SQLite with sqlite-vec, retrieve top-k by cosine similarity."""
import sqlite3
import struct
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
    db = init_db()
    db.execute("DELETE FROM chunks")
    count = 0
    for md_file in sorted(RUNBOOKS_DIR.glob("*.md")):
        text = md_file.read_text(encoding="utf-8-sig")
        for chunk in chunk_markdown(text):
            title_prefix = f"{md_file.stem}: {chunk['heading']}\n"
            vec = embed(title_prefix + chunk["text"])
            db.execute(
                "INSERT INTO chunks (doc_id, title, heading, text, embedding) "
                "VALUES (?, ?, ?, ?, ?)",
                (md_file.stem, md_file.stem, chunk["heading"], chunk["text"], _pack(vec)),
            )
            count += 1
    db.commit()
    db.close()
    return count


def retrieve(query: str, k: int = 4) -> list[dict]:
    db = init_db()
    q = _pack(embed(query))
    rows = db.execute(
        """
        SELECT doc_id, title, heading, text,
               1.0 - vec_distance_cosine(embedding, ?) AS score
        FROM chunks
        ORDER BY vec_distance_cosine(embedding, ?)
        LIMIT ?
        """,
        (q, q, k),
    ).fetchall()
    db.close()
    return [
        {"doc_id": r[0], "title": r[1], "heading": r[2],
         "text": r[3], "score": float(r[4])}
        for r in rows
    ]


if __name__ == "__main__":
    n = build_index()
    print(f"Indexed {n} chunks")
    for hit in retrieve("my service will not start"):
        print(f"  [{hit['score']:.3f}] {hit['title']}#{hit['heading']}")
