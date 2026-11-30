"""Explicit, evidence-bound ReAct decisions and result reviews, never private CoT."""
from contextlib import closing
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from career_agent_tools import CareerTools, definitions, BUSINESS_MODELS
from career_agent_business import CareerBusiness

PROTOCOL = 'react-v1'


class Record(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Decision(Record):
    purpose: str = Field(min_length=1, max_length=240, description='简短的行动目标摘要，不输出内部思维链。')
    evidence_ids: list[str] = Field(max_length=8, description='只引用已返回的observation_id或source_id；首次读取上下文可为空。')
    expected_result: str = Field(min_length=1, max_length=300, description='本次行动的可核对完成标准。')


class Reflection(Record):
    observation_id: str = Field(min_length=1, max_length=100)
    outcome: Literal['success', 'partial', 'empty', 'failed', 'waiting_user', 'uncertain']
    finding: str = Field(min_length=1, max_length=400, description='仅概括上一工具实际返回的事实、缺口或错误。')
    adjustment: Literal['continue', 'change_action', 'replan', 'ask_user', 'stop']
    next_step: str = Field(min_length=1, max_length=300, description='简短说明下一步怎样依据该结果调整。')


class Action(Record):
    name: str = Field(min_length=1, max_length=80)
    arguments: dict


class Step(Record):
    decision: Decision
    reflection: Reflection | None
    action: Action


class Finish(Record):
    summary: str = Field(min_length=1, max_length=6000)


def inline_schema(schema):
    """Inline local references so nested action schemas remain valid JSON Schema."""
    defs = schema.get('$defs', {})
    def expand(value):
        if isinstance(value, dict):
            if '$ref' in value:
                return expand(defs[value['$ref'].rsplit('/', 1)[-1]])
            return {k: expand(v) for k, v in value.items() if k != '$defs'}
        if isinstance(value, list): return [expand(v) for v in value]
        return value
    return expand(schema)


def react_definition(available):
    parameters = inline_schema(Step.model_json_schema())
    choices = []
    for item in available:
        tool = item['function']
        choices.append({'type': 'object', 'additionalProperties': False,
            'properties': {'name': {'type': 'string', 'const': tool['name'], 'description': tool['description']},
                           'arguments': inline_schema(tool['parameters'])}, 'required': ['name', 'arguments']})
    choices.append({'type': 'object', 'additionalProperties': False,
        'properties': {'name': {'type': 'string', 'const': 'finish', 'description': '复核最后结果后结束本轮，等待用户执行。'},
                       'arguments': inline_schema(Finish.model_json_schema())}, 'required': ['name', 'arguments']})
    parameters['properties']['action'] = {'oneOf': choices}
    return [{'type': 'function', 'function': {'name': 'react_step',
        'description': '执行一个ReAct步骤：先用reflection复核最新工具结果，再提供简短行动摘要并选择一个实际工具。首次reflection为null。每轮只调用一次；结束也必须选择finish。摘要仅是可核对的决策记录，不是内部思维链。',
        'parameters': parameters}}]


def outcome_of(result):
    if result.get('error') == 'user_answer_required' or result.get('waiting_for_user'):
        return 'waiting_user'
    if result.get('error'):
        if result.get('error') == 'business_result_unavailable' or 'unknown' in str(result.get('status', '')):
            return 'uncertain'
        return 'failed'
    if 'results' in result and not result['results']: return 'empty'
    if any(not item.get('found') for item in result.get('checks', [])): return 'partial'
    return 'success'


def source_ids(value):
    found = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('source_id', 'resource_id') and isinstance(item, str): found.add(item)
            else: found.update(source_ids(item))
    elif isinstance(value, list):
        for item in value: found.update(source_ids(item))
    return found


def run_react(owner, token, run_id, goal, feedback, user_answer, *, system, max_rounds, max_tools):
    from career_agent import encode
    settings = owner.model.settings()
    recorded = None
    if user_answer:
        if owner._is_cancelled(token, run_id):
            owner._finish(token, run_id, 'cancelled'); return
        recorded = CareerBusiness(owner, token, run_id).record_answer(user_answer)
        with owner.guard, closing(owner._open(token)) as conn, conn:
            owner._event(conn, run_id, 'user_interview_answer', recorded)
    memory = owner.recent_reviews(token, exclude_run=run_id)
    messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': encode({
        'protocol': PROTOCOL, 'goal': goal, 'latest_user_feedback': feedback,
        'latest_interview_answer': recorded, 'recent_execution_reviews': memory})}]
    tools = CareerTools(owner, token, run_id)
    last = None
    known_ids, attempts = {r['observation_id'] for r in memory}, {}
    saved_plan, uncertain_business, context_read = False, False, False
    waiting_for_answer = False
    needs_plan = True
    protocol_failures = 0
    for round_number in range(1, max_rounds + 1):
        if owner._is_cancelled(token, run_id):
            owner._finish(token, run_id, 'cancelled'); return
        capabilities = owner.model.status()
        available = definitions(include_business=owner.workbench.session_preparation is not None and capabilities.get('business_tools_supported', True),
            include_knowledge=capabilities.get('knowledge_tools_supported', True) and owner.knowledge.session(token).status()['ready_documents'] > 0)
        names = {t['function']['name'] for t in available}
        payload = owner.model.payload(messages, react_definition(available), settings)
        result = owner._call(token, run_id, payload, settings)
        if result is None or owner._is_cancelled(token, run_id):
            owner._finish(token, run_id, 'cancelled'); return
        choices = result.get('choices', [])
        if len(choices) != 1: raise ValueError('Invalid model choices')
        message = choices[0].get('message', {})
        calls = message.get('tool_calls') or []
        if message.get('role') != 'assistant' or choices[0].get('finish_reason') not in ('stop', 'tool_calls'):
            raise ValueError('Incomplete model response')
        if not calls:
            # Plain text cannot bypass the result review / completion checkpoint.
            protocol_failures += 1
            messages.append({'role': 'user', 'content': '尚未完成ReAct检查点。请只调用react_step：复核最新observation_id，再选择行动；结束使用action.name=finish。不要输出内部思维链。'})
            with owner.guard, closing(owner._open(token)) as conn, conn:
                owner._event(conn, run_id, 'react_control', {'round': round_number, 'error': 'structured_step_required'})
            if protocol_failures >= 3:
                owner._finish(token, run_id, 'limit_reached', error='模型连续未遵守ReAct步骤协议，已停止；未按这些回复执行工具。'); return
            continue
        if not isinstance(calls, list) or not 1 <= len(calls) <= 4: raise ValueError('Invalid calls')
        ids = [c.get('id') for c in calls]
        if any(not isinstance(i, str) or not 1 <= len(i) <= 200 for i in ids) or len(set(ids)) != len(ids):
            raise ValueError('Invalid call identity')
        if any(c.get('type') != 'function' or not isinstance(c.get('function'), dict) or
               c['function'].get('name') != 'react_step' or not isinstance(c['function'].get('arguments'), str) for c in calls):
            protocol_failures += 1
            messages.append({'role': 'user', 'content': '该回复未执行。只能调用当前声明的react_step函数，并提供JSON参数。'})
            with owner.guard, closing(owner._open(token)) as conn, conn:
                owner._event(conn, run_id, 'react_control', {'round': round_number, 'error': 'undeclared_function_rejected'})
            if protocol_failures >= 3:
                owner._finish(token, run_id, 'limit_reached', error='连续调用未声明函数，已停止且未执行这些动作。'); return
            continue
        # Ignore free-form assistant prose: only validated public step fields are recorded.
        messages.append({'role': 'assistant', 'content': None, 'tool_calls': calls})
        if len(calls) != 1:
            for call in calls:
                messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': encode({'error': 'serial_steps_required', 'message': '每次只能执行一个react_step，观察并复核结果后再选下一步；本批未执行。'})})
            protocol_failures += 1
            with owner.guard, closing(owner._open(token)) as conn, conn:
                owner._event(conn, run_id, 'react_control', {'round': round_number, 'error': 'serial_steps_required'})
            if protocol_failures >= 3:
                owner._finish(token, run_id, 'limit_reached', error='连续违反串行ReAct协议，未执行本批动作。'); return
            continue
        call = calls[0]
        step_id = f'{run_id}:{round_number}'
        error = None
        try:
            if call.get('function', {}).get('name') != 'react_step': raise ValueError('react_step_required')
            step = Step.model_validate_json(call['function']['arguments'])
            if last is None:
                if step.reflection is not None: raise ValueError('no_observation_to_review')
            else:
                review = step.reflection
                if review is None or review.observation_id != last['observation_id']:
                    raise ValueError('latest_observation_review_required')
                if review.outcome != last['outcome']:
                    raise ValueError('review_outcome_conflict')
                if last['outcome'] in ('empty', 'failed', 'partial') and review.adjustment == 'continue':
                    raise ValueError('adjustment_required')
                if review.adjustment == 'change_action' and step.action.name == 'finish':
                    raise ValueError('changed_action_required')
                if last['outcome'] == 'uncertain' and review.adjustment not in ('ask_user', 'stop', 'replan'):
                    raise ValueError('uncertain_result_no_retry')
            if set(step.decision.evidence_ids) - known_ids: raise ValueError('unknown_evidence_reference')
        except (ValidationError, ValueError, KeyError, TypeError) as exc:
            error = 'invalid_step_schema' if isinstance(exc, ValidationError) else str(exc)[:100]
        if error:
            protocol_failures += 1
            value = {'error': error, 'message': '该动作未执行。修正ReAct结构、最新结果编号和结果分类后再提交。',
                     'latest_observation': last, 'known_evidence_ids': sorted(known_ids)[-12:]}
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': encode(value)})
            with owner.guard, closing(owner._open(token)) as conn, conn:
                owner._event(conn, run_id, 'react_control', {'round': round_number, **value})
            if protocol_failures >= 3:
                owner._finish(token, run_id, 'limit_reached', error='模型连续未通过结果复核，已停止；未执行被拒绝的动作。'); return
            continue
        protocol_failures = 0
        name, arguments = step.action.name, step.action.arguments
        with owner.guard, closing(owner._open(token)) as conn, conn:
            if step.reflection:
                owner._event(conn, run_id, 'react_reflection', {'step_id': last['step_id'], **step.reflection.model_dump()})
            owner._event(conn, run_id, 'react_decision', {'step_id': step_id, 'round': round_number,
                'action_name': name, **step.decision.model_dump()})
        if step.reflection and step.reflection.adjustment == 'replan': needs_plan = True
        result = None
        if name == 'finish':
            try: final = Finish.model_validate(arguments)
            except ValidationError: result = {'error': 'invalid_finish', 'message': '结束时必须提供summary。'}
            if result is None and user_answer:
                report = owner.workbench.interview(token, user_answer['interview_id'])['interview'].get('report') or {}
                if report.get('review_status') == 'pending_candidate_review':
                    result = {'error': 'interview_review_required', 'message': '先复盘用户真实回答，再根据结果保存计划。'}
            if result is None and (not saved_plan or needs_plan):
                result = {'error': 'updated_plan_required', 'message': '先根据已复核的结果调用save_plan保存任务，再结束。'}
            if result is None:
                with owner.guard, closing(owner._open(token)) as conn, conn:
                    owner._event(conn, run_id, 'react_completed', {'step_id': step_id, 'reviewed_observation': last['observation_id']})
                owner._finish(token, run_id, 'waiting_user', summary=final.summary)
                return
        elif name not in names:
            result = {'error': 'unknown_tool', 'message': '请选择当前开放的工具。'}
        elif name != 'read_context' and not context_read:
            result = {'error': 'context_required', 'message': '先读取上下文。'}
        elif uncertain_business and name in BUSINESS_MODELS:
            result = {'error': 'uncertain_business_no_retry', 'message': '本轮已有业务结果未知，请保留回执并安排核对任务，不能重新派发业务。'}
        elif waiting_for_answer and name in BUSINESS_MODELS:
            result = {'error': 'real_answer_required', 'message': '本轮已经等待真实用户作答，请先保存准备任务并结束，不能继续业务派发。'}
        elif step.reflection and step.reflection.adjustment in ('ask_user', 'stop') and name in BUSINESS_MODELS:
            result = {'error': 'review_action_conflict', 'message': '复核要求等待或停止，不能继续派发业务请求。'}
        else:
            fingerprint = hashlib.sha256(encode({'name': name, 'arguments': arguments}).encode()).hexdigest()
            previous = attempts.get(fingerprint)
            if previous and previous['outcome'] in ('failed', 'empty', 'partial', 'uncertain'):
                result = {'error': 'repeated_failed_action', 'message': '相同未解决动作不原样重试，请修改参数、选择其他工具或调整任务。'}
            elif round_number > max_tools:
                owner._finish(token, run_id, 'limit_reached', error='本轮达到工具上限。'); return
            else:
                if owner._is_cancelled(token, run_id):
                    owner._finish(token, run_id, 'cancelled'); return
                with owner.guard, closing(owner._open(token)) as conn, conn:
                    owner._event(conn, run_id, 'tool_call', {'name': name, 'arguments': arguments, 'step_id': step_id})
                result = tools.execute(name, arguments)
                attempts[fingerprint] = {'outcome': outcome_of(result)}
                if name == 'read_context' and not result.get('error'): context_read = True
                if name in BUSINESS_MODELS: saved_plan, needs_plan = False, True
                if name == 'save_plan' and result.get('saved'): saved_plan, needs_plan = True, False
        if outcome_of(result) == 'uncertain': uncertain_business = True
        if outcome_of(result) == 'waiting_user': waiting_for_answer = True
        if len(encode(result)) > 22000:
            result = {'error': 'observation_too_large', 'message': '结果过长，请缩小查询范围。'}
        last = {'observation_id': f'OBS-{run_id[:8]}-{round_number}', 'step_id': step_id,
                'outcome': outcome_of(result), 'action_name': name}
        known_ids.add(last['observation_id']); known_ids.update(source_ids(result))
        with owner.guard, closing(owner._open(token)) as conn, conn:
            owner._event(conn, run_id, 'tool_result', {'name': name, 'result': result, 'step_id': step_id})
            owner._event(conn, run_id, 'react_observation', last)
        messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': encode({**result, '_react': last})})
    owner._finish(token, run_id, 'limit_reached', error='本轮达到8次决策上限，已保存行动、观察和结果复核。')
