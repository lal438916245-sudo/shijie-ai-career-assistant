"""HTTP fixture adapter: actual ReAct envelope, deterministic public summaries."""
import copy
import json
import uuid


def react_message(message, body):
    if message.get('tool_calls') and message['tool_calls'][0]['function']['name'] == 'react_step': return message
    calls = message.get('tool_calls') or []
    assert len(calls) <= 1, 'ReAct business actions must be serial'
    if calls:
        action = {'name': calls[0]['function']['name'], 'arguments': json.loads(calls[0]['function']['arguments'])}
    else:
        action = {'name': 'finish', 'arguments': {'summary': message.get('content') or '本轮已结束。'}}
    previous = next((json.loads(m['content']).get('_react') for m in reversed(body['messages'])
                     if m['role'] == 'tool' and json.loads(m['content']).get('_react')), None)
    reflection = None
    if previous:
        outcome = previous['outcome']
        adjustment = ('replan' if action['name'] == 'save_plan' else 'ask_user' if outcome == 'uncertain' else
                      'change_action' if outcome in ('failed', 'empty', 'partial') else 'continue')
        reflection = {'observation_id': previous['observation_id'], 'outcome': outcome,
            'finding': '已检查工具实际返回的状态、缺口和证据。', 'adjustment': adjustment,
            'next_step': '依据结果选择下一项操作，失败时修正行动，等待真实用户执行。'}
    step = {'decision': {'purpose': '执行' + action['name'] + '以推进当前准备目标。',
                'evidence_ids': [previous['observation_id']] if previous else [], 'expected_result': '获得可核对的返回结果或保存具体任务。'},
            'reflection': reflection, 'action': action}
    return {'role': 'assistant', 'content': None, 'tool_calls': [{'id': 'call_' + uuid.uuid4().hex,
        'type': 'function', 'function': {'name': 'react_step', 'arguments': json.dumps(step, ensure_ascii=False)}}]}


def action_names(body):
    return [json.loads(m['tool_calls'][0]['function']['arguments'])['action']['name']
            for m in body['messages'] if m['role'] == 'assistant' and m.get('tool_calls')]
