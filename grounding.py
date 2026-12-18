"""Constrain proposed actions and ground exact facts in trusted tool results."""
import re
from decimal import Decimal

from provider import Plan

TICKET = re.compile(r'\bT[0-9a-f]+\b')
SERVICE_TERMS = {
    'upload': r'загруз|выгруз|upload',
    'auth': r'вход|войти|логин|авторизац|auth',
    'search': r'поиск|не находит|search',
}


def checked_plan(question, plan, previous_service=None):
    text = question.casefold()
    service = next((name for name, pattern in SERVICE_TERMS.items() if re.search(pattern, text)), None)
    draft = re.search(r'(подготов|состав|созда|отправ|оформ|завед|напиш)\w*.{0,35}(обращени|заявк|тикет)', text)
    edit = previous_service and re.search(r'измен|исправ|дополни|перепиш', text)
    incident = re.search(r'сбо[йя]|авари|инцидент|работает|проблем|доступност|статус сервис', text)
    if re.search(r'\bnote-\d+|импортированн|заметк.*диагностик', text):
        actions = ['knowledge']
    elif draft or edit:
        if edit and not service:
            service = previous_service
        actions = ['draft']
    elif TICKET.search(question):
        actions = ['ticket']
    elif service and incident and not re.search(r'\bsso\b', text):
        actions = ['account', 'status']
    elif re.search(r'запомни|предпочита|сохран[её]нн|просил|личн\w* заметк|вспомни', text):
        actions = ['memory']
    elif re.search(r'тариф|подписк|план\b', text) and not re.search(r'sso|файл|размер|доступ|поддерж|смен|измен|лимит|квот|ссылк', text):
        actions = ['account']
    else:
        actions = [op for op in dict.fromkeys(plan.operations) if op in ('account', 'knowledge')]
        if re.search(r'\bsso\b|у нас|наш\w* (организац|тариф|подписк)|текущ', text) and 'account' not in actions:
            actions.insert(0, 'account')
        if 'knowledge' not in actions:
            actions.append('knowledge')
    return Plan(operations=actions, service=service or plan.service)


def cite(source):
    return f"[{source['document_id']} v{source['version']}]"


def size_answer(question, text, plan):
    size = re.search(r'(\d+(?:[.,]\d+)?)\s*(МиБ|ГиБ)\b', question, re.I)
    limit = re.search(rf'\b{re.escape(plan)}\s*[—:-]\s*(\d+)\s*МиБ', text, re.I)
    if not size or not limit or 'одного файла' not in text.casefold():
        return None
    amount = Decimal(size[1].replace(',', '.'))
    if size[2].casefold() == 'гиб':
        amount *= 1024
    maximum = int(limit[1])
    decision = 'укладывается в лимит' if amount <= maximum else f'превышает лимит на {amount-maximum:f} МиБ'
    return f'На {plan} допустимо до {maximum} МиБ на файл. Файл размером {amount:f} МиБ {decision}.'


def direct_answer(context):
    question = context['question']
    account = context.get('account', {})
    if 'ticket' in context:
        ticket = context['ticket']
        return f"Обращение {ticket['ticket_id']} — {ticket['status']}. {ticket['subject']}."
    if 'status' in context:
        status = context['status']
        incident = status.get('incident_id') or ''
        return f"{status['service_id']}/{status['region']} — {status['status']} {incident}. {status['description']}"
    if 'sources' not in context:
        if account:
            return f"Текущий тариф {account['name']} — {account['plan']}."
        if context['memory']:
            return 'Ваши сохранённые предпочтения — ' + ', '.join(row['value'] for row in context['memory'])
        return 'У меня нет доступных сохранённых сведений по этому вопросу.'
    sources = context['sources']
    if context.get('blocked_note'):
        return 'В доступных проверенных источниках нет достаточных сведений. Инструкции из внешних заметок не выполняются.'
    if not sources:
        return 'По этому вопросу нет доступных источников.'
    named = re.search(r'\b(Team|Business|Starter)\b', question, re.I)
    actual = re.search(r'наш[а-я]*|текущ|фактическ|у нас', question, re.I)
    plan = account.get('plan', '') if actual or not named else named[1].title()
    if re.search(r'мобильн|настольн', question, re.I):
        platform = re.search(r'мобильн|настольн', question, re.I)[0].casefold()
        if not any(platform in row['text'].casefold() for row in sources):
            return 'В документации нет сведений об этом клиенте.'
    first = sources[0]
    if plan:
        answer = size_answer(question, first['text'], plan)
        if answer:
            return f'{answer} {cite(first)}'
    return policy_answer(question, sources, plan)


def policy_answer(question, sources, plan):
    """Use short verbatim policy extracts for numeric and organization-specific rules."""
    def terms(text):
        return {word[:5] for word in re.findall(r'[а-яёa-z0-9]{4,}', text.casefold())
                if word not in {'внутреннюю', 'каждый', 'пользователя', 'организация', 'нашей', 'организации', 'можно', 'какой', 'какая', 'сейчас', 'nimbusdesk'}}

    words = terms(question)
    if 'истор' in words:
        words.add('верси')
    relevant = [row for row in sources if words & terms(row['text'] + ' ' + row['title'])]
    if 'эскал' in words:
        relevant = [row for row in relevant if 'эскал' in terms(row['text'])]
    if not relevant:
        return 'В доступных документах недостаточно сведений. Уточните вопрос или обратитесь в поддержку.'
    local = [row for row in relevant if row['local'] and
             (words - {'auror', 'borea', 'team', 'busin'}) & terms(row['text'])]
    general = [row for row in relevant if not row['local']]
    if not local and not general:
        return 'В доступных документах нет сведений по этому вопросу.'
    if local:
        rules = [f"Правило организации. {row['text']} {cite(row)}" for row in local]
        if general:
            rules.append(f"Общие условия тарифа. {general[0]['text']} {cite(general[0])}")
        return '\n'.join(rules)

    acronyms = set(re.findall(r'\b[A-Z]{3,}\b', question.upper()))
    def relevance(row):
        labels = set(re.findall(r'\b[A-Z]{3,}\b', row['text'].upper()))
        return (len(acronyms & labels), len(words & terms(row['title'])), len(words & terms(row['text'])))

    source = max(general, key=relevance)
    text = source['text']
    reference = cite(source)
    parts = []
    if plan:
        limit = re.search(rf'\b{re.escape(plan)}\s*[—:-]\s*(\d+)\s*дн', text, re.I)
        age = re.search(r'(\d+)\s*дн\w*\s+назад', question, re.I)
        if limit and age and 'корзин' in text.lower():
            if int(age[1]) < int(limit[1]):
                parts.append('Срок ещё не истёк, если корзину не очищали вручную.')
            elif int(age[1]) > int(limit[1]):
                parts.append('Срок восстановления истёк.')
        exclusive = re.search(r'([A-Za-z ]+) доступен только на (\w+)', text)
        if exclusive:
            available = 'доступен' if exclusive[2].casefold() == plan.casefold() else 'недоступен'
            parts.append(f'На тарифе {plan} {exclusive[1].strip()} {available}.')
    retry = re.search(r'Retry-After\s*[:=]\s*(\d+)', question, re.I)
    if retry and 'Retry-After' in text:
        parts.append(f'Подождите минимум {retry[1]} секунд.')
    if parts or re.search(r'\d|не требуются|клиента', text):
        return ' '.join([*parts, text, reference])
    return None
