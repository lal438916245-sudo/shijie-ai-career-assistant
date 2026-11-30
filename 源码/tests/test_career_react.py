"""ReAct reviews must change control flow, not merely decorate a transcript."""
from contextlib import closing
from copy import deepcopy
import json

from test_career_agent import setup, tool, request, wait, plan_from_context, reply
from career_agent import CareerAgent
from career_agent_tools import CareerTools, definitions
from career_react import react_definition
from react_provider import react_message


def edited(body, message, change):
    wrapped = react_message(message, body)
    step = json.loads(wrapped['tool_calls'][0]['function']['arguments'])
    change(step)
    wrapped['tool_calls'][0]['function']['arguments'] = json.dumps(step, ensure_ascii=False)
    return wrapped


def test_empty_retrieval_review_changes_query_then_plan(setup, monkeypatch):
    agent, token, calls, decisions = setup
    queries = []
    def search(_self, args):
        queries.append(args.query)
        return {'results': [] if len(queries) == 1 else [{'source_id': 'NOTE-1', 'text': '先手算未匹配行。'}]}
    monkeypatch.setattr(CareerTools, 'search_resources', search)
    def revise(body):
        previous = json.loads(body['messages'][-1]['content'])
        assert previous['_react']['outcome'] == 'empty' and not previous['results']
        return tool('search_resources', {'query': 'LEFT JOIN 未匹配行'})
    decisions.extend([tool('read_context', {}), tool('search_resources', {'query': '太宽泛'}), revise,
                      plan_from_context, {'role': 'assistant', 'content': '依据笔记，先手算未匹配行。'}])
    run = request(); agent.start(token, run); state = wait(agent, token, run['request_id'])
    assert state['runs'][0]['status'] == 'waiting_user'
    assert queries == ['太宽泛', 'LEFT JOIN 未匹配行']
    trace = state['react']['trace']
    assert any(e['kind'] == 'react_reflection' and e['content']['outcome'] == 'empty' and e['content']['adjustment'] == 'change_action' for e in trace)
    assert any(e['kind'] == 'react_completed' for e in trace)
    assert len(calls) == 5


def test_false_success_review_cannot_execute_next_action(setup, monkeypatch):
    agent, token, _, decisions = setup
    queries = []
    monkeypatch.setattr(CareerTools, 'search_resources', lambda _self, args: queries.append(args.query) or {'results': []})
    def lie(body):
        return edited(body, tool('search_resources', {'query': '不应执行'}), lambda step: step['reflection'].update(outcome='success'))
    decisions.extend([tool('read_context', {}), tool('search_resources', {'query': '无结果'}), lie,
                      plan_from_context, {'role': 'assistant', 'content': '检索未命中，改为基础练习。'}])
    run = request(); agent.start(token, run); state = wait(agent, token, run['request_id'])
    assert state['runs'][0]['status'] == 'waiting_user'
    assert queries == ['无结果']
    assert any(e['kind'] == 'react_control' and e['content']['error'] == 'review_outcome_conflict' for e in state['react']['trace'])


def test_same_failed_action_is_not_reexecuted(setup, monkeypatch):
    agent, token, _, decisions = setup
    sent = []
    monkeypatch.setattr(CareerTools, 'search_resources', lambda _self, args: sent.append(args.query) or {'error': 'not_available'})
    decisions.extend([tool('read_context', {}), tool('search_resources', {'query': '原请求'}), tool('search_resources', {'query': '原请求'}),
                      plan_from_context, {'role': 'assistant', 'content': '已安排替代任务。'}])
    run = request(); agent.start(token, run); state = wait(agent, token, run['request_id'])
    assert sent == ['原请求'] and state['runs'][0]['status'] == 'waiting_user'
    assert any(e['kind'] == 'tool_result' and e['content']['result'].get('error') == 'repeated_failed_action' for e in state['events'])


def test_foreign_evidence_and_missing_final_review_are_rejected(setup):
    agent, token, _, decisions = setup
    def foreign(body):
        return edited(body, plan_from_context(body), lambda step: step['decision'].update(evidence_ids=['OBS-other-session']))
    def finish_without_review(body):
        return edited(body, {'role': 'assistant', 'content': '不得提前结束'}, lambda step: step.update(reflection=None))
    decisions.extend([tool('read_context', {}), foreign, plan_from_context, finish_without_review,
                      {'role': 'assistant', 'content': '最终结果已复核，等待执行。'}])
    run = request(); agent.start(token, run); state = wait(agent, token, run['request_id'])
    assert state['runs'][0]['summary'] == '最终结果已复核，等待执行。'
    errors = {e['content']['error'] for e in state['react']['trace'] if e['kind'] == 'react_control'}
    assert errors == {'unknown_evidence_reference', 'latest_observation_review_required'}
    assert state['plan_version'] == 1


def test_blocked_feedback_requires_actual_task_change(setup):
    agent, token, _, decisions = setup
    decisions.extend([tool('read_context', {}), plan_from_context, {'role': 'assistant', 'content': '先执行任务。'}])
    first = request(); agent.start(token, first); state = wait(agent, token, first['request_id'])
    task = state['tasks'][0]
    def unchanged(body):
        message = plan_from_context(body)
        args = json.loads(message['tool_calls'][0]['function']['arguments'])
        args['tasks'][0]['title'] = '只改标题'
        message['tool_calls'][0]['function']['arguments'] = json.dumps(args)
        return message
    def fix(body):
        assert json.loads(body['messages'][-1]['content'])['error'] == 'blocked_plan_unchanged'
        return plan_from_context(body, '先画出逐行配对')
    decisions.extend([tool('read_context', {}), unchanged, fix, {'role': 'assistant', 'content': '先手算，暂不写SQL。'}])
    second = request({'task_id': task['task_id'], 'status': 'blocked', 'content': '不会SQL连接语法，需要前置练习。'})
    agent.start(token, second); state = wait(agent, token, second['request_id'])
    assert state['runs'][0]['status'] == 'waiting_user'
    assert state['tasks'][0]['action'] != task['action'] and state['plan_version'] == 3


def test_private_provider_reasoning_not_persisted_and_reviews_restore(setup):
    agent, token, _, decisions = setup
    complete = agent.model.complete
    def with_private(*args, **kwargs):
        result = complete(*args, **kwargs)
        result['choices'][0]['message']['reasoning_content'] = 'PRIVATE-REASONING-SENTINEL'
        return result
    agent.model.complete = with_private
    decisions.extend([tool('read_context', {}), plan_from_context, {'role': 'assistant', 'content': '等待执行。'}])
    run = request(); agent.start(token, run); state = wait(agent, token, run['request_id'])
    with closing(agent._open(token)) as conn:
        assert all('PRIVATE-REASONING-SENTINEL' not in row[0] for row in conn.execute('select response from calls where response is not null'))
    restored = CareerAgent(agent.workbench, model=agent.model, enabled=True)
    assert restored.snapshot(token)['react'] == state['react']
    assert restored.recent_reviews(token) and restored.context(token)['recent_execution_reviews']


def test_unstructured_completion_cannot_bypass_tools_and_stops(setup):
    agent, token, calls, _ = setup
    sent = []
    def plain(*_args, **_kwargs):
        sent.append(1)
        return reply({'role': 'assistant', 'content': '声称已执行但没有结构化动作'})
    agent.model.complete = plain
    run = request(); agent.start(token, run); state = wait(agent, token, run['request_id'])
    assert len(sent) == 3 and state['runs'][0]['status'] == 'limit_reached'
    assert not state['tasks'] and not any(e['kind'] == 'tool_call' for e in state['events'])


def test_schema_and_gateway_support_native_react_envelope():
    from judge_gateway import validate_agent_messages
    tools = react_definition(definitions(include_business=True, include_knowledge=True))
    schema = tools[0]['function']['parameters']
    assert '$ref' not in json.dumps(schema)
    assert len(schema['properties']['action']['oneOf']) == 11
    validate_agent_messages({'tools': tools, 'tool_choice': 'auto', 'messages': [{'role': 'user', 'content': 'test'}]})
