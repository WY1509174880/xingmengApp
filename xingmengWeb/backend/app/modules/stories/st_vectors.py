"""ST collection protocol. One SQLite store per private workspace, no remote inference."""
import json
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from threading import Lock

from app.shared.errors import AppError

MODEL = Path(__file__).resolve().parents[3] / ".st-private" / "bge-small-zh-v1.5"
_LOCK = Lock()


@lru_cache(maxsize=1)
def _encoder():
    try:
        import onnxruntime as ort
        import numpy as np
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        session = ort.InferenceSession(str(MODEL / "model_quantized.onnx"),
                                       sess_options=options, providers=["CPUExecutionProvider"])
        return np, tokenizer, session
    except Exception as exc:
        raise AppError("VECTOR_UNAVAILABLE", "未安装或无法启动本地 BGE 向量模型", 503) from exc


def encode(texts):
    with _LOCK:
        np, tokenizer, session = _encoder()
        result = []
        for pos in range(0, len(texts), 8):
            tokens = tokenizer.encode_batch(texts[pos:pos+8])
            inputs = {"input_ids": [t.ids for t in tokens],
                      "attention_mask": [t.attention_mask for t in tokens],
                      "token_type_ids": [t.type_ids for t in tokens]}
            feed = {x.name: np.asarray(inputs[x.name], dtype=np.int64) for x in session.get_inputs()}
            embeddings = session.run(None, feed)[0][:, 0, :]
            embeddings /= np.maximum(np.linalg.norm(embeddings, axis=1, keepdims=True), 1e-12)
            result.extend(embeddings.astype("<f4"))
        return result


def _valid(ok):
    if not ok:
        raise AppError("INVALID_VECTOR", "向量集合、内容或参数无效", 400)


def _ids(values):
    _valid(isinstance(values, list) and 0 < len(values) <= 128)
    _valid(all(isinstance(x, str) and 0 < len(x) <= 256 and
               x not in {"__proto__", "prototype", "constructor"} for x in values))
    return list(dict.fromkeys(values))


def _hash(value):
    _valid(type(value) is int and -(2**53) < value < 2**53)
    return value


def vectors(root, op, body):
    if op == "purge-all":
        with closing(sqlite3.connect(root / "vectors.sqlite3")) as db, db:
            db.execute("DROP TABLE IF EXISTS embeddings")
        return {"ok": True}
    ids = _ids(body.get("collectionIds") if op == "query-multi" else [body.get("collectionId")])
    channel = json.dumps([body.get("source") or "transformers", body.get("model") or ""])
    _valid(len(channel) <= 512)
    with closing(sqlite3.connect(root / "vectors.sqlite3", timeout=8)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS embeddings (
                   channel TEXT, collection TEXT, hash INTEGER, metadata TEXT, vector BLOB,
                   PRIMARY KEY(channel,collection,hash))""")
        key = (channel, ids[0])
        if op == "list":
            return [r[0] for r in db.execute("SELECT hash FROM embeddings WHERE channel=? AND collection=? ORDER BY rowid", key)]
        if op == "insert":
            items = body.get("items")
            _valid(isinstance(items, list) and len(items) <= 128)
            records = []
            for item in items:
                _valid(isinstance(item, dict) and isinstance(item.get("text"), str)
                       and 0 < len(item["text"]) <= 32000)
                records.append(dict(hash=_hash(item.get("hash")), text=item["text"], index=item.get("index")))
            values = encode([r["text"] for r in records])
            db.execute("BEGIN IMMEDIATE")
            db.executemany("""INSERT INTO embeddings VALUES (?,?,?,?,?) ON CONFLICT(channel,collection,hash)
                           DO UPDATE SET metadata=excluded.metadata, vector=excluded.vector""",
                           [(*key, r["hash"], json.dumps(r, ensure_ascii=False), v.tobytes())
                            for r, v in zip(records, values, strict=True)])
            count, size = db.execute("SELECT COUNT(*),sum(length(CAST(metadata AS BLOB))) FROM embeddings").fetchone()
            if count > 20000 or (size or 0) > 64 * 1024 * 1024:
                raise AppError("VECTOR_QUOTA", "本分支的向量库已满", 413)
        elif op == "delete":
            keys = body.get("hashes")
            _valid(isinstance(keys, list) and len(keys) <= 20000)
            db.executemany("DELETE FROM embeddings WHERE channel=? AND collection=? AND hash=?",
                           [(*key, _hash(x)) for x in keys])
        elif op == "purge":
            db.execute("DELETE FROM embeddings WHERE collection=?", (ids[0],))
        elif op in ("query", "query-multi"):
            text = body.get("searchText")
            top = body.get("topK") or 10
            threshold = body.get("threshold") or 0
            _valid(isinstance(text, str) and 0 < len(text) <= 32000 and
                   type(top) is int and 1 <= top <= 500 and
                   type(threshold) in (int, float) and -1 <= threshold <= 1)
            query = encode([text])[0]
            np, _, _ = _encoder()
            scores = []
            for name in ids:
                for rowid, vector in db.execute("SELECT rowid,vector FROM embeddings WHERE channel=? AND collection=?", (channel,name)):
                    score = float(np.dot(query, np.frombuffer(vector, dtype="<f4")))
                    if score >= threshold:
                        scores.append((score, rowid, name))
            result = {}
            for _, rowid, name in sorted(scores, reverse=True)[:top]:
                item = db.execute("SELECT metadata FROM embeddings WHERE rowid=?", (rowid,)).fetchone()
                if item:
                    record = json.loads(item[0])
                    group = result.setdefault(name, {"hashes": [], "metadata": []})
                    group["hashes"].append(record["hash"])
                    group["metadata"].append(record)
            return result if op == "query-multi" else result.get(ids[0], {"hashes": [], "metadata": []})
        else:
            raise AppError("VECTOR_UNKNOWN", "尚未支持该向量操作", 404)
        return {"ok": True}
