"""Reconcile one observed production hour with intersecting logged events."""
import re
from datetime import datetime, timedelta

from question_scope import dates_in
from workshop import MACHINES, EQUIPMENT, SHIFT_COUNT


def incident_plan(question, context):
    text=question.lower().replace('ё','е')
    pending=(context.get('clarification') or {}).get('question','').startswith('Для разбора часа')
    if pending and len(context.get('turns',[]))>=2:
        original=context['turns'][-2].lower().replace('ё','е')
        if dates_in(text) and not re.search(r'\d:\d{2}',text) and not dates_in(original):
            text=original+' '+text
        elif not dates_in(text) and re.search(r'\d:\d{2}',text) and not re.search(r'\d:\d{2}',original):
            text=original+' '+text
    direct=re.search(r'(?:что (?:там )?(?:произошло|случилось)|разбер\w* час|разбор часа|почему.{0,30}(?:выпуск|просел|отста|упал|недовып)|почему\s*[?!.]*$)',text)
    clocks=re.findall(r'\b(\d{1,2}):(\d{2})\b',text)
    if not direct and not (len(clocks)==2 and re.search(r'просто|брак|выпуск|интервал|останов',text)) and not (pending and (dates_in(text) or clocks)): return None
    prior=context.get('plan') or {}
    focus=context.get('focus') or {}
    area_match=re.search(r'(?:участ(?:ок|к\w*)|лини\w*)\s+([абab])\b',text)
    area=('А' if area_match[1] in ('а','a') else 'Б') if area_match else focus.get('area',prior.get('area'))
    machine_match=re.search(r'\b[sсc][- –]?(\d{3,})\b',text)
    machine='S-'+machine_match[1] if machine_match else focus.get('machine',prior.get('machine'))
    if machine not in (*MACHINES,None): return {'view':'clarify','question':'Уточните код станка из справочника.'}
    if machine and area and machine not in EQUIPMENT.get(area,()):
        if machine_match and not area_match:area=None
        elif area_match and not machine_match:machine=None
    if prior.get('subjects') and len(prior['subjects'])>1 and not (area_match or machine_match):
        return {'view':'clarify','question':'Для разбора часа укажите один станок или участок, дату и время.'}
    dates=dates_in(text)
    if dates:
        try:datetime.fromisoformat(dates[0])
        except ValueError:return {'view':'clarify','question':'Для разбора часа укажите существующую дату.'}
    clock=re.search(r'\b(\d{1,2}):(\d{2})\b',text)
    if len(dates)>1 or len(clocks)>2 or any(int(h)>23 or int(m)>59 for h,m in clocks):
        return {'view':'clarify','question':'Для разбора часа укажите одну дату и время, например 16 ноября в 14:00.'}
    known=focus.get('at_hour','')
    day=dates[0] if dates else known[:10] or prior.get('date')
    hour=f'{int(clock[1]):02}:00' if clock else known[11:] if not dates or dates[0]==known[:10] else ''
    if not day or not hour:
        return {'view':'clarify','question':'Для разбора часа укажите дату и время, например «16 ноября в 14:00, участок А».'}
    bounds={}
    if len(clocks)==2:
        hour=f'{int(clocks[0][0]):02}:{clocks[0][1]}'
        start=datetime.fromisoformat(day+' '+hour)
        end=start.replace(hour=int(clocks[1][0]),minute=int(clocks[1][1]))
        if end==start:return {'view':'clarify','question':'Укажите разные времена начала и окончания интервала.'}
        if end<start:end+=timedelta(days=1)
        bounds['until']=end.strftime('%Y-%m-%d %H:%M')
    return {'view':'incident','at_hour':day+' '+hour,'period':SHIFT_COUNT,**bounds,
            **({'area':area} if area else {}),**({'machine':machine} if machine else {})}


def incident_result(db, p, run_plan):
    if 'until' in p:return interval_result(db,p,run_plan)
    begin=datetime.fromisoformat(p['at_hour'])
    end=(begin+timedelta(hours=1)).strftime('%Y-%m-%d %H:%M')
    shift=db.execute('SELECT seq,date(start) FROM shift_calendar WHERE start<=? AND end>?',(p['at_hour'],p['at_hour'])).fetchone()
    if not shift:return {'status':'unknown','question':'В учебном календаре отсутствует этот час.','rows':[]}
    scope={k:p[k] for k in ('area','machine') if k in p}
    scope.update(shift=shift[0],date=shift[1],period=SHIFT_COUNT)
    hours=run_plan(db,{'view':'hourly',**scope})
    stops=run_plan(db,{'view':'stops',**scope})
    for r in (hours,stops):
        if r['status']!='ready':return r
    rows=[r for r in hours['rows'] if r['hour']==p['at_hour']]
    events=[]
    for e in stops['rows']:
        start,finish=max(p['at_hour'],e['start']),min(end,e['end'])
        if start<finish:
            minutes=int((datetime.fromisoformat(finish)-datetime.fromisoformat(start)).total_seconds()//60)
            events.append({**e,'overlap_min':minutes,'clip_start':start,'clip_end':finish})
    return {**hours,'rows':rows,'events':events,'shift_count':1,'log_sql':stops['sql'],'log_bindings':stops['bindings']}


def interval_result(db,p,run_plan):
    start,end=p['at_hour'],p['until']
    selections=db.execute('SELECT seq,date(start),start,end,kind FROM shift_calendar WHERE start<? AND end>? ORDER BY start',(end,start)).fetchall()
    if not selections or selections[0][2]>start or selections[-1][3]<end:
        return {'status':'unknown','rows':[],'question':'Весь интервал должен находиться в учебном календаре.'}
    for seq,day,*_ in selections:
        scope={k:p[k] for k in ('area','machine') if k in p}
        for view in ('hourly','stops'):
            check=run_plan(db,dict(view=view,shift=seq,date=day,period=SHIFT_COUNT,**scope))
            if check['status']!='ready':return check
    params=dict(begin=start,finish=end,area=p.get('area'),machine=p.get('machine'))
    assets='SELECT machine FROM machine_ref WHERE (:area IS NULL OR area=:area) AND (:machine IS NULL OR machine=:machine)'
    log_sql=f"""WITH assets AS ({assets}) SELECT d.machine,d.start,d.end,d.reason,
        (unixepoch(d.end)-unixepoch(d.start))/60 minutes,MAX(d.start,:begin) clip_start,MIN(d.end,:finish) clip_end,
        (unixepoch(MIN(d.end,:finish))-unixepoch(MAX(d.start,:begin)))/60 overlap_min
        FROM downtime d JOIN assets USING(machine) WHERE d.start<:finish AND d.end>:begin ORDER BY d.start,d.machine,d.id"""
    cursor=db.execute(log_sql,params)
    events=[dict(zip((c[0] for c in cursor.description),r)) for r in cursor]
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_batch'").fetchone():
        return {'status':'unknown','question':'В этой версии учебной базы отсутствует журнал партий. Откройте базу из обновлённого архива.','rows':[]}
    mismatch=db.execute(f"""WITH assets AS ({assets}) SELECT 1 FROM production f JOIN assets USING(machine)
        LEFT JOIN production_batch b USING(machine,hour_start,order_id)
        WHERE f.hour_start>=substr(:begin,1,13)||':00' AND f.hour_start<:finish
        GROUP BY f.machine,f.hour_start,f.order_id HAVING f.good<>COALESCE(SUM(b.good),0)
        OR f.reject<>COALESCE(SUM(b.reject),0) LIMIT 1""",params).fetchone()
    if mismatch:return {'status':'unknown','question':'В выбранных часах журнал партий расходится с журналом выпуска. Требуется сверка записей.','rows':[]}
    source=f""" FROM production_batch JOIN ({assets}) USING(machine)
        WHERE completed_at>=:begin AND completed_at<:finish"""
    sql="SELECT COUNT(*) batches,COALESCE(SUM(good),0) good,COALESCE(SUM(reject),0) reject"+source
    count,good,bad=db.execute(sql,params).fetchone()
    cursor=db.execute('SELECT batch_id,completed_at,machine,order_id,good,reject'+source+' ORDER BY completed_at,batch_id LIMIT 100',params)
    keys=[c[0] for c in cursor.description]
    batches=[dict(zip(keys,r)) for r in cursor]
    row={'interval_start':start,'interval_end':end,'good':good,'reject':bad,'defect_pct':100*bad/(good+bad) if good+bad else None,'batches':count}
    return {'status':'ready','question':'','rows':[row],'events':events,'batch_rows':batches,'shift_count':len(selections),
            'selected_shifts':[dict(shift=seq,kind=kind,start=begin,end=finish) for seq,_,begin,finish,kind in selections],
            'sql':sql,'bindings':params,'log_sql':log_sql,'log_bindings':params}
