import unittest

from agent import Account, ServiceStatus, Ticket
from contracts import validate_result
from settings import STATE, USERS


class ResultValidationTest(unittest.TestCase):
    def test_domain_cannot_supply_a_different_owner(self):
        ticket = next(t for t in STATE['tickets'] if t['user_id'] == 'anton')
        command = Ticket(action='get_ticket', ticket_id=ticket['ticket_id'])
        with self.assertRaisesRegex(ValueError, 'ticket_owner'):
            validate_result(command, ticket, USERS['alice'])
        valid = validate_result(command, ticket, USERS['olga'])
        self.assertEqual(valid['ticket_id'], ticket['ticket_id'])

    def test_wrong_organization_and_service(self):
        with self.assertRaisesRegex(ValueError, 'account_scope'):
            validate_result(Account(action='get_account'), STATE['accounts'][1], USERS['alice'])
        with self.assertRaisesRegex(ValueError, 'service_mismatch'):
            validate_result(ServiceStatus(action='get_service_status', service_id='auth'),
                            STATE['service_statuses'][0], USERS['alice'])
