"""Acceptance checks against primary workshop records. Add --live for Russian questions."""
import argparse
import math
import sqlite3
from contextlib import closing

from app import ROOT, answer, calculate


def verify(db,live):
    def report(plan,question,previous=None):
        context=previous['context'] if previous else {}
        result=answer({'mode':'llm','question':question,'context':context},'qwen2.5:3b',11434) if live else calculate(plan,question,context)
        assert result['status']=='ready',(question,result['plan'],result['note'])
        if result['rows']:assert result['recommendation'],question
        return result

    q=report({'view':'summary','shifts':[2,4],'period':5,'area':'А'},
             'Сравни смены 2 и 4 на линии А за последние 5 смен по выпуску и плану')
    assert {(r['area'],r['shift']) for r in q['rows']}=={('А',2),('А',4)},q['plan']
    first=next(r for r in q['rows'] if r['shift']==2)
    assert (first['plan'],first['good'],first['reject'],first['stop_min'])==(1200,864,165,65)
    assert math.isclose(first['deviation_pct'],-28)
    assert len(q['hourly_preview']['rows'])==12
    load=report({'view':'summary','shifts':[2,4],'period':5,'area':'А','shift_metric':'load_pct'},
                'Сравни загрузку за смены 2 и 4 на линии А за последние пять смен')
    for r in load['rows']:
        ratio=db.execute("""SELECT 100.*SUM(CASE WHEN t.state='работа' THEN t.minutes ELSE 0 END)/SUM(t.minutes)
          FROM state_minutes t JOIN shift_calendar s USING(shift_id) JOIN machine_ref USING(machine)
          WHERE s.start=? AND area='А'""",(r['shift_start'],)).fetchone()[0]
        assert math.isclose(r['load_pct'],ratio)
    assert '% загрузки' in load['note']
    print('OK  Сравнение двух смен и показатели участка')

    asset=report({'view':'summary','machine':'S-102','period':5},'Покажи план и факт по сменам станка S-102 за последние 5 смен')
    wk=report({'view':'summary','machine':'S-102','period':5,'previous_week':True},'Сравни с прошлой неделей',asset)
    for r in wk['rows']:
        cur=db.execute("""SELECT p.plan_good,SUM(f.good),SUM(f.reject) FROM production f
            JOIN machine_plan p USING(shift_id,machine) JOIN shift_calendar s USING(shift_id)
            WHERE f.machine='S-102' AND s.start=?""",(r['shift_start'],)).fetchone()
        prev=db.execute("""SELECT SUM(good) FROM production JOIN shift_calendar s USING(shift_id)
            WHERE machine='S-102' AND s.start=strftime('%Y-%m-%d %H:%M',?,'-7 days')""",(r['shift_start'],)).fetchone()[0]
        assert (r['plan'],r['good'],r['reject'],r['previous_good'])==(*cur,prev)
    print('OK  План станка и соответствующая смена неделей ранее')

    p={'view':'hourly','date':'2026-11-16','shift':2,'area':'А','period':62}
    hr=report(p,'Покажи выпуск по часам на участке А в смене 2 от 16 ноября')
    running=0
    for i,r in enumerate(hr['rows']):
        running+=r['good']
        assert r['cumulative_good']==running and r['hour_plan']==100
        assert r['delta_hour']==(r['good']-hr['rows'][i-1]['good'] if i else None)
    assert len(hr['rows'])==12 and running==864 and len(hr['events'])==2
    print('OK  Часовой план, оконные функции и журнал')

    interval=dict(view='incident',area='А',period=62,at_hour='2026-11-16 14:00',until='2026-11-16 15:30')
    incident=report(interval,'Какие были простои и доля брака на линии А 16 ноября с 14:00 до 15:30?')
    row=incident['rows'][0]
    assert incident['plan']['area']=='А' and (row['good'],row['reject'],row['batches'])==(52,10,15)
    assert math.isclose(row['defect_pct'],100*10/62)
    assert [(e['machine'],e['overlap_min']) for e in incident['events']]==[('S-102',45),('S-102',20)]
    assert 'учебному журналу' in incident['note'] and 'материал' in incident['recommendation']
    if live:
        missing=answer({'mode':'llm','question':'Какие простои на линии А с 14:00 до 15:30?'},'qwen2.5:3b',11434)
        assert missing['status']=='clarify'
        clarified=report(interval,'16 ноября',missing)
        assert clarified['rows']==incident['rows'] and clarified['events']==incident['events']
    tail=calculate({**interval,'at_hour':interval['until'],'until':'2026-11-16 16:00'},'Остаток часа')['rows'][0]
    for field in ('good','reject'):
        assert row[field]+tail[field]==sum(r[field] for r in hr['rows'] if r['hour'][11:13] in ('14','15'))
    print('OK  Интервал 14:00–15:30, пересечения остановок и сохранение часовых итогов')

    reason=report({'view':'defects','area':'А','defect_reason':'дефект поверхности','period':5},
                  'Сколько брака по причине «дефект поверхности» на участке А за последние пять смен?')
    subset,total=db.execute("""WITH s AS (SELECT shift_id FROM shift_calendar ORDER BY start DESC LIMIT 5)
        SELECT SUM(CASE WHEN d.reason='дефект поверхности' THEN pieces ELSE 0 END),SUM(pieces)
        FROM defect_detail d JOIN s USING(shift_id) JOIN machine_ref USING(machine) WHERE area='А'""").fetchone()
    assert len(reason['rows'])==1 and reason['rows'][0]['pieces']==subset and math.isclose(reason['rows'][0]['share_pct'],100*subset/total)
    ordered=report({'view':'totals','period':1,'order_status':'в работе'},'Сколько годных и брака за последнюю смену по активным заказам?')
    source=db.execute("""SELECT SUM(good),SUM(reject) FROM production JOIN order_ref USING(order_id)
       WHERE status='в работе' AND shift_id=(SELECT shift_id FROM shift_calendar ORDER BY start DESC LIMIT 1)""").fetchone()
    assert tuple(ordered['rows'][0][k] for k in ('good','reject'))==source
    print('OK  Фильтры по причине брака и по статусу заказа')

    ranking=report({'view':'ranking','top':3,'period':5},'Выведи топ-3 станка по доле брака')
    night=report({**ranking['plan'],'kind':'night'},'Покажи только ночные смены',ranking)
    assert len(night['rows'])==3 and night['plan']['kind']=='night'
    weekly=report({**night['plan'],'week_baseline':True},'Сравни с прошлой неделей',night)
    pairs=weekly['baseline']['comparison_rows']
    assert len(pairs)==3 and [r['indicator'] for r in pairs]==[r['machine'] for r in night['rows']]
    for pair in pairs:
        for days,key in [(0,'current_value'),(7,'prior_value')]:
            val=db.execute("""WITH latest AS (SELECT shift_id,kind FROM shift_calendar WHERE end<=
                strftime('%Y-%m-%d %H:%M','2026-11-18 08:00',?) ORDER BY end DESC LIMIT 5)
                SELECT 100.*SUM(reject)/SUM(good+reject) FROM production JOIN latest USING(shift_id)
                WHERE machine=? AND kind='ночная'""",(f'-{days} days',pair['indicator'])).fetchone()[0]
            assert math.isclose(pair[key],val)
    stops=report({'view':'stops','minutes_op':'>','minutes':30,'period':5},'Покажи простои длиннее 30 минут с причиной')
    assert sorted(r['minutes'] for r in stops['rows'])==[45,50] and all(r['reason'] for r in stops['rows'])
    empty=report({'view':'stops','minutes_op':'>','minutes':90,'period':5},'Какие простои были дольше 90 минут?')
    assert not empty['rows'] and not empty['recommendation']
    print('OK  Ночные смены, топ-3, недельное сравнение, строгий порог простоя и пустая выборка')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--live',action='store_true')
    args=parser.parse_args()
    with closing(sqlite3.connect((ROOT/'demo.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        verify(db,args.live)
