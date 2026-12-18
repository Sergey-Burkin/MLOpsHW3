import json
import unittest
from unittest.mock import Mock, patch

import httpx

from agent import run_turn
from knowledge import CORPUS_PATH
from nimbusdesk_service import STATE_PATH, create_app


class AgentTest(unittest.TestCase):
    def setUp(self):
        state = json.loads(STATE_PATH.read_text())
        self.identity = next(row for row in state['identities'] if row['user_id'] == 'alice')
        app = create_app(state, {'alice': 'test-token'})
        self.service = httpx.Client(
            transport=httpx.WSGITransport(app=app), base_url='http://nimbusdesk',
            headers={'Authorization': 'Bearer test-token'},
        )
        self.addCleanup(self.service.close)

    def turn(self, decide, **options):
        return run_turn('Разрешён ли файл 1200 МиБ?', decide, self.service, None, self.identity, **options)

    def test_account_then_search_then_answer(self):
        documents = map(json.loads, CORPUS_PATH.read_text().splitlines())
        source = next(d for d in documents if d['document_id'] == 'upload_limits' and d['status'] == 'current')
        commands = iter(['get_account', 'search_knowledge', 'answer'])

        def decide(history, schema):
            action = next(commands)
            if action == 'get_account':
                return {'action': action}
            result = history[-1]['result']
            if action == 'search_knowledge':
                self.assertEqual(result['plan'], 'Team')
                return {'action': action, 'query': f"Размер файла {result['plan']}"}
            document = result['matches'][0]
            self.assertIn('Team — 1024 МиБ', document['text'])
            return {'action': action, 'text': f"Лимит превышен. [{document['document_id']} v{document['version']}]"}

        with patch('agent.search_knowledge', return_value={'matches': [source]}) as search:
            result = self.turn(decide)
        self.assertEqual(result['state'], 'completed')
        self.assertIn('[upload_limits v2]', result['text'])
        self.assertEqual([call['action'] for call in result['calls']], ['get_account', 'search_knowledge'])
        search.assert_called_once_with(None, 'Размер файла Team', self.identity)

    def test_invalid_commands_never_execute(self):
        for command in [{'action': 'get_account', 'tenant_id': 'borealis'}, {'action': 'unknown'},
                        {'action': 'get_ticket', 'ticket_id': '../account'}]:
            with self.subTest(command=command):
                self.assertEqual(self.turn(Mock(return_value=command)), {'state': 'invalid_command', 'calls': []})

    def test_repeat_and_step_limit(self):
        account = Mock(return_value={'action': 'get_account'})
        self.assertEqual(self.turn(account), {'state': 'repeated_call', 'calls': [{'action': 'get_account'}]})
        self.assertEqual(self.turn(account, max_steps=1)['state'], 'step_limit')

    def test_inaccessible_ticket_ends_turn(self):
        result = self.turn(Mock(return_value={'action': 'get_ticket', 'ticket_id': 'T200'}))
        self.assertEqual(result['state'], 'tool_error')
