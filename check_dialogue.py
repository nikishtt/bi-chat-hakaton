"""Verify batch provenance, time boundaries and conversational references."""
import argparse
import sqlite3
from contextlib import closing

from app import ROOT,answer,calculate
from incident import interval_result
from planner import run_plan


def verify_batches(db):
    mismatches=db.execute("""SELECT f.machine,f.hour_start,f.order_id FROM production f
        LEFT JOIN production_batch b USING(machine,hour_start,order_id) GROUP BY f.machine,f.hour_start,f.order_id
        HAVING f.good<>COALESCE(SUM(b.good),0) OR f.reject<>COALESCE(SUM(b.reject),0)""").fetchall()
    assert not mismatches and not db.execute('PRAGMA foreign_key_check').fetchall()
    assert db.execute("""SELECT COUNT(*) FROM production_batch b JOIN downtime d USING(machine)
        WHERE b.completed_at>=d.start AND b.completed_at<d.end""").fetchone()[0]==0
    for lo,hi in [('2026-11-16 14:02','2026-11-16 14:05'),('2026-11-16 14:10','2026-11-16 14:55'),
                  ('2026-11-16 19:50','2026-11-16 20:10'),('2026-11-16 23:59','2026-11-17 01:10'),
                  ('2026-11-16 08:00','2026-11-17 08:00')]:
        r=calculate({'view':'incident','at_hour':lo,'until':hi,'machine':'S-102'},'Проверка границ')
        expected=db.execute("""SELECT batch_id,good,reject FROM production_batch WHERE machine='S-102'
            AND completed_at>=? AND completed_at<? ORDER BY completed_at,batch_id""",(lo,hi)).fetchall()
        row=r['rows'][0]
        assert (row['batches'],row['good'],row['reject'])==(len(expected),sum(e[1] for e in expected),sum(e[2] for e in expected))
        assert [x['batch_id'] for x in r['batch_rows']]==[e[0] for e in expected[:100]]
        if lo.endswith('14:10'):assert (row['batches'],row['defect_pct'])==(0,None)
    with closing(sqlite3.connect(':memory:')) as scratch:
        db.backup(scratch)
        scratch.execute("DELETE FROM production_batch WHERE machine='S-102' AND hour_start='2026-11-16 14:00'")
        p={'view':'incident','at_hour':'2026-11-16 14:00','until':'2026-11-16 15:30','area':'А'}
        assert interval_result(scratch,p,run_plan)['status']=='unknown'
        scratch.execute('DROP TABLE production_batch')
        assert interval_result(scratch,p,run_plan)['status']=='unknown'
    print('OK  Все партии и часы, начало и конец интервала, остановка, граница смены, полночь, пропуски')


def verify_dialogue(db):
    def ask(text,prev=None):
        return answer({'mode':'llm','question':text,'context':prev['context'] if prev else {}},'qwen2.5:3b',11434)
    r=ask('Выведи топ-3 станка по доле брака')
    names=[v['machine'] for v in r['rows']]
    assert 'А если исключить лидера?' in r['suggestions']
    second=ask('А у второго?',r)
    assert second['plan']['subjects']==[names[1]] and second['rows'][0]['defect_pct']==r['rows'][1]['defect_pct']
    assert ask('А у третьего?',second)['plan']['subjects']==names[2:3]
    assert ask('Покажи того, кто идет следом за лидером',r)['plan']['subjects']==names[1:2]
    assert ask('А по предпоследнему?',r)['plan']['subjects']==names[1:2]
    assert ask('А что у того, кто замыкает тройку?',r)['plan']['subjects']==names[-1:]
    last_two=ask('А у второго за две последние смены?',r)
    assert last_two['plan']['period']==2 and last_two['plan']['subjects']==names[1:2]
    yesterday=ask('А у второго сколько годняка за вчера?',r)
    assert yesterday['plan']['measure']=='good' and yesterday['plan']['date']=='2026-11-17'
    reduced=ask('Давай без победителя',r)
    full=calculate({'view':'ranking','top':6,'period':5},'Все станки')
    assert reduced['rows']==full['rows'][1:4] and reduced['plan']['excluded']==names[:1]
    src=ask('Сравни S-102 и S-104 по доле брака с 3 по 9 ноября')
    vague=ask('А у него?',src)
    assert vague['status']=='clarify' and len(vague['suggestions'])==2
    chosen=ask(vague['suggestions'][1],vague)
    assert chosen['rows']==src['rows'][1:] and chosen['plan']['date_from']=='2026-11-03'
    assert ask('А у второго?')['status']=='clarify'
    question='Какие простои и сколько брака на линии А 16 ноября с 14 до 15:30?'
    inc=ask(question)
    assert inc['rows'][0]['batches']==15 and 'Что было за час до остановки?' in inc['suggestions']
    pick=ask('Что было за час до неё?',inc)
    assert pick['status']=='clarify' and len(pick['suggestions'])==2
    before=ask('вторая',pick)
    assert (before['plan']['at_hour'],before['plan']['until'])==('2026-11-16 14:06','2026-11-16 15:06')
    after=ask('А после неё?',before)
    assert (after['plan']['at_hour'],after['plan']['until'])==('2026-11-16 15:26','2026-11-16 16:26')
    for result in (before,after):
        p=result['plan']
        wanted=db.execute("""SELECT SUM(good),SUM(reject) FROM production_batch JOIN machine_ref USING(machine)
            WHERE area='А' AND completed_at>=? AND completed_at<?""",(p['at_hour'],p['until'])).fetchone()
        assert tuple(result['rows'][0][k] for k in ('good','reject'))==wanted
    first=ask(pick['suggestions'][0],pick)
    assert first['plan']['at_hour']=='2026-11-16 13:10'
    fresh=ask('Выведи топ-3 станка по доле брака',pick)
    assert fresh['rows']==r['rows'] and 'pending_reference' not in fresh['context']
    generic=ask('Как дела в цехе?')
    assert generic['status']=='clarify' and len(generic['suggestions'])==3
    assert ask(generic['suggestions'][1],generic)['rows']==r['rows']
    print('OK  Порядок объектов, исключение и пересчёт, уточнение местоимений, разговорный запрос, выбор события и переход к новой теме')


def verify_presentation(db):
    def follow(question, report):
        return answer({'mode':'llm','question':question,'context':report['context']},'',0)

    original=calculate({'view':'summary','period':5,'area':'А'},'План и факт по участку')
    expected=db.execute('SELECT seq,kind,start,end FROM shift_calendar WHERE end<=? ORDER BY end DESC LIMIT 5',
                        ('2026-11-18 08:00',)).fetchall()[::-1]
    assert [tuple(s[k] for k in ('shift','kind','start','end')) for s in original['selected_shifts']]==expected
    result=original
    for question,hidden in [('Оставь одну таблицу',True),('А теперь покажи это столбцами',False),
                            ('Не рисуй график',True),('Покажи это линией',False)]:
        result=follow(question,result)
        assert result['plan']==original['plan'] and result['rows']==original['rows']
        assert result['selected_shifts']==original['selected_shifts'] and result['chart_hidden']==hidden
    assert result['chart']['kind']=='line'
    focused=follow('Только процент брака по часам',result)
    assert focused['chart']['metric']=='defect_pct' and focused['plan']=={**original['plan'],'view':'hourly'}
    bars=follow('Покажи это столбиками',follow('Оставь одну таблицу',focused))
    assert bars['rows']==focused['rows'] and bars['chart']=={**focused['chart'],'kind':'bar'}
    drop=follow('Когда упал выпуск?',focused)
    lowest=min(r['delta_hour'] for r in focused['rows'] if r['delta_hour'] is not None)
    assert any(r['hour'] in drop['note'] for r in focused['rows'] if r['delta_hour']==lowest)
    window=calculate({'view':'incident','at_hour':'2026-11-16 19:50','until':'2026-11-16 20:10'},'Стык смен')
    assert [s['shift'] for s in window['selected_shifts']]==[2,3]
    empty=calculate({'view':'stops','minutes_op':'>','minutes':1000,'period':5,'kind':'night'},'Ночные простои')
    assert not empty['rows'] and len(empty['selected_shifts'])==3
    assert all(s['kind']=='ночная' for s in empty['selected_shifts'])
    print('OK  Формат без изменения данных, почасовой брак и снижение выпуска, календарь и пустая выборка')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--live',action='store_true')
    args=parser.parse_args()
    with closing(sqlite3.connect((ROOT/'demo.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
        verify_batches(db)
        verify_presentation(db)
        if args.live:verify_dialogue(db)
