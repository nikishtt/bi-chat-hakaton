"""Classify failures by the consequence visible to the shift manager."""
OUTCOMES={'correct':'Верный ответ','wrong_table':'Неверная таблица',
          'clarification':'Лишнее или неточное уточнение','failure':'Запрос не выполнен'}


def outcome(record):
    if record['passed']: return 'correct'
    if record.get('status')=='ready': return 'wrong_table'
    if record.get('status')=='clarify': return 'clarification'
    return 'failure'
