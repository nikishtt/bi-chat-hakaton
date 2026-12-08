"""Read the underlying records for a specific finding in a workshop report."""
import json
import sqlite3
from contextlib import closing
from html import escape
from datetime import datetime, timedelta

from app import ROOT, number
from engine import SCOPE
from planner import run_plan
from assessment import OUTCOMES, outcome


def h(value):
    return escape(str(value)) if value is not None else 'нет данных'


def table(headers, rows):
    if not rows:
        return '<p>Записей в этом срезе нет.</p>'
    head=''.join('<th>'+h(c)+'</th>' for c in headers)
    body=''.join('<tr>'+''.join('<td>'+h(v)+'</td>' for v in row)+'</tr>' for row in rows[:100])
    limit=f'<p>Первые 100 из {len(rows)} записей. Расчёт учитывает все записи.</p>' if len(rows)>100 else ''
    return limit+'<div class="records"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div>'


def proof(label, explanation, headers, rows):
    return ('<details class="proof"><summary>'+h(label)+'</summary><p>'+h(explanation)+'</p>'+
            table(headers,rows)+'</details>')


def batch_journal(result):
    if 'batch_rows' not in result:return ''
    count=result['rows'][0]['batches']
    return proof(f'Журнал завершённых партий · {count}',f'Показано {min(count,100)} из {count}. Правая граница интервала исключена.',
                 ['№ партии','Время завершения','Станок','Заказ','Годные','Брак'],
                 [(b['batch_id'],b['completed_at'],b['machine'],b['order_id'],b['good'],b['reject']) for b in result['batch_rows']])


def evidence(result):
    if result['status']!='ready':
        return '<p>'+h(result['question'])+'</p>'
    plan=result['plan']
    view=plan['view']
    if view=='incident':
        journal=proof('Журнал остановок','Минуты простоя учитываются только внутри выбранного интервала.',
            ['Станок','Запись с','Запись до','Минут в интервале','Причина'],
            [(e['machine'],e['start'],e['end'],e['overlap_min'],e['reason']) for e in result.get('events',[])])
        return journal
    if view=='compare':
        return proof('Проверить составляющие расчёта','Доля брака = брак / (годные + брак). Среднесуточный выпуск = годные / число различных дат начала смен.',
            ['Объект / период','Дата','Годные','Брак','Дней','Смен'],[(r['series'],r.get('day','весь период'),r['good'],r['reject'],r['days'],r['shifts']) for r in result['rows']])
    params=dict(result['bindings'])
    with closing(sqlite3.connect((ROOT/'demo.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        if not result['rows']:
            relaxed={k:v for k,v in plan.items() if k not in ('lag_op','lag_pct','minutes_op','minutes')}
            candidates=run_plan(db,relaxed)['rows']
            if view=='summary' and 'lag_op' in plan:
                return proof('Проверить пустую выборку',f"До применения порога было строк: {len(candidates)}. Условие: отклонение {plan['lag_op']} {plan['lag_pct']} %.",
                             ['Начало','Участок','Отклонение, %'],[(r['shift_start'],r['area'],number(r['deviation_pct'])) for r in candidates])
            if view=='stops' and 'minutes_op' in plan:
                return proof('Проверить пустую выборку',f"Проверено событий: {len(candidates)}. Условие: длительность {plan['minutes_op']} {plan['minutes']} мин.",
                             ['Станок','Начало','Минуты'],[(r['machine'],r['start'],r['minutes']) for r in candidates])
            return '<p>По выбранным условиям записей нет.</p>'
        rows=result['rows']
        r=rows[0]
        if view=='loss':
            plan_sum=sum(x['plan'] for x in rows)
            good_sum=sum(x['good'] for x in rows)
            return proof('Проверить вклад смен в недовыпуск',
                         f'Чистый недовыпуск = {plan_sum} − {good_sum} = {plan_sum-good_sum} шт. '
                         'Отрицательная величина показывает перевыпуск. Доля = (план − факт) строки / чистый недовыпуск × 100. '
                         'Доля определена, когда суммарный план выше факта. Нажмите строку основной таблицы для исходных записей смены.',
                         ['Дата','Участок','План','Факт','План − факт'],[(x['shift_start'],x['area'],x['plan'],x['good'],x['net_loss']) for x in rows])
        if view=='defects':
            sources=db.execute(SCOPE+""" SELECT s.start,a.area,d.machine,d.reason,d.pieces FROM defect_detail d
                JOIN selected s USING(shift_id) JOIN assets a USING(machine) ORDER BY s.start,a.area,d.reason""",params).fetchall()
            total=sum(x[4] for x in sources)
            if plan.get('defect_reason'):sources=[x for x in sources if x[3]==plan['defect_reason']]
            return proof('Проверить причины по записям смен',f"Всего бракованных изделий в срезе — {total}. "
                         'Доля равна количеству по причине, делённому на весь брак в срезе. Суммы сверены с почасовым выпуском для каждого станка и смены.',
                         ['Начало смены','Участок','Станок','Причина','Штуки'],sources)
        if view in ('machines','daily_stops'):
            if view=='machines':
                return proof('План и факт по станкам','План складывается из сменных заданий станка. Недовыпуск равен плану за выбранные смены минус количество годных изделий.',
                             ['Станок','План','Годные','Недовыпуск'],[(x['machine'],x['plan'],x['good'],x['net_loss']) for x in rows])
            return proof('Суммарные станко-минуты','Пересекающиеся интервалы объединены для каждого станка. Каждая смена относится к дате её начала.',
                         ['Дата','Станко-минуты'],[(x['day'],x['stop_min']) for x in rows])
        if view in ('load','machine_load','daily_load'):
            records=db.execute(SCOPE+""" SELECT s.start,t.machine,t.state,t.minutes
                FROM selected s JOIN state_minutes t USING(shift_id) JOIN assets a USING(machine)
                ORDER BY s.start,t.machine,t.state""",params).fetchall()
            run=sum(n for _,_,state,n in records if state=='работа')
            fund=sum(n for *_,n in records)
            return proof(f"Загрузка всего среза · {number(100*run/fund)} %",f'Работа / фонд времени × 100 = {run} / {fund} × 100. Источник — баланс состояний оборудования.',
                         ['Начало смены','Станок','Состояние','Минуты'],records)
        if view=='stops':
            longest=max(rows,key=lambda x:x['minutes'])
            records=db.execute(SCOPE+""" SELECT d.id,d.machine,d.start,d.end,d.reason,c.clip_start,c.clip_end
                FROM selected s JOIN downtime_clipped c USING(shift_id) JOIN downtime d ON d.id=c.id
                JOIN assets a ON a.machine=d.machine WHERE c.machine=:event_machine
                AND c.clip_start=:begin AND c.clip_end=:end AND d.reason=:reason""",
                {**params,'event_machine':longest['machine'],'begin':longest['start'],'end':longest['end'],'reason':longest['reason']}).fetchall()
            return proof(f"Самая длинная остановка · {longest['minutes']} мин",
                         f"Из {len(rows)} событий выбрано максимальное. Минуты считаются между началом и концом внутри смены.",
                         ['№ события','Станок','Начало записи','Конец записи','Причина','Начало в смене','Конец в смене'],records)
        condition=''
        prefix=''
        if view=='summary':
            valid=[x for x in rows if x['deviation_pct'] is not None]
            r=min(valid,key=lambda x:x['deviation_pct']) if valid else r
            params.update(target_start=r['shift_start'],target_area=r['area'])
            condition=' AND s.start=:target_start AND a.area=:target_area'
            if plan.get('machine'):
                plan_sql="""SELECT s.start,p.machine,p.plan_good FROM machine_plan p JOIN shift_calendar s USING(shift_id)
                            WHERE s.start=:target_start AND p.machine=:machine"""
            else:
                plan_sql="""SELECT s.start,p.area,p.plan_good FROM plan p JOIN shift_calendar s USING(shift_id)
                            WHERE s.start=:target_start AND p.area=:target_area"""
            plans=db.execute(plan_sql,params).fetchall()
            prefix=proof(f"Отклонение · {number(r['deviation_pct'])} %",f"Участок {r['area']}, смена {r['shift']}. "
                         f"({number(r['good'])} − {number(r['plan'])}) / {number(r['plan'])} × 100. Сопоставлены {len(rows)} строк отчёта. "
                         "План взят из сменного задания, фактический выпуск — из записей по заказам ниже.",
                         ['Начало смены','Станок' if plan.get('machine') else 'Участок','План годных, шт.'],plans)
            if r.get('previous_good') is not None:
                previous=(datetime.fromisoformat(r['shift_start'])-timedelta(days=7)).strftime('%Y-%m-%d %H:%M')
                historical=db.execute("""SELECT f.hour_start,f.machine,f.order_id,f.good,f.reject FROM production f
                    JOIN shift_calendar s USING(shift_id) JOIN machine_ref a USING(machine)
                    WHERE s.start=:prior_start AND a.area=:target_area AND (:machine IS NULL OR f.machine=:machine)
                    ORDER BY f.hour_start,f.machine""",{**params,'prior_start':previous}).fetchall()
                prefix+=proof('Сравнение с прошлой неделей',f"Выпуск в сопоставимой смене — {r['previous_good']} шт. Изменение: {r['good']} − {r['previous_good']} = {r['change_good']} шт.",
                              ['Час','Станок','Заказ','Годные','Брак'],historical)
        elif view=='hourly':
            valid=[x for x in rows if x['defect_pct'] is not None]
            if not valid:
                return '<p>Во всех часах выпуск равен нулю. Доля брака не определена.</p>'
            r=max(valid,key=lambda x:x['defect_pct'])
            params['focus_hour']=r['hour']
            condition=' AND f.hour_start=:focus_hour'
        elif view=='ranking':
            params['first_machine']=r['machine']
            condition=' AND f.machine=:first_machine'
        records=db.execute(SCOPE+""" SELECT f.hour_start,f.machine,f.order_id,o.status,f.good,f.reject
            FROM production f JOIN selected s USING(shift_id) JOIN assets a USING(machine) JOIN order_ref o USING(order_id)
            WHERE f.hour_start>=s.start AND f.hour_start<s.end AND (:status IS NULL OR o.status=:status)"""+condition+
            " ORDER BY f.hour_start,f.machine,f.order_id",params).fetchall()
        good=sum(v[-2] for v in records)
        bad=sum(v[-1] for v in records)
        locus={'hourly':r.get('hour'),'ranking':r.get('machine'),'summary':r.get('shift_start')}.get(view)
        detail=f'Годные — {good} шт., брак — {bad} шт. Доля брака = {bad} / ({good} + {bad}) × 100.'
        if not good+bad:
            detail+=' При нулевом выпуске доля не определена.'
        return prefix+proof('Выпуск и доля брака'+(' · '+locus if locus else ''),detail,
                            ['Час','Станок','Заказ','Статус заказа','Годные, шт.','Брак, шт.'],records)


def quality_html():
    path=ROOT/'quality-results.json'
    if not path.is_file():
        return '<p>Для замера запустите <code>py evaluate_questions.py</code> при работающей Ollama.</p>'
    legacy=json.loads(path.read_text(encoding='utf-8'))
    reports=[('Прежние вопросы после обновления',legacy)]
    fresh=ROOT/'quality-fresh.json'
    if fresh.exists():
        reports.append(('Дополнительные вопросы после исправления',json.loads(fresh.read_text(encoding='utf-8'))))
    holdout=ROOT/'quality-holdout.json'
    blind=ROOT/'quality-blind.json'
    if blind.exists():
        reports.append(('Независимые вопросы · первый прогон',json.loads(blind.read_text(encoding='utf-8'))))
    if holdout.exists():
        reports.append(('Те же вопросы после исправления',json.loads(holdout.read_text(encoding='utf-8'))))
    headers=['Проверка',*OUTCOMES.values(),'Всего']
    summaries=[]
    baseline=ROOT/'quality-baseline.json'
    if baseline.exists():
        base=json.loads(baseline.read_text(encoding='utf-8'))
        summaries.append(['Прежняя версия',*(base['counts'].get(k,0) for k in OUTCOMES),base['total']])
    for label,rep in reports:
        records=rep['cases']
        summaries.append([label,*(sum(outcome(r)==k for r in records) for k in OUTCOMES),len(records)])
    result='<h2>Проверка модели</h2>'+table(headers,summaries)
    first_pass=ROOT/'quality-first-pass.json'
    if first_pass.exists():
        first=json.loads(first_pass.read_text(encoding='utf-8'))
        n=sum(r['passed'] for r in first['cases'])
        result+=f'<p>При первом прогоне дополнительных вопросов верны {n} из {len(first["cases"])}. Одно уточнение вызвал союз «и» после слова «участок». В отдельном независимом наборе система показала выпуск по вопросу о расходе краски. Оба первых результата сохранены. Повторные прогоны проверяют исправления на знакомых вопросах.</p>'
    result+='<p>Сначала исправляем неверные таблицы: такой ответ может выглядеть убедительно. Для каждой ошибки ниже видны вопрос, эталон и фактический план.</p>'
    if 'suite' in legacy:
        revised=sum(bool(r.get('revised_scope')) for r in legacy['cases'])
        strict=sum(r.get('original_ok',False) for r in legacy['cases'])
        result+=f'<p>Для {revised} вопросов эталон учитывает повторение номеров и продолжительность периода в новом календаре. По исходным ожиданиям верны {strict} из {len(legacy["cases"])} ответов.</p>'
    return result+''.join(quality_details(label,rep) for label,rep in reports)


def quality_details(label,report):
    cases=report['cases']
    def count(k): return sum(r[k] for r in cases)
    passed=count('passed')
    date=datetime.fromisoformat(report['at']).strftime('%d.%m.%Y %H:%M')
    expected_questions=[r for r in cases if r['expected_status']=='clarify']
    handled=sum(r['result_ok'] for r in expected_questions)
    extra=sum(r['status']=='clarify' and r['expected_status']!='clarify' for r in cases)
    result=(f'<h3>{h(label)}</h3><p>{h(report["model"])} · {date} · {len(cases)} вопросов</p>'
            f'<p><b>Полностью верны {passed} из {len(cases)}.</b> Исходный план Qwen верен в {count("raw_ok")} случаях, '
            f'план после проверок — в {count("plan_ok")}, результат или уточнение — в {count("result_ok")}.</p>'
            f'<p>Уместные уточнения: {handled} из {len(expected_questions)}. Лишние уточнения: {extra}.</p>'
            '<p>Эталонные фильтры заданы вручную. Сравниваются все строки SQL, включая порядок. '
            'Для недоступных показателей проверяется уточнение по теме. Внутри диалога передаётся реальный предыдущий ответ.</p>')
    for category in ('wrong_table','clarification','failure','correct'):
        group=[r for r in cases if outcome(r)==category]
        result+='<details class="proof"'+(' open' if category=='wrong_table' and group else '')+'><summary>'+OUTCOMES[category]+' · '+str(len(group))+'</summary>'
        for r in group:
            def fmt(v): return json.dumps(v,ensure_ascii=False)
            result+='<details class="proof"><summary>'+h(r['question'])+'</summary><p>Диалог '+str(r['group'])+' · '+str(r['seconds'])+' с</p>'
            result+=table(['Проверка','Эталон','Ответ системы'],[
                ['Фильтры / тема уточнения',fmt(r['expected']),fmt(r.get('actual'))],
                ['Статус',r['expected_status'],r['status']],['Число строк',r['expected_rows'],r.get('rows')]])
            source='Дата выбрана из календаря.' if r.get('date_selection') else 'Первый план модели: '+h(fmt(r['raw']))
            result+='<p>'+source+'</p><p>'+h(r['explanation'])+'</p></details>'
        result+='</details>'
    return result
