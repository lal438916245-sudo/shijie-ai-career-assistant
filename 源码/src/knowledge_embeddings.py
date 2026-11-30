"""CPU embeddings and an embedded Chroma index; no personal text leaves the host."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import sys
import threading

from knowledge_documents import KnowledgeError

MODEL_NAME = 'BAAI/bge-small-zh-v1.5'
MODEL_VERSION = 'bge-small-zh-v1.5-fastembed-v1'
_engine = None
_lock = threading.RLock()


def bundle_root():
    return Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[1]


class LocalEmbeddings:
    model_name = MODEL_NAME
    version = MODEL_VERSION
    dimension = 512

    def __init__(self, cache_directory=None):
        self.lock = threading.RLock()
        self.model = None
        self.state = 'not_loaded'
        self.error = ''
        self.cache_directory = Path(cache_directory) if cache_directory else bundle_root() / 'embedding_models'

    def status(self):
        return {'name': self.model_name, 'version': self.version, 'dimension': self.dimension,
                'state': self.state, 'error': self.error, 'local': True}

    def load(self):
        with self.lock:
            if self.model is not None: return
            self.state, self.error = 'loading', ''
            try:
                os.environ.setdefault('HF_HUB_DISABLE_IMPLICIT_TOKEN', '1')
                from fastembed import TextEmbedding
                self.cache_directory.mkdir(parents=True, exist_ok=True)
                manifest_path = self.cache_directory / 'manifest.json'
                options = {'model_name': self.model_name, 'cache_dir': str(self.cache_directory),
                           'threads': 2, 'providers': ['CPUExecutionProvider']}
                if manifest_path.exists():
                    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                    if manifest['model'] != self.model_name or manifest['version'] != self.version:
                        raise KnowledgeError('本地向量模型版本不匹配，请重新准备运行包。')
                    relative = Path(manifest['directory'])
                    if relative.is_absolute() or '..' in relative.parts:
                        raise KnowledgeError('向量模型路径无效。')
                    directory = (self.cache_directory / relative).resolve()
                    if not directory.is_relative_to(self.cache_directory.resolve()):
                        raise KnowledgeError('向量模型路径无效。')
                    for name, expected in manifest['files'].items():
                        member = Path(name)
                        if member.is_absolute() or '..' in member.parts or not (directory / member).is_file():
                            raise KnowledgeError('向量模型文件缺失。')
                        if hashlib.sha256((directory / member).read_bytes()).hexdigest() != expected:
                            raise KnowledgeError('向量模型文件校验失败，请重新准备运行包。')
                    options.update(specific_model_path=str(directory), local_files_only=True)
                self.model = TextEmbedding(**options)
                weights = Path(self.model.model._model_dir) / self.model.model.model_description.model_file
                self.version = MODEL_VERSION + '-' + hashlib.sha256(weights.read_bytes()).hexdigest()[:16]
                self.state = 'ready'
            except KnowledgeError:
                self.state, self.error = 'failed', '本地向量模型无法读取，请检查运行包。'
                raise
            except ImportError as exc:
                self.state, self.error = 'failed', '缺少本地向量组件，请使用完整运行包或安装知识库依赖。'
                raise KnowledgeError(self.error) from exc
            except Exception as exc:
                self.state, self.error = 'failed', '本地向量模型尚未就绪，请检查模型文件或网络后重试导入。'
                raise KnowledgeError(self.error) from exc

    def documents(self, texts):
        with self.lock:
            self.load()
            return [vector.tolist() for vector in self.model.passage_embed(texts, batch_size=16)]

    def query(self, text):
        with self.lock:
            self.load()
            return next(self.model.query_embed(text)).tolist()


def embeddings():
    global _engine
    with _lock:
        if _engine is None: _engine = LocalEmbeddings()
        return _engine


class ChromaIndex:
    def __init__(self, directory, version):
        self.directory, self.version = Path(directory), version
        self.collection = None

    def open(self):
        if self.collection is None:
            try:
                import chromadb
                from chromadb.config import Settings
                self.client = chromadb.PersistentClient(path=str(self.directory), settings=Settings(anonymized_telemetry=False))
                collection_name = 'personal-knowledge-' + hashlib.sha256(self.version.encode()).hexdigest()[:16]
                self.collection = self.client.get_or_create_collection(collection_name,
                    embedding_function=None, metadata={'hnsw:space': 'cosine', 'embedding_version': self.version})
                if self.collection.metadata.get('embedding_version') != self.version:
                    raise KnowledgeError('索引模型版本已变化，请重新导入资料。')
            except ImportError as exc:
                raise KnowledgeError('向量库组件未安装，请使用完整运行包。') from exc
        return self.collection

    def replace(self, document_id, ids, texts, vectors, metadata):
        collection = self.open()
        collection.delete(where={'document_id': document_id})
        for offset in range(0, len(ids), 32):
            collection.upsert(ids=ids[offset:offset + 32], documents=texts[offset:offset + 32],
                embeddings=vectors[offset:offset + 32], metadatas=metadata[offset:offset + 32])

    def delete(self, document_id):
        if self.directory.exists():
            self.open()
            for item in self.client.list_collections():
                name = item.name if hasattr(item, 'name') else item
                self.client.get_collection(name, embedding_function=None).delete(where={'document_id': document_id})

    def query(self, vector, count):
        collection = self.open()
        total = collection.count()
        if not total: return []
        result = collection.query(query_embeddings=[vector], n_results=min(total, count), include=['distances'])
        return list(zip(result['ids'][0], result['distances'][0]))
