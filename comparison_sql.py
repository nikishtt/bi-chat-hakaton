"""Compare equivalent groups starting from one row per shift and machine."""
from engine import FACTS, STATES


def comparison_query(q, params):
    params['has_second']=int(q.second_from is not None)
    ctes=FACTS+STATES+"""
    , windows(label,lo,hi) AS (
        SELECT COALESCE(:date_from||' … '||:date_to,'Весь период'),:date_from,:date_to
        UNION ALL SELECT :second_from||' … '||:second_to,:second_from,:second_to WHERE :has_second=1
    ), actual AS (
        SELECT shift_id,machine,area,SUM(good) good,SUM(reject) reject FROM facts GROUP BY shift_id,machine,area
    ), stop_totals AS (
        SELECT shift_id,machine,SUM(minutes) minutes FROM downtime_union GROUP BY shift_id,machine
    ), observations AS (
        SELECT date(s.start) day,s.shift_id,a.machine,a.area,a.good,a.reject,m.plan_good,
               b.available,b.run,b.states,b.observed,c.is_complete,COALESCE(t.minutes,0) stop_min
        FROM actual a JOIN selected s USING(shift_id) JOIN balance b USING(shift_id,machine)
        LEFT JOIN machine_plan m USING(shift_id,machine) LEFT JOIN downtime_coverage c USING(shift_id,machine)
        LEFT JOIN stop_totals t USING(shift_id,machine)
    )"""
    checks=[("""EXISTS (SELECT value FROM json_each(:subjects) EXCEPT
               SELECT CASE :dimension WHEN 'machine' THEN machine WHEN 'area' THEN area END FROM assets)""",
             'clarify',"'Часть выбранных объектов исключена другими фильтрами. Уточните участок и станки.'"),
            ("EXISTS (SELECT 1 FROM facts WHERE observations=0)",'unknown',"'В выбранных сменах есть часы без записей выпуска.'")]
    if q.measure=='load_pct':
        checks.append(("EXISTS (SELECT 1 FROM observations WHERE states<>3 OR observed IS NOT available)",'unknown',"'Баланс работы станка неполон.'"))
    if q.measure=='stop_min':
        checks.append(("EXISTS (SELECT 1 FROM observations WHERE is_complete IS NOT 1)",'unknown',"'В выбранном срезе неполный журнал простоев.'"))
    if q.measure in ('plan','net_loss'):
        checks.append(("EXISTS (SELECT 1 FROM observations WHERE plan_good IS NULL)",'unknown',"'В выбранном срезе отсутствует сменное задание.'"))
    checks.append(("EXISTS (SELECT 1 FROM windows w WHERE NOT EXISTS (SELECT 1 FROM observations o WHERE w.lo IS NULL OR o.day BETWEEN w.lo AND w.hi))",
                   'unknown',"'В одном из периодов нет смен с выбранными условиями.'"))
    expressions={'good':'SUM(good)','reject':'SUM(reject)','defect_pct':'100.0*SUM(reject)/NULLIF(SUM(good+reject),0)',
        'plan':'SUM(plan_good)','net_loss':'SUM(plan_good-good)','avg_good':'1.0*SUM(good)/COUNT(DISTINCT day)',
        'load_pct':'100.0*SUM(run)/NULLIF(SUM(available),0)','stop_min':'SUM(stop_min)'}
    subject={'machine':'machine','area':"'Участок '||area",'total':"COALESCE(:machine,'Участок '||:area,'Цех')"}[q.dimension]
    label=subject if not q.second_from else ('w.label' if q.dimension=='total' else subject+"||' · '||w.label")
    columns=['series']+(['day'] if q.by_day else [])+['good','reject','defect_pct']
    select=[label+' AS series']+(['day'] if q.by_day else [])+[expressions[k]+' AS '+k for k in ('good','reject','defect_pct')]
    if q.measure not in columns:
        columns.append(q.measure);select.append(expressions[q.measure]+' AS '+q.measure)
    columns+=['days','shifts']
    select+=['COUNT(DISTINCT day) AS days','COUNT(DISTINCT shift_id) AS shifts']
    group='series,day' if q.by_day else 'series'
    body='SELECT '+','.join(select)+' FROM observations JOIN windows w ON w.lo IS NULL OR day BETWEEN w.lo AND w.hi GROUP BY '+group+' ORDER BY '+group
    return columns,body,ctes,checks
