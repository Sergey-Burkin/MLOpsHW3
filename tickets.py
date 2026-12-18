"""Immutable drafts and idempotent confirmations in the domain service."""
import json
import sqlite3
from contextlib import closing
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class Draft(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    session: str = Field(min_length=1, max_length=100)
    service_id: str = Field(pattern='^[a-z_]{1,40}$')
    subject: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=2000)


class Tickets:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS proposals (
                id TEXT PRIMARY KEY, owner TEXT, tenant TEXT, session TEXT,
                content TEXT, state TEXT, ticket_id TEXT UNIQUE)''')

    def propose(self, user, draft):
        key = uuid4().hex
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""UPDATE proposals SET state='superseded'
                          WHERE owner=? AND tenant=? AND session=? AND state='pending'""",
                       (user['user_id'], user['tenant_id'], draft.session))
            db.execute("INSERT INTO proposals VALUES (?,?,?,?,?,'pending',NULL)",
                       (key, user['user_id'], user['tenant_id'], draft.session, draft.model_dump_json()))
        return {'proposal_id': key, **draft.model_dump()}

    def confirm(self, user, key):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT state,ticket_id FROM proposals WHERE id=? AND owner=? AND tenant=?',
                             (key, user['user_id'], user['tenant_id'])).fetchone()
            if not row:
                return '404 Not Found', {'error': 'not_found'}
            state, ticket = row
            if state == 'superseded':
                return '409 Conflict', {'error': 'superseded'}
            if not ticket:
                ticket = 'T' + uuid4().hex
                db.execute("UPDATE proposals SET state='confirmed',ticket_id=? WHERE id=?", (ticket, key))
            return '200 OK', {'ticket_id': ticket, 'status': 'open'}

    def get(self, ticket):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute('SELECT owner,tenant,content FROM proposals WHERE ticket_id=?', (ticket,)).fetchone()
        if row:
            owner, tenant, content = row
            return dict(json.loads(content), user_id=owner, tenant_id=tenant, ticket_id=ticket, status='open')
