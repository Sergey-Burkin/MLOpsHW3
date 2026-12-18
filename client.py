import argparse
import json
from uuid import uuid4

import httpx

from settings import tokens


def client(user):
    return httpx.Client(base_url='http://127.0.0.1:8082', timeout=90,
                        headers={'Authorization': 'Bearer ' + tokens()[user]})


def ask(api, question, session, key=None):
    body = dict(question=question, session=session, request_key=key or uuid4().hex)
    with api.stream('POST', '/chat', json=body) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith('event: '):
                kind = line[7:]
            elif line.startswith('data: '):
                yield kind, json.loads(line[6:])


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--user', default='alice')
    parser.add_argument('--session', default='demo')
    parser.add_argument('action', choices=['ask', 'confirm', 'remember', 'forget', 'trace', 'list'])
    parser.add_argument('value', nargs='?', default='')
    parser.add_argument('--name', default='preference')
    args = parser.parse_args()
    with client(args.user) as api:
        if args.action == 'ask':
            for kind, value in ask(api, args.value, args.session):
                if kind == 'text':
                    print(value, end='', flush=True)
                else:
                    print(f'\n{kind} {value}')
        else:
            if args.action == 'confirm':
                response = api.post('/confirm/' + args.value)
            elif args.action == 'remember':
                response = api.put('/memory/' + args.name, json={'value': args.value})
            elif args.action == 'forget':
                response = api.delete('/memory/' + args.name)
            else:
                response = api.get('/traces' + ('/' + args.value if args.action == 'trace' else ''))
            print(json.dumps(response.json(), ensure_ascii=False, indent=2))
