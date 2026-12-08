"""Findings and next checks anchored to the rows returned by the query."""
from datetime import datetime, timedelta
from workshop import AS_OF, START


def weekly_result(db,plan,current,run_plan):
    p={k:v for k,v in plan.items() if k!='week_baseline'}
    for key in ('date','date_from','date_to'):
        if key in p:
            day=datetime.fromisoformat(p[key])-timedelta(days=7)
            if day.date()<START.date():return {'status':'unknown','rows':[],'question':'В учебной базе нет полного сопоставимого периода неделей раньше.'}
            p[key]=day.date().isoformat()
    as_of=(datetime.fromisoformat(AS_OF)-timedelta(days=7)).strftime('%Y-%m-%d %H:%M')
    if p['view']=='ranking':p['top']=100
    result=run_plan(db,p,as_of=as_of)
    if result['status']!='ready':return result
    view=p['view']
    if view=='stops':
        return {**result,'comparison_rows':[{'indicator':'Сумма длительностей записей, мин',
          'current_value':sum(r['minutes'] for r in current['rows']),'prior_value':sum(r['minutes'] for r in result['rows'])}]}
    field={'ranking':'defect_pct','defects':'pieces','load':'load_pct','machine_load':'load_pct','daily_load':'load_pct',
           'daily_stops':'stop_min','machines':'net_loss','loss':'net_loss','hourly':'good','totals':'good','daily':'good'}.get(view)
    if not field:return result
    def label(r,offset):
        if 'shift_start' in r:
            stamp=datetime.fromisoformat(r['shift_start'])+timedelta(days=7 if offset else 0)
            return f"{stamp:%Y-%m-%d %H:%M} · {r['area']}"
        for key in ('machine','defect_reason','hour','day'):
            if key in r:
                if key in ('hour','day') and offset:return (datetime.fromisoformat(r[key])+timedelta(days=7)).isoformat(' ',timespec='minutes')[:len(r[key])]
                return r[key]
        return p.get('area','Цех')
    previous={label(r,True):r[field] for r in result['rows']}
    result['comparison_rows']=[{'indicator':label(r,False),'current_value':r[field],'prior_value':previous.get(label(r,False))} for r in current['rows']]
    result['metric']=field
    return result


def advice(plan,result):
    view=plan['view']
    rows=result['rows']
    if not rows:return ''
    events=result.get('events',[]) or (rows if view=='stops' else (result.get('hourly_preview') or {}).get('events',[]))
    if events:
        event=max(events,key=lambda e:e.get('overlap_min',e.get('minutes',0)))
        reason=event['reason'].lower()
        action=('сверьте подачу заготовок с заявкой на материал и журналом конвейера' if 'материал' in reason else
                'проверьте журнал срабатываний датчика и время возврата в работу' if 'датчик' in reason else
                'проверьте запись мастера о регулировке узла подачи' if 'подач' in reason else
                'сверьте причину остановки и время восстановления с журналом инцидентов')
        return f"По станку {event['machine']} {action}."
    if view=='defects':
        reason=rows[0]['defect_reason']
        return {'отклонение размера':'Проверьте настройку размера и калибровку измерительного инструмента.',
                'дефект поверхности':'Проверьте состояние оснастки и результаты осмотра поверхности.'}.get(reason,'Уточните описание дефекта в журнале качества.')
    if view=='ranking':return f"Проверьте журнал брака {rows[0]['machine']} и сравните причины по сменам."
    if view in ('load','machine_load','daily_load'):return 'Сопоставьте загрузку с фондом времени и плановыми переналадками.'
    if view in ('summary','loss','machines'):return 'Сверьте сменное задание и фактическую выработку в часах наибольшего отставания.'
    if view=='incident':return 'Сверьте почасовые записи с журналом мастера, чтобы уточнить обстоятельства выпуска.'
    return 'Проверьте смены с наибольшим отклонением по журналам выпуска и брака.'
