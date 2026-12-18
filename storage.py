import os
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from qdrant_client import models

from embeddings import VECTOR_SIZE, embed_passages, embed_query


def connect():
    return psycopg.connect(host=os.getenv('DB_HOST', '127.0.0.1'), port=os.getenv('DB_PORT', '55433'),
                           dbname='nimbus', user='postgres', password=os.environ['DB_PASSWORD'],
                           row_factory=dict_row, connect_timeout=3)


def init():
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS turns (
            id text PRIMARY KEY, owner text, session text, request_key text, question text,
            state text, answer text, config text, trace jsonb, created timestamptz DEFAULT now(),
            UNIQUE(owner,request_key))""")
        db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS busy_dialog
                      ON turns(owner,session) WHERE state='running'""")
        db.execute("""CREATE TABLE IF NOT EXISTS memories (
            id uuid PRIMARY KEY, owner text, name text, value text, version integer, deleted boolean,
            UNIQUE(owner,name))""")
        db.execute("""ALTER TABLE memories ADD COLUMN IF NOT EXISTS
                      changed_at timestamptz NOT NULL DEFAULT now()""")
        db.execute("UPDATE turns SET state='interrupted' WHERE state='running'")


def save_memory(index, owner, name, value):
    with connect() as db:
        row = db.execute("""INSERT INTO memories (id,owner,name,value,version,deleted) VALUES (%s,%s,%s,%s,1,%s)
            ON CONFLICT(owner,name) DO UPDATE SET value=excluded.value, version=memories.version+1,
            deleted=excluded.deleted, changed_at=now() RETURNING *""", (uuid4(), owner, name, value, value is None)).fetchone()
        if value is not None:
            upsert_memory(index, row)
    return row


def upsert_memory(index, row):
    vector = next(embed_passages([row['value']]))
    payload = {'owner': row['owner'], 'version': row['version']}
    index.upsert('memory', [models.PointStruct(id=str(row['id']), vector=vector.tolist(), payload=payload)])


def rebuild(index):
    if index.collection_exists('memory'):
        index.delete_collection('memory')
    index.create_collection('memory', vectors_config=models.VectorParams(size=VECTOR_SIZE, distance=models.Distance.COSINE))
    with connect() as db:
        for row in db.execute('SELECT * FROM memories WHERE NOT deleted'):
            upsert_memory(index, row)


def recall(index, owner, query):
    condition = models.FieldCondition(key='owner', match=models.MatchValue(value=owner))
    hits = index.query_points('memory', query=embed_query(query).tolist(),
                              query_filter=models.Filter(must=[condition]), limit=5).points
    facts = []
    with connect() as db:
        for hit in hits:
            row = db.execute("""SELECT name,value,version FROM memories
                WHERE id=%s AND owner=%s AND version=%s AND NOT deleted""",
                (hit.id, owner, hit.payload['version'])).fetchone()
            if row:
                facts.append(row)
    return facts


def finish(request_id, state, answer, trace):
    with connect() as db:
        db.execute("UPDATE turns SET state=%s,answer=%s,trace=%s WHERE id=%s AND state='running'",
                   (state, answer if state == 'completed' else None, Jsonb(trace), request_id))
