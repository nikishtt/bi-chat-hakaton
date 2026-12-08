"""Gradio report controls, shift selection and traceable findings."""
import sqlite3
from contextlib import closing
from uuid import uuid4

import gradio as gr

from app import EXAMPLES, ROOT, answer, calculate, number
from evidence import batch_journal, evidence, h, quality_html, table
from planner import ModelError, proposes_threshold
from workshop import SHIFT_COUNT, WEEK_SHIFTS
from comparison_scope import METRICS
from report_intent import REASONS
from report_visuals import baseline_chart


ANY = 'all'
LABEL = {'view':'Отчёт','period':'Последних смен','area':'Участок','kind':'Тип смены','shift':'Номер смены',
         'machine':'Станок','date':'Дата начала','lag_op':'Отклонение от плана','lag_pct':'Порог, %',
         'minutes_op':'Длительность','minutes':'Порог, мин','top':'Сколько станков',
         'previous_week':'Сравнить с прошлой неделей','order_status':'Статус заказа','week':'Календарная неделя'}
COMMON = {'view','period','area','kind','shift','shifts','machine','date','week','date_from','date_to'}
SPECIAL = {'summary':{'lag_op','lag_pct','previous_week'},'stops':{'minutes_op','minutes'},
           'ranking':{'top','order_status','excluded'},'hourly':{'order_status'},'load':set(),'totals':{'order_status'},
           'loss':set(),'defects':set(),'daily':{'order_status'},'machines':set(),'machine_load':set(),'daily_load':set(),'daily_stops':set()}
SIGNS={'<':'<','<=':'≤','>':'>','>=':'≥','=':'='}
SPECIAL['compare']={'dimension','measure','subjects','by_day','second_from','second_to','order_status'}
SPECIAL['incident']={'at_hour','until'}
SPECIAL['defects'].add('defect_reason')
LABEL.update(date_from='Начало периода',date_to='Конец периода',second_from='Начало второго периода',second_to='Конец второго периода',
             dimension='Сравнить по',subjects='Объекты',measure='Показатель',by_day='По дням',at_hour='Начало интервала',
             until='Конец интервала',shifts='Сравниваемые смены',defect_reason='Причина брака',excluded='Исключить станки')
DEFAULT = {'view':'summary','period':5,'lag_pct':None,'minutes':None,'top':3,'previous_week':False}


def plan_from_controls(values):
    p={k:values[k] for k in COMMON|SPECIAL[values['view']] if values[k] not in (ANY,None,'',[])}
    if p.get('date_from'):p['period']=SHIFT_COUNT
    for op,n in [('lag_op','lag_pct'),('minutes_op','minutes')]:
        if op not in p:
            p.pop(n,None)
        elif n not in p:
            raise ValueError('Для выбранного условия введите порог.')
    for field in ('period','shift','minutes','top'):
        if field in p:
            if not float(p[field]).is_integer():
                raise ValueError('Введите целое число в поле «'+LABEL[field]+'».')
            p[field]=int(p[field])
    if not p.get('previous_week'):
        p.pop('previous_week',None)
    return p


def describe(plan):
    if plan['view']=='clarify':
        return ''
    window='Весь учебный месяц' if plan['period']==SHIFT_COUNT else f"Последних смен: {plan['period']}"
    parts=[('Дата начала смены '+plan['date']) if plan.get('date') else window,'участок '+plan['area'] if plan.get('area') else 'все участки']
    if plan.get('date_from'):parts[0]=plan['date_from']+' — '+plan['date_to']+' включительно'
    if plan.get('second_from'):parts.insert(1,plan['second_from']+' — '+plan['second_to']+' включительно')
    if plan.get('subjects'):parts.append(', '.join(plan['subjects']))
    if plan.get('at_hour'):parts[0]=plan['at_hour']+(' — '+plan['until'] if plan.get('until') else '')
    if 'kind' in plan:
        parts.append('ночные смены' if plan['kind']=='night' else 'дневные смены')
    if 'shift' in plan: parts.append(f"смена {plan['shift']}")
    if plan.get('shifts'):parts.append('смены '+', '.join(map(str,plan['shifts'])))
    if plan.get('defect_reason'):parts.append(plan['defect_reason'])
    if plan.get('excluded'):parts.append('без '+', '.join(plan['excluded']))
    parts.extend(plan[k] for k in ('machine','order_status') if k in plan)
    if 'lag_op' in plan: parts.append(f"отклонение {SIGNS[plan['lag_op']]} {number(plan['lag_pct'])} %")
    if 'minutes_op' in plan: parts.append(f"простой {SIGNS[plan['minutes_op']]} {number(plan['minutes'])} мин")
    if plan['view']=='ranking': parts.append(f"первые {plan.get('top',3)}")
    if plan.get('previous_week') or plan.get('week_baseline'): parts.append('сравнение с прошлой неделей')
    if plan.get('week'):
        parts[0]=f"До {plan['period']} последних смен выбранной недели"
        parts.append('прошлая календарная неделя' if plan['week']=='previous' else 'текущая календарная неделя')
    return ' · '.join(parts)


def drill(parent, row):
    scope={'area':row['area'],'date':row['shift_start'][:10],'shift':row['shift'],'period':parent['plan']['period']}
    if 'machine' in parent['plan']:
        scope['machine']=parent['plan']['machine']
    if 'week' in parent['plan']:
        scope['week']=parent['plan']['week']
    query='Разбор выбранной смены'
    hours=calculate({'view':'hourly',**scope},query)
    stops=calculate({'view':'stops',**scope},query)
    summary=calculate({'view':'summary',**scope,'previous_week':parent['plan'].get('previous_week',False)},query)
    defects=calculate({'view':'defects',**scope},query)
    return hours,stops,summary,defects


def shift_calendar(result, label='Смены по учебной базе'):
    shifts=result.get('selected_shifts',[])
    if not shifts:
        return ''
    def stamp(value):
        day,time=value.split(' ')
        return '.'.join(reversed(day.split('-')))+' '+time
    bounds=f"с {stamp(shifts[0]['start'])} по {stamp(shifts[-1]['end'])}"
    caption=f"{label} · {len(shifts)} · {bounds}"
    records=[(s['shift'],s['kind'],stamp(s['start']),stamp(s['end'])) for s in shifts]
    return ('<details class="proof shift-calendar"><summary>'+h(caption)+'</summary>'
            '<p>Завершённые смены в выбранном календарном окне. Условия по показателям применяются к записям внутри него.</p>'+
            table(['Смена','Тип','Начало','Окончание'],records)+'</details>')


def build(model,port,chart,grid,audit_text,titles,page_title,names):
    def messages(history):
        return [{'role':m['role'],'content':m['text']+
                 ('\n\n[Открыть график](#report-'+m['key']+')' if 'key' in m else '')}
                for m in history]
    def state_of(r,history): return {'result':r,'history':history,'context':r['context']}
    def heading(r,origin):
        desc=describe(r['plan'])
        if r.get('selected_start'):
            desc+=' · начало '+r['selected_start']
        suggestion=('<p>Для слова «сильно» предложен порог 10 %. Его можно поменять в условиях.</p>'
                    if proposes_threshold(r['request']) and r['plan'].get('lag_pct')==-10 else '')
        title=titles[r['plan']['view']]
        if r['plan']['view']=='hourly' and r['chart'].get('metric')=='defect_pct':
            title='Доля брака по часам'
        return ('<h2>'+h(title)+'</h2><p class="conditions">'+h(origin)+
                (' · '+h(desc) if desc else '')+'</p>'+suggestion+shift_calendar(r)+
                shift_calendar(r.get('baseline',{}),'Смены неделей раньше'))
    with closing(sqlite3.connect((ROOT/'demo.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        dates=[r[0] for r in db.execute('SELECT DISTINCT date(start) FROM shift_calendar ORDER BY 1 DESC')]
        assets=db.execute('SELECT area,machine FROM machine_ref ORDER BY area,machine').fetchall()
    def all_choices(label, items): return [(label,ANY)]+[(str(x),x) for x in items]
    choices={
        'view':[(titles[v],v) for v in SPECIAL], 'period':list(range(1,SHIFT_COUNT+1)),
        'week':[('Весь календарь',ANY),('Текущая неделя','current'),('Предыдущая неделя','previous')],
        'area':all_choices('Все',sorted({a for a,_ in assets})), 'machine':all_choices('Все',[m for _,m in assets]),
        'kind':[('Все',ANY),('Дневные','day'),('Ночные','night')], 'shift':all_choices('Все',range(1,WEEK_SHIFTS+1)),
        'date':all_choices('Любая',dates), 'lag_op':[('Без порога',ANY)]+[(v,k) for k,v in SIGNS.items()],
        'minutes_op':[('Без порога',ANY)]+[(SIGNS[k],k) for k in ('>','>=','=')],
        'order_status':all_choices('Все',['в работе','завершён']),'defect_reason':all_choices('Все',REASONS),
        'shifts':list(range(1,WEEK_SHIFTS+1)),'excluded':[m for _,m in assets]}
    for k in ('date_from','date_to','second_from','second_to'): choices[k]=all_choices('Любая',dates)
    choices.update(dimension=[('Весь срез','total'),('Станки','machine'),('Участки','area')],
        subjects=sorted({m for _,m in assets}|{a for a,_ in assets}),measure=[(v,k) for k,v in METRICS.items()])
    def value(p,k):
        extra={'dimension':'total','subjects':[],'shifts':[],'excluded':[],'measure':'good','by_day':False,'at_hour':'','until':''}
        return p.get(k,extra.get(k,DEFAULT.get(k,ANY)))

    with gr.Blocks(title=page_title,analytics_enabled=False) as ui:
        session=gr.State({})
        with gr.Column(elem_id='workspace'):
            with gr.Row(elem_id='chat-nav'):
                gr.HTML('<h1>Чат цеха</h1>')
                reset=gr.Button('Новый чат',size='sm',scale=0,min_width=100)
            chat=gr.Chatbot(value=[],show_label=False,height='clamp(280px, 56vh, 650px)',buttons=[],layout='bubble',
                            placeholder='О чём спросить цех?',elem_id='dialogue')
            history_action=gr.Button('Перейти к выбранному расчёту',visible='hidden',elem_id='open-history-plot')
            date_choice=gr.Radio(choices=[],label='Выберите дату начала смены',visible=False,elem_id='choose-date')
            with gr.Row(elem_id='composer'):
                prompt=gr.Textbox(show_label=False,label='Сообщение',placeholder='Спросите про цех…',
                                  lines=1,max_lines=5,max_length=1000,container=False,elem_id='question',scale=8,min_width=160)
                send=gr.Button('Отправить',variant='primary',scale=0,min_width=100)
            status=gr.Markdown('',elem_id='notice')
            follow=gr.Radio(choices=[],label='Продолжить разбор',visible=False,interactive=True,elem_id='followups')
            with gr.Row(elem_id='starters') as starters:
                shortcuts=[(gr.Button(label,size='sm'),key) for label,key in
                           [('Выпуск за месяц','daily'),('Где отстаём?','loss'),('Сравнить станки','machines')]]
            with gr.Group(visible=False,elem_id='result-panel') as panel:
                heading_box=gr.HTML('',elem_id='result-title')
                tab=gr.Dataframe(visible=False,interactive=False,label='Данные выборки',max_height=325,elem_id='bi-table')
                batch_proof=gr.HTML('',visible=False,elem_id='batch-records')
                main_plot=gr.Plot(show_label=False,visible=False,elem_id='report-plot')
                second_plot=gr.Plot(show_label=False,visible=False,elem_id='report-extra')
                previous_table=gr.Dataframe(interactive=False,visible=False,label='Сопоставимый период неделей раньше',max_height=240)
                events=gr.Dataframe(interactive=False,visible=False,label='Записи журнала остановок',max_height=225)
                with gr.Group(visible=False,elem_id='shift-detail') as detail:
                    detail_title=gr.HTML()
                    detail_plot=gr.Plot(show_label=False)
                    detail_hours=gr.Dataframe(interactive=False,label='Выпуск и брак по часам',max_height=270)
                    detail_log=gr.HTML()
                    close_detail=gr.Button('Закрыть разбор смены')
            with gr.Accordion('Данные и настройки',open=False,elem_id='report-tools'):
                with gr.Accordion('Ещё примеры',open=False):
                    pick=gr.Dropdown(choices=[(v[0],k) for k,v in EXAMPLES.items()],value='lag',label='Вопрос')
                    sample=gr.Button('Открыть пример')
                with gr.Accordion('Изменить условия',open=False,elem_id='editor'):
                    controls={}
                    for group in [('view','period','area','kind'),('shift','shifts','date','week','machine','order_status','defect_reason'),
                                  ('lag_op','lag_pct','minutes_op','minutes','top','excluded','previous_week'),
                                  ('date_from','date_to','second_from','second_to'),('dimension','subjects','measure','by_day','at_hour','until')]:
                        with gr.Row():
                            for k in group:
                                opts=dict(label=LABEL[k],value=value({},k),min_width=118,
                                          visible=k in COMMON|SPECIAL['summary'],elem_id='f-'+k)
                                if k in choices:
                                    controls[k]=gr.Dropdown(choices=choices[k],allow_custom_value=False,multiselect=k in ('subjects','shifts','excluded'),**opts)
                                elif k in ('previous_week','by_day'):
                                    controls[k]=gr.Checkbox(**opts)
                                elif k in ('at_hour','until'):controls[k]=gr.Textbox(**opts)
                                else:
                                    controls[k]=gr.Number(**opts)
                    apply=gr.Button('Применить условия',variant='primary')
                proofs=gr.HTML('',elem_id='proofs')
                with gr.Accordion('SQL и параметры',open=False,visible=False) as audit:
                    sql=gr.Code(value='',label='Запрос к базе',interactive=False,language=None)
                with gr.Accordion('Проверка модели',open=False):
                    gr.HTML(quality_html(),elem_id='quality')

        def editor_values(plan):
            view=plan.get('view','summary')
            if view=='clarify': view='summary'
            return {c:gr.update(value=view if k=='view' else value(plan,k),visible=k in COMMON|SPECIAL[view])
                    for k,c in controls.items()}

        def display(r,state,origin,*,reopen=False):
            rows,stops=r['rows'],r.get('events',[])
            p=r['plan']
            figure=extra=None
            text=r['note']
            if r.get('recommendation'):text+='\n\nРекомендация. '+r['recommendation']
            baseline=r.get('baseline',{})
            previous=baseline.get('comparison_rows',[])
            if rows and not r['chart_hidden']:
                try: figure=chart(r)
                except ValueError as exc:
                    text+='\n\n'+str(exc)+' В панели показан стандартный график для этого отчёта.'
                    figure=chart({**r,'chart':{}})
                if previous and not r['chart'].get('single'):
                    extra=baseline_chart(baseline,names)
                elif figure is not None and r.get('hourly_preview') and not r['chart']:
                    extra=chart(r['hourly_preview'])
            if rows: text+='\n\n'+describe(p)
            if rows and r.get('shift_count'):text+=f" · Смен в выборке: {r['shift_count']}"
            history=state.get('history',[])
            if not reopen:
                entry={'role':'assistant','text':text}
                if figure is not None:
                    entry.update(key=uuid4().hex,plan=p,chart=r['chart'],request=r['request'],context=r['context'])
                history=(history+[{'role':'user','text':r['request']},entry])[-60:]
            return {session:state_of(r,history),chat:messages(history),prompt:'',status:'',heading_box:heading(r,origin),
                    panel:gr.update(visible=bool(rows or r.get('selected_shifts'))),main_plot:gr.update(value=figure,visible=figure is not None),
                    second_plot:gr.update(value=extra,visible=extra is not None),
                    batch_proof:gr.update(value=batch_journal(r),visible='batch_rows' in r),
                    previous_table:gr.update(value=grid(previous),visible=bool(previous)),
                    starters:gr.update(visible=False),tab:gr.update(value=grid(rows),visible=bool(rows),
                    label='Смены и участки · нажмите строку для разбора' if p['view'] in ('summary','loss') else 'Данные выборки'),
                    date_choice:gr.update(choices=[(s,s[:10]) for s in r.get('choices',[])],value=None,visible=bool(r.get('choices'))),
                    follow:gr.update(choices=r['suggestions'],value=None,visible=bool(r['suggestions']),
                                     label='Уточните выбор' if r['status']=='clarify' else 'Продолжить разбор'),
                    events:gr.update(value=grid(stops),visible=bool(stops)),detail:gr.update(visible=False),
                    proofs:evidence(r),audit:gr.update(visible=True),sql:audit_text(r),
                    **editor_values((state.get('context',{}).get('plan') or {}) if p['view']=='clarify' else p)}

        def error(exc,state):
            msg='Не удалось прочитать базу.' if isinstance(exc,sqlite3.Error) else str(exc)
            note=' На экране показан предыдущий расчёт.' if state.get('result') else ''
            return {status:'**Запрос не выполнен.** '+msg+' Можно исправить условия вручную.'+note}

        def open_chart(key,state):
            entry=next((m for m in state.get('history',[]) if m.get('key')==key and key),None)
            if not entry:
                return {}
            r=calculate(entry['plan'],entry['request'],chart=entry['chart'])
            r['context']=entry['context']
            return display(r,state,'Из истории чата',reopen=True)

        def ask(text,state):
            try:
                r=answer({'mode':'llm','question':text,'context':state.get('context',{})},model,port)
                return display(r,state,'По вопросу')
            except (ModelError,ValueError,sqlite3.Error) as exc:
                return error(exc,state)

        def example(key,state):
            return display(answer({'mode':'example','id':key},model,port),state,'Пример')

        def manual(state,*fields):
            try:
                plan=plan_from_controls(dict(zip(controls,fields,strict=True)))
                prior=(state.get('context') or {}).get('plan') or {}
                if prior.get('week_baseline') and prior['view']==plan['view']:plan['week_baseline']=True
                r=calculate(plan,'Условия заданы вручную. '+describe(plan),state.get('context'))
                return display(r,state,'Выбранные условия')
            except (ValueError,sqlite3.Error) as exc:
                return error(exc,state)

        def clear():
            return {session:{},chat:[],prompt:'',heading_box:'',status:'',starters:gr.update(visible=True),date_choice:gr.update(visible=False),tab:gr.update(visible=False),
                    follow:gr.update(choices=[],value=None,visible=False),
                    batch_proof:gr.update(value='',visible=False),
                    panel:gr.update(visible=False),main_plot:gr.update(value=None,visible=False),second_plot:gr.update(value=None,visible=False),
                    previous_table:gr.update(visible=False),detail:gr.update(visible=False),proofs:'',events:gr.update(visible=False),
                    audit:gr.update(visible=False),sql:'',**editor_values({'view':'summary','period':5})}

        def select(state,evt:gr.SelectData):
            r=state.get('result',{})
            if r.get('plan',{}).get('view') not in ('summary','loss') or not evt.selected:
                return {detail:gr.update(visible=False)}
            values=evt.row_value or []
            if len(values)<3:
                return {detail:gr.update(visible=False)}
            row=next((x for x in r['rows'] if (x['shift_start'],x['area'])==(str(values[1]),str(values[2]))),None)
            if not row:
                return {detail:gr.update(visible=False)}
            hourly,log,summary,defects=drill(r,row)
            stop_rows=[(e['machine'],e['start'],e['end'],e['minutes'],e['reason']) for e in log['rows']]
            detail_sources=('<h4>Журнал остановок</h4>'+table(['Станок','Начало','Конец','Минуты','Причина'],stop_rows)+
                            '<h4>Причины брака</h4><p>'+h(defects['note'])+'</p>'+
                            table(['Причина','Изделия, шт.','Доля брака, %'],
                                  [(x['defect_reason'],x['pieces'],number(x['share_pct'])) for x in defects['rows']])+
                            evidence(summary)+evidence(hourly)+(evidence(log) if stop_rows else ''))
            return {detail:gr.update(visible=True),detail_title:'<h3>Участок '+h(row['area'])+' · смена '+
                    h(row['shift'])+'</h3><p>Начало '+h(row['shift_start'])+'</p>',detail_plot:chart(hourly),
                    detail_hours:grid(hourly['rows']),detail_log:detail_sources}

        outputs=[session,chat,prompt,status,heading_box,date_choice,follow,panel,tab,batch_proof,main_plot,second_plot,previous_table,detail,proofs,events,audit,sql,starters,*controls.values()]
        timing={'concurrency_id':'report','concurrency_limit':1,'show_progress':'hidden'}
        gr.on([send.click,prompt.submit],ask,[prompt,session],outputs,api_name='ask',
              **{**timing,'show_progress':'minimal','show_progress_on':[status]})
        sample.click(example,[pick,session],outputs,api_name='example',**timing)
        def shortcut(key):
            def open_example(state): return example(key,state)
            return open_example
        for button,key in shortcuts:
            button.click(shortcut(key),[session],outputs,**timing)
        date_choice.input(ask,[date_choice,session],outputs,api_name='choose_shift_date',**timing)
        follow.input(ask,[follow,session],outputs,api_name='followup',**timing)
        reset.click(clear,[],outputs,api_name='reset_report',**timing)
        ui.load(None,js="""() => {
            const chat = document.getElementById('dialogue');
            if (!chat || chat.dataset.historyLinks) return;
            chat.dataset.historyLinks = 'ready';
            chat.addEventListener('click', event => {
                const link = event.target.closest('a[href*="#report-"]');
                const key = link?.hash.match(/^#report-([0-9a-f]{32})$/);
                if (!key || link.origin !== location.origin || link.pathname !== location.pathname) return;
                event.preventDefault();
                const action = document.getElementById('open-history-plot');
                action.dataset.key = key[1];
                (action.querySelector('button') || action).click();
            });
        }""")
        history_action.click(open_chart,[history_action,session],outputs,
            js="(_,state) => [document.getElementById('open-history-plot').dataset.key,state]",**timing).success(
            None,js="() => requestAnimationFrame(() => document.getElementById('report-plot')?.scrollIntoView({block:'center'}))")
        chat.clear(clear,[],outputs,**timing)
        apply.click(manual,[session,*controls.values()],outputs,api_name='apply_filters',**timing)
        dependent={k:v for k,v in controls.items() if k not in COMMON}
        def show_fields(view):
            return {w:gr.update(visible=k in SPECIAL[view]) for k,w in dependent.items()}
        controls['view'].input(show_fields,[controls['view']],list(dependent.values()),queue=False)
        tab.select(select,[session],[detail,detail_title,detail_plot,detail_hours,detail_log],**timing)
        close_detail.click(lambda:gr.update(visible=False),[],[detail],**timing)
    return ui
