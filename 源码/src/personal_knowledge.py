"""Session-isolated uploads, durable import jobs, and local semantic retrieval."""
import base64
import binascii
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import uuid

from knowledge_documents import KnowledgeError, MAX_FILE_BYTES, extract, filename, split_sections
from knowledge_embeddings import ChromaIndex, embeddings

PROCESSING = ('queued', 'parsing', 'preparing_model', 'embedding', 'indexing')
MAX_DOCUMENTS = 40
MAX_SESSION_CHUNKS = 3000
UPLOAD_BODY_LIMIT = 12 * 1024 * 1024
_index_gate = threading.BoundedSemaphore(1)


def now():
    return datetime.now(timezone.utc).isoformat()


class KnowledgeSession:
    def __init__(self, directory, engine, index_factory=ChromaIndex):
        self.directory, self.engine, self.index_factory = Path(directory), engine, index_factory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'documents.db'
        self.lock = threading.RLock()
        self.index = None
        with closing(self.db()) as conn, conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS documents(
                    document_id TEXT PRIMARY KEY,file_name TEXT NOT NULL,sha256 TEXT NOT NULL,revision INTEGER NOT NULL,
                    content BLOB,status TEXT NOT NULL,error TEXT NOT NULL DEFAULT '',warnings TEXT NOT NULL DEFAULT '[]',
                    size_bytes INTEGER NOT NULL,chunk_count INTEGER NOT NULL DEFAULT 0,model_version TEXT NOT NULL DEFAULT '',
                    sections TEXT NOT NULL DEFAULT '[]',created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS chunks(
                    source_id TEXT PRIMARY KEY,document_id TEXT NOT NULL,revision INTEGER NOT NULL,ordinal INTEGER NOT NULL,
                    text TEXT NOT NULL,section INTEGER NOT NULL,start INTEGER NOT NULL,end INTEGER NOT NULL,location TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS imports(request_id TEXT PRIMARY KEY,body_digest TEXT NOT NULL,
                    document_id TEXT NOT NULL,revision INTEGER NOT NULL);
            ''')
            conn.execute("UPDATE documents SET status='interrupted',error='上次导入中断，请点击重试。' WHERE status IN ('queued','parsing','preparing_model','embedding','indexing')")

    def db(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def vector_index(self):
        if self.index is None or self.index.version != self.engine.version:
            self.index = self.index_factory(self.directory / 'vectors', self.engine.version)
        return self.index

    def status(self):
        with self.lock, closing(self.db()) as conn:
            rows = conn.execute("SELECT document_id,file_name,revision,status,error,warnings,size_bytes,chunk_count,model_version,created_at,updated_at FROM documents WHERE status!='deleted' ORDER BY created_at DESC").fetchall()
        documents = [dict(row) for row in rows]
        for doc in documents: doc['warnings'] = json.loads(doc['warnings'])
        return {'source_kind': 'personal_knowledge', 'documents': documents, 'model': self.engine.status(),
                'ready_documents': sum(d['status'] == 'ready' for d in documents),
                'processing_documents': sum(d['status'] in PROCESSING for d in documents),
                'total_chunks': sum(d['chunk_count'] for d in documents if d['status'] == 'ready'),
                'max_file_bytes': MAX_FILE_BYTES, 'max_documents': MAX_DOCUMENTS, 'scope': 'current_personal_session'}

    def upload(self, body):
        if not isinstance(body, dict) or set(body) != {'request_id', 'file_name', 'content_base64'}:
            raise KnowledgeError('上传字段无效。')
        try:
            request_id = str(uuid.UUID(body['request_id']))
            name, _ = filename(body['file_name'])
            encoded = body['content_base64']
            if not isinstance(encoded, str) or len(encoded) > (MAX_FILE_BYTES + 2) // 3 * 4:
                raise KnowledgeError('文件不能超过8 MB。')
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError, AttributeError, binascii.Error) as exc:
            if isinstance(exc, KnowledgeError): raise
            raise KnowledgeError('上传文件或请求编号无效。') from exc
        if not 0 < len(raw) <= MAX_FILE_BYTES:
            raise KnowledgeError('请选择大于0且不超过8 MB的文件。')
        sha = hashlib.sha256(raw).hexdigest()
        fingerprint = hashlib.sha256((name + ':' + sha).encode()).hexdigest()
        with self.lock, closing(self.db()) as conn, conn:
            previous = conn.execute('SELECT * FROM imports WHERE request_id=?', (request_id,)).fetchone()
            if previous:
                if previous['body_digest'] != fingerprint:
                    raise KnowledgeError('同一上传编号已用于其他内容。')
                return previous['document_id'], previous['revision'], False
            duplicate = conn.execute("SELECT document_id,revision FROM documents WHERE sha256=? AND status NOT IN ('deleted','deleting','delete_failed')", (sha,)).fetchone()
            if duplicate:
                conn.execute('INSERT INTO imports VALUES(?,?,?,?)', (request_id, fingerprint, *tuple(duplicate)))
                return duplicate['document_id'], duplicate['revision'], False
            existing = conn.execute("SELECT * FROM documents WHERE file_name=? AND status!='deleted' ORDER BY revision DESC LIMIT 1", (name,)).fetchone()
            if existing and existing['status'] in (*PROCESSING, 'deleting', 'delete_failed'):
                raise KnowledgeError('同名资料正在处理，请完成后再更新。')
            if not existing and conn.execute("SELECT count(*) FROM documents WHERE status!='deleted'").fetchone()[0] >= MAX_DOCUMENTS:
                raise KnowledgeError('本次求职准备最多保存40份资料，请先删除不再使用的文件。')
            if conn.execute("SELECT count(*) FROM documents WHERE status IN ('queued','parsing','preparing_model','embedding','indexing')").fetchone()[0] >= 4:
                raise KnowledgeError('已有4份资料在处理中，请稍后继续上传。')
            document_id = existing['document_id'] if existing else uuid.uuid4().hex
            revision = existing['revision'] + 1 if existing else 1
            if existing:
                conn.execute("UPDATE documents SET sha256=?,revision=?,content=?,status='queued',error='',warnings='[]',size_bytes=?,chunk_count=0,sections='[]',updated_at=? WHERE document_id=?",
                             (sha, revision, raw, len(raw), now(), document_id))
            else:
                conn.execute('INSERT INTO documents(document_id,file_name,sha256,revision,content,status,size_bytes,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
                             (document_id, name, sha, revision, raw, 'queued', len(raw), now(), now()))
            conn.execute('INSERT INTO imports VALUES(?,?,?,?)', (request_id, fingerprint, document_id, revision))
        return document_id, revision, True

    def retry(self, document_id):
        with self.lock, closing(self.db()) as conn, conn:
            row = conn.execute('SELECT * FROM documents WHERE document_id=?', (document_id,)).fetchone()
            if not row or row['status'] not in ('failed', 'interrupted') or row['content'] is None:
                raise KnowledgeError('这份资料无需重试或已删除。')
            conn.execute("UPDATE documents SET status='queued',error='',updated_at=? WHERE document_id=?", (now(), document_id))
            return row['revision']

    def set_phase(self, document_id, revision, phase):
        with self.lock, closing(self.db()) as conn, conn:
            changed = conn.execute("UPDATE documents SET status=?,updated_at=? WHERE document_id=? AND revision=? AND status IN ('queued','parsing','preparing_model','embedding','indexing')",
                                   (phase, now(), document_id, revision))
            return changed.rowcount == 1

    def process(self, document_id, revision):
        try:
            with _index_gate:
                if not self.set_phase(document_id, revision, 'parsing'): return
                with self.lock, closing(self.db()) as conn:
                    row = conn.execute('SELECT * FROM documents WHERE document_id=?', (document_id,)).fetchone()
                sections, warnings = extract(row['file_name'], bytes(row['content']))
                chunks = split_sections(sections)
                with self.lock, closing(self.db()) as conn:
                    count = conn.execute('SELECT count(*) FROM chunks c JOIN documents d USING(document_id) WHERE d.status=\'ready\' AND c.revision=d.revision AND c.document_id!=?', (document_id,)).fetchone()[0]
                if count + len(chunks) > MAX_SESSION_CHUNKS:
                    raise KnowledgeError('当前资料库超过3000个片段，请精简资料。')
                if not self.set_phase(document_id, revision, 'preparing_model'): return
                self.engine.load()
                if not self.set_phase(document_id, revision, 'embedding'): return
                vectors = self.engine.documents([chunk['text'] for chunk in chunks])
                if len(vectors) != len(chunks): raise KnowledgeError('向量化结果不完整，请重试导入。')
                if not self.set_phase(document_id, revision, 'indexing'): return
                with self.lock, closing(self.db()) as conn:
                    current = conn.execute('SELECT revision,status FROM documents WHERE document_id=?', (document_id,)).fetchone()
                    if not current or current['revision'] != revision or current['status'] != 'indexing': return
                    ids = [f'KB-{document_id}-v{revision}-{i:04}' for i in range(len(chunks))]
                    self.vector_index().replace(document_id, ids, [c['text'] for c in chunks], vectors,
                        [{'document_id': document_id, 'revision': revision, 'location': c['location']} for c in chunks])
                    with conn:
                        conn.execute('DELETE FROM chunks WHERE document_id=?', (document_id,))
                        conn.executemany('INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?)',
                            [(source_id, document_id, revision, i, c['text'], c['section'], c['start'], c['end'], c['location'])
                             for i, (source_id, c) in enumerate(zip(ids, chunks))])
                        conn.execute("UPDATE documents SET status='ready',error='',warnings=?,chunk_count=?,model_version=?,sections=?,updated_at=? WHERE document_id=? AND revision=?",
                            (json.dumps(warnings, ensure_ascii=False), len(chunks), self.engine.version,
                             json.dumps(sections, ensure_ascii=False), now(), document_id, revision))
        except Exception as exc:
            message = str(exc) if isinstance(exc, KnowledgeError) else '资料导入未完成，请检查文件后重试。原文件已保留。'
            with self.lock, closing(self.db()) as conn, conn:
                conn.execute("UPDATE documents SET status='failed',error=?,updated_at=? WHERE document_id=? AND revision=? AND status IN ('queued','parsing','preparing_model','embedding','indexing')",
                             (message[:500], now(), document_id, revision))

    def delete(self, document_id):
        with self.lock, closing(self.db()) as conn:
            row = conn.execute('SELECT status FROM documents WHERE document_id=?', (document_id,)).fetchone()
            if not row: raise KnowledgeError('资料不属于当前求职准备。')
            if row['status'] == 'deleted': return
            with conn:
                conn.execute("UPDATE documents SET status='deleting',content=NULL,sections='[]',chunk_count=0,error='',updated_at=? WHERE document_id=?", (now(), document_id))
                conn.execute('DELETE FROM chunks WHERE document_id=?', (document_id,))
            try:
                self.vector_index().delete(document_id)
            except Exception as exc:
                with conn:
                    conn.execute("UPDATE documents SET status='delete_failed',error='正文已移除，索引清理尚未完成，请重试删除。' WHERE document_id=?", (document_id,))
                raise KnowledgeError('正文已移除，索引清理尚未完成，请重试删除。') from exc
            with conn: conn.execute("UPDATE documents SET status='deleted',error='' WHERE document_id=?", (document_id,))

    def search(self, query, limit=4):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 500 or type(limit) is not int or not 1 <= limit <= 5:
            raise KnowledgeError('请输入1～500字检索内容，最多返回5段。')
        if not self.status()['ready_documents']:
            return {'results': [], 'scope': 'current_personal_session', 'notice': '当前没有已就绪资料，请先上传并等待导入完成。'}
        vector = self.engine.query(query.strip())
        results, per_document = [], {}
        with self.lock, closing(self.db()) as conn:
            for source_id, distance in self.vector_index().query(vector, 24):
                score = 1.0 - float(distance)
                if score < .45: continue
                row = conn.execute("SELECT c.*,d.file_name,d.model_version FROM chunks c JOIN documents d USING(document_id) WHERE c.source_id=? AND d.status='ready' AND c.revision=d.revision", (source_id,)).fetchone()
                if not row or row['model_version'] != self.engine.version: continue
                if per_document.get(row['document_id'], 0) >= 2: continue
                per_document[row['document_id']] = per_document.get(row['document_id'], 0) + 1
                results.append({key: row[key] for key in ('source_id', 'document_id', 'file_name', 'revision', 'text', 'location', 'start', 'end')} | {'similarity': round(score, 4)})
                if len(results) >= limit: break
        return {'results': results, 'scope': 'current_personal_session', 'retrieval': 'local_dense_vector',
                'embedding_model': self.engine.model_name,
                'notice': '上传资料为待核实参考，不能当作本人已掌握技能或已完成经历；回答请引用source_id。' if results else '未找到足够相关的资料片段，请调整问题或补充资料。'}

    def source(self, source_id):
        if not isinstance(source_id, str) or len(source_id) > 120: raise KnowledgeError('引用编号无效。')
        with self.lock, closing(self.db()) as conn:
            row = conn.execute("SELECT c.*,d.file_name,d.sections FROM chunks c JOIN documents d USING(document_id) WHERE c.source_id=? AND d.status='ready' AND c.revision=d.revision", (source_id,)).fetchone()
        if not row: return {'found': False, 'message': '原文已删除、更新或不属于当前资料库；历史引用不会自动撤回。'}
        section = json.loads(row['sections'])[row['section']]['text']
        left, right = max(0, row['start'] - 200), min(len(section), row['end'] + 200)
        return {'found': True, **{key: row[key] for key in ('source_id', 'file_name', 'revision', 'location', 'text')},
                'context': section[left:right], 'highlight_start': row['start'] - left, 'highlight_end': row['end'] - left}


class PersonalKnowledge:
    def __init__(self, owner, engine=None, index_factory=ChromaIndex):
        self.owner, self.engine, self.index_factory = owner, engine or embeddings(), index_factory
        self.sessions, self.workers = {}, {}
        self.guard = threading.RLock()

    def session(self, token):
        # Resolve identity using the existing personal-session authorization, never a client-supplied path.
        identity = self.owner._path(token).stem
        with self.guard:
            if identity not in self.sessions:
                root = self.owner.directory.parent / 'personal-knowledge'
                path = root / hashlib.sha256(identity.encode()).hexdigest()
                if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                    raise KnowledgeError('个人知识库路径无效。')
                self.sessions[identity] = KnowledgeSession(path, self.engine, self.index_factory)
            return self.sessions[identity]

    def start_job(self, session, document_id, revision, active=None):
        key = (str(session.path), document_id)
        with self.guard:
            if key in self.workers: return
            marker = hashlib.sha256((str(session.path) + document_id + str(revision)).encode()).hexdigest()
            def run():
                try: session.process(document_id, revision)
                finally:
                    with self.guard: self.workers.pop(key, None)
                    if active: active(False, marker)
            worker = threading.Thread(target=run, daemon=True, name='personal-knowledge-index')
            self.workers[key] = worker
            if active: active(True, marker)
            try: worker.start()
            except Exception:
                self.workers.pop(key, None)
                if active: active(False, marker)
                raise

    def upload(self, token, body, active=None):
        session = self.session(token)
        document_id, revision, start = session.upload(body)
        if start: self.start_job(session, document_id, revision, active)
        return session.status() | {'document_id': document_id, 'reused': not start}

    def retry(self, token, document_id, active=None):
        session = self.session(token)
        revision = session.retry(document_id)
        self.start_job(session, document_id, revision, active)
        return session.status()
