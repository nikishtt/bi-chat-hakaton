"""Local workshop BI application. Start with: py app.py"""
import argparse
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from planner import ModelError, get_model_plan, interpret_reference, normalize, run_plan
from dialogue import natural_text, resolve, suggestions
from question_scope import dates_in
from chart_request import OUTPUT_DROP, chart_request, hides_chart, hourly_percent_only, only_presentation
from comparison_scope import METRICS, measure_in
from incident import incident_plan
from shift_report import advice, weekly_result

ROOT = Path(__file__).resolve().parent
EXAMPLES = {
    'lag': ('Где отставание от плана за последние 5 смен составило не менее 10 %?',
            {'view': 'summary', 'lag_op': '<=', 'lag_pct': -10}),
    'hourly': ('Как менялись выпуск и брак по часам на участке А в смене 2?',
               {'view': 'hourly', 'area': 'А', 'shift': 2}),
    'stops': ('Какие простои длились дольше 30 минут и что указано в журнале?',
              {'view': 'stops', 'minutes_op': '>', 'minutes': 30}),
    'weekly': ('Сравни выпуск и брак по сменам и участкам с прошлой неделей.',
               {'view': 'summary', 'previous_week': True}),
    'ranking': ('Покажи топ-3 станка по доле брака.', {'view': 'ranking', 'top': 3}),
    'load': ('Какова загрузка станка S-102 в смене 2?', {'view': 'load', 'machine': 'S-102', 'shift': 2}),
    'totals': ('Сколько годных изделий и брака за последние 5 смен?', {'view': 'totals'}),
    'loss': ('Где цех потерял больше всего выпуска за последние пять смен?',{'view':'loss','period':5}),
    'defects': ('Какой дефект встречался чаще всего на участке А в смене 2 от 16.11.2026?',
                {'view':'defects','area':'А','shift':2,'date':'2026-11-16','period':10}),
    'daily': ('Построй график выпуска по дням за месяц.',{'view':'daily','period':62}),
    'machines': ('Какой станок тянет участок А вниз по выпуску?',{'view':'machines','area':'А'}),
}


def number(value):
    if value is None:
        return 'нет данных'
    return f'{value:,.2f}'.rstrip('0').rstrip('.').replace(',', ' ').replace('.', ',')


def narrative(view, rows):
    if not rows:
        if view=='defects':
            return 'В выбранных сменах не зарегистрировано бракованных изделий.'
        return 'В выбранном срезе нет строк, которые удовлетворяют условию. Проверьте период и порог.'
    first = rows[0]
    if view in ('daily_load','daily_stops'):
        field='load_pct' if view=='daily_load' else 'stop_min'
        peak=max(rows,key=lambda x:x[field])
        label='Максимальная загрузка' if view=='daily_load' else 'Наибольший суммарный простой оборудования'
        unit='%' if view=='daily_load' else 'станко-мин'
        return f"{label} — {number(peak[field])} {unit}. Дата начала смен — {peak['day']}."
    if view=='machine_load':
        return f"Самая высокая загрузка у {first['machine']} — {number(first['load_pct'])} % фонда рабочего времени."
    if view=='machines':
        return (f"Наибольший недовыпуск у {first['machine']} — {number(first['net_loss'])} шт. "
                if first['net_loss']>0 else 'Все выбранные станки выполнили план. ')+f"Станков в расчёте — {len(rows)}."
    if view=='daily':
        peak=max(rows,key=lambda x:x['good'])
        return (f"За выбранные смены выпустили {number(sum(x['good'] for x in rows))} годных изделий. "
                f"Самый большой выпуск по дате начала смены — {number(peak['good'])} шт. ({peak['day']}).")
    if view=='loss':
        plan=sum(r['plan'] for r in rows)
        actual=sum(r['good'] for r in rows)
        net=plan-actual
        missed=sum(max(0,r['net_loss']) for r in rows)
        extra=missed-net
        note=f"План — {number(plan)} шт., выпустили {number(actual)} годных. "
        note+=(f"Чистый недовыпуск — {number(net)} шт. " if net>0 else
               f"Суммарный план превышен на {number(-net)} шт. " if net<0 else "Суммарный план выполнен точно. ")
        if missed:
            note+=(f"В отстающих сменах не хватило {number(missed)} шт., перевыпуск составил {number(extra)} шт. "
                   f"Самый большой недовыпуск у участка {first['area']} в смене {first['shift']} — {number(first['net_loss'])} шт.")
            if net>0: note+=f" Это {number(first['contribution_pct'])} % чистого недовыпуска."
        return note
    if view=='defects':
        total=sum(r['pieces'] for r in rows)
        leaders=[r['defect_reason'] for r in rows if r['pieces']==first['pieces']]
        return (f"Всего бракованных изделий — {number(total)}. "
                f"На первом месте {', '.join('«'+s+'»' for s in leaders)}. "
                f"{'На каждую причину приходится' if len(leaders)>1 else 'На эту причину приходится'} "
                f"{number(first['pieces'])} из {number(total)} шт. ({number(first['share_pct'])} %).")
    if view == 'summary':
        valid = [r for r in rows if r['deviation_pct'] is not None]
        if not valid:
            return 'Для выбранных строк отклонение от плана не определено.'
        r = min(valid, key=lambda x: x['deviation_pct'])
        asset=r.get('machine') or ('Участок '+r['area'])
        note = f"{asset}, смена {r['shift']}. Выпустили {number(r['good'])} годных при плане {number(r['plan'])}. "
        gap = r['good'] - r['plan']
        if gap < 0:
            note += f"До плана не хватило {number(-gap)} шт. ({number(-r['deviation_pct'])} %). "
        elif gap > 0:
            note += f"План превышен на {number(gap)} шт. ({number(r['deviation_pct'])} %). "
        else:
            note += 'План выполнен точно. '
        note += f"Доля брака — {number(r['defect_pct'])} %."
        if 'previous_good' in r:
            if r['previous_good'] is None:
                return note + ' Для этой строки нет сопоставимого наблюдения неделю назад.'
            return note + f" В ту же смену неделю назад выпустили {number(r['previous_good'])} годных."
        return note
    if view == 'hourly':
        valid = [r for r in rows if r['defect_pct'] is not None]
        if not valid:
            return 'В выборке нет часов с ненулевым выпуском для расчёта доли брака.'
        r = max(valid, key=lambda x: x['defect_pct'])
        return (f"Максимальная доля брака за час составила {number(r['defect_pct'])} % "
                f"({r['hour']}). За этот час зарегистрировано {number(r['reject'])} бракованных "
                f"и {number(r['good'])} годных изделий.")
    if view == 'stops':
        r = max(rows, key=lambda x: x['minutes'])
        return (f"Событий в выборке — {len(rows)}. Самая длительная остановка заняла {r['minutes']} мин "
                f"на станке {r['machine']} ({r['start']}). В журнале указано «{r['reason']}».")
    if view == 'ranking':
        return (f"Первое место по доле брака у {first['machine']} — {number(first['defect_pct'])} %. "
                f"В рейтинг вошло станков: {len(rows)}.")
    if view == 'load':
        return f"Время работы составляет {number(first['load_pct'])} % календарного фонда выбранных станков и смен."
    return (f"Годных изделий — {number(first['good'])}, бракованных — {number(first['reject'])}. "
            f"Доля брака от всего выпуска составляет {number(first['defect_pct'])} %.")


def clean_context(raw):
    if not isinstance(raw, dict):
        return {}
    plan = raw.get('plan')
    turns = raw.get('turns', [])
    if not isinstance(turns, list) or not all(isinstance(t, str) and len(t) <= 1500 for t in turns):
        raise ValueError('Некорректная история диалога.')
    pending = raw.get('clarification')
    chart=raw.get('chart')
    if not isinstance(chart,dict) or chart.get('kind') not in ('auto','line','bar','pie'): chart={}
    focus=raw.get('focus')
    if not isinstance(focus,dict): focus={}
    reference=raw.get('pending_reference')
    remembered={k:normalize(raw[k]) for k in ('event_source','list_source') if isinstance(raw.get(k),dict)}
    if 'event_source' in remembered and isinstance(raw.get('event_label'),str) and type(raw.get('window_minutes'))==int and 1<=raw['window_minutes']<=1440:
        remembered.update(event_label=raw['event_label'][:200],window_minutes=raw['window_minutes'])
    return {'plan': normalize(plan) if plan else None, 'turns': turns[-4:], 'chart':chart,
            **remembered,
            'pending_reference':reference if isinstance(reference,str) and len(reference)<=1000 else None,
            'focus':{k:v for k,v in focus.items() if k in ('at_hour','area','machine') and isinstance(v,str) and len(v)<=20},
            'clarification': normalize(pending) if pending else None}


def answer(data, model, ollama_port, trace=None):
    mode = data.get('mode')
    context = {}
    if mode == 'example' and data.get('id') in EXAMPLES:
        question, plan = EXAMPLES[data['id']]
    elif mode == 'llm':
        question = data.get('question')
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
            raise ValueError('Введите вопрос длиной от 1 до 1000 символов.')
        context = clean_context(data.get('context'))
        wording=natural_text(question)
        spec,requested=chart_request(question,context)
        prior=context.get('plan') or {}
        if requested and only_presentation(question):
            fallback={'view':'clarify','question':'Какие данные показать? Например, выпуск за последние пять смен.'}
            result=calculate(prior or fallback,question,context,spec)
            for key in ('event_source','event_label','window_minutes','list_source','pending_reference'):
                if key in context:
                    result['context'][key]=context[key]
            return result
        drop=OUTPUT_DROP.fullmatch(wording)
        if (drop or hourly_percent_only(question)) and set(prior) <= {
            'view','period','area','machine','date','date_from','date_to','kind','week','shift','order_status'
        }:
            return calculate({**prior,'view':'hourly'},question,context,{'kind':'line','metric':'good'} if drop else spec)
        resolved=resolve(wording,context,lambda p:calculate(p,''),
                         lambda text,objects:interpret_reference(text,objects,model,ollama_port))
        if resolved:
            r=calculate(resolved['plan'],question,context,chart_request(question,context)[0])
            if resolved.get('anchor'):
                r['note']=resolved['anchor']+' '+r['note']
                r['context']['turns'][-1]=r['note'][:1400]
            if 'options' in resolved:r['suggestions']=resolved['options']
            if resolved.get('pending'):r['context']['pending_reference']=resolved['pending']
            r['context'].update({k:resolved[k] for k in ('event_source','list_source','event_label','window_minutes') if k in resolved})
            if resolved.get('pending') and context.get('list_source'):r['context']['list_source']=context['list_source']
            if resolved.get('event_source') and r['status']=='ready':
                r['suggestions']=['А до неё?'] if resolved['after'] else ['А после неё?']
            return r
        incident=incident_plan(wording,context)
        if incident: return calculate(incident,question,context,{'kind':'timeline'} if incident['view']=='incident' else {})
        supplied_dates=dates_in(question)
        if (context.get('clarification') and context.get('plan') and context['plan'].get('shift')
            and len(supplied_dates)==1 and re.fullmatch(r'\s*(?:(?:за|бер[её]м|выбираю)\s+)?\d[\d.\-]*(?:\s+[а-я]+(?:\s+\d{4})?)?[.!]?\s*',question,re.I)):
            previous=calculate(context['plan'],question,context)
            if previous.get('choices'):
                if supplied_dates[0] not in {start[:10] for start in previous['choices']}:
                    return previous
                if trace is not None: trace['selection']=True
                return calculate({**context['plan'],'date':supplied_dates[0]},question,context,context.get('chart'))
        planning_question=wording if wording!=question.lower().replace('ё','е').strip() else question
        pending=(context.get('clarification') or {}).get('question','')
        if pending.startswith('По какому показателю сравнить') and len(context.get('turns',[]))>=2 and measure_in(question.lower()):
            planning_question=context['turns'][-2]+' '+question
        plan = get_model_plan(planning_question, context, model, ollama_port, trace)
    else:
        raise ValueError('Выберите один из доступных примеров или режим LLM.')
    spec=chart_request(question,context)[0]
    if plan['view']=='compare' and plan.get('by_day') and not hides_chart(question):
        spec=spec or {'kind':'line'}
    return calculate(plan, question, context, spec)


def calculate(plan, question, context=None, chart=None):
    context = context or {}
    plan = normalize(plan)
    with closing(sqlite3.connect((ROOT/'demo.sqlite3').as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        result = run_plan(db, plan)
        if plan['view'] == 'hourly' and result['status'] == 'ready':
            events = run_plan(db, {**{k:v for k,v in plan.items() if k not in ('order_status','week_baseline')}, 'view': 'stops'})
            if events['status'] == 'ready':
                result['events'] = events['rows']
            else:result['log_notice']=events['question']
        focus={}
        if result['status']=='ready' and result['rows']:
            base={k:plan[k] for k in ('machine','area') if k in plan}
            if plan['view'] in ('summary','loss'):
                row=result['rows'][0]
                scope={**base,'area':row['area'],'date':row['shift_start'][:10],'shift':row['shift'],'period':62}
                hours=run_plan(db,{'view':'hourly',**scope})['rows']
                if hours:
                    low=min(hours,key=lambda r:r['good'])
                    focus={**base,'area':row['area'],'at_hour':low['hour']}
                    log=run_plan(db,{'view':'stops',**scope})
                    result['hourly_preview']={'plan':{'view':'hourly',**scope},'rows':hours,'events':log['rows'],'status':'ready'}
                    if log['status']!='ready':result['log_notice']=log['question']
            elif plan['view']=='hourly':
                valid=[r for r in result['rows'] if r['defect_pct'] is not None]
                if valid:focus={**base,'at_hour':max(valid,key=lambda r:r['defect_pct'])['hour']}
            elif plan['view']=='incident':focus={**base,'at_hour':plan['at_hour']}
            if plan.get('week_baseline'):result['baseline']=weekly_result(db,plan,result,run_plan)
    if result['status']!='ready':note=result['question']
    elif plan['view']=='compare':
        metric=plan['measure']
        if plan.get('by_day'):
            labels=list(dict.fromkeys(r['series'] for r in result['rows']))
            note=METRICS[metric]+' по дням начала смен. '+', '.join(labels)+'.'
        else:
            lines=[METRICS[metric]]
            for r in result['rows']:
                detail=f" (годных {number(r['good'])}, брак {number(r['reject'])})" if metric=='defect_pct' else ''
                if metric=='avg_good':detail=f" ({number(r['good'])} годных за {r['days']} дн.)"
                lines.append(r['series']+' — '+number(r[metric])+detail)
            if len(result['rows'])==2:
                a,b=result['rows']
                if a[metric] is not None and b[metric] is not None:
                    unit='п. п.' if metric in ('defect_pct','load_pct') else 'станко-мин' if metric=='stop_min' else 'шт./день' if metric=='avg_good' else 'шт.'
                    lines.append('Разность (вторая строка минус первая): '+number(b[metric]-a[metric])+' '+unit)
            note='\n'.join(lines)
    elif plan['view']=='incident':
        row=result['rows'][0]
        if 'until' in plan:
            finish=plan['until'][11:] if plan['at_hour'][:10]==plan['until'][:10] else plan['until']
            window=f"За интервал {plan['at_hour']} — {finish}"
        else:window=f"За час с {row['hour']}"
        note=f"{window} годный выпуск составил {number(row['good'])} шт., брак — {number(row['reject'])} шт. Доля брака — {number(row['defect_pct'])} %."
        if result['events']:
            where='в интервале' if 'until' in plan else 'в этом часу'
            note+=' В журнале: '+'. '.join(f"{e['machine']}, {e['start'][11:]}–{e['end'][11:]}, {e['reason']} ({e['overlap_min']} мин {where})" for e in result['events'][:3])+'.'
        else:note+=' В журнале остановок за этот интервал событий нет.'
        if 'until' in plan:
            note+=f" Партий, завершённых в этом интервале по учебному журналу, — {row['batches']}."
    else: note=narrative(plan['view'],result['rows']) 
    if plan['view']=='hourly' and result['rows'] and OUTPUT_DROP.fullmatch(question.strip()):
        decreasing=[r for r in result['rows'] if r['delta_hour'] is not None and r['delta_hour']<0]
        if decreasing:
            row=min(decreasing,key=lambda r:r['delta_hour'])
            note=(f"Наибольшее снижение началось {row['hour']}. За этот час выпустили "
                  f"{number(row['good'])} годных, на {number(-row['delta_hour'])} шт. меньше, "
                  "чем за предыдущий час той же смены.")
        else:
            note='В выбранных сменах снижения выпуска относительно предыдущего часа не зафиксировано.'
    if plan.get('defect_reason') and result['status']=='ready':
        if result['rows']:
            r=result['rows'][0]
            note=f"«{r['defect_reason']}» — {number(r['pieces'])} шт., {number(r['share_pct'])} % всего брака в выбранном срезе."
        else:note=f"В этом срезе брак по причине «{plan['defect_reason']}» не зарегистрирован."
    if plan.get('shifts') and result['rows']:
        details=[]
        for seq in plan['shifts']:
            group=[r for r in result['rows'] if r['shift']==seq]
            good=sum(r['good'] for r in group)
            bad=sum(r['reject'] for r in group)
            target=sum(r['plan'] for r in group)
            metric=plan.get('shift_metric','good')
            value=f"{number(good)} годных при плане {number(target)}"
            if metric=='defect_pct':value=number(100*bad/(good+bad) if good+bad else None)+' % брака'
            elif metric=='reject':value=number(bad)+' шт. брака'
            elif metric=='stop_min':value=number(sum(r['stop_min'] for r in group) if all(r['stop_min'] is not None for r in group) else None)+' станко-мин простоя'
            elif metric=='load_pct':value=number(sum(r['load_pct'] for r in group)/len(group) if group and all(r['load_pct'] is not None for r in group) else None)+' % загрузки'
            elif metric=='net_loss':value=number(target-good)+' шт. (план минус факт)'
            details.append(f"смена {seq} — {value}")
        note='Сравнение смен. '+', '.join(details)+'. '+note
    if plan['view'] in ('summary','loss') and focus:
        hour=focus['at_hour']
        note+=' Минимальный часовой выпуск в этой смене начался '+hour+'.'
        end=(datetime.fromisoformat(hour)+timedelta(hours=1)).strftime('%Y-%m-%d %H:%M')
        relevant=[e for e in result['hourly_preview']['events'] if e['start']<end and e['end']>hour]
        if relevant:
            event=max(relevant,key=lambda e:datetime.fromisoformat(min(end,e['end']))-datetime.fromisoformat(max(hour,e['start'])))
            note+=f" В это время в журнале {event['machine']} записан простой {event['start'][11:]}–{event['end'][11:]} по причине «{event['reason']}»."
    if result.get('log_notice'):note+=' '+result['log_notice']
    if plan['view']=='daily' and result['rows'] and chart and chart.get('metric') in ('reject','defect_pct'):
        metric=chart['metric']
        values=[r for r in result['rows'] if r[metric] is not None]
        if values:
            peak=max(values,key=lambda r:r[metric])
            note=(f"Наибольшая доля брака — {number(peak[metric])} %." if metric=='defect_pct'
                  else f"Больше всего брака — {number(peak[metric])} шт.")+f" Дата начала смен — {peak['day']}."
    baseline=result.get('baseline',{})
    if baseline:
        metric=baseline.get('metric')
        pair=next(iter(baseline.get('comparison_rows',[])),None)
        if pair:
            unit='%' if metric in ('defect_pct','load_pct') else 'мин' if metric=='stop_min' or plan['view']=='stops' else 'шт.'
            note+=f" {pair['indicator']}: сейчас {number(pair['current_value'])} {unit}, неделей ранее {number(pair['prior_value'])} {unit}."
        else:note+=' '+(baseline.get('question') or 'Сопоставимого наблюдения неделю назад нет.')
    recommendation=advice(plan,result) if result['status']=='ready' else ''
    result.update(plan=plan, note=note, recommendation=recommendation,request=question, chart=chart or {},
                  chart_hidden=hides_chart(question),
                  context={'plan': plan if plan['view'] != 'clarify' else context.get('plan'),'chart':chart or {},
                           'focus': focus if plan['view']!='clarify' else context.get('focus',{}),
                           'clarification': {'view':'clarify','question':note} if result['status']=='clarify' else None,
                           'turns': (context.get('turns', []) + [question, note[:1400]])[-4:]})
    result['suggestions']=suggestions(result)
    return result


class API(BaseHTTPRequestHandler):
    def send_content(self, status, content, mime):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(content)

    def send_json(self, status, data):
        self.send_content(status, json.dumps(data, ensure_ascii=False, allow_nan=False).encode(), 'application/json; charset=utf-8')

    def do_GET(self):
        path = urlsplit(self.path).path
        assets = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'),
                  '/style.css': ('style.css', 'text/css')}
        if path == '/api/config':
            return self.send_json(200, {'model': self.server.model,
                                        'examples': {key: pair[0] for key, pair in EXAMPLES.items()}})
        if path not in assets:
            return self.send_error(404)
        name, mime = assets[path]
        self.send_content(200, (ROOT/name).read_bytes(), mime+'; charset=utf-8')

    def do_POST(self):
        host = self.headers.get('Host', '')
        allowed = {f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'}
        if host not in allowed or self.headers.get('Origin', 'http://'+host) != 'http://'+host:
            return self.send_error(403)
        if self.path != '/api/ask':
            return self.send_error(404)
        if self.headers.get_content_type() != 'application/json':
            return self.send_error(415)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 65536:
                return self.send_error(413)
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError('Требуется объект запроса.')
            result = answer(data, self.server.model, self.server.ollama_port)
        except ModelError as exc:
            return self.send_json(503, {'error': str(exc)})
        except (ValueError, TypeError) as exc:
            return self.send_json(400, {'error': str(exc)})
        except sqlite3.Error:
            return self.send_json(500, {'error': 'Не удалось прочитать учебную базу. Проверьте файл demo.sqlite3.'})
        self.send_json(200, result)


def main():
    parser = argparse.ArgumentParser(description='BI цеха с локальной моделью Ollama')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--ollama-port', type=int, default=11434)
    parser.add_argument('--model', default='qwen2.5:3b')
    args = parser.parse_args()
    if not (ROOT/'demo.sqlite3').is_file():
        parser.exit(1, 'Файл demo.sqlite3 отсутствует. Выполните py create_data.py.\n')
    try:
        server = ThreadingHTTPServer(('127.0.0.1', args.port), API)
    except OSError:
        parser.exit(1, 'Порт недоступен. Попробуйте py app.py --port 8766.\n')
    server.model, server.ollama_port = args.model, args.ollama_port
    print(f'http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
