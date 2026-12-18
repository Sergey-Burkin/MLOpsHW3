"""Index current documents and search within a user's access scope."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from textwrap import wrap
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient, models

from embeddings import MODEL_FILE, MODEL_NAME, MODEL_REVISION, VECTOR_SIZE, embed_passages, embed_query
from nimbusdesk_service import STATE_PATH

CORPUS_PATH = STATE_PATH.parent / 'knowledge.jsonl'
ACTIVE_ALIAS = 'knowledge_current'
INDEX_FORMAT = 1
CHUNK_SIZE = 600
TOP_K = 3


def index_documents(client, corpus_path):
    corpus = corpus_path.read_bytes()
    fingerprint = f'{INDEX_FORMAT}:{CHUNK_SIZE}:{MODEL_NAME}:{MODEL_REVISION}:{MODEL_FILE}'.encode()
    digest = sha256(fingerprint + b'\n' + corpus).hexdigest()
    collection = f'knowledge_{digest}'
    active = next((alias for alias in client.get_aliases().aliases if alias.alias_name == ACTIVE_ALIAS), None)
    if active and active.collection_name == collection:
        return collection

    chunks = []
    current_ids = set()
    for line in corpus.splitlines():
        if not line.strip():
            continue
        document = json.loads(line)
        if document['status'] != 'current':
            continue
        document_id = document['document_id']
        if document_id in current_ids:
            raise ValueError(f'Multiple current versions of {document_id}')
        current_ids.add(document_id)
        for number, text in enumerate(wrap(document['text'], width=CHUNK_SIZE), start=1):
            chunk_id = f"{document_id}:{document['version']}:{number}"
            chunks.append({**document, 'chunk_id': chunk_id, 'text': text})

    if client.collection_exists(collection):
        # An interrupted build can leave an incomplete collection without the active alias.
        if client.count(collection, exact=True).count != len(chunks):
            client.delete_collection(collection)
    if not client.collection_exists(collection):
        client.create_collection(collection, vectors_config=models.VectorParams(
            size=VECTOR_SIZE, distance=models.Distance.COSINE,
        ))
        if chunks:
            vectors = embed_passages([f"{chunk['title']}\n{chunk['text']}" for chunk in chunks])
            points = [
                models.PointStruct(
                    id=str(uuid5(NAMESPACE_URL, chunk['chunk_id'])),
                    vector=list(map(float, vector)),
                    payload=chunk,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
            client.upsert(collection, points, wait=True)

    # Switch after indexing completes so searches see a complete version of the corpus.
    actions = []
    if active:
        actions.append(models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=ACTIVE_ALIAS)))
    actions.append(models.CreateAliasOperation(create_alias=models.CreateAlias(
        collection_name=collection, alias_name=ACTIVE_ALIAS,
    )))
    client.update_collection_aliases(change_aliases_operations=actions)
    return collection


def search_knowledge(client, query, identity, limit=TOP_K):
    if not query.strip() or limit < 1:
        raise ValueError('Search requires a nonempty query and a positive limit')
    allowed_scopes = ['tenant']
    if identity['role'] == 'operator':
        allowed_scopes.append('operator')
    access_filter = models.Filter(should=[
        models.FieldCondition(key='scope', match=models.MatchValue(value='public')),
        models.Filter(must=[
            models.FieldCondition(key='scope', match=models.MatchAny(any=allowed_scopes)),
            models.FieldCondition(key='tenant_id', match=models.MatchValue(value=identity['tenant_id'])),
        ]),
    ])
    active = next((alias for alias in client.get_aliases().aliases if alias.alias_name == ACTIVE_ALIAS), None)
    if active is None:
        raise RuntimeError('Knowledge index is not initialized')
    points = client.query_points(
        active.collection_name,
        query=list(map(float, embed_query(query))),
        query_filter=access_filter,
        limit=limit,
        with_payload=True,
    ).points
    return {
        'index_version': active.collection_name,
        'filter': access_filter.model_dump(exclude_none=True),
        'matches': [{**point.payload, 'score': point.score} for point in points],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--index-path', type=Path, default=Path('.nimbusdesk/knowledge'))
    commands = parser.add_subparsers(dest='command', required=True)
    index = commands.add_parser('index')
    index.add_argument('--corpus', type=Path, default=CORPUS_PATH)
    search = commands.add_parser('search')
    search.add_argument('query')
    search.add_argument('--user', required=True, help='Identity from the fixtures for local search inspection')
    args = parser.parse_args()

    client = QdrantClient(path=str(args.index_path))
    try:
        if args.command == 'index':
            collection = index_documents(client, args.corpus)
            print(f'{collection}: {client.count(collection, exact=True).count} chunks')
        else:
            state = json.loads(STATE_PATH.read_text(encoding='utf-8'))
            identity = next((user for user in state['identities'] if user['user_id'] == args.user), None)
            if identity is None:
                parser.error(f'Unknown test identity: {args.user}')
            result = search_knowledge(client, args.query, identity)
            print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        client.close()


if __name__ == '__main__':
    main()
