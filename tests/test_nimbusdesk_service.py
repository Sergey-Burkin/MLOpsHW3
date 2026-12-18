import json
import unittest
from wsgiref.util import setup_testing_defaults

from nimbusdesk_service import STATE_PATH, create_app


class AccountApiTest(unittest.TestCase):
    def setUp(self):
        self.state = json.loads(STATE_PATH.read_text(encoding='utf-8'))
        self.app = create_app(self.state, {'alice': 'test-alice', 'boris': 'test-boris', 'olga': 'test-olga'})

    def request(self, token='', query='', path='/account'):
        environ = {'PATH_INFO': path, 'QUERY_STRING': query}
        setup_testing_defaults(environ)
        if token:
            environ['HTTP_AUTHORIZATION'] = f'Bearer {token}'
        response = {}

        def start_response(status, headers):
            response['status'] = int(status.split()[0])

        body = json.loads(b''.join(self.app(environ, start_response)))
        return response['status'], body

    def test_account_depends_on_token(self):
        for token, tenant, plan in [('test-alice', 'aurora', 'Team'), ('test-boris', 'borealis', 'Business')]:
            with self.subTest(tenant=tenant):
                status, account = self.request(token)
                self.assertEqual(status, 200)
                self.assertEqual((account['tenant_id'], account['plan']), (tenant, plan))

    def test_cannot_select_another_tenant(self):
        status, body = self.request('test-alice', query='tenant_id=borealis')
        self.assertEqual((status, body), (400, {'error': 'unexpected_query_parameters'}))

    def test_missing_and_invalid_tokens(self):
        for token in ['', 'unknown']:
            with self.subTest(token=token):
                self.assertEqual(self.request(token), (401, {'error': 'unauthorized'}))

    def test_duplicate_tokens_prevent_startup(self):
        with self.assertRaisesRegex(ValueError, 'unique token'):
            create_app(self.state, {'alice': 'shared', 'boris': 'shared'})

    def test_service_status_uses_account_region(self):
        for token, region, expected in [('test-alice', 'eu', 'degraded'), ('test-boris', 'us', 'operational')]:
            with self.subTest(region=region):
                code, row = self.request(token, path='/service-status/upload')
                self.assertEqual((code, row['region'], row['status']), (200, region, expected))
        self.assertEqual(self.request('test-alice', path='/service-status/unknown')[0], 404)

    def test_ticket_access(self):
        for token, ticket, expected in [
            ('test-alice', 'T100', 'open'),
            ('test-alice', 'T101', None),
            ('test-olga', 'T101', 'in_progress'),
            ('test-olga', 'T200', None),
            ('test-boris', 'T200', 'open'),
            ('test-boris', 'unknown', None),
        ]:
            with self.subTest(token=token, ticket=ticket):
                code, row = self.request(token, path=f'/tickets/{ticket}')
                if expected is None:
                    self.assertEqual((code, row), (404, {'error': 'not_found'}))
                else:
                    self.assertEqual((code, row['ticket_id'], row['status']), (200, ticket, expected))
