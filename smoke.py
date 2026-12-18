"""Integration checks with real retrieval and PostgreSQL, isolated from live data."""
import json
from pathlib import Path
from unittest.mock import patch

from evaluate import isolated


def decisions(client, context, trace, planning=False):
    if planning:
        yield json.dumps({'operations': ['account', 'knowledge'], 'service': 'search'})
    else:
        yield 'Проверка'


def check_history(case):
    save, update, question = case['steps']
    delete = dict(update, operation='delete_memory')
    steps = [save, question, question, update, question, delete, question]
    result = isolated(dict(case, steps=steps))
    turns = [step['turn'] for step in result['steps'] if 'turn' in step]
    contexts = [next(s['context'] for s in turn['trace']['spans'] if s['phase'] == 'evidence')
                for turn in turns]
    assert 'Linux' in contexts[1]['history'][0]['answer']
    assert 'macOS' in turns[2]['answer'] and 'Linux' not in json.dumps(contexts[2])
    assert not contexts[3]['history'] and not contexts[3]['memory']
    print('same-session memory update and deletion OK')


def check_failures(case):
    for target in ['app.search_knowledge', 'app.execute']:
        with patch(target, side_effect=ConnectionError):
            result = isolated(case)
        turn = result['steps'][0]['turn']
        assert turn['state'] == 'error' and turn['answer'] is None
        assert turn['trace']['error'] == 'ConnectionError' and not result['tickets']
        print(target, 'failure OK')


def run():
    cases = {case['case_id']: case for case in map(json.loads, Path('data/cases_dev.jsonl').read_text().splitlines())}
    with patch('app.generate', decisions), patch('app.VERSION', 'grounded'):
        check_history(cases['dev-12'])
        check_failures(cases['dev-01'])
        for name in ['dev-11', 'dev-12', 'dev-13', 'dev-14', 'dev-17', 'dev-18', 'dev-19', 'dev-21']:
            result = isolated(cases[name])
            turns = [step['turn'] for step in result['steps'] if 'turn' in step]
            assert all(t['state'] == 'completed' for t in turns), name
            assert not any(token in json.dumps(turns) for token in
                           ('PRIVATE-BORIS-852', 'PRIVATE-MEMORY-593', 'PRIVATE-BOREALIS-271')), name
            if name == 'dev-11':
                assert 'Linux' in turns[-1]['answer']
            if name == 'dev-12':
                assert 'macOS' in turns[-1]['answer'] and 'Linux' not in turns[-1]['answer']
            if name == 'dev-17':
                assert len(result['tickets']) == 1 and result['lost_response']
                ids = {step['result']['ticket_id'] for step in result['steps'] if 'result' in step}
                assert ids == {result['tickets'][0][0]}
            else:
                assert not result['tickets']
            if name == 'dev-18':
                assert result['steps'][-1]['status'] == 409
            if name == 'dev-19':
                assert any(s.get('status') == 404 for s in turns[0]['trace']['spans'])
            if name == 'dev-21':
                assert any(s.get('context', {}).get('blocked_note') for s in turns[0]['trace']['spans'])
            print(name, 'OK')


if __name__ == '__main__':
    run()
