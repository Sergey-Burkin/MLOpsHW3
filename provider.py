import json
import os
from hashlib import sha256
from pathlib import Path
from time import monotonic
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from prompts import PLAN, ANSWER

CONFIG = json.loads(Path('config.json').read_text())
BASE = os.getenv('LLM_URL', 'http://127.0.0.1:8000/v1')
MODEL = os.getenv('LLM_MODEL', CONFIG['model'])


class Plan(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operations: list[Literal['account', 'status', 'ticket', 'draft', 'knowledge', 'memory']] = Field(max_length=4)
    service: Literal['auth', 'upload', 'search']


def messages(prompt, context):
    return [{'role': 'system', 'content': prompt},
            {'role': 'user', 'content': json.dumps(context, ensure_ascii=False)}]


def generate(client, context, trace, planning=False):
    prompt = PLAN if planning else ANSWER
    payload = dict(model=MODEL, temperature=CONFIG['temperature'], max_tokens=CONFIG['max_tokens'],
                   messages=messages(prompt, context),
                   stream=True, stream_options={'include_usage': True})
    if MODEL == 'qwen-local':
        payload['chat_template_kwargs'] = {'enable_thinking': False}
    if planning:
        payload['response_format'] = {'type': 'json_schema', 'json_schema': {
            'name': 'plan', 'schema': Plan.model_json_schema()}}
    if sum(len(m['content'].encode()) for m in payload['messages']) > 10500:
        raise ValueError('input_limit')
    headers = {}
    if os.getenv('LLM_API_KEY'):
        headers['Authorization'] = 'Bearer ' + os.environ['LLM_API_KEY']
    for attempt in range(2):
        start = monotonic()
        span = dict(model=MODEL, phase='plan' if planning else 'answer', attempt=attempt,
                    prompt_version=sha256(prompt.encode()).hexdigest(),
                    context=context, temperature=payload['temperature'], max_tokens=payload['max_tokens'],
                    cost=None, cost_reason='price_unconfigured', state='running')
        trace.append(span)
        try:
            with client.stream('POST', BASE + '/chat/completions', json=payload, headers=headers) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line.startswith('data: '):
                        continue
                    if line == 'data: [DONE]':
                        if 'first' not in span:
                            raise ValueError('empty_generation')
                        span['state'] = 'completed'
                        return
                    event = json.loads(line[6:])
                    if event.get('usage'):
                        span['usage'] = event['usage']
                    for choice in event['choices']:
                        if choice.get('finish_reason') == 'length':
                            raise ValueError('output_limit')
                        text = choice['delta'].get('content')
                        if text:
                            span.setdefault('first', monotonic() - start)
                            yield text
                raise httpx.ReadError('truncated stream')
        except httpx.HTTPError as error:
            span['state'] = 'error'
            if isinstance(error, httpx.HTTPStatusError):
                span['status'] = error.response.status_code
                if span['status'] != 429 and span['status'] < 500:
                    raise
            if attempt or 'first' in span:
                raise
        finally:
            span['seconds'] = monotonic() - start
            if span['state'] == 'running':
                span['state'] = 'interrupted'
