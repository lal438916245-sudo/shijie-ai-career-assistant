const reads = new Set(['knowledge-state'])
const writes = new Set(['knowledge-upload', 'knowledge-retry', 'knowledge-delete', 'knowledge-search', 'knowledge-source'])

export async function knowledgeRequest(path, token, body, transport = fetch) {
  if (!/^[0-9a-f]{64}$/.test(token) || !(body === undefined ? reads : writes).has(path)) throw Error('知识库请求无效。')
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 30000)
  try {
    const response = await transport('/api/live/workbench/' + path, {
      method: body === undefined ? 'GET' : 'POST', cache: 'no-store', signal: controller.signal,
      headers: {'X-CP-Session': token, ...(body === undefined ? {} : {'Content-Type': 'application/json'})},
      ...(body === undefined ? {} : {body: JSON.stringify(body)})
    })
    const value = await response.json()
    if (!response.ok) throw Error(value.error || '知识库操作未完成。')
    if (value.data?.source_kind !== 'personal_knowledge') throw Error('知识库响应来源无效。')
    return value.data
  } catch (error) {
    if (error.name === 'AbortError') throw Error('操作结果暂未确认，请重新读取资料列表；重复上传相同内容会复用。')
    throw error
  } finally {clearTimeout(timer)}
}

export function fileBase64(file) {
  if (!file || !file.size || file.size > 8 * 1024 * 1024) return Promise.reject(Error('文件须大于0且不超过8 MB。'))
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1])
    reader.onerror = () => reject(Error('文件读取失败，请重新选择。'))
    reader.readAsDataURL(file)
  })
}
