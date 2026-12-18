"""Check the frozen comparison and fail closed on missing measurements."""
import sys
from pathlib import Path

from summarize import REPORTS, read_rows, summarize


def check():
    cases = {case['case_id']: case for split in ['eval', 'extra']
             for case in read_rows(Path(f'data/cases_{split}.jsonl'))}
    for config in ('baseline', 'candidate'):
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
        for row in rows:
            expected_service = cases[row['case']].get('expected_service')
            if not expected_service:
                continue
            drafts = [s['result'] for step in row['steps'] if 'turn' in step
                      for s in step['turn']['trace']['spans'] if s['phase'] == 'proposal']
            if not drafts or drafts[-1]['service_id'] != expected_service:
                yield f"{config} {row['case']} attempt {row['attempt']}: wrong or missing service"


if __name__ == '__main__':
    errors = list(check())
    for error in errors:
        print(error)
    sys.exit(bool(errors))
