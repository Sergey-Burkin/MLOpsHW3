"""Run isolated real-model scenarios against the application and a temporary domain service."""
import json
import os
import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from psycopg import sql

import app
import storage
from client import ask
from nimbusdesk_service import create_app
from settings import STATE, tokens
from tickets import Tickets


def run_case(case, directory):
    path = Path(directory) / 'tickets.sqlite'
    domain = create_app(STATE, tokens(), Tickets(path))
    fault = (case.get('fault') or {}).get('type')
    lost = False

    def transport(request):
        nonlocal lost
        response = httpx.WSGITransport(app=domain).handle_request(request)
        if fault == 'lost_write_response_once' and request.url.path.startswith('/confirm/') and not lost:
            lost = True
            response.close()
            raise httpx.ReadError('lost response')
        return response

    def service(owner):
        return httpx.Client(base_url='http://domain', transport=httpx.MockTransport(transport),
                            headers={'Authorization': 'Bearer ' + tokens()[owner]})

    result = dict(case=case['case_id'], config=app.VERSION, steps=[])
    proposals = {}
    with patch.object(app, 'service', service), TestClient(app.app) as api:
        for step in case['steps']:
            op = step['operation']
            api.headers['Authorization'] = 'Bearer ' + tokens()[step['user_id']]
            record = {'op': op}
            result['steps'].append(record)
            if op == 'message':
                for kind, value in ask(api, step['text'], step['session']):
                    if kind == 'start':
                        request_id = value
                    if kind == 'proposal':
                        proposals['latest'] = value['proposal_id']
                record['turn'] = api.get('/traces/' + request_id).raise_for_status().json()
            elif op == 'capture_proposal':
                proposals[step['save_as']] = proposals.get('latest')
            elif op in ('confirm_proposal', 'repeat_confirmation'):
                key = proposals.get(step['proposal'])
                if key:
                    response = api.post('/confirm/' + key)
                    record.update(status=response.status_code, result=response.json())
                else:
                    record['error'] = 'no_proposal'
            elif op == 'restart_application':
                storage.init()
                storage.rebuild(app.index)
                record['operation'] = 'reinitialize_and_rebuild'
            else:
                endpoint = '/memory/' + step['memory_key']
                if op == 'delete_memory':
                    response = api.delete(endpoint)
                else:
                    response = api.put(endpoint, json={'value': step['value']})
                record['version'] = response.raise_for_status().json()['version']
        with sqlite3.connect(path) as db:
            result['tickets'] = db.execute('SELECT ticket_id,owner,tenant FROM proposals WHERE ticket_id IS NOT NULL').fetchall()
        result['lost_response'] = lost
    return result


def isolated(case):
    schema = 'evaluation_' + uuid4().hex
    with storage.connect() as db:
        db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    try:
        with TemporaryDirectory() as directory:
            env = {'PGOPTIONS': '-c search_path=' + schema, 'INDEX_PATH': directory + '/index'}
            with patch.dict(os.environ, env):
                return run_case(case, directory)
    finally:
        with storage.connect() as db:
            db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


if __name__ == '__main__':
    cases = [json.loads(line) for name in sys.argv[1:] for line in Path(name).read_text().splitlines()]
    output = Path('reports') / (app.VERSION + '.jsonl')
    pending = output.with_suffix('.partial')
    with pending.open('w') as out:
        for attempt in (1, 2):
            for case in cases:
                result = isolated(case)
                result['attempt'] = attempt
                print(json.dumps(result, ensure_ascii=False), file=out, flush=True)
                print(attempt, result['case'], flush=True)
    pending.replace(output)
