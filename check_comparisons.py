"""Verify the comparison dialogue against independently aggregated source records."""
import argparse
import math
import sqlite3
from contextlib import closing

from app import ROOT, answer, calculate
from comparison_scope import ground, verify_coverage


def verify(live=False):
    def ask(text, previous=None):
        context=previous['context'] if previous else {}
        if live:
            return answer({'mode':'llm','question':text,'context':context},'qwen2.5:3b',11434)
        p=ground({'view':'totals'},text,context)
        return calculate(verify_coverage(p,text,context),text,context)

    with closing(sqlite3.connect((ROOT/'demo.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        sql="""SELECT machine,date(s.start),SUM(good),SUM(reject) FROM production
            JOIN shift_calendar s USING(shift_id) WHERE machine IN ('S-102','S-104')
            AND date(s.start) BETWEEN ? AND ? GROUP BY machine,date(s.start)"""
        bounds=('2026-11-03','2026-11-09')
        expected={(m,d):(g,b) for m,d,g,b in db.execute(sql,bounds)}
        initial=ask('Сопоставь S-102 и S-104 по проценту брака с 3 по 9 ноября включительно')
        assert {r['series'] for r in initial['rows']}=={'S-102','S-104'}
        for r in initial['rows']:
            records=[v for (m,d),v in expected.items() if m==r['series']]
            good=sum(g for g,b in records);bad=sum(b for g,b in records)
            assert (r['good'],r['reject'])==(good,bad) and math.isclose(r['defect_pct'],100*bad/(good+bad))
        daily=ask('А теперь покажи по дням',initial)
        assert daily['shift_count']==14 and len(daily['rows'])==len(expected)==14
        for r in daily['rows']:
            good,bad=expected[r['series'],r['day']]
            assert (good,bad)==(r['good'],r['reject']) and math.isclose(r['defect_pct'],100*bad/(good+bad))
        total=ask('Сколько годных выпустили на участке Б с 3 по 9 ноября?')
        assert total['rows'][0]['good']==16524 and total['shift_count']==14
        stops=ask('Сколько длились простои на участке А с 3 ноября по 9 ноября?')
        reference=db.execute("""SELECT SUM(minutes) FROM downtime_union JOIN shift_calendar s USING(shift_id)
            JOIN machine_ref USING(machine) WHERE area='А' AND date(s.start) BETWEEN ? AND ?""",bounds).fetchone()[0]
        assert stops['rows'][0]['stop_min']==reference==604
        halves=ask('Сравни среднесуточный выпуск первой и второй половины учебного месяца')
        for row,(lo,hi) in zip(halves['rows'],[('2026-10-18','2026-11-01'),('2026-11-02','2026-11-17')],strict=True):
            good,days=db.execute("""SELECT SUM(good),COUNT(DISTINCT date(s.start)) FROM production JOIN shift_calendar s USING(shift_id)
                WHERE date(s.start) BETWEEN ? AND ?""",(lo,hi)).fetchone()
            assert row['days']==days and math.isclose(row['avg_good'],good/days)
        sites=ask('Сравни участки А и Б по выпуску с 03.11 по 09.11')
        assert {r['series'] for r in sites['rows']}=={'Участок А','Участок Б'}
        windows=ask('Сопоставь выпуск с 29 октября по 2 ноября и с 8 по 11 ноября')
        assert [r['days'] for r in windows['rows']]==[5,4]
        for r,(a,b) in zip(windows['rows'],[('2026-10-29','2026-11-02'),('2026-11-08','2026-11-11')]):
            assert r['good']==db.execute('SELECT SUM(good) FROM production JOIN shift_calendar s USING(shift_id) WHERE date(s.start) BETWEEN ? AND ?',(a,b)).fetchone()[0]
        week=ask('Сколько годных выпустили на участке Б с понедельника по пятницу?')
        assert (week['plan']['date_from'],week['plan']['date_to'])==('2026-11-09','2026-11-13')
        for q in ['Сравни S-102 и S-999 по выпуску за месяц','Выпуск с 31 февраля по 2 марта',
                  'Сравни S-102 и S-104 по температуре за месяц','Выпуск с 10 по 3 ноября',
                  'Сколько выпустили с 1 октября по 4 ноября?']:
            assert ask(q)['status']=='clarify',q
        assert verify_coverage({'view':'totals'},'Сравни S-102 и S-104 по доле брака',{})['view']=='clarify'
        partial=calculate({'view':'compare','measure':'good','dimension':'machine',
                           'subjects':['S-102','S-205'],'area':'А'},'Проверка пересечения условий')
        assert partial['status']=='clarify' and not partial['rows']
        incident=calculate({'view':'incident','at_hour':'2026-11-16 14:00','area':'А'},'Разбор часа')
        assert incident['rows'][0]['good']==24 and [(e['machine'],e['overlap_min']) for e in incident['events']]==[('S-102',45)]
        if live:
            loss=ask('Где цех потерял больше всего выпуска за последние пять смен?')
            why=ask('А что произошло в тот час?',loss)
            assert why['plan']['at_hour']=='2026-11-16 14:00' and why['events']==incident['events']
    print('OK: both machines, 14 chart points, shift count, area totals, downtime, period means, weekdays, coverage and incident.')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--live',action='store_true')
    verify(parser.parse_args().live)
