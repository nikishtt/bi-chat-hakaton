"""Verify analytical results, and optionally run a genuine two-turn dialogue with Ollama."""
import argparse
import math
import sqlite3
from contextlib import closing

from app import ROOT, answer
from planner import ModelError, normalize, run_plan


def verify():
    with closing(sqlite3.connect((ROOT/'demo.sqlite3').as_uri()+'?mode=ro', uri=True)) as db:
        def result(**plan):
            return run_plan(db, plan)

        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert db.execute('SELECT COUNT(*) FROM production').fetchone() == (4464,)
        assert db.execute('SELECT area,COUNT(*) FROM machine_ref GROUP BY area').fetchall()==[('А',3),('Б',3)]
        assert db.execute('SELECT COUNT(*),MIN(start),MAX(end) FROM shift_calendar').fetchone()==(62,'2026-10-18 08:00','2026-11-18 08:00')
        assert db.execute('PRAGMA foreign_key_check').fetchall()==[]
        assert not db.execute('SELECT shift_id,machine FROM production GROUP BY shift_id,machine HAVING COUNT(*)<>12').fetchall()
        assert not db.execute('SELECT shift_id,machine FROM state_minutes GROUP BY shift_id,machine HAVING SUM(minutes)<>720').fetchall()
        assert not db.execute('''SELECT p.shift_id,p.area FROM plan p JOIN machine_ref r USING(area)
            LEFT JOIN machine_plan m ON m.shift_id=p.shift_id AND m.machine=r.machine
            GROUP BY p.shift_id,p.area HAVING COUNT(m.machine)<>3 OR SUM(m.plan_good)<>p.plan_good''').fetchall()
        loads=result(view='daily_load',period=62)['rows']
        assert len(loads)==31 and all(0<=r['load_pct']<=100 for r in loads)
        downtime=result(view='daily_stops',period=62)['rows']
        assert len(downtime)==31 and sum(r['stop_min'] for r in downtime)==db.execute('SELECT SUM(minutes) FROM downtime_union').fetchone()[0]
        assert result(view='defects',period=62)['status']=='ready'
        daily=result(view='daily',period=62)['rows']
        machines=result(view='machines',period=62)['rows']
        assert len(daily)==31 and len(machines)==6
        assert sum(r['good'] for r in daily)==sum(r['good'] for r in machines)==db.execute('SELECT SUM(good) FROM production').fetchone()[0]
        assert sum(r['net_loss'] for r in machines)==sum(r['net_loss'] for r in result(view='loss',period=62)['rows'])
        lag = dict(view='summary', lag_op='<=', lag_pct=-10)
        pairs = result(**lag)['rows']
        assert [(r['area'], r['shift'], r['good'], r['deviation_pct'], r['stop_min']) for r in pairs] == [
            ('А', 2, 864, -28, 65), ('Б', 4, 924, -23, 80)]
        assert result(**lag, kind='night')['rows'] == []
        assert len(result(view='summary', lag_op='<', lag_pct=0, kind='night')['rows']) == 3
        h = result(view='hourly', area='А', shift=2)['rows']
        peak = max(h, key=lambda x:x['defect_pct'])
        assert len(h) == 12 and sum(r['good'] for r in h) == 864
        assert peak['hour'] == '2026-11-16 17:00' and (peak['reject'], peak['good']) == (16, 74)
        assert [r['minutes'] for r in result(view='stops', minutes_op='>', minutes=30)['rows']] == [45, 50]
        assert [r['minutes'] for r in result(view='stops', minutes_op='=', minutes=30)['rows']] == [30]
        ranking = result(view='ranking',top=3)['rows']
        assert len(ranking)==3 and ranking==sorted(ranking,key=lambda r:-r['defect_pct'])
        assert math.isclose(result(view='load', machine='S-102', shift=2)['rows'][0]['load_pct'],635/720*100)
        totals = result(view='totals')['rows'][0]
        assert (totals['good'],totals['reject']) == (11328,661) and math.isclose(totals['defect_pct'],661/11989*100)
        by_week = result(view='summary',previous_week=True)['rows']
        assert len(by_week) == 10 and sum(r['change_good'] for r in by_week) == -600
        active = result(view='totals',area='А',shift=2,order_status='в работе')['rows'][0]
        assert (active['good'],active['reject']) == (377,73)
        assert result(view='summary',period=62,shift=2)['status'] == 'clarify'
        assert result(view='summary',period=10,shift=2,date='2026-11-16')['rows'][0]['good'] == 864
        assert result(view='load',machine='S-102',area='Б')['status'] == 'clarify'
        losses=result(view='loss')['rows']
        assert sum(r['plan'] for r in losses)==12000 and sum(r['net_loss'] for r in losses)==672
        assert (losses[0]['shift'],losses[0]['area'],losses[0]['net_loss'],losses[0]['contribution_pct'])==(2,'А',336,50)
        assert sum(max(-r['net_loss'],0) for r in losses)==60 and math.isclose(sum(r['contribution_pct'] for r in losses),100)
        assert result(view='loss',shift=5,area='Б')['rows'][0]['contribution_pct'] is None
        defects=result(view='defects',shift=2,area='А')['rows']
        assert [(r['defect_reason'],r['pieces']) for r in defects]==[('отклонение размера',90),('дефект поверхности',50),('прочее',25)]
        assert math.isclose(defects[0]['share_pct'],90/165*100)
        dates=result(view='defects',shift=2,period=62)['choices']
        assert len(dates)==5 and dates[-2:]==['2026-11-09 08:00','2026-11-16 08:00']
        assert result(view='summary',period=14,week='previous',shift=2)['rows'][0]['shift_start']=='2026-11-09 08:00'
        with closing(sqlite3.connect(':memory:')) as scratch:
            db.backup(scratch)
            scratch.execute("DELETE FROM defect_detail WHERE shift_id=2 AND machine='S-102'")
            defect_plan={'view':'defects','machine':'S-102','shift':2}
            assert run_plan(scratch,defect_plan)['status']=='unknown'
            scratch.execute("UPDATE production SET reject=0 WHERE shift_id=2 AND machine='S-102'")
            zero=run_plan(scratch,defect_plan)
            assert zero['status']=='ready' and zero['rows']==[]
        for invalid in [dict(view='load',lag_op='<',lag_pct=0),dict(view='summary',period=0),
                        dict(view='totals',sql='SELECT 1'),dict(view='stops', minutes=30)]:
            try:
                normalize(invalid)
            except ValueError:
                continue
            raise AssertionError(invalid)
    print('OK: SQLite and analytical checks.')


def verify_live(model, port):
    question = 'За последние 5 смен покажи смены и участки с отставанием от плана не менее 10 %.'
    first = answer({'mode':'llm','question':question}, model, port)
    print('1.',first['plan'],first['note'])
    assert first['status'] == 'ready' and [(r['area'],r['shift']) for r in first['rows']] == [('А',2),('Б',4)], 'Первый ответ отличается от эталона.'
    second = answer({'mode':'llm','question':'Теперь только ночные смены, сохрани тот же порог.',
                     'context':first['context']}, model, port)
    print('2.',second['plan'],second['note'])
    assert second['status'] == 'ready' and second['plan'].get('kind') == 'night' and second['plan'].get('lag_op')=='<=' and second['plan'].get('lag_pct')==-10 and not second['rows'], 'Модель не сохранила условия уточнения.'
    print('OK: live Ollama dialogue.')
    def ask(text,previous=None):
        return answer({'mode':'llm','question':text,'context':previous['context'] if previous else {}},model,port)
    month=ask('Нарисуй, сколько выпустили по дням за месяц')
    assert month['plan']=={'view':'daily','period':62} and len(month['rows'])==31 and month['chart']
    area=ask('А теперь только по участку Б',month)
    assert area['plan']=={**month['plan'],'area':'Б'} and area['chart']
    bars=ask('Покажи эти данные столбиками',area)
    assert bars['rows']==area['rows'] and bars['chart']['kind']=='bar'
    by_machine=ask('Какой станок тянет участок А вниз по выпуску?')
    assert by_machine['rows'][0]['machine']=='S-102' and len(by_machine['rows'])==3
    usage=ask('Покажи загрузку по станкам участка Б за месяц столбиками')
    assert usage['plan']['view']=='machine_load' and {r['machine'] for r in usage['rows']}=={'S-205','S-206','S-207'}
    reasons=ask('Нарисуй круговую диаграмму причин брака на станке с 104 за вчера')
    assert reasons['plan']['machine']=='S-104' and reasons['plan']['date']=='2026-11-17' and reasons['chart']['kind']=='pie'
    missing=ask('Построй график')
    assert missing['status']=='clarify'
    print('OK: month, spoken filters, previous result as chart, machine comparison, loading and defect charts.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--model', default='qwen2.5:3b')
    parser.add_argument('--ollama-port', type=int, default=11434)
    args = parser.parse_args()
    verify()
    if args.live:
        try:
            verify_live(args.model, args.ollama_port)
        except (ModelError, AssertionError) as exc:
            parser.exit(1, str(exc)+'\n')
