import {useEffect, useRef, useState} from 'react'
import {Button} from './ui/button'
import {Input} from './ui/input'
import {Textarea} from './ui/textarea'
import {fileBase64, knowledgeRequest} from '@/lib/knowledge-api.mjs'

const phases: Record<string, string> = {queued: '等待导入', parsing: '解析正文', preparing_model: '准备本地向量模型',
  embedding: '向量化中', indexing: '保存索引', ready: '已就绪', failed: '导入失败', interrupted: '导入曾中断',
  deleting: '正在删除', delete_failed: '删除待完成'}

export default function PersonalKnowledgePanel({token, initial, citations, running, onChange}: {
  token: string; initial: any; citations: any[]; running: boolean; onChange: (value: any) => void
}) {
  const [data, setData] = useState<any>(initial)
  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState(''), [text, setText] = useState('')
  const [query, setQuery] = useState(''), [matches, setMatches] = useState<any>(null)
  const [source, setSource] = useState<any>(null)
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('')
  const input = useRef<HTMLInputElement>(null)
  const callback = useRef(onChange)
  callback.current = onChange
  useEffect(() => {if (initial) setData(initial)}, [initial])
  const processing = Boolean(data?.processing_documents)
  useEffect(() => {
    let disposed = false
    async function refresh() {
      try {
        const value = await knowledgeRequest('knowledge-state', token)
        if (!disposed) {setData(value); callback.current(value)}
      } catch (e) {if (!disposed) setError((e as Error).message)}
    }
    void refresh()
    const timer = setInterval(() => {void refresh()}, processing ? 2000 : 15000)
    return () => {disposed = true; clearInterval(timer)}
  }, [token, processing])

  async function action(path: string, body?: any) {
    if (busy) return
    setBusy(true); setError(''); setNotice('')
    try {
      const value = await knowledgeRequest(path, token, body)
      if (value.documents) {setData(value); onChange(value)}
      return value
    } catch (e) {setError((e as Error).message)}
    finally {setBusy(false)}
  }

  async function upload(selected: File, pasted = false) {
    try {
      const content = await fileBase64(selected)
      const result = await action('knowledge-upload', {request_id: crypto.randomUUID(), file_name: selected.name, content_base64: content})
      if (result) {
        setNotice(result.reused ? '相同内容已存在，已复用原资料。' : '资料已接收，正在自动解析和向量化。')
        if (pasted) {setText(''); setTitle('')}
        else {setFile(null); if (input.current) input.current.value = ''}
      }
    } catch (e) {setError((e as Error).message)}
  }

  async function openSource(id: string) {
    const value = await action('knowledge-source', {source_id: id})
    if (value) setSource(value)
  }

  return <section className="agent-knowledge">
    <h3>个人知识库</h3>
    <p>当前求职准备专用 · 已就绪 {data?.ready_documents ?? 0} 份 · {data?.total_chunks ?? 0} 个片段</p>
    <p className="wb-muted">导入与向量化在本机完成。智能体使用资料时，检索到的相关片段会发送给当前配置的对话模型。</p>
    {error && <p role="alert" className="multi-error">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <details open={!data?.documents?.length}>
      <summary>添加资料</summary>
      <label>选择资料文件<Input ref={input} type="file" accept=".txt,.md,.pdf,.docx" disabled={busy || running}
        onChange={e => setFile(e.target.files?.[0] ?? null)}/></label>
      <p className="wb-muted">支持 TXT、Markdown、DOCX、文字型 PDF，单个最多8 MB。扫描件需先做OCR。同名文件更新版本，重复内容会复用。</p>
      <Button disabled={busy || running || !file} onClick={() => file && upload(file)}>上传并自动入库</Button>
      <details><summary>也可以粘贴文字</summary>
        <label>资料标题<Input value={title} maxLength={150} disabled={busy || running} onChange={e => setTitle(e.target.value)}/></label>
        <label>资料正文<Textarea value={text} maxLength={120000} disabled={busy || running} onChange={e => setText(e.target.value)}/></label>
        <Button disabled={busy || running || !text.trim()} onClick={() => upload(new File([text], (title.trim() || '个人笔记') + '.md', {type: 'text/markdown'}), true)}>保存文字并自动入库</Button>
      </details>
    </details>
    {data?.documents?.map((doc: any) => <article className="knowledge-document" key={doc.document_id}>
      <div><strong>{doc.file_name}</strong><span>第{doc.revision}版 · {phases[doc.status] ?? doc.status}{doc.status === 'ready' ? ` · ${doc.chunk_count}段` : ''}</span></div>
      {doc.error && <p>{doc.error}</p>}{doc.warnings?.map((warning: string) => <p key={warning}>{warning}</p>)}
      <div className="multi-actions">
        {['failed', 'interrupted'].includes(doc.status) && <Button variant="outline" disabled={busy || running}
          onClick={() => action('knowledge-retry', {document_id: doc.document_id})}>重试导入</Button>}
        <Button variant="ghost" disabled={busy || running} onClick={() => {
          if (window.confirm(`删除“${doc.file_name}”的正文和索引？历史回答中的引用不会自动撤回。`))
            void action('knowledge-delete', {document_id: doc.document_id})
        }}>{doc.status === 'delete_failed' ? '重试删除' : '删除资料'}</Button>
      </div>
    </article>)}
    {Boolean(data?.ready_documents) && <div className="knowledge-search">
      <label>检索我的资料<Input value={query} maxLength={500} disabled={busy} onChange={e => setQuery(e.target.value)} placeholder="例如：笔记中怎样处理接口重复提交？"/></label>
      <Button variant="outline" disabled={busy || !query.trim()} onClick={async () => {
        const value = await action('knowledge-search', {query})
        if (value) setMatches(value)
      }}>检索资料片段</Button>
    </div>}
    {matches && <section><h4>检索结果</h4><p>{matches.notice}</p>
      {matches.results.map((item: any) => <article className="knowledge-hit" key={item.source_id}>
        <strong>{item.file_name} · {item.location}</strong><p className="agent-preserve">{item.text}</p>
        <Button variant="ghost" disabled={busy} onClick={() => openSource(item.source_id)}>查看原文位置</Button>
      </article>)}
    </section>}
    {citations?.length > 0 && <details><summary>智能体本轮检索资料 · {citations.length}处</summary>
      {citations.map(item => <article className="knowledge-hit" key={item.source_id}>
        <strong>{item.file_name} · {item.location} · {item.cited ? '回答已引用' : '检索到的片段'}</strong>
        <p className="agent-preserve">{item.text}</p><small className="agent-preserve">{item.source_id}</small>
        <Button variant="ghost" disabled={busy} onClick={() => openSource(item.source_id)}>查看引用原文</Button>
      </article>)}
    </details>}
    {source && <section className="knowledge-source" aria-label="知识库原文片段">
      <div className="multi-actions"><h4>{source.found ? `${source.file_name} · ${source.location}` : '原文不可用'}</h4>
        <Button variant="ghost" onClick={() => setSource(null)}>收起原文</Button></div>
      {source.found ? <p className="agent-preserve">{source.context.slice(0, source.highlight_start)}<mark>{source.context.slice(source.highlight_start, source.highlight_end)}</mark>{source.context.slice(source.highlight_end)}</p> : <p>{source.message}</p>}
    </section>}
  </section>
}
