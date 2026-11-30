import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtemp,writeFile,rm,mkdir} from 'node:fs/promises'
import {resolve,join} from 'node:path'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {build} from 'vite'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

test('ReAct trace shows observed failure, adjustment and pending review for the current run',async()=>{
 const root=fileURLToPath(new URL('..',import.meta.url));const cache=join(root,'node_modules','.cache')
 await mkdir(cache,{recursive:true});const dir=await mkdtemp(join(cache,'react-trace-'))
 try{
  const result=await build({root,configFile:resolve(root,'vite.config.ts'),logLevel:'silent',build:{ssr:resolve(root,'src/components/ReActTrace.tsx'),write:false,minify:false}})
  const output=Array.isArray(result)?result[0].output:result.output
  const entry=join(dir,'trace.mjs');await writeFile(entry,output.find(x=>x.type==='chunk'&&x.isEntry).code)
  const {default:Trace}=await import(pathToFileURL(entry))
  const event=(kind,content,run_id='current')=>({kind,content,run_id})
  const trace=[event('react_decision',{step_id:'s1',round:1,action_name:'search',purpose:'查找原文',expected_result:'找到证据'}),
   event('react_observation',{step_id:'s1',observation_id:'OBS-1',outcome:'empty'}),
   event('react_reflection',{step_id:'s1',finding:'首次检索没有命中',adjustment:'change_action',next_step:'缩短关键词重新查找'}),
   event('react_decision',{step_id:'s2',round:2,action_name:'search',purpose:'换一个检索词',expected_result:'找到相关片段'}),
   event('react_observation',{step_id:'s2',observation_id:'OBS-2',outcome:'success'}),
   event('react_decision',{step_id:'other',purpose:'另一轮的记录'},'other')]
  const html=renderToStaticMarkup(React.createElement(Trace,{trace,runId:'current',toolNames:{search:'检索资料'}}))
  assert.match(html,/未找到结果|首次检索没有命中/);assert.match(html,/修正行动|缩短关键词重新查找/)
  assert.match(html,/此结果尚未完成复核/);assert.doesNotMatch(html,/另一轮的记录/)
  const empty=renderToStaticMarkup(React.createElement(Trace,{trace:[],runId:'none',toolNames:{}}))
  assert.match(empty,/开始后/)
 } finally {await rm(dir,{recursive:true,force:true})}
})
