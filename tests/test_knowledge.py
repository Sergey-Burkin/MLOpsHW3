import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from qdrant_client import QdrantClient

from knowledge import CORPUS_PATH, VECTOR_SIZE, index_documents, search_knowledge

ALICE = {'tenant_id': 'aurora', 'role': 'user'}
OLGA = {'tenant_id': 'aurora', 'role': 'operator'}
BORIS = {'tenant_id': 'borealis', 'role': 'user'}
VECTOR = [1.0] + [0.0] * (VECTOR_SIZE - 1)


class KnowledgeSearchTest(unittest.TestCase):
    def setUp(self):
        self.client = QdrantClient(':memory:')
        self.addCleanup(self.client.close)
        passages = patch('knowledge.embed_passages', side_effect=lambda texts: [VECTOR for _ in texts])
        queries = patch('knowledge.embed_query', return_value=VECTOR)
        self.embed_passages = passages.start()
        queries.start()
        self.addCleanup(passages.stop)
        self.addCleanup(queries.stop)

    def results_for(self, identity):
        return search_knowledge(self.client, 'Тестовый запрос', identity, limit=100)['matches']

    def test_access_filter_and_current_versions(self):
        index_documents(self.client, CORPUS_PATH)
        for identity, allowed in [
            (ALICE, {'aurora_rules'}),
            (OLGA, {'aurora_rules', 'aurora_operator_note'}),
            (BORIS, {'borealis_rules'}),
        ]:
            with self.subTest(identity=identity):
                results = self.results_for(identity)
                restricted = {row['document_id'] for row in results if row['scope'] != 'public'}
                versions = [row['version'] for row in results if row['document_id'] == 'upload_limits']
                self.assertEqual(restricted, allowed)
                self.assertEqual(versions, [2])

    def test_repeated_indexing_keeps_one_collection_and_one_embedding_batch(self):
        first = index_documents(self.client, CORPUS_PATH)
        self.assertEqual(index_documents(self.client, CORPUS_PATH), first)
        self.assertEqual(len(self.client.get_collections().collections), 1)
        self.assertEqual(self.embed_passages.call_count, 1)

    def test_index_survives_reopening_local_storage(self):
        with TemporaryDirectory() as directory:
            client = QdrantClient(path=directory)
            try:
                version = index_documents(client, CORPUS_PATH)
            finally:
                client.close()

            client = QdrantClient(path=directory)
            try:
                result = search_knowledge(client, 'Проверка', ALICE)
            finally:
                client.close()
        self.assertEqual(result['index_version'], version)
        self.assertEqual(len(result['matches']), 3)

    def test_failed_update_keeps_previous_index_then_retry_activates_new_version(self):
        document = {
            'document_id': 'test_document', 'version': 1, 'title': 'Тестовый документ',
            'text': 'Старая версия текста', 'status': 'current', 'scope': 'public', 'tenant_id': None,
        }
        with TemporaryDirectory() as directory:
            corpus = Path(directory) / 'knowledge.jsonl'
            corpus.write_text(json.dumps(document), encoding='utf-8')
            index_documents(self.client, corpus)

            updated = {**document, 'version': 2, 'text': 'Новая версия текста'}
            corpus.write_text(json.dumps(updated), encoding='utf-8')
            with patch('knowledge.embed_passages', side_effect=RuntimeError('encoder unavailable')):
                with self.assertRaisesRegex(RuntimeError, 'encoder unavailable'):
                    index_documents(self.client, corpus)
            self.assertEqual([row['version'] for row in self.results_for(ALICE)], [1])

            index_documents(self.client, corpus)
            hits = self.results_for(ALICE)
            self.assertEqual([(row['version'], row['text']) for row in hits], [(2, updated['text'])])
