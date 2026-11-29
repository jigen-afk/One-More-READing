from pathlib import Path
from threading import Lock


class LocalEmbedding:
    def __init__(self, path):
        self.path = str(Path(path).resolve(strict=True))
        self.encoder = None
        self.lock = Lock()

    def __call__(self, text):
        with self.lock:
            if self.encoder is None:
                from sentence_transformers import SentenceTransformer

                self.encoder = SentenceTransformer(self.path, local_files_only=True,
                                                   trust_remote_code=False)
            return self.encoder.encode(text, normalize_embeddings=True).tolist()
