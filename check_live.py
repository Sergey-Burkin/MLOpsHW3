"""Exercise the running SSE API in a fresh session without creating tickets."""
import json
from time import monotonic, sleep
from uuid import uuid4

from client import ask, client


def main():
    session = uuid4().hex
    question = 'Какой тариф у нашей организации?'
    with client('alice') as api:
        stream = ask(api, question, session)
        kind, interrupted = next(stream)
        assert kind == 'start'
        try:
            body = dict(session=session, question=question, request_key=uuid4().hex)
            busy = api.post('/chat', json=body)
            assert busy.status_code == 409, 'expected a conflict while the first turn was running'
        finally:
            stream.close()

        deadline = monotonic() + 10
        while monotonic() < deadline:
            turn = api.get('/traces/' + interrupted).raise_for_status().json()
            if turn['state'] != 'running':
                break
            sleep(0.1)
        assert turn['state'] == 'cancelled' and turn['answer'] is None

        key = uuid4().hex
        original = list(ask(api, question, session, key))
        assert original[-1] == ('end', 'completed')
        request_id = original[0][1]
        replay = list(ask(api, question, session, key))
        assert replay[0] == ('start', request_id)
        assert replay[-1] == ('end', 'completed')
        texts = [''.join(value for kind, value in events if kind == 'text') for events in (original, replay)]
        assert texts[0] == texts[1] and texts[0].strip()
        conflict = api.post('/chat', json=dict(session=session, question='Другой вопрос', request_key=key))
        assert conflict.status_code == 409
        saved = api.get('/traces/' + request_id).raise_for_status().json()
        history = next(s for s in saved['trace']['spans'] if s['phase'] == 'history')
        assert history['count'] == 0
        print(json.dumps(dict(config=saved['config'], cancelled=interrupted, busy=busy.status_code,
                              history=history['count'], replayed=request_id, conflict=conflict.status_code),
                         indent=2))


if __name__ == '__main__':
    main()
