"""Reproduce the held-out Russian question suite with the project's live Ollama adapter."""
import argparse
import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

from app import ROOT, answer, calculate
from planner import ModelError, normalize
from assessment import outcome


def case(question, view, **filters):
    return question, {'view':view, **filters}


# A list is one dialogue. Context comes from the actual preceding response.
SUITE = [
    [case('Какие смены недовыполнили план не менее чем на 12 процентов?', 'summary', lag_op='<=',lag_pct=-12),
     case('С этим же условием оставь только ночные смены.', 'summary', lag_op='<=',lag_pct=-12,kind='night'),
     case('Порог сними, оставь любое отставание в ночных сменах.', 'summary',lag_op='<',lag_pct=0,kind='night')],
    [case('Количества годных и брака в целом за три последние смены?', 'totals',period=3),
     case('А в этих же трёх сменах только на участке Б?', 'totals',period=3,area='Б'),
     case('Новая задача. Нужен журнал всех простоев за последние пять смен.', 'stops',period=5)],
    [case('Перечисли остановки оборудования дольше 30 минут.', 'stops',minutes_op='>',minutes=30),
     case('Теперь включи и те, что длились ровно 30 минут, вместе с более долгими.', 'stops',minutes_op='>=',minutes=30)],
    [case('Выбери остановки длительностью ровно 30 минут.', 'stops',minutes_op='=',minutes=30)],
    [case('Есть простои свыше 90 минут?', 'stops',minutes_op='>',minutes=90)],
    [case('Какие остановки S-102 заняли не менее 40 минут?', 'stops',machine='S-102',minutes_op='>=',minutes=40)],
    [case('Где сильно отстаём от плана?', 'summary',lag_op='<=',lag_pct=-10)],
    [case('Найди недовыпуск больше 23 % в последних пяти сменах.', 'summary',lag_op='<',lag_pct=-23)],
    [case('Где отставание от плана не менее 23 %?', 'summary',lag_op='<=',lag_pct=-23)],
    [case('Отставание ровно 28 процентов: какие смена и участок?', 'summary',lag_op='=',lag_pct=-28)],
    [case('Дай план и факт по участку Б за две последние смены.', 'summary',period=2,area='Б')],
    [case('Сопоставь выпуск по сменам участка А с теми же сменами неделей ранее.', 'summary',area='А',previous_week=True)],
    [case('Разложи выпуск годных и брака по часам на участке А в смене номер 2.', 'hourly',shift=2,area='А')],
    [case('Нужен часовой выпуск участка Б за смену 4.', 'hourly',area='Б',shift=4)],
    [case('Разбей выпуск станка S-205 по часам за последнюю смену.', 'hourly',machine='S-205',period=1)],
    [case('Сколько годных и брака суммарно по цеху за последние пять смен?', 'totals')],
    [case('Выведи суммарный выпуск по участку А только за дневные смены.', 'totals',area='А',kind='day')],
    [case('Дай количество годных и бракованных изделий S-102 для заказов в работе.', 'totals',machine='S-102',order_status='в работе')],
    [case('Сколько всего годных и брака у завершённых заказов в смене 4?', 'totals',shift=4,order_status='завершён')],
    [case('Расставь станки по доле брака. Нужен только лидер.', 'ranking',top=1)],
    [case('Три станка с наибольшим процентом брака среди ночных смен.', 'ranking',top=3,kind='night')],
    [case('Какую долю смены номер 4 работал станок S-205?', 'load',machine='S-205',shift=4)],
    [case('Посчитай процент загрузки оборудования на участке А за последние две смены.', 'load',area='А',period=2)],
    [case('Покажи загрузку всех станков за дневные смены.', 'load',kind='day')],
    [case('Дай разбивку план–факт за десять завершённых смен по обоим участкам.', 'summary',period=10)],
    [case('Покажи план и факт смены 2 по обеим неделям, выбери одну смену по этому номеру.', 'summary',shift=2,period=10)],
    [('Сколько стоил брак в рублях на участке А?', ('денеж','стоим','цен','рубл','финанс','деньг'))],
    [('Покажи продажи изделий по каждому клиенту.', ('продаж','клиент','покупател','заказчик'))],
    [('Какая температура была у подшипника S-102 вчера?', ('температур','датчик','подшипник'))],
    [('Какова зарплата рабочих в ночную смену?', ('зарплат','оплат','денеж','финанс','сотрудник'))],
    [('Сколько электричества потребил цех в киловатт-часах?', ('энерг','электр','киловатт'))],
]


def canonical(p):
    p = normalize(p)
    if p.get('previous_week') is False:
        p.pop('previous_week')
    if p['view']=='ranking':
        p.setdefault('top',3)
    if p['view']=='stops' and p.get('minutes_op')=='>=' and p.get('minutes')==0:
        del p['minutes_op'], p['minutes']
    return p


def run(model, port, suite_name):
    if suite_name in ('fresh','holdout'):
        groups=json.loads((ROOT/(suite_name+'_questions.json')).read_text(encoding='utf-8'))
    else:
        groups=SUITE
    records=[]
    for group, dialogue in enumerate(groups,1):
        context={}
        for question, target in dialogue:
            missing = isinstance(target,(tuple,list))
            # The original suite assumed five shifts even for a standalone shift number.
            # Retain this original expectation as a separate strict historical score.
            legacy_target=target
            revised=(suite_name=='legacy' and not missing and 'shift' in target and not context and
                     ('period' not in target or 'обеим неделям' in question))
            if revised:
                target={**target,'period':28 if 'обеим неделям' in question else 62}
            exp = None if missing else calculate(target,question)
            trace={}
            start=time.monotonic()
            record={'group':group,'question':question,'expected':list(target) if missing else canonical(target),
                    'expected_status':'clarify' if missing else exp['status'],
                    'expected_rows':None if missing else len(exp['rows']),'raw_ok':False,'plan_ok':False,'result_ok':False,
                    'revised_scope':revised,'original_ok':False}
            try:
                actual=answer({'mode':'llm','question':question,'context':context},model,port,trace)
                context=actual['context']
                def matches(plan):
                    if missing:
                        return plan.get('view')=='clarify' and any(t in plan.get('question','').lower() for t in target)
                    return canonical(plan)==canonical(target)
                record.update(actual=actual['plan'],status=actual['status'],rows=len(actual['rows']),explanation=actual['note'])
                record['plan_ok']=matches(actual['plan'])
                record['result_ok']=(actual['status']=='clarify' and record['plan_ok']) if missing else (
                    actual['status']==exp['status'] and actual['rows']==exp['rows'] and actual.get('choices')==exp.get('choices'))
                if revised:
                    old=calculate(legacy_target,question)
                    record['original_ok']=(canonical(actual['plan'])==canonical(legacy_target)
                                           and actual['status']==old['status'] and actual['rows']==old['rows'])
                if trace.get('raw'):
                    try:
                        record['raw_ok']=matches(trace['raw'])
                    except (TypeError,ValueError):
                        pass
            except (ModelError,ValueError) as exc:
                record.update(status='error',explanation=str(exc))
            record.update(raw=trace.get('raw'),date_selection=bool(trace.get('selection')),seconds=round(time.monotonic()-start,2))
            record['passed']=record['plan_ok'] and record['result_ok']
            if not revised: record['original_ok']=record['passed']
            record['outcome']=outcome(record)
            records.append(record)
            print(len(records),'OK' if record['passed'] else 'FAIL',question,flush=True)
    return {'at':datetime.now().astimezone().isoformat(timespec='seconds'),'model':model,'suite':suite_name,
            'database_sha256':hashlib.sha256((ROOT/'demo.sqlite3').read_bytes()).hexdigest(),
            'planner_sha256':hashlib.sha256((ROOT/'planner.py').read_bytes()).hexdigest(),
            'scope_sha256':hashlib.sha256((ROOT/'question_scope.py').read_bytes()).hexdigest(),'cases':records}


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',default='qwen2.5:3b')
    parser.add_argument('--ollama-port',type=int,default=11434)
    parser.add_argument('--suite',choices=['legacy','fresh','holdout','all'],default='all')
    args=parser.parse_args()
    for name in (['legacy','fresh','holdout'] if args.suite=='all' else [args.suite]):
        report=run(args.model,args.ollama_port,name)
        if all(r.get('status')=='error' for r in report['cases']):
            raise SystemExit('Нет успешных обращений к модели. Проверьте подключение к Ollama.')
        path=Path(__file__).with_name('quality-results.json' if name=='legacy' else f'quality-{name}.json')
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        tmp.replace(path)
        print(name,'Passed:',sum(r['passed'] for r in report['cases']),'/',len(report['cases']))
