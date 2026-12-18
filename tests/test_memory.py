import unittest
from array import array
from unittest.mock import patch
from uuid import uuid4

from qdrant_client import QdrantClient, models

from storage import VECTOR_SIZE, recall, upsert_memory


class MemoryTest(unittest.TestCase):
    def test_owner_filter_and_stale_version(self):
        index = QdrantClient(':memory:')
        self.addCleanup(index.close)
        index.create_collection('memory', vectors_config=models.VectorParams(
            size=VECTOR_SIZE, distance=models.Distance.COSINE))
        vector = array('f', [1.0] * VECTOR_SIZE)
        with patch('storage.embed_passages', side_effect=lambda texts: iter([vector])):
            for owner in ('alice', 'boris'):
                upsert_memory(index, dict(owner=owner, id=uuid4(), version=1, value='Linux'))
        with patch('storage.connect') as connect, patch('storage.embed_query', return_value=vector):
            db = connect.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = None
            self.assertEqual(recall(index, 'alice', 'OS'), [])
            db.execute.assert_called_once()
            query, arguments = db.execute.call_args.args
            self.assertIn('NOT deleted', query)
            self.assertIn('version=%s', query)
            self.assertEqual(arguments[1:], ('alice', 1))
