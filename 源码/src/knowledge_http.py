"""Personal knowledge endpoints share the workbench origin/session authorization."""
from knowledge_documents import KnowledgeError
from personal_knowledge import UPLOAD_BODY_LIMIT
from competition_workbench import WorkbenchError, WorkbenchConflict

PATHS = {'knowledge-state', 'knowledge-upload', 'knowledge-retry', 'knowledge-delete', 'knowledge-search', 'knowledge-source'}


def handle(handler, agent, kind, parsed, write):
    if kind not in PATHS: return False
    if parsed.query or write == (kind == 'knowledge-state'):
        raise WorkbenchError('知识库请求方法无效。')
    token = handler.token()
    session = agent.knowledge.session(token)

    def active(started, identity):
        with handler.server.guard:
            marker = ('knowledge-index', identity)
            if started: handler.server.active.add(marker)
            else: handler.server.active.discard(marker)

    try:
        if kind == 'knowledge-state':
            value = session.status()
        else:
            body = handler.body(limit=UPLOAD_BODY_LIMIT) if kind == 'knowledge-upload' else handler.body()
            if kind in ('knowledge-upload', 'knowledge-retry', 'knowledge-delete') and agent.is_active(token):
                raise WorkbenchConflict('智能体正在执行，请在本轮结束后更新知识库。')
            if kind == 'knowledge-upload':
                value = agent.knowledge.upload(token, body, active)
            elif kind in ('knowledge-retry', 'knowledge-delete'):
                if set(body) != {'document_id'} or not isinstance(body['document_id'], str):
                    raise KnowledgeError('资料编号无效。')
                if kind == 'knowledge-retry': value = agent.knowledge.retry(token, body['document_id'], active)
                else:
                    session.delete(body['document_id'])
                    value = session.status()
            elif kind == 'knowledge-search':
                if set(body) != {'query'}: raise KnowledgeError('检索字段无效。')
                value = {'source_kind': 'personal_knowledge', **session.search(body['query'])}
            else:
                if set(body) != {'source_id'}: raise KnowledgeError('引用字段无效。')
                value = {'source_kind': 'personal_knowledge', **session.source(body['source_id'])}
    except KnowledgeError as exc:
        raise WorkbenchError(str(exc)) from None
    handler.reply(200, {'data': value})
    return True
