from pathlib import Path


class Encoder:
    def __init__(self, path: Path, device: str = "cpu", threads: int = 2, *, lazy=False):
        revision = (path / "REVISION").read_text(encoding="utf-8").strip()
        if len(revision) != 40 or any(char not in "0123456789abcdef" for char in revision):
            raise ValueError("Missing a valid model revision")
        self.model_id = f"e5-small:{revision}:mean128-v1"
        self.path = path
        self.device_name = device
        self.threads = threads
        self.model = None
        if not lazy:
            self._load()

    def _load(self):
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.device = torch.device(self.device_name)
        self.torch = torch
        torch.set_num_threads(self.threads)
        self.tokenizer = AutoTokenizer.from_pretrained(self.path, local_files_only=True)
        self.model = AutoModel.from_pretrained(self.path, local_files_only=True, use_safetensors=True).eval().to(self.device)
        if self.model.config.hidden_size != 384:
            raise ValueError("The search index requires 384 dimensions")

    def encode(self, texts, *, query=False):
        if self.model is None:
            self._load()
        prefix = "query: " if query else "passage: "
        inputs = self.tokenizer([prefix + text for text in texts], max_length=128,
                                padding=True, truncation=True, return_tensors="pt").to(self.device)
        with self.torch.inference_mode():
            hidden = self.model(**inputs).last_hidden_state
            mask = inputs.attention_mask.unsqueeze(-1)
            mean = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1)
            return self.torch.nn.functional.normalize(mean, dim=1).cpu().tolist()


def vector_literal(vector):
    return "[" + ",".join(f"{value:.8g}" for value in vector) + "]"


def refresh_vectors(conn, encoder, *, batch_size, limit=None, on_batch=None, atomic=False, source_key=None):
    scope = ""
    source_args = ()
    if source_key is not None:
        scope = """ AND EXISTS (SELECT 1 FROM catalog_offers o
                                 WHERE o.doc_key = d.doc_key AND o.source_key = %s)"""
        source_args = (source_key,)
    position = ""
    attempted = written = 0
    while limit is None or attempted < limit:
        count = batch_size if limit is None else min(batch_size, limit - attempted)
        rows = conn.execute(f"""
            SELECT d.doc_key,d.document_text,d.text_hash FROM search_documents d
            LEFT JOIN search_vectors v ON v.doc_key=d.doc_key AND v.model_id=%s AND v.text_hash=d.text_hash
            WHERE d.has_available AND d.doc_key > %s AND v.doc_key IS NULL {scope}
            ORDER BY d.doc_key LIMIT %s
        """, (encoder.model_id, position, *source_args, count)).fetchall()
        if not atomic:
            conn.commit()
        if not rows:
            break
        vectors = encoder.encode([row["document_text"] for row in rows])
        params = [(encoder.model_id, vector_literal(vector), row["doc_key"], row["text_hash"])
                  for row, vector in zip(rows, vectors, strict=True)]
        with conn.transaction(), conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO search_vectors(doc_key,model_id,text_hash,embedding)
                SELECT doc_key,%s,text_hash,%s::vector FROM search_documents
                WHERE doc_key=%s AND text_hash=%s AND has_available
                ON CONFLICT (doc_key,model_id) DO UPDATE SET text_hash=EXCLUDED.text_hash, embedding=EXCLUDED.embedding
            """, params)
            written += cursor.rowcount
        attempted += len(rows)
        position = rows[-1]["doc_key"]
        if on_batch:
            on_batch(attempted, written)
    missing = conn.execute(f"""
        SELECT count(*) AS missing FROM search_documents d
        WHERE d.has_available {scope} AND NOT EXISTS (
            SELECT 1 FROM search_vectors v WHERE v.doc_key=d.doc_key AND v.model_id=%s AND v.text_hash=d.text_hash
        )
    """, (*source_args, encoder.model_id)).fetchone()["missing"]
    return {"processed": written, "skipped": attempted - written, "missing_current": missing}
