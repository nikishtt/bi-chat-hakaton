"""Translate a bounded analytical plan into one parameterized SQLite query."""
import json
import re
from dataclasses import dataclass
from datetime import date
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from engine import SCOPE, execute_query
from comparison_scope import EXTENSIONS, METRICS, verify_coverage
from report_intent import REASONS, report_plan
from workshop import MACHINES, SHIFT_COUNT, WEEK_SHIFTS


@dataclass(frozen=True)
class Query:
    last_shifts: int = 5
    shift_id: int | None = None
    shift_type: str | None = None
    area: str | None = None
    machine: str | None = None
    metrics: tuple = ()
    group: tuple = ()
    comparison: str | None = None
    below_plan: bool = False
    deviation_filter: tuple | None = None
    duration: tuple | None = None
    order: str | None = None
    limit: int | None = None
    order_status: str | None = None
    shift_date: str | None = None
    week: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    second_from: str | None = None
    second_to: str | None = None
    subjects: tuple = ()
    dimension: str = 'total'
    measure: str = 'good'
    by_day: bool = False
    shifts: tuple = ()
    excluded: tuple = ()
    defect_reason: str | None = None
    as_of: str | None = None


VIEWS = {
    'summary': (('shift', 'area'), ('good', 'plan', 'deviation_pct', 'defect_pct')),
    'hourly': (('hour',), ('good', 'reject', 'defect_pct')),
    'stops': (('event',), ('downtime',)),
    'ranking': (('machine',), ('defect_pct',)),
    'load': ((), ('load_pct',)),
    'totals': ((), ('good', 'reject', 'defect_pct')),
    'loss': (('shift','area'),('loss',)),
    'defects': (('reason',),('defects',)),
    'daily': (('day',), ('good','reject','defect_pct')),
    'machines': (('machine',), ('machine_loss',)),
    'machine_load': (('machine',), ('load_pct',)),
    'daily_load': (('day',), ('load_pct',)),
    'daily_stops': (('day',), ('stop_min',)),
}


def choice(*values):
    return {'type': 'string', 'enum': list(values)}


FIELDS = {
    'view': choice(*VIEWS, 'clarify'),
    'period': {'type': 'integer', 'minimum': 1, 'maximum': SHIFT_COUNT},
    'area': choice('А', 'Б'),
    'machine': choice(*MACHINES),
    'shift': {'type': 'integer', 'minimum': 1, 'maximum': WEEK_SHIFTS},
    'date': {'type': 'string', 'format': 'date'},
    'week': choice('previous','current'),
    'kind': choice('day', 'night'),
    'lag_op': choice('<', '<=', '=', '>', '>='),
    'lag_pct': {'type': 'number', 'minimum': -100, 'maximum': 1000},
    'minutes_op': choice('>', '>=', '='),
    'minutes': {'type': 'integer', 'minimum': 0, 'maximum': 10080},
    'top': {'type': 'integer', 'minimum': 1, 'maximum': 100},
    'previous_week': {'type': 'boolean'},
    'order_status': choice('в работе', 'завершён'),
    'question': {'type': 'string', 'minLength': 1, 'maxLength': 500},
}

PROMPT = """Ты переводишь русскоязычные вопросы начальника смены в план аналитики JSON.
Не пиши SQL и не вычисляй ответ. Верни только план по схеме, без лишних и пустых полей.
Срез на 18 ноября 2026 08:00. По умолчанию period=5 последних завершённых смен.
В БД непрерывный месяц: 62 смены. На участке А станки S-102, S-103, S-104; на Б — S-205, S-206, S-207.
daily: выпуск, брак и доля брака по дням начала смен. machines: план, выпуск, брак и недовыпуск по каждому станку.
«Как шли дела день за днём» означает daily. «Кто тянет участок вниз по выпуску» означает machines.
График — способ показать выбранный показатель. При просьбе визуализировать предыдущий ответ сохрани его фильтры.
summary: план, выпуск годных, отклонение и доля брака по сменам и участкам.
Отставание не менее 10%: lag_op="<=", lag_pct=-10. Любое отставание: lag_op="<", lag_pct=0.
Предыдущая неделя при сопоставлении смен: previous_week=true. hourly: почасовой выпуск и брак.
stops: события с причинами, строго дольше 30 минут minutes_op=">", minutes=30; ровно 30 означает "=".
ranking: станки по убыванию доли брака, top задаёт число станков. load: доля рабочего времени.
totals: суммарные годные и брак. loss: вклад участков и смен в недовыпуск в штуках.
defects: виды дефектов и причины брака, число изделий и доля среди брака.
week=previous/current задаёт календарную неделю, previous_week=true только для сравнения двух недель.
order_status применим к hourly, totals, ranking.
Передаётся несколько последних реплик и предыдущий план. В уточнениях сохраняй прежние фильтры,
пока пользователь не отменит их. Для независимого вопроса начни новый план.
Включай только явно запрошенные фильтры. Не подменяй неизвестный участок, метрику, период
или нестандартную агрегацию ближайшим доступным ответом. При неоднозначности или отсутствии
поддерживаемого расчёта верни view=clarify и короткий вопрос или пояснение на русском."""


class ModelError(Exception):
    pass


def interpret_reference(question,objects,model,port):
    """Ask the local model for an operation and a row number in a bounded list."""
    schema={'type':'object','properties':{'action':{'type':'string','enum':['select','exclude','clarify','other']},
            'position':{'type':'integer','minimum':0,'maximum':len(objects)}},
            'required':['action','position'],'additionalProperties':False}
    system=('Определи, ссылается ли вопрос на строку предыдущего ответа. Порядок строк указан в сообщении. '
            'select — показать одну позицию; exclude — убрать указанную позицию из рейтинга. '
            '«идёт за лидером» — позиция 2; «замыкает список» — последняя; «предпоследний» — перед последним. '
            'Если указатель неоднозначен, выбери clarify, position=0. Если это отдельная задача, выбери other, position=0.')
    content=json.dumps({'строки':list(enumerate(objects,1)),'вопрос':question},ensure_ascii=False)
    body=json.dumps({'model':model,'stream':False,'format':schema,'options':{'temperature':0},
                     'messages':[{'role':'system','content':system},{'role':'user','content':content}]}).encode()
    request=Request(f'http://127.0.0.1:{port}/api/chat',data=body,headers={'Content-Type':'application/json'})
    try:
        with build_opener(ProxyHandler({})).open(request,timeout=45) as response:
            answer=json.loads(json.loads(response.read(64000))['message']['content'])
        action,position=answer['action'],answer['position']
        if action in ('select','exclude','clarify','other') and type(position)==int and 0<=position<=len(objects):
            return action,position
    except (ValueError,TypeError,KeyError,HTTPException,OSError):
        pass
    return 'clarify',0


def normalize(raw):
    if not isinstance(raw, dict) or set(raw) - FIELDS.keys() - EXTENSIONS:
        raise ValueError('Неизвестная структура плана.')
    plan = {key: value for key, value in raw.items() if value is not None}
    for key, value in plan.items():
        if key in EXTENSIONS or (key=='view' and value in ('compare','incident')): continue
        field = FIELDS[key]
        if 'enum' in field and value not in field['enum']:
            raise ValueError('Неизвестное значение поля ' + key)
        if field['type'] in ('integer', 'number'):
            types = (int,) if field['type'] == 'integer' else (int, float)
            if type(value) not in types or not field['minimum'] <= value <= field['maximum']:
                raise ValueError('Недопустимое число в поле ' + key)
        if field['type'] == 'boolean' and type(value) is not bool:
            raise ValueError('Недопустимый признак ' + key)
        if field['type'] == 'string' and (not isinstance(value, str) or not value.strip() or len(value) > 500):
            raise ValueError('Недопустимый текст в поле ' + key)
    if 'date' in plan:
        if date.fromisoformat(plan['date']).isoformat() != plan['date']:
            raise ValueError('Требуется дата в формате ГГГГ-ММ-ДД.')
    view = plan.get('view')
    if view == 'clarify' and plan.get('question'):
        return {'view': view, 'question': plan['question']}
    if view not in (*VIEWS,'compare','incident') or 'question' in plan:
        raise ValueError('Не определён вид расчёта.')
    allowed = {'summary': {'lag_op', 'lag_pct', 'previous_week'}, 'stops': {'minutes_op', 'minutes'},
               'ranking': {'top', 'order_status'}, 'hourly': {'order_status'}, 'totals': {'order_status'},
    'load': set(),'loss':set(),'defects':set(),'daily':{'order_status'},'machines':set(),'machine_load':set(),
    'daily_load':set(),'daily_stops':set()}
    allowed['compare']={'second_from','second_to','subjects','dimension','measure','by_day','order_status'}
    allowed['incident']={'at_hour','until'}
    allowed['defects'].add('defect_reason')
    allowed['ranking'].add('excluded')
    if 'excluded' in plan:
        items=plan['excluded']
        if not isinstance(items,list) or len(items)>len(MACHINES) or any(m not in MACHINES for m in items):
            raise ValueError('Уточните исключаемые станки.')
    allowed['summary'].add('shift_metric')
    if 'shift_metric' in plan and (not plan.get('shifts') or plan['shift_metric'] not in ('reject','defect_pct','stop_min','load_pct','net_loss')):
        raise ValueError('Укажите поддерживаемый показатель сравнения смен.')
    if set(plan) - {'view', 'period', 'area', 'machine', 'shift','shifts','date', 'week', 'kind','date_from','date_to','week_baseline'} - allowed[view]:
        raise ValueError('Для данного расчёта запрошен несовместимый фильтр.')
    if 'shifts' in plan and (not isinstance(plan['shifts'],list) or not plan['shifts'] or any(type(n)!=int or not 1<=n<=WEEK_SHIFTS for n in plan['shifts']) or 'shift' in plan):raise ValueError('Укажите список сравниваемых смен.')
    if 'defect_reason' in plan and plan['defect_reason'] not in REASONS:raise ValueError('Неизвестная причина брака.')
    if 'week_baseline' in plan and (type(plan['week_baseline'])!=bool or view in ('compare','incident')):raise ValueError('Неподдерживаемое сравнение.')
    from workshop import START, AS_OF
    for lo,hi in [('date_from','date_to'),('second_from','second_to')]:
        if not (lo in plan or hi in plan): continue
        if lo not in plan or hi not in plan: raise ValueError('Укажите обе границы периода.')
        a,b=date.fromisoformat(plan[lo]),date.fromisoformat(plan[hi])
        if not START.date()<=a<=b<date.fromisoformat(AS_OF[:10]): raise ValueError('Указанный интервал выходит за границы учебной базы.')
    if 'second_from' in plan and 'date_from' not in plan: raise ValueError('Задайте первый период сравнения.')
    if view=='incident':
        from datetime import datetime
        stamp=datetime.strptime(plan.get('at_hour',''),'%Y-%m-%d %H:%M')
        if stamp.strftime('%Y-%m-%d %H:%M')!=plan['at_hour'] or (stamp.minute and not plan.get('until')): raise ValueError('Укажите точные границы интервала.')
        if 'until' in plan:
            end=datetime.strptime(plan['until'],'%Y-%m-%d %H:%M')
            if not 0<(end-stamp).total_seconds()<=86400:raise ValueError('Интервал должен занимать от минуты до суток.')
    if view=='compare':
        if plan.get('measure') not in METRICS or plan.get('dimension') not in ('total','area','machine'):
            raise ValueError('Уточните показатель и объекты сравнения.')
        subjects=plan.get('subjects',[])
        options={'total':(), 'machine':MACHINES,'area':('А','Б')}[plan['dimension']]
        if not isinstance(subjects,list) or any(x not in options for x in subjects) or len(set(subjects))!=len(subjects):
            raise ValueError('Уточните список объектов сравнения.')
        if type(plan.get('by_day',False)) is not bool: raise ValueError('Уточните разбивку по дням.')
    for operator, number in [('lag_op', 'lag_pct'), ('minutes_op', 'minutes')]:
        if (operator in plan) != (number in plan):
            raise ValueError('У фильтра должны быть знак сравнения и число.')
    if 'date_from' in plan:
        plan['period']=SHIFT_COUNT
    else:
        plan.setdefault('period', 5)
    return plan


def proposes_threshold(question):
    text=question.lower().replace('ё','е')
    return bool(re.search(r'(сильн|существен|значительн)\w*',text) and
                re.search(r'отста|отстав|недовып',text) and not re.search(r'\d\s*(%|процент)',text))


def check_wording(raw, question):
    """Keep explicit numeric bounds from the current question when compiling a plan."""
    if not isinstance(raw, dict):
        return raw
    plan = raw.copy()
    text = question.lower().replace('ё','е')
    if proposes_threshold(question):
        return {**{k:v for k,v in plan.items() if k in ('period','shift','date','week','kind','area','machine')},
                'view':'summary','lag_op':'<=','lag_pct':-10}
    if plan.get('view') in ('summary','stops'):
        stops = plan['view']=='stops'
        unit = r'мин(?:ут\w*)?\b' if stops else r'(?:%|процент\w*)'
        bound = re.findall(r'(не\s+(?:менее|меньше|более|больше)|как минимум|более чем|больше чем|более|больше|свыше|дольше|длиннее|строго больше|ровно|от)\s+(\d+(?:[.,]\d+)?)\s*'+unit,text)
        if len(bound)==1 and not re.search(r'вместе|включая|за исключением|кроме',text) and (stops or re.search(r'отста|недовып|ниже план',text)):
            phrase, literal = bound[0]
            op = '=' if phrase=='ровно' else '>=' if phrase in ('не менее','не меньше','как минимум','от') else '<=' if phrase in ('не более','не больше') else '>'
            value = float(literal.replace(',','.'))
            if stops and op in ('>','>=','=') and value.is_integer():
                plan.update(minutes_op=op,minutes=int(value))
            elif not stops:
                plan.update(lag_op={'>':'<','>=':'<=','<=':'>=','=':'='}[op],lag_pct=-value)
    return plan


def get_model_plan(question, context, model, port, trace=None):
    examples = [
        ('Какой суммарный выпуск годных и брака?', {'view':'totals','period':5}),
        ('Как изменилась выручка по сменам за месяц?', {'view':'clarify','question':'В базе нет денежных показателей. Показать выпуск в штуках?'}),
        ('Назови два станка с самой высокой долей брака.', {'view':'ranking','top':2}),
        ('Какова загрузка станка S-205?', {'view':'load','machine':'S-205','period':5}),
        ('Покажи остановки дольше 15 минут.', {'view':'stops','minutes_op':'>','minutes':15}),
        ('А теперь длительностью не менее 20 минут.', {'view':'stops','minutes_op':'>=','minutes':20}),
        ('Покажи часовой выпуск участка Б в смене 4.', {'view':'hourly','area':'Б','shift':4}),
        ('Нужны участки и смены с недовыпуском от 8 процентов за три смены.', {'view':'summary','period':3,'lag_op':'<=','lag_pct':-8}),
        ('Оставь только дневные в том же отчёте.', {'view':'summary','period':3,'kind':'day','lag_op':'<=','lag_pct':-8}),
    ]
    messages = [{'role':'system','content':PROMPT + '\nФильтр kind: «ночные» = night, «дневные» = day. '
                 'Фильтр order_status указывай только при явном упоминании статуса заказа. '
                 'Сохраняй исходное числовое значение порога при уточнении. '
                 '«Дольше», «свыше», «больше» означают строго >, «не менее» означает >=. '
                 'Денежные показатели (прибыль, выручка, затраты, себестоимость) отсутствуют; для них выбери clarify. '
                 'Допустимые поля: ' + ', '.join(FIELDS) + '.'}]
    for example, plan in examples:
        messages.extend([{'role':'user','content':example},
                         {'role':'assistant','content':json.dumps(plan,ensure_ascii=False)}])
    turns = (context or {}).get('turns', [])
    if len(turns) >= 2:
        last_plan = context.get('clarification') or context.get('plan') or {'view':'clarify','question':turns[-1]}
        previous = 'Новый диалог. ' + turns[-2]
        if context.get('clarification') and context.get('plan'):
            previous += '\nПредыдущий расчёт: ' + json.dumps(context['plan'],ensure_ascii=False)
        messages.extend([{'role':'user','content':previous},
                         {'role':'assistant','content':json.dumps(last_plan,ensure_ascii=False)}])
    messages.append({'role':'user','content':question if turns else 'Новый диалог. ' + question})
    try:
        for attempt in range(2):
            schema={'type':'object','properties':FIELDS,'required':['view'],'additionalProperties':False}
            body = json.dumps({'model': model, 'messages': messages, 'format': schema, 'stream': False,
                               'options': {'temperature':0}}).encode()
            request = Request(f'http://127.0.0.1:{port}/api/chat', data=body, headers={'Content-Type':'application/json'})
            with build_opener(ProxyHandler({})).open(request, timeout=180) as response:
                content = json.loads(response.read(256_000))['message']['content']
            try:
                raw = json.loads(content)
                if trace is not None and attempt == 0:
                    trace['raw'] = raw
                plan=normalize(check_wording(report_plan(raw,question,context),question))
                return verify_coverage(plan,question,context)
            except (TypeError, ValueError) as exc:
                if attempt:
                    raise
                messages.extend([{'role':'assistant','content':content[:1800]},
                                 {'role':'user','content':'Исправь план. '+str(exc)+'. Допустимые значения: '+
                                  json.dumps({k:v['enum'] for k,v in FIELDS.items() if 'enum' in v},ensure_ascii=False)+
                                  '. Опускай неуказанные фильтры. Если данных нет, верни clarify с вопросом.'}])
    except HTTPError as exc:
        if exc.code == 404:
            raise ModelError(f'Проверьте наличие модели командой ollama list. Для загрузки выполните ollama pull {model}.') from exc
        raise ModelError(f'Ollama вернула ошибку HTTP {exc.code}. Проверьте её журнал и доступную память.') from exc
    except (TimeoutError, URLError, HTTPException, OSError) as exc:
        raise ModelError('Нет ответа от Ollama. Запустите Ollama, проверьте ollama list и повторите вопрос.') from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelError('Модель вернула непригодный план. Уточните показатель, период и участок. ' + str(exc)[:160]) from exc


def run_plan(db, plan, *, as_of=None):
    p = normalize(plan)
    view = p['view']
    if view == 'clarify':
        return {'status': 'clarify', 'question': p['question'], 'rows': []}
    if view=='incident':
        from incident import incident_result
        return incident_result(db,p,run_plan)
    group, metrics = (('comparison',),('comparison',)) if view=='compare' else VIEWS[view]
    lag = (p['lag_op'], p['lag_pct']) if 'lag_op' in p else None
    query = Query(last_shifts=p['period'], shift_id=p.get('shift'), shift_type=p.get('kind'),
                  area=p.get('area'), machine=p.get('machine'), group=group, metrics=metrics,
                  shift_date=p.get('date'), week=p.get('week'), order_status=p.get('order_status'), deviation_filter=lag,
                  date_from=p.get('date_from'),date_to=p.get('date_to'),second_from=p.get('second_from'),second_to=p.get('second_to'),
                  subjects=tuple(p.get('subjects',())),dimension=p.get('dimension','total'),measure=p.get('measure','good'),by_day=p.get('by_day',False),
                  shifts=tuple(p.get('shifts',())),excluded=tuple(p.get('excluded',())),defect_reason=p.get('defect_reason'),as_of=as_of,
                  comparison=('previous_week' if p.get('previous_week') else 'plan') if view == 'summary' else None,
                  duration=(p.get('minutes_op', '>='), p.get('minutes', 0)) if view == 'stops' else None,
                  limit=p.get('top', 3) if view == 'ranking' else None,
                  order='defect_pct_desc' if view == 'ranking' else None)
    out = execute_query(db, query)
    result={'status':out.status,'question':out.question,'rows':out.rows,'sql':out.sql,'bindings':out.bindings}
    if out.status=='ready':
        calendar=db.execute(SCOPE+' SELECT seq,kind,start,end FROM selected ORDER BY start',out.bindings)
        result['selected_shifts']=[dict(zip(('shift','kind','start','end'),row)) for row in calendar]
        result['shift_count']=len(result['selected_shifts'])
    if out.status in ('ready','clarify') and out.bindings and p.get('shift') and not p.get('date'):
        starts=[row[0] for row in db.execute(SCOPE+' SELECT start FROM selected ORDER BY start',out.bindings)]
        if out.status=='clarify' and len(starts)>1:
            result.update(choices=starts,question='Какую дату начала взять для смены '+str(p['shift'])+'? '+
                          ' или '.join(starts)+'.')
        elif out.status=='ready' and len(starts)==1:
            result['selected_start']=starts[0]
    return result
