import json
import unittest

import httpx

from provider import generate


class ProviderTest(unittest.TestCase):
    def test_retry_before_first_text(self):
        for failure in (429, 503, 'timeout'):
            spans = []

            def handle(request):
                if len(spans) == 1:
                    if failure == 'timeout':
                        raise httpx.ReadTimeout('simulated')
                    return httpx.Response(failure)
                data = json.dumps({'choices': [{'delta': {'content': 'ok'}}]})
                return httpx.Response(200, text=f'data: {data}\n\ndata: [DONE]\n\n')

            with self.subTest(failure=failure), httpx.Client(transport=httpx.MockTransport(handle)) as api:
                self.assertEqual(list(generate(api, {}, spans)), ['ok'])
                self.assertEqual([span['state'] for span in spans], ['error', 'completed'])

    def test_no_retry_after_partial_generation(self):
        data = json.dumps({'choices': [{'delta': {'content': 'partial'}}]})
        transport = httpx.MockTransport(lambda req: httpx.Response(200, text=f'data: {data}\n\n'))
        spans = []
        with httpx.Client(transport=transport) as api:
            output = generate(api, {}, spans)
            self.assertEqual(next(output), 'partial')
            with self.assertRaises(httpx.ReadError):
                next(output)
        self.assertEqual(len(spans), 1)
