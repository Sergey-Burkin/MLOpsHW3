"""HTTP API for the NimbusDesk fixture data."""

import json
import os
from settings import STATE_PATH, STATE, tokens
from tickets import Draft, Tickets
from secrets import compare_digest
from wsgiref.simple_server import make_server




def create_app(state, tokens, storage=None):
    accounts = {account['tenant_id']: account for account in state['accounts']}
    statuses = {(row['region'], row['service_id']): row for row in state['service_statuses']}
    tickets = {ticket['ticket_id']: ticket for ticket in state['tickets']}
    identities = [
        (tokens[identity['user_id']].encode(), identity)
        for identity in state['identities']
        if tokens.get(identity['user_id'])
    ]
    if not identities:
        raise ValueError('Set at least one NIMBUSDESK_TOKEN_<USER_ID>')
    if len({token for token, _ in identities}) != len(identities):
        raise ValueError('Assign a unique token to each user')

    def app(environ, start_response):
        headers = [('Content-Type', 'application/json'), ('Cache-Control', 'no-store')]
        scheme, _, credential = environ.get('HTTP_AUTHORIZATION', '').partition(' ')
        identity = None
        if scheme.lower() == 'bearer':
            credential_bytes = credential.encode()
            identity = next(
                (identity for token, identity in identities if compare_digest(token, credential_bytes)),
                None,
            )

        path = environ['PATH_INFO']
        resource, _, item_id = path.removeprefix('/').partition('/')
        item_route = resource in {'service-status', 'tickets'} and item_id and '/' not in item_id
        write = path == '/proposals' or (resource == 'confirm' and item_id and '/' not in item_id)
        method = 'POST' if write else 'GET'
        if path != '/account' and not item_route and not write:
            status, body = '404 Not Found', {'error': 'not_found'}
        elif environ['REQUEST_METHOD'] != method:
            status, body = '405 Method Not Allowed', {'error': 'method_not_allowed'}
            headers.append(('Allow', method))
        elif identity is None:
            status, body = '401 Unauthorized', {'error': 'unauthorized'}
            headers.append(('WWW-Authenticate', 'Bearer'))
        elif environ['QUERY_STRING']:
            status, body = '400 Bad Request', {'error': 'unexpected_query_parameters'}
        elif write and storage is None:
            status, body = '503 Service Unavailable', {'error': 'storage_unavailable'}
        elif write:
            try:
                length = int(environ.get('CONTENT_LENGTH') or 0)
                if resource == 'confirm' and length == 0:
                    status, body = storage.confirm(identity, item_id)
                elif path == '/proposals' and 0 < length <= 16384:
                    draft = Draft.model_validate_json(environ['wsgi.input'].read(length))
                    if (accounts[identity['tenant_id']]['region'], draft.service_id) not in statuses:
                        raise ValueError('unknown service')
                    status, body = '201 Created', storage.propose(identity, draft)
                else:
                    raise ValueError('unexpected body')
            except ValueError:
                status, body = '400 Bad Request', {'error': 'invalid_request'}
        else:
            account = accounts[identity['tenant_id']]
            if resource == 'account':
                result = account
            elif resource == 'service-status':
                result = statuses.get((account['region'], item_id))
            else:
                result = tickets.get(item_id) or (storage.get(item_id) if storage else None)
                if result and (result['tenant_id'] != identity['tenant_id'] or
                               (identity['role'] != 'operator' and result['user_id'] != identity['user_id'])):
                    result = None
            if result is None:
                status, body = '404 Not Found', {'error': 'not_found'}
            else:
                status, body = '200 OK', result

        start_response(status, headers)
        return [json.dumps(body, ensure_ascii=False).encode()]

    return app


if __name__ == '__main__':
    storage = Tickets(os.getenv('TICKET_DB', '.nimbusdesk/tickets.sqlite'))
    with make_server(os.getenv('BIND_HOST', '127.0.0.1'), 8081, create_app(STATE, tokens(), storage)) as server:
        server.serve_forever()
