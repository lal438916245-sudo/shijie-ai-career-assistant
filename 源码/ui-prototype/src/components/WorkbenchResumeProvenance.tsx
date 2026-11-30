import {Sparkles,FileCheck2} from 'lucide-react'

export default function WorkbenchResumeProvenance({report}:{report:any}){
 const real=report.model_application?.simulated===false
 const personal=Boolean(report.personal_input_profile)&&!real
 const origin=report.result_provenance
 return <section className={'wbd-provenance '+(real?'is-real':'is-fixed')} aria-label="本份简历结果来源">
  <div className="wbd-origin-heading">{real?<Sparkles size={18}/>:<FileCheck2 size={18}/>}<strong>{real?'真实模型结果 · 已核对采用':personal?'个人资料 · 本地建议':'固定演示建议'}</strong></div>
  <p>{real?'本份修改由真实模型生成，已逐条核对并保存为正式简历版本。':personal?(report.model_application?'本次修改来自已核对采用的SDK本地替身，未调用真实模型；仍需本人核实原文与证据。':'基于用户自己的简历和本会话记录整理，不调用模型；当前仅提供排版与补证建议。'):'本份建议为人工编写的固定示例，用于体验原文对照和证据流程。'}</p>
  {real&&origin&&<div className="wbd-origin-facts"><span>{origin.provider} · {origin.model}</span><span>{new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',dateStyle:'short',timeStyle:'short'}).format(new Date(origin.generated_at))} 北京时间</span><span>历史调用 {origin.requests} 次 · {origin.usage.total_tokens.toLocaleString('zh-CN')} tokens</span><span>平台费用核对：小于 0.01 元，未提供精确值</span></div>}
  <div className="wbd-evidence-origin"><span>简历修改：<strong>{real?'真实模型生成':personal?'本地规则整理':'固定演示'}</strong></span><span>原简历、学习成果、考核、复测与面试：<strong>{personal?'用户原文与作答；参考练习和评分为本地替身':'固定虚构演示'}</strong></span></div>
  {real&&origin?.missing_evidence?.length>0&&<details><summary>仍需补充的材料（{origin.missing_evidence.length}项）</summary><ul>{origin.missing_evidence.map((text:string)=><li key={text}>{text}</li>)}</ul></details>}
 </section>
}
