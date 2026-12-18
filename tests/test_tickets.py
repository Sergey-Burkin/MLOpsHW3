import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

import httpx

from nimbusdesk_service import create_app
from settings import STATE
from tickets import Tickets


class TicketTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = directory.name + '/tickets.db'
        self.draft = dict(session='s1', service_id='upload', subject='Файл', description='Загрузка прервалась')
        self.client = self.connect()

    def connect(self):
        app = create_app(STATE, {'alice': 'alice', 'anton': 'anton'}, Tickets(self.path))
        client = httpx.Client(transport=httpx.WSGITransport(app=app), base_url='http://service',
                              headers={'Authorization': 'Bearer alice'})
        self.addCleanup(client.close)
        return client

    def propose(self):
        return '/confirm/' + self.client.post('/proposals', json=self.draft).json()['proposal_id']

    def test_owner_content_and_replacement(self):
        old = self.propose()
        self.draft['description'] = 'Новая версия'
        new = self.propose()
        self.assertEqual(self.client.post(old).status_code, 409)
        self.assertEqual(self.client.post(new, headers={'Authorization': 'Bearer anton'}).status_code, 404)
        self.assertEqual(self.client.post(new, json=self.draft).status_code, 400)
        ticket = self.client.post(new).json()['ticket_id']
        self.assertEqual(self.client.get('/tickets/' + ticket).json()['description'], 'Новая версия')

    def test_lost_response_restart_and_race(self):
        path = self.propose()
        self.client.post(path).raise_for_status()
        client = self.connect()
        with ThreadPoolExecutor(4) as pool:
            ids = list(pool.map(lambda _: client.post(path).json()['ticket_id'], range(8)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(self.client.post(path).json()['ticket_id'], ids[0])
