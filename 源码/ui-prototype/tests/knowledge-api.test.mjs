import test from 'node:test'
import assert from 'node:assert/strict'
import {knowledgeRequest, fileBase64} from '../src/lib/knowledge-api.mjs'

test('personal knowledge preserves session, methods and provenance', async () => {
  const requests = []
  const transport = async (url, options) => {
    requests.push({url, options})
    return {ok: true, json: async () => ({data: {source_kind: 'personal_knowledge'}})}
  }
  const token = 'a'.repeat(64)
  await knowledgeRequest('knowledge-state', token, undefined, transport)
  await knowledgeRequest('knowledge-upload', token, {request_id: 'one', content_base64: 'dGVzdA=='}, transport)
  assert.equal(requests[0].options.method, 'GET')
  assert.equal(requests[1].options.method, 'POST')
  assert.equal(requests[1].options.headers['X-CP-Session'], token)
  assert.equal(JSON.parse(requests[1].options.body).content_base64, 'dGVzdA==')
  await assert.rejects(knowledgeRequest('knowledge-state', 'invalid', undefined, transport))
  await assert.rejects(knowledgeRequest('knowledge-state', token, {}, transport))
  await assert.rejects(knowledgeRequest('knowledge-source', token, {}, async () => ({ok: true, json: async () => ({data: {source_kind: 'other'}})})), /来源无效/)
})

test('uncertain imports are not automatically sent twice and file size is bounded', async () => {
  let calls = 0
  await assert.rejects(knowledgeRequest('knowledge-upload', 'b'.repeat(64), {}, async () => {
    calls++; throw Object.assign(Error('timeout'), {name: 'AbortError'})
  }), /重新读取/)
  assert.equal(calls, 1)
  await assert.rejects(fileBase64({size: 0}))
  await assert.rejects(fileBase64({size: 8 * 1024 * 1024 + 1}))
})
