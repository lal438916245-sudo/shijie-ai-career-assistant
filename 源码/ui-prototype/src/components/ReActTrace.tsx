const outcomes: Record<string,string> = {success:'已完成', partial:'部分支持', empty:'未找到结果', failed:'执行失败', waiting_user:'等待真实作答', uncertain:'结果未知'}
const adjustments: Record<string,string> = {continue:'继续推进', change_action:'修正行动', replan:'调整任务', ask_user:'等待用户核对', stop:'停止推进'}

export default function ReActTrace({trace, runId, toolNames}: {trace: any[]; runId?: string; toolNames: Record<string,string>}) {
  const events = (trace ?? []).filter(e => e.run_id === runId)
  const decisions = events.filter(e => e.kind === 'react_decision')
  const controls = events.filter(e => e.kind === 'react_control')
  return <section className="agent-react" aria-label="ReAct执行过程">
    <h3>ReAct 执行过程</h3>
    <p className="wb-muted">行动摘要 → 工具执行 → 观察结果 → 结果复核 → 调整下一步。展示可核对的决策摘要和返回结果。</p>
    {!decisions.length && <p>开始后，每一步的执行结果及调整会显示在这里。</p>}
    {controls.length > 0 && <p role="status">有 {controls.length} 次步骤未通过协议校验，对应动作未执行。</p>}
    {decisions.length > 0 && <details open><summary>本轮步骤 · {decisions.length} 步</summary>
      {decisions.map(event => {
        const step = event.content
        const observation = events.find(e => e.kind === 'react_observation' && e.content.step_id === step.step_id)?.content
        const review = events.find(e => e.kind === 'react_reflection' && e.content.step_id === step.step_id)?.content
        const finished = events.some(e => e.kind === 'react_completed' && e.content.step_id === step.step_id)
        return <article className="react-step" key={step.step_id}>
          <h4>第 {step.round} 步 · {step.action_name === 'finish' ? '结束并等待执行' : toolNames[step.action_name] ?? step.action_name}</h4>
          <p><strong>行动目标</strong>　{step.purpose}</p>
          <p><strong>预期结果</strong>　{step.expected_result}</p>
          {observation && <p><strong>实际结果</strong>　{outcomes[observation.outcome] ?? observation.outcome} <small>{observation.observation_id}</small></p>}
          {review && <div className="react-review"><p><strong>结果复核</strong>　{review.finding}</p>
            <p><strong>{adjustments[review.adjustment] ?? review.adjustment}</strong>　{review.next_step}</p></div>}
          {!review && observation && <p className="wb-muted">此结果尚未完成复核，后续行动需先通过复核。</p>}
          {finished && <p>最后一项结果已复核，本轮结束。</p>}
        </article>
      })}
    </details>}
  </section>
}
