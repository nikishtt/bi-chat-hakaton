"""Parameterized analytical templates for the synthetic workshop database."""

from dataclasses import dataclass
import json
from datetime import date, timedelta
from math import isfinite
from workshop import AS_OF


SCOPE = """
WITH RECURSIVE latest AS (
    SELECT * FROM shift_calendar WHERE end <= :as_of
    AND (:week_start IS NULL OR (date(start)>=:week_start AND date(start)<date(:week_start,'+7 days')))
    ORDER BY end DESC, shift_id DESC LIMIT :num
), selected AS (
    SELECT * FROM latest WHERE (:kind IS NULL OR kind=:kind)
    AND (:shift IS NULL OR seq=:shift)
    AND (:shifts='[]' OR seq IN (SELECT value FROM json_each(:shifts)))
    AND (:shift_date IS NULL OR date(start)=:shift_date)
    AND (:date_from IS NULL OR date(start) BETWEEN :date_from AND :date_to
         OR date(start) BETWEEN :second_from AND :second_to)
), assets AS (
    SELECT machine,area FROM machine_ref WHERE (:area IS NULL OR area=:area)
    AND (:machine IS NULL OR machine=:machine)
    AND machine NOT IN (SELECT value FROM json_each(:excluded))
    AND (:subjects='[]' OR CASE :dimension WHEN 'machine' THEN machine WHEN 'area' THEN area END IN (SELECT value FROM json_each(:subjects)))
)
"""
FACTS = """
, intervals(shift_id,hour,end) AS (
    SELECT shift_id,start,end FROM selected
    UNION ALL
    SELECT shift_id,strftime('%Y-%m-%d %H:%M',hour,'+1 hour'),end
    FROM intervals WHERE strftime('%Y-%m-%d %H:%M',hour,'+1 hour')<end
), facts AS (
    SELECT i.shift_id,i.hour,a.machine,a.area,COUNT(f.order_id) AS observations,
           SUM(CASE WHEN :status IS NULL OR o.status=:status THEN f.good ELSE 0 END) AS good,
           SUM(CASE WHEN :status IS NULL OR o.status=:status THEN f.reject ELSE 0 END) AS reject
    FROM intervals i CROSS JOIN assets a
    LEFT JOIN production f ON f.shift_id=i.shift_id AND f.machine=a.machine AND f.hour_start=i.hour
    LEFT JOIN order_ref o ON o.order_id=f.order_id
    GROUP BY i.shift_id,i.hour,a.machine,a.area
)
"""
STATES = """
, balance AS (
    SELECT s.shift_id,a.machine,COUNT(t.state) AS states,SUM(t.minutes) AS observed,
           (unixepoch(s.end)-unixepoch(s.start))/60 AS available,
           SUM(CASE WHEN t.state='работа' THEN t.minutes ELSE 0 END) AS run
    FROM selected s CROSS JOIN assets a
    LEFT JOIN state_minutes t ON t.shift_id=s.shift_id AND t.machine=a.machine
    GROUP BY s.shift_id,a.machine
)
"""
METRICS = {
    'good': 'SUM(good)',
    'reject': 'SUM(reject)',
    'defect_pct': '100.0*SUM(reject)/NULLIF(SUM(good+reject),0)',
}


class UnsupportedQuery(ValueError):
    """This combination cannot be answered by an available template."""


@dataclass
class QueryResult:
    status: str
    rows: list
    question: str
    sql: str | None
    bindings: dict | None


def compile_query(q):
    """Return one bound SQL statement. The two engine-prefixed columns communicate data issues."""
    kind = {None:None, 'night':'ночная', 'day':'дневная'}.get(q.shift_type)
    if kind is None and q.shift_type is not None:
        raise UnsupportedQuery('Уточните тип смены.')
    if type(q.last_shifts) is not int or q.last_shifts < 1:
        raise UnsupportedQuery('Уточните положительное число завершённых смен.')
    status = getattr(q, 'order_status', None)
    as_of=getattr(q,'as_of',None) or AS_OF
    params = dict(as_of=as_of, num=q.last_shifts, shift=q.shift_id, kind=kind,
                  area=q.area, machine=q.machine, status=status, shift_date=getattr(q,'shift_date',None))
    week=getattr(q,'week',None)
    anchor=date.fromisoformat(as_of[:10])
    monday=anchor-timedelta(days=anchor.weekday()+(7 if week=='previous' else 0))
    params['week_start']=monday.isoformat() if week else None
    params['shifts']=json.dumps(getattr(q,'shifts',()))
    params['excluded']=json.dumps(getattr(q,'excluded',()))
    for key in ('date_from','date_to','second_from','second_to'):
        params[key]=getattr(q,key,None)
    params.update(subjects=json.dumps(getattr(q,'subjects',()),ensure_ascii=False),dimension=getattr(q,'dimension','total'))
    issues = [
        (":week_start IS NULL AND :shift_date IS NULL AND :date_from IS NULL AND (SELECT COUNT(*) FROM latest)<:num", 'unknown', "'В календаре недостаточно завершённых смен для выбранного окна.'"),
        (":shift IS NOT NULL AND (SELECT COUNT(*) FROM selected)>1", 'clarify', "'Номер смены встречается на нескольких датах. Уточните дату начала смены.'"),
        ("NOT EXISTS (SELECT 1 FROM selected)", 'unknown', "'В выбранном окне нет такой смены.'"),
        ("EXISTS (SELECT value FROM json_each(:shifts) EXCEPT SELECT seq FROM selected)",'clarify',"'Одна из сравниваемых смен не входит в выбранный период. Уточните период.'"),
        ("NOT EXISTS (SELECT 1 FROM assets)", 'clarify', "'Проверьте участок и код станка по справочнику.'"),
        (":status IS NOT NULL AND NOT EXISTS (SELECT 1 FROM order_ref WHERE status=:status)", 'clarify', "'Уточните статус заказа.'"),
    ]
    ctes = SCOPE
    metrics = set(q.metrics)
    group = tuple(q.group)
    if not metrics:
        raise UnsupportedQuery('Уточните показатель.')
    if q.duration and group != ('event',):
        raise UnsupportedQuery('Чтобы отобрать остановки по длительности, выберите журнал событий.')
    if q.limit is not None and group != ('machine',):
        raise UnsupportedQuery('Ограничение числа позиций применяется к рейтингу станков.')
    if q.comparison not in (None, 'plan', 'previous_week'):
        raise UnsupportedQuery('Уточните базу сравнения.')
    if q.comparison == 'plan' and group != ('shift','area'):
        raise UnsupportedQuery('План доступен в разрезе смен и участков.')
    if q.comparison == 'previous_week' and group != ('shift','area'):
        raise UnsupportedQuery('Для сравнения по неделям выберите сводку по сменам и участкам.')
    if q.deviation_filter and group != ('shift','area'):
        raise UnsupportedQuery('Условие отклонения применяется к сменному плану участка.')

    if group==('comparison',):
        from comparison_sql import comparison_query
        columns,body,extra,checks=comparison_query(q,params)
        ctes+=extra
        issues.extend(checks)
    elif group == ('event',) and q.duration and metrics == {'downtime'} and not status:
        signs = {'>':'>', '>=':'>=', '=':'='}
        sign, duration = q.duration
        if sign not in signs or duration < 0:
            raise UnsupportedQuery('Уточните условие длительности остановки.')
        params['duration'] = duration
        issues.append(("""EXISTS (SELECT 1 FROM selected s CROSS JOIN assets a
            LEFT JOIN downtime_coverage c ON c.shift_id=s.shift_id AND c.machine=a.machine
            WHERE c.is_complete IS NOT 1)""", 'unknown', "'Журнал остановок неполон для выбранных смен и станков.'"))
        columns = ['machine','start','end','reason','minutes','event_start','event_end']
        body = f"""SELECT d.machine,d.clip_start AS start,d.clip_end AS end,d.reason,
            (unixepoch(d.clip_end)-unixepoch(d.clip_start))/60 AS minutes,original.start event_start,original.end event_end
            FROM downtime_clipped d JOIN downtime original USING(id) JOIN selected s USING(shift_id) JOIN assets a ON a.machine=d.machine
            WHERE unixepoch(d.clip_end)-unixepoch(d.clip_start) {signs[sign]} 60*:duration
            ORDER BY d.clip_start,d.machine,d.id"""
    elif group in ((),('machine',),('day',)) and metrics == {'load_pct'} and not status:
        ctes += STATES
        issues.append(("EXISTS (SELECT 1 FROM balance WHERE states<>3 OR observed IS NOT available)",
                       'unknown', "'Неполный баланс времени одного или нескольких станков.'"))
        columns = ['load_pct']
        if group: columns.insert(0,group[0])
        dimension={(): '',('machine',):'machine,',('day',):'date(s.start) AS day,'}[group]
        body = 'SELECT '+dimension+'100.0*SUM(run)/NULLIF(SUM(available),0) AS load_pct FROM balance JOIN selected s USING(shift_id)'
        if group==('machine',): body+=' GROUP BY machine ORDER BY load_pct DESC,machine'
        if group==('day',): body+=' GROUP BY day ORDER BY day'
    elif group==('day',) and metrics=={'stop_min'} and not status:
        issues.append(("""EXISTS (SELECT 1 FROM selected CROSS JOIN assets LEFT JOIN downtime_coverage
            USING(shift_id,machine) WHERE is_complete IS NOT 1)""",'unknown',"'Журнал остановок неполон.'"))
        columns=['day','stop_min']
        body="""SELECT date(s.start) day,COALESCE(SUM(d.minutes),0) stop_min FROM selected s
                CROSS JOIN assets a LEFT JOIN downtime_union d USING(shift_id,machine)
                GROUP BY day ORDER BY day"""
    else:
        ctes += FACTS
        issues.append(("EXISTS (SELECT 1 FROM facts WHERE observations=0)", 'unknown',
                       """(SELECT 'Нет наблюдения за машино-час ' || machine || ' ' || hour ||
                       '. Пропусков: ' || (SELECT COUNT(*) FROM facts WHERE observations=0)
                       FROM facts WHERE observations=0 ORDER BY hour,machine LIMIT 1)"""))
        if group == ('shift','area') and (metrics <= {'good','plan','deviation_pct','defect_pct'} or metrics=={'loss'}) and not status:
            source='shift_kpi'
            if q.machine:
                source='asset_kpi'
                ctes+=""", asset_kpi AS (
                    SELECT s.shift_id,s.seq,s.start,s.end,s.kind,m.area,p.plan_good,
                    SUM(f.good) good,SUM(f.reject) reject,
                    100.0*(SUM(f.good)-p.plan_good)/NULLIF(p.plan_good,0) dev_pct,
                    100.0*SUM(f.reject)/NULLIF(SUM(f.good+f.reject),0) bad_pct,
                    CASE WHEN c.is_complete=1 THEN COALESCE((SELECT SUM(u.minutes) FROM downtime_union u
                        WHERE u.shift_id=s.shift_id AND u.machine=:machine),0) END AS stop_min
                    FROM shift_calendar s JOIN production f USING(shift_id) JOIN machine_ref m USING(machine)
                    LEFT JOIN machine_plan p ON p.shift_id=s.shift_id AND p.machine=m.machine
                    LEFT JOIN downtime_coverage c ON c.shift_id=s.shift_id AND c.machine=m.machine
                    WHERE m.machine=:machine GROUP BY s.shift_id
                    HAVING COUNT(DISTINCT f.hour_start)=(unixepoch(s.end)-unixepoch(s.start))/3600)"""
                issues.append(("EXISTS (SELECT 1 FROM selected LEFT JOIN machine_plan m ON m.shift_id=selected.shift_id AND m.machine=:machine WHERE m.plan_good IS NULL)",
                               'unknown',"'В выбранных сменах отсутствует план станка.'"))
            issues.append(("""EXISTS (SELECT 1 FROM selected s CROSS JOIN (SELECT DISTINCT area FROM assets) a
                           LEFT JOIN plan p ON p.shift_id=s.shift_id AND p.area=a.area
                           WHERE p.plan_good IS NULL)""", 'unknown', "'Отсутствует сменный план участка.'"))
            columns = ['shift','shift_start','area','plan','good','deviation_pct','defect_pct','stop_min','reject']
            projection = ('k.seq AS shift,k.start AS shift_start,k.area,k.plan_good AS plan,k.good,'
                          'k.dev_pct AS deviation_pct,k.bad_pct AS defect_pct,k.stop_min,k.reject')
            history = ''
            if q.shifts:
                ctes+=STATES
                projection+=""", (SELECT CASE WHEN MIN(b.states=3 AND b.observed=b.available)=1 THEN
                    100.0*SUM(b.run)/NULLIF(SUM(b.available),0) END FROM balance b JOIN assets a USING(machine)
                    WHERE b.shift_id=k.shift_id AND a.area=k.area) AS load_pct"""
                columns.append('load_pct')
            if q.comparison == 'previous_week':
                columns += ['previous_good','change_good','change_defect_pp']
                projection += ',b.good AS previous_good,k.good-b.good AS change_good,k.bad_pct-b.bad_pct AS change_defect_pp'
                history = f"""LEFT JOIN {source} b ON b.area=k.area AND b.kind=k.kind
                    AND b.start=strftime('%Y-%m-%d %H:%M',k.start,'-7 days')
                    AND b.end=strftime('%Y-%m-%d %H:%M',k.end,'-7 days')"""
            body = f"""SELECT {projection} FROM {source} k JOIN selected s USING(shift_id)
                       {history} WHERE k.area IN (SELECT area FROM assets)"""
            if q.deviation_filter:
                sign, params['cutoff'] = q.deviation_filter
                if (sign not in ('<','<=','>','>=','=') or
                        type(params['cutoff']) not in (int,float) or not isfinite(params['cutoff'])):
                    raise UnsupportedQuery('Уточните условие отклонения от плана.')
                body += f' AND k.dev_pct {sign} :cutoff'
            body += ' ORDER BY k.dev_pct,k.seq,k.area'
            if metrics=={'loss'}:
                columns=['shift','shift_start','area','plan','good','net_loss','contribution_pct']
                body=f"""SELECT k.seq AS shift,k.start AS shift_start,k.area,k.plan_good AS plan,k.good,
                       k.plan_good-k.good AS net_loss,
                       CASE WHEN SUM(k.plan_good-k.good) OVER()>0 THEN
                       100.0*(k.plan_good-k.good)/SUM(k.plan_good-k.good) OVER() END AS contribution_pct
                       ,k.reject,k.bad_pct AS defect_pct,k.dev_pct AS deviation_pct,k.stop_min
                       FROM {source} k JOIN selected s USING(shift_id)
                       WHERE k.area IN (SELECT area FROM assets)
                       ORDER BY net_loss DESC,k.start,k.area"""
                columns+=['reject','defect_pct','deviation_pct','stop_min']
            if q.machine:
                columns+=['machine']
                body='SELECT z.*,:machine AS machine FROM ('+body+') z'
        elif group==('reason',) and metrics=={'defects'} and not status:
            issues.append(("""EXISTS (SELECT f.shift_id,f.machine FROM facts f GROUP BY f.shift_id,f.machine
                HAVING SUM(f.reject)<>COALESCE((SELECT SUM(d.pieces) FROM defect_detail d
                WHERE d.shift_id=f.shift_id AND d.machine=f.machine),0))""",
                'unknown',"'Число изделий по причинам не сходится с журналом брака в выбранной смене.'"))
            columns=['defect_reason','pieces','share_pct']
            body="""SELECT d.reason AS defect_reason,SUM(d.pieces) AS pieces,
                100.0*SUM(d.pieces)/NULLIF(SUM(SUM(d.pieces)) OVER(),0) AS share_pct
                FROM defect_detail d JOIN selected s USING(shift_id) JOIN assets a USING(machine)
                GROUP BY d.reason HAVING SUM(d.pieces)>0 ORDER BY pieces DESC,d.reason"""
            if q.defect_reason:
                params['reason_filter']=q.defect_reason
                body='SELECT * FROM ('+body+') WHERE defect_reason=:reason_filter'
        elif group == ('machine',) and metrics == {'machine_loss'} and not status:
            issues.append(("""EXISTS (SELECT 1 FROM selected CROSS JOIN assets
                LEFT JOIN machine_plan USING(shift_id,machine) WHERE plan_good IS NULL)""",
                'unknown', "'Отсутствует план станка для одной из выбранных смен.'"))
            columns = ['machine','area','plan','good','net_loss','reject','defect_pct']
            body = """WITH shifts AS (SELECT shift_id,machine,area,SUM(good) good,SUM(reject) reject
                        FROM facts GROUP BY shift_id,machine,area)
                      SELECT machine,area,SUM(plan_good) plan,SUM(good) good,SUM(plan_good-good) net_loss,
                             SUM(reject) reject,100.0*SUM(reject)/NULLIF(SUM(good+reject),0) defect_pct
                      FROM shifts JOIN machine_plan USING(shift_id,machine) GROUP BY machine,area
                      ORDER BY net_loss DESC,machine"""
        elif group == ('machine',) and q.order == 'defect_pct_desc' and metrics == {'defect_pct'}:
            if not isinstance(q.limit,int) or q.limit<1:
                raise UnsupportedQuery('Уточните число станков в рейтинге.')
            params['limit'] = q.limit
            columns = ['machine','good','reject','defect_pct']
            body = """SELECT machine,SUM(good) AS good,SUM(reject) AS reject,
                100.0*SUM(reject)/NULLIF(SUM(good+reject),0) AS defect_pct
                FROM facts GROUP BY machine HAVING SUM(good+reject)>0
                ORDER BY defect_pct DESC,machine LIMIT :limit"""
        elif group==('hour',) and metrics=={'good','reject','defect_pct'}:
            columns=['hour','good','reject','defect_pct','hour_plan','delta_hour','cumulative_good']
            body="""WITH per_hour AS (
                SELECT f.shift_id,f.hour,SUM(f.good) good,SUM(f.reject) reject,
                 CASE WHEN :status IS NULL AND COUNT(p.plan_good)=COUNT(*) THEN
                 3600.0*SUM(p.plan_good)/(unixepoch(s.end)-unixepoch(s.start)) END hour_plan
                FROM facts f JOIN selected s USING(shift_id)
                LEFT JOIN machine_plan p ON p.shift_id=f.shift_id AND p.machine=f.machine
                GROUP BY f.shift_id,f.hour)
                SELECT hour,good,reject,100.0*reject/NULLIF(good+reject,0) defect_pct,hour_plan,
                good-LAG(good) OVER(PARTITION BY shift_id ORDER BY hour) delta_hour,
                SUM(good) OVER(PARTITION BY shift_id ORDER BY hour ROWS UNBOUNDED PRECEDING) cumulative_good
                FROM per_hour ORDER BY hour"""
        elif group in ((),('day',)) and metrics <= METRICS.keys():
            columns = list(dict.fromkeys(q.metrics))
            projections = [f'{METRICS[m]} AS {m}' for m in columns]
            if group:
                columns.insert(0,group[0])
                projections.insert(0,'date(s.start) AS day' if group==('day',) else 'hour')
            body = 'SELECT ' + ','.join(projections) + ' FROM facts JOIN selected s USING(shift_id)'
            if group:
                body += ' GROUP BY '+group[0]+' ORDER BY '+group[0]
        else:
            raise UnsupportedQuery('Уточните сочетание показателя, группировки и фильтров. Для выбранного сочетания нет расчётного шаблона.')

    checks = ' UNION ALL '.join(
        f"SELECT {i} AS priority, '{state}' AS status, {message} AS message WHERE {condition}"
        for i,(condition,state,message) in enumerate(issues))
    empty = ','.join('NULL' for _ in columns)
    sql = ctes + f""", problems AS ({checks}),
        problem AS (SELECT status,message FROM problems ORDER BY priority LIMIT 1),
        result AS ({body})
        SELECT 'ready' AS _engine_status, '' AS _engine_message, {','.join(columns)}
        FROM result WHERE NOT EXISTS (SELECT 1 FROM problem)
        UNION ALL SELECT status,message,{empty} FROM problem"""
    return sql, params


def execute_query(db, query):
    """Validate the scope against the same snapshot used for the calculation."""
    try:
        sql, params = compile_query(query)
    except UnsupportedQuery as exc:
        return QueryResult('clarify', [], str(exc), None, None)
    cursor = db.execute(sql,params)
    names = [col[0] for col in cursor.description]
    rows = []
    for row in cursor:
        item = dict(zip(names,row))
        status = item.pop('_engine_status')
        message = item.pop('_engine_message')
        if status != 'ready':
            return QueryResult(status, [], message, sql, params)
        rows.append(item)
    return QueryResult('ready', rows, '', sql, params)
