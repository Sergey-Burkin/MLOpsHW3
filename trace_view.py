"""Read a live request or the saved turns of one evaluation attempt."""
import argparse
import json
from pathlib import Path

from client import client


def show(turn):
    trace = turn['trace']
    print(turn['id'], turn['config'], turn['state'])
    print('Вопрос:', turn['question'])
    if not trace:
        print('Нет завершённой трассы')
        return
    print(f"Всего {trace['seconds']:.3f} с")
    if trace['first'] is not None:
        print(f"До первого текста {trace['first']:.3f} с")
    for span in trace['spans']:
        duration = f"{span['seconds'] * 1000:7.1f} мс" if 'seconds' in span else '         —'
        print(duration, span['phase'], span.get('state', ''), span.get('status', ''))
        if 'usage' in span:
            usage = span['usage']
            print('   ', span['model'], 'токены вход/выход', usage['prompt_tokens'], usage['completion_tokens'])
        if 'selected' in span:
            print('    План модели', span['proposed'])
            print('    После проверки', span['selected'])
        for match in span.get('matches', []):
            print(f"    {match['chunk_id']}  {match['score']:.3f}  {match['title']}")
    print('Ответ:', turn['answer'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('identifier')
    parser.add_argument('--config', choices=['baseline', 'candidate', 'grounded'])
    parser.add_argument('--attempt', type=int, choices=[1, 2], default=1)
    parser.add_argument('--user', default='alice')
    args = parser.parse_args()
    if args.config:
        path = Path('reports') / f'{args.config}.jsonl'
        rows = map(json.loads, path.read_text().splitlines())
        row = next((r for r in rows if r['case'] == args.identifier and r['attempt'] == args.attempt), None)
        if not row:
            parser.error('Сценарий не найден')
        for step in row['steps']:
            if 'turn' in step:
                show(step['turn'])
            else:
                print(step)
        print('Потеря ответа:', row['lost_response'], 'Записи:', row['tickets'])
    else:
        with client(args.user) as api:
            show(api.get('/traces/' + args.identifier).raise_for_status().json())
