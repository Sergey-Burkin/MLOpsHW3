import unittest

from grounding import checked_plan, direct_answer
from provider import Plan


class GroundingTest(unittest.TestCase):
    def setUp(self):
        self.plan = Plan(operations=['draft'], service='search')

    def test_action_and_service_validation(self):
        plan = checked_plan('Есть ли сейчас проблемы со входом?', self.plan)
        self.assertEqual(plan.operations, ['account', 'status'])
        self.assertEqual(plan.service, 'auth')
        self.assertEqual(checked_plan('Покажи T700', self.plan).operations, ['ticket'])
        self.assertNotIn('draft', checked_plan('Что такое публичная ссылка?', self.plan).operations)
        self.assertNotIn('draft', checked_plan('Измени описание', self.plan, False).operations)
        self.assertIn('draft', checked_plan('Исправь описание', self.plan, 'upload').operations)

    def test_changed_limit_and_inclusive_boundary(self):
        source = dict(document_id='updated_policy', version=9, text='Размер одного файла: Team — 2048 МиБ.')
        context = dict(question='Можно ли загрузить на Team 2 ГиБ?', sources=[source])
        self.assertIn('укладывается', direct_answer(context))
        source['text'] = 'Размер одного файла: Team — 1800 МиБ.'
        self.assertIn('превышает лимит на 248 МиБ', direct_answer(context))
        self.assertIn('[updated_policy v9]', direct_answer(context))
