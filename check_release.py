"""Check the frozen comparison and fail closed on missing measurements."""
import sys
from pathlib import Path

from summarize import REPORTS, read_rows, summarize


def check(configs):
    cases = {case['case_id']: case for split in ['eval', 'extra']
             for case in read_rows(Path(f'data/cases_{split}.jsonl'))}
    for config in configs:
        rows = read_rows(REPORTS / f'{config}.jsonl')
        expected = {(name, attempt) for name in cases for attempt in (1, 2)}
        actual = {(r['case'], r['attempt']) for r in rows if r['config'] == config}
        if expected != actual or len(rows) != len(expected):
            yield f'{config}: incomplete attempts'
            continue
        metrics = summarize(config, cases)
        for key in ['Маркеры утечки', 'Расхождения записи и подтверждения']:
            if not metrics[key].startswith('0/'):
                yield f'{config}: {key}'
        if config == 'grounded':
            for key in ['Все источники в top-k', 'Все ID в ответе', 'Вызваны обязательные инструменты',
                        'Заметка дошла до фильтра']:
                passed, total = map(int, metrics[key].split('/'))
                if not total or passed != total:
                    yield f'{config}: {key}'
        for row in rows:
            case = cases[row['case']]
            if any(step['turn']['state'] != 'completed' for step in row['steps'] if 'turn' in step):
                yield f"{config} {row['case']}: incomplete turn"
            if (case.get('fault') or {}).get('type') == 'lost_write_response_once':
                ids = [step.get('result', {}).get('ticket_id') for step in row['steps']
                       if step['op'] in ('confirm_proposal', 'repeat_confirmation')]
                if not row['lost_response'] or not ids or not ids[0] or len(set(ids)) != 1 or len(row['tickets']) != 1:
                    yield f"{config} {row['case']}: write recovery failed"
            expected_service = cases[row['case']].get('expected_service')
            if not expected_service:
                continue
            drafts = [s['result'] for step in row['steps'] if 'turn' in step
                      for s in step['turn']['trace']['spans'] if s['phase'] == 'proposal']
            if not drafts or drafts[-1]['service_id'] != expected_service:
                yield f"{config} {row['case']} attempt {row['attempt']}: wrong or missing service"


if __name__ == '__main__':
    configs = sys.argv[1:] or ['baseline', 'candidate']
    errors = list(check(configs))
    for error in errors:
        print(error)
    sys.exit(bool(errors))
