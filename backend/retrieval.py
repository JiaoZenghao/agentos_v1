"""Exact hybrid retrieval over the active versions a caller can read."""

import math
import os
import re
from collections import Counter
from heapq import nlargest

import httpx
from pgvector.sqlalchemy import Vector
from sqlalchemy import Float, literal, select

from .knowledge import Chunk, Document, Version, visible_documents

EMBED_SIZE = 1024
STOP = set(
    "请问 如何 什么 是什么 是否 哪些 这个 那个 多少 可以 怎么 进行 我们 公司 的了 the a is are of how what in an".split()
)


def tokens(text):
    words = []
    for token in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.casefold()):
        if "\u3400" <= token[0] <= "\u9fff":
            words.extend(token[i : i + 2] for i in range(max(len(token) - 1, 1)))
        else:
            words.append(token)
    return [word for word in words if word not in STOP]


def headers(key):
    value = os.environ.get(key)
    return {"Authorization": f"Bearer {value}"} if value else {}


def embeddings(texts):
    endpoint = os.getenv("EMBEDDING_BASE_URL", "").rstrip("/")
    if not endpoint:
        return [None] * len(texts)
    model = os.getenv("EMBEDDING_MODEL", "bge-m3")
    vectors = []
    with httpx.Client(timeout=45) as client:
        for offset in range(0, len(texts), 32):
            batch = texts[offset : offset + 32]
            resp = client.post(
                endpoint + "/embeddings",
                headers=headers("EMBEDDING_API_KEY"),
                json={"model": model, "input": batch},
            )
            resp.raise_for_status()
            records = sorted(resp.json()["data"], key=lambda r: r["index"])
            if [r["index"] for r in records] != list(range(len(batch))):
                raise ValueError("Invalid embedding batch")
            for record in records:
                value = record["embedding"]
                if len(value) != EMBED_SIZE or not all(math.isfinite(x) for x in value):
                    raise ValueError("Invalid 1024-dimensional embedding")
                vectors.append(value)
    return vectors


def retrieve(session, ctx, question, knowledge_id, allowed_libraries):
    visible = visible_documents(ctx).with_only_columns(Document.id)
    if knowledge_id:
        visible = visible.where(Document.knowledge_id == knowledge_id)
    if allowed_libraries:
        visible = visible.where(Document.knowledge_id.in_(allowed_libraries))
    query = (
        select(
            Chunk.id,
            Chunk.text,
            Chunk.location,
            Document.id.label("document_id"),
            Version.number,
            Version.filename,
        )
        .join(Version, Version.id == Chunk.version_id)
        .join(Document, Document.id == Version.document_id)
        .where(Document.id.in_(visible), Document.active_version == Version.number)
    )
    corpus = list(session.execute(query))
    if not corpus:
        return []
    terms = set(tokens(question))
    term_counts = [Counter(tokens(r.text)) for r in corpus]
    frequency = Counter(t for counts in term_counts for t in terms.intersection(counts))
    avg_len = sum(c.total() for c in term_counts) / len(corpus) or 1
    scores = {}
    for row, counts in zip(corpus, term_counts):
        score = 0.0
        for term in terms.intersection(counts):
            weight = math.log1p((len(corpus) - frequency[term] + 0.5) / (frequency[term] + 0.5))
            tf = counts[term]
            score += weight * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * counts.total() / avg_len))
        if score:
            scores[row.id] = score
    ranks = [nlargest(20, scores, key=scores.get)]
    if os.getenv("EMBEDDING_BASE_URL"):
        vector = embeddings([question])[0]
        model = os.getenv("EMBEDDING_MODEL", "bge-m3")
        if session.get_bind().dialect.name == "postgresql":
            dist = Chunk.embedding.op("<=>", return_type=Float)(
                literal(vector, type_=Vector(EMBED_SIZE))
            )
            semantic = (
                query.with_only_columns(Chunk.id, dist.label("distance"))
                .where(Chunk.embedding_model == model, dist < 0.62)
                .order_by(dist)
                .limit(20)
            )
            ranks.append([r.id for r in session.execute(semantic)])
        else:
            similarities = {}
            for row in session.execute(
                query.with_only_columns(Chunk.id, Chunk.embedding).where(Chunk.embedding_model == model)
            ):
                norm = math.sqrt(sum(v * v for v in vector) * sum(v * v for v in row.embedding))
                similarity = sum(a * b for a, b in zip(vector, row.embedding)) / norm if norm else 0
                if similarity > 0.38:
                    similarities[row.id] = similarity
            ranks.append(nlargest(20, similarities, key=similarities.get))
    fused = Counter()
    for ranked in ranks:
        for position, chunk_id in enumerate(ranked, 1):
            fused[chunk_id] += 1 / (60 + position)
    by_id = {r.id: r for r in corpus}
    chosen = [by_id[k] for k, _ in fused.most_common(20)]
    endpoint = os.environ.get("RERANK_URL")
    if endpoint and chosen:
        resp = httpx.post(
            endpoint,
            headers=headers("RERANK_API_KEY"),
            timeout=45,
            json={
                "model": os.getenv("RERANK_MODEL", "bge-reranker-v2-m3"),
                "query": question,
                "documents": [r.text for r in chosen],
                "top_n": 5,
            },
        )
        resp.raise_for_status()
        indexes = [v["index"] for v in resp.json()["results"]]
        if len(set(indexes)) != len(indexes) or any(
            type(i) is not int or i < 0 or i >= len(chosen) for i in indexes
        ):
            raise ValueError("Invalid reranking result")
        chosen = [chosen[i] for i in indexes]
    return [
        dict(
            document_id=r.document_id,
            title=r.filename,
            version=r.number,
            location=r.location,
            text=r.text,
            url=f"/api/documents/{r.document_id}/versions/{r.number}/download",
        )
        for r in chosen[:5]
    ]
