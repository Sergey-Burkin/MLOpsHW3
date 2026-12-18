import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from uuid import uuid4

from client import ask, client

QUESTIONS = ['Какой у нас тариф?', 'Сколько дней хранится корзина на Team?', 'Покажи статус T100.']


def measure(number):
    with client('alice') as api:
        question = QUESTIONS[number % len(QUESTIONS)]
        result = dict(question=question, first=None, chars=0, state='error')
        start = monotonic()
        try:
            for kind, value in ask(api, question, uuid4().hex):
                if kind == 'text':
                    if value.strip() and result['first'] is None:
                        result['first'] = monotonic() - start
                    result['chars'] += len(value)
                elif kind == 'start':
                    result['id'] = value
                elif kind == 'end':
                    result['state'] = value
        except Exception as error:
            result['error'] = type(error).__name__
        result['seconds'] = monotonic() - start
        return result


if __name__ == '__main__':
    config, level = sys.argv[1], int(sys.argv[2])
    with client('alice') as api:
        assert api.get('/health').json()['config'] == config
    warmup = measure(0)
    start = monotonic()
    with ThreadPoolExecutor(level) as pool:
        rows = list(pool.map(measure, range(30)))
    result = dict(config=config, concurrency=level, warmup=warmup, rows=rows, seconds=monotonic()-start)
    Path(f'reports/load-{config}-{level}.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
