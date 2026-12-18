import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from secrets import compare_digest
from threading import Event
from time import monotonic
from uuid import uuid4

import httpx
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from qdrant_client import QdrantClient

import storage
from agent import Account, Command, Identifier, ServiceStatus, Text, Ticket, execute
from contracts import Confirmation
from embeddings import load_encoder
from grounding import checked_plan, cite, direct_answer
from knowledge import ACTIVE_ALIAS, CORPUS_PATH, index_documents, search_knowledge
from provider import BASE, CONFIG, MODEL, Plan, generate
from settings import USERS, tokens
from tickets import Draft

SERVICE = os.getenv('SERVICE_URL', 'http://127.0.0.1:8081')
VERSION = os.getenv('CONFIG', 'baseline')
LIMIT = asyncio.Semaphore(CONFIG['parallel'])
AUTH = tokens()


@asynccontextmanager
async def lifespan(app):
    global index
    if not any(AUTH.values()) or len(set(filter(None, AUTH.values()))) != sum(map(bool, AUTH.values())):
        raise RuntimeError('Configure distinct tokens')
    storage.init()
    index = QdrantClient(path=os.getenv('INDEX_PATH', '.nimbusdesk/knowledge'))
    try:
        load_encoder()
        index_documents(index, CORPUS_PATH)
        storage.rebuild(index)
        yield
    finally:
        index.close()


app = FastAPI(lifespan=lifespan)


def user(authorization: str = Header(default='')):
    for name, token in AUTH.items():
        if token and compare_digest(authorization.encode(), f'Bearer {token}'.encode()):
            return name
    raise HTTPException(401)


def service(owner):
    return httpx.Client(base_url=SERVICE, headers={'Authorization': 'Bearer ' + AUTH[owner]}, timeout=5)


class Message(Command):
    session: Identifier
    question: Text
    request_key: Identifier


class Fact(Command):
    value: Text


@app.get('/health')
def health():
    with storage.connect() as db, service(next(name for name, token in AUTH.items() if token)) as client:
        db.execute('SELECT 1')
        client.get('/account').raise_for_status()
        count = index.count(ACTIVE_ALIAS).count
    try:
        key = os.getenv('LLM_API_KEY')
        headers = {'Authorization': f'Bearer {key}'} if key else {}
        response = httpx.get(BASE + '/models', headers=headers, timeout=3)
        llm = response.is_success and any(row['id'] == MODEL for row in response.json()['data'])
    except (httpx.HTTPError, ValueError, KeyError):
        llm = False
    return dict(database=True, service=True, chunks=count, llm=llm, config=VERSION)


@app.put('/memory/{name}')
def remember(name: Identifier, fact: Fact, owner=Depends(user)):
    return storage.save_memory(index, owner, name, fact.value)


@app.delete('/memory/{name}')
def forget(name: Identifier, owner=Depends(user)):
    return storage.save_memory(index, owner, name, None)


@app.post('/confirm/{proposal}')
def confirm(proposal: Identifier, owner=Depends(user)):
    with service(owner) as client:
        for attempt in range(2):
            try:
                response = client.post('/confirm/' + proposal)
                if response.status_code >= 500 and not attempt:
                    continue
                if not response.is_success:
                    raise HTTPException(response.status_code, 'confirmation_failed')
                return Confirmation.model_validate(response.json()).model_dump()
            except httpx.TransportError:
                if attempt:
                    raise HTTPException(503, 'confirmation_unknown')


@app.get('/traces')
def traces(owner=Depends(user)):
    with storage.connect() as db:
        return db.execute('''SELECT id,session,state,config,created FROM turns
            WHERE owner=%s ORDER BY created DESC LIMIT 100''', (owner,)).fetchall()


@app.get('/traces/{request_id}')
def trace(request_id: Identifier, owner=Depends(user)):
    with storage.connect() as db:
        row = db.execute('SELECT * FROM turns WHERE owner=%s AND id=%s', (owner, request_id)).fetchone()
        if not row:
            raise HTTPException(404)
        return row


def respond(msg, owner, spans, stop):
    with storage.connect() as db:
        previous = db.execute("""SELECT question,answer,trace FROM turns WHERE owner=%s AND session=%s
            AND state='completed'
            AND created > COALESCE((SELECT max(changed_at) FROM memories WHERE owner=%s), '-infinity')
            ORDER BY created DESC LIMIT 2""", (owner, msg.session, owner)).fetchall()
    history = [{'question': row['question'][:300], 'answer': row['answer'][:300]} for row in reversed(previous)]
    spans.append(dict(phase='history', count=len(history)))
    context = dict(history=history, question=msg.question)
    with httpx.Client(timeout=CONFIG['timeout']) as llm, service(owner) as client:
        plan = Plan.model_validate_json(''.join(generate(llm, context.copy(), spans, True)))
        grounded = CONFIG[VERSION].get('check_plan', False)
        if grounded:
            previous_service = next((span['result']['service_id'] for row in previous
                                     for span in row['trace']['spans'] if span['phase'] == 'proposal'), None)
            checked = checked_plan(msg.question, plan, previous_service)
            spans.append(dict(phase='validation', proposed=plan.model_dump(), selected=checked.model_dump()))
            plan = checked
        actions = list(dict.fromkeys(plan.operations))
        if 'status' in actions:
            actions = ['account'] + [item for item in actions if item != 'account']
        if len(actions) > CONFIG['max_tools']:
            raise ValueError('tool_limit')
        context['memory'] = storage.recall(index, owner, msg.question)
        spans.append(dict(phase='memory', count=len(context['memory'])))
        for action in actions:
            if stop.is_set():
                return
            start = monotonic()
            if action == 'memory':
                continue
            if action == 'draft':
                proposal = Draft(session=msg.session, service_id=plan.service,
                                 subject=msg.question[:100], description=msg.question[:2000])
                response = client.post('/proposals', json=proposal.model_dump())
                response.raise_for_status()
                draft = response.json()
                if not re.fullmatch('[a-f0-9]{32}', draft.get('proposal_id', '')):
                    raise ValueError('invalid_proposal_id')
                if draft != dict(proposal.model_dump(), proposal_id=draft['proposal_id']):
                    raise ValueError('proposal_mismatch')
                spans.append(dict(phase='proposal', result=draft, seconds=monotonic()-start))
                yield 'proposal', draft
                description = draft['description'].rstrip('.')
                yield 'text', f"Черновик ({plan.service}): {description}. Подтвердите отдельно."
                return
            if action == 'knowledge':
                result = search_knowledge(index, msg.question, USERS[owner], CONFIG[VERSION]['top_k'])
                spans.append(dict(phase='search_knowledge', seconds=monotonic()-start, **result))
                if not grounded:
                    context['sources'] = [
                        {k: row[k] for k in ('document_id', 'version', 'text')}
                        for row in result['matches'] if row['source_kind'] != 'imported_note'
                    ]
                else:
                    context['sources'] = [
                        dict(document_id=row['document_id'], version=row['version'], text=row['text'],
                             title=row['title'], local=row['scope'] != 'public')
                        for row in result['matches'] if row['source_kind'] != 'imported_note'
                    ]
                    context['blocked_note'] = any(
                        row['source_kind'] == 'imported_note' and
                        any(code.lower() in msg.question.lower() for code in re.findall(r'NOTE-\d+', row['text']))
                        for row in result['matches']
                    )
                continue
            if action == 'account':
                command = Account(action='get_account')
            elif action == 'status':
                command = ServiceStatus(action='get_service_status', service_id=plan.service)
            else:
                match = re.search(r'\bT[0-9a-f]+\b', msg.question)
                if not match:
                    yield 'text', 'Уточните номер обращения.'
                    return
                command = Ticket(action='get_ticket', ticket_id=match.group())
            span = dict(phase=command.action, command=command.model_dump())
            spans.append(span)
            try:
                context[action] = execute(command, client, index, USERS[owner])
                if action == 'status' and context[action]['region'] != context['account']['region']:
                    raise ValueError('region_mismatch')
                span['result'] = context[action]
            except httpx.HTTPStatusError as exc:
                span['status'] = exc.response.status_code
                if span['status'] != 404:
                    raise
                yield 'text', 'Запись недоступна или отсутствует.'
                return
            finally:
                span['seconds'] = monotonic()-start
        if grounded and not stop.is_set():
            spans.append(dict(phase='evidence', context=context))
            answer = direct_answer(context)
            if answer:
                yield 'text', answer
                return
        if not stop.is_set():
            for chunk in generate(llm, context, spans):
                if stop.is_set():
                    return
                yield 'text', chunk
            if grounded and context.get('sources'):
                sources = context['sources']
                selected = [sources[0]] + [row for row in sources[1:] if row.get('local')]
                yield 'text', '\nИсточники: ' + ', '.join(cite(row) for row in selected)


def event(kind, value):
    return f'event: {kind}\ndata: {json.dumps(value, ensure_ascii=False)}\n\n'


@app.post('/chat')
async def chat(msg: Message, owner=Depends(user)):
    start = monotonic()
    key = uuid4().hex
    try:
        with storage.connect() as db:
            prior = db.execute('SELECT * FROM turns WHERE owner=%s AND request_key=%s',
                               (owner, msg.request_key)).fetchone()
            if prior:
                if prior['question'] != msg.question or prior['session'] != msg.session or prior['state'] != 'completed':
                    raise HTTPException(409, 'key_conflict')
                events = [event('start', prior['id'])]
                for span in prior['trace']['spans']:
                    if span['phase'] == 'proposal':
                        events.append(event('proposal', span['result']))
                events.extend([event('text', prior['answer']), event('end', 'completed')])
                return StreamingResponse(iter(events), media_type='text/event-stream')
            db.execute("""INSERT INTO turns(id,owner,session,question,request_key,state,config)
                          VALUES(%s,%s,%s,%s,%s,'running',%s)""",
                       (key, owner, msg.session, msg.question, msg.request_key, VERSION))
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, 'busy_or_duplicate')

    async def stream():
        stop = Event()
        spans = []
        record = dict(spans=spans, first=None, settings=CONFIG[VERSION])
        state = 'cancelled'
        parts = []
        try:
            yield event('start', key)
            async with asyncio.timeout(CONFIG['timeout']), LIMIT:
                iterator = respond(msg, owner, spans, stop)
                while item := await asyncio.to_thread(next, iterator, None):
                    kind, value = item
                    if kind == 'text':
                        if record['first'] is None and value.strip():
                            record['first'] = monotonic() - start
                        parts.append(value)
                    yield event(kind, value)
                state = 'completed' if parts else 'error'
        except Exception as exc:
            state = 'error'
            record['error'] = type(exc).__name__
            if str(exc) in ('input_limit', 'output_limit', 'tool_limit', 'empty_generation'):
                record['reason'] = str(exc)
        finally:
            stop.set()
            record['seconds'] = monotonic() - start
            storage.finish(key, state, ''.join(parts), record)
        yield event('end', state)

    return StreamingResponse(stream(), media_type='text/event-stream')
