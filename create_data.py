"""Rebuild the synthetic SQLite fixture and run the numerical acceptance checks."""
import json
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from workshop import EQUIPMENT, SHIFT_COUNT, START
from production_batches import build_batches

DIR = Path(__file__).resolve().parent
ASOF = "2026-11-18 08:00"
CURRENT_GOOD = [1176,1212,864,1188,1224,1152,1200,924,1164,1224]
CURRENT_BAD = [49,37,165,49,38,61,50,138,36,38]
CURRENT_STOP = [14,10,65,16,8,21,12,80,16,9]
CURRENT_SETUP = [15,18,20,16,22,18,12,30,18,15]
PREVIOUS_GOOD = [1188,1200,1176,1212,1200,1188,1188,1164,1212,1200]
PREVIOUS_BAD = [60,40,49,38,50,50,61,62,38,50]
PREVIOUS_STOP = [12,16,18,12,10,15,12,20,14,10]
PREVIOUS_SETUP = [15,18,20,16,22,18,12,30,18,15]
A2_HOURS = [80,82,85,79,81,80,24,52,71,74,78,78]
A2_REJECT = [16,15,16,14,15,16,5,8,12,16,16,16]

def dtstr(value):
    return value.strftime('%Y-%m-%d %H:%M')

def split_evenly(total, parts):
    return [total//parts + (i < total%parts) for i in range(parts)]

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE shift_calendar(shift_id INTEGER PRIMARY KEY, seq INTEGER NOT NULL,
    start TEXT UNIQUE NOT NULL, end TEXT NOT NULL, kind TEXT NOT NULL, period TEXT NOT NULL);
CREATE TABLE machine_ref(machine TEXT PRIMARY KEY, area TEXT NOT NULL);
CREATE TABLE plan(shift_id INTEGER REFERENCES shift_calendar, area TEXT NOT NULL,
    plan_good INTEGER NOT NULL CHECK(plan_good >= 0), PRIMARY KEY(shift_id,area));
CREATE TABLE order_ref(order_id TEXT PRIMARY KEY, status TEXT NOT NULL);
CREATE TABLE production(shift_id INTEGER REFERENCES shift_calendar, machine TEXT REFERENCES machine_ref,
    hour_start TEXT NOT NULL, order_id TEXT REFERENCES order_ref,
    good INTEGER NOT NULL CHECK(good >= 0), reject INTEGER NOT NULL CHECK(reject >= 0),
    PRIMARY KEY(machine,hour_start,order_id));
CREATE TABLE downtime(id INTEGER PRIMARY KEY, machine TEXT REFERENCES machine_ref,
    start TEXT NOT NULL, end TEXT NOT NULL CHECK(end > start), reason TEXT NOT NULL);
CREATE TABLE downtime_coverage(shift_id INTEGER REFERENCES shift_calendar,
    machine TEXT REFERENCES machine_ref, is_complete INTEGER NOT NULL CHECK(is_complete IN (0,1)),
    PRIMARY KEY(shift_id,machine));
CREATE TABLE state_minutes(shift_id INTEGER REFERENCES shift_calendar, machine TEXT REFERENCES machine_ref,
    state TEXT NOT NULL CHECK(state IN ('работа','внеплановый простой','плановая переналадка')),
    minutes INTEGER NOT NULL CHECK(minutes >= 0),
    PRIMARY KEY(shift_id,machine,state));
CREATE TABLE defect_detail(shift_id INTEGER REFERENCES shift_calendar, machine TEXT REFERENCES machine_ref,
    reason TEXT NOT NULL, pieces INTEGER NOT NULL CHECK(pieces >= 0), PRIMARY KEY(shift_id,machine,reason));
"""

VIEWS = """
CREATE VIEW downtime_clipped AS
SELECT s.shift_id, e.id, e.machine, e.reason,
       MAX(e.start,s.start) AS clip_start, MIN(e.end,s.end) AS clip_end
FROM downtime e
JOIN shift_calendar s ON e.start < s.end AND e.end > s.start;

CREATE VIEW downtime_union AS
WITH ordered AS (
  SELECT d.*, MAX(clip_end) OVER (
      PARTITION BY shift_id,machine ORDER BY clip_start,clip_end,id
      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_max
  FROM downtime_clipped d
), islands AS (
  SELECT ordered.*, SUM(CASE WHEN prev_max IS NULL OR clip_start > prev_max
                             THEN 1 ELSE 0 END) OVER (
      PARTITION BY shift_id,machine ORDER BY clip_start,clip_end,id
      ROWS UNBOUNDED PRECEDING) AS g
  FROM ordered
)
SELECT shift_id,machine,MIN(clip_start) AS start,MAX(clip_end) AS end,
       (unixepoch(MAX(clip_end))-unixepoch(MIN(clip_start)))/60 AS minutes
FROM islands GROUP BY shift_id,machine,g;

CREATE VIEW shift_kpi AS
WITH valid_machine_days AS (
  SELECT p.shift_id,p.machine,SUM(p.good) AS good,SUM(p.reject) AS reject
  FROM production p JOIN shift_calendar s USING(shift_id)
  WHERE p.hour_start>=s.start AND p.hour_start<s.end AND substr(p.hour_start,15,2)='00'
  GROUP BY p.shift_id,p.machine
  HAVING COUNT(DISTINCT p.hour_start)=(unixepoch(s.end)-unixepoch(s.start))/3600
), facts AS (
  SELECT v.shift_id,m.area,SUM(v.good) AS good,SUM(v.reject) AS reject
  FROM valid_machine_days v JOIN machine_ref m USING(machine) GROUP BY v.shift_id,m.area
  HAVING COUNT(*)=(SELECT COUNT(*) FROM machine_ref z WHERE z.area=m.area)
), stops AS (
  SELECT u.shift_id,m.area,SUM(u.minutes) AS stop_min
  FROM downtime_union u JOIN machine_ref m USING(machine) GROUP BY u.shift_id,m.area
), stop_coverage AS (
  SELECT c.shift_id,m.area,SUM(c.is_complete) AS complete_machines
  FROM downtime_coverage c JOIN machine_ref m USING(machine) GROUP BY c.shift_id,m.area
), complete_state_days AS (
  SELECT t.shift_id,t.machine,SUM(t.minutes) AS observed_minutes,
         SUM(CASE WHEN t.state='работа' THEN t.minutes ELSE 0 END) AS run_min
  FROM state_minutes t JOIN shift_calendar s USING(shift_id) GROUP BY t.shift_id,t.machine
  HAVING COUNT(*)=3 AND SUM(t.minutes)=(unixepoch(s.end)-unixepoch(s.start))/60
), states AS (
  SELECT t.shift_id,m.area,SUM(t.observed_minutes) AS observed_minutes,SUM(t.run_min) AS run_min
  FROM complete_state_days t JOIN machine_ref m USING(machine) GROUP BY t.shift_id,m.area
  HAVING COUNT(*)=(SELECT COUNT(*) FROM machine_ref z WHERE z.area=m.area)
), machines AS (SELECT area,COUNT(*) AS n FROM machine_ref GROUP BY area)
SELECT s.shift_id,s.seq,s.start,s.end,s.kind,s.period,p.area,p.plan_good,
       f.good,f.reject,f.good+f.reject AS total, f.good-p.plan_good AS gap,
       100.0*(f.good-p.plan_good)/NULLIF(p.plan_good,0) AS dev_pct,
       100.0*f.reject/NULLIF(f.good+f.reject,0) AS bad_pct,
       CASE WHEN c.complete_machines=n.n THEN COALESCE(t.stop_min,0) END AS stop_min,v.run_min,
       (unixepoch(s.end)-unixepoch(s.start))/60*n.n AS fund_min,
       CASE WHEN v.observed_minutes = (unixepoch(s.end)-unixepoch(s.start))/60*n.n
            THEN 100.0*v.run_min/NULLIF(v.observed_minutes,0) END AS load_pct
FROM plan p JOIN shift_calendar s USING(shift_id) JOIN machines n USING(area)
LEFT JOIN facts f ON f.shift_id=p.shift_id AND f.area=p.area
LEFT JOIN stops t ON t.shift_id=p.shift_id AND t.area=p.area
LEFT JOIN stop_coverage c ON c.shift_id=p.shift_id AND c.area=p.area
LEFT JOIN states v ON v.shift_id=p.shift_id AND v.area=p.area;
"""

SELECT_5 = """
WITH scope AS (
  SELECT shift_id FROM shift_calendar WHERE end<=:asof ORDER BY end DESC LIMIT :num
) SELECT k.* FROM shift_kpi k JOIN scope USING(shift_id)
WHERE (:kind IS NULL OR k.kind=:kind) AND (:area IS NULL OR k.area=:area)
ORDER BY k.dev_pct,k.seq,k.area
"""
RANK = """
SELECT m.machine,m.area,SUM(p.good) good,SUM(p.reject) reject,
       100.0*SUM(p.reject)/NULLIF(SUM(p.good+p.reject),0) AS bad_pct
FROM production p JOIN shift_calendar s USING(shift_id) JOIN machine_ref m USING(machine)
WHERE s.period=:period GROUP BY m.machine,m.area
HAVING SUM(p.good+p.reject)>0 ORDER BY bad_pct DESC, m.machine LIMIT :k
"""
HOURLY = """
WITH h AS (
  SELECT hour_start,SUM(good) AS good,SUM(reject) AS reject
  FROM production WHERE shift_id=:sid AND machine=:machine GROUP BY hour_start
) SELECT h.*,SUM(good) OVER (ORDER BY hour_start ROWS UNBOUNDED PRECEDING) AS cum_good
FROM h ORDER BY hour_start
"""
LONG_STOPS = """
SELECT machine,clip_start,clip_end,(unixepoch(clip_end)-unixepoch(clip_start))/60 AS minutes,reason
FROM downtime_clipped WHERE shift_id=:sid AND machine=:machine
AND (unixepoch(clip_end)-unixepoch(clip_start))>:min*60 ORDER BY clip_start
"""
STATUS = """
SELECT o.status,SUM(p.good) good,SUM(p.reject) reject,
       100.0*SUM(p.reject)/NULLIF(SUM(p.good+p.reject),0) AS bad_pct
FROM production p JOIN order_ref o USING(order_id)
WHERE p.shift_id=:sid AND p.machine=:machine AND o.status=:status GROUP BY o.status
"""
REASONS = """
SELECT d.reason,d.pieces,100.0*d.pieces/NULLIF(SUM(d.pieces) OVER (),0) AS pct_of_reject
FROM defect_detail d WHERE d.shift_id=:sid AND d.machine=:machine ORDER BY d.pieces DESC,d.reason
"""
PERIOD_TOTALS = """
WITH scope AS (
  SELECT s.period,s.shift_id,a.area FROM shift_calendar s
  CROSS JOIN (SELECT DISTINCT area FROM machine_ref) a
), sum_kpi AS (
  SELECT s.period,COUNT(*) AS pairs,
      CASE WHEN COUNT(k.plan_good)=COUNT(*) THEN SUM(k.plan_good) END AS plan_good,
      CASE WHEN COUNT(k.good)=COUNT(*) THEN SUM(k.good) END AS good,
      CASE WHEN COUNT(k.reject)=COUNT(*) THEN SUM(k.reject) END AS reject,
      CASE WHEN COUNT(k.stop_min)=COUNT(*) THEN SUM(k.stop_min) END AS stop_min,
      CASE WHEN COUNT(k.run_min)=COUNT(*) THEN SUM(k.run_min) END AS run_min,
      CASE WHEN COUNT(k.fund_min)=COUNT(*) THEN SUM(k.fund_min) END AS fund_min
  FROM scope s LEFT JOIN shift_kpi k ON k.shift_id=s.shift_id AND k.area=s.area GROUP BY s.period
) SELECT period,pairs,plan_good,good,reject,good+reject AS total,good-plan_good AS gap,
       100.0*good/NULLIF(plan_good,0) AS fulfillment_pct,
       100.0*reject/NULLIF(good+reject,0) AS bad_pct,stop_min,run_min,fund_min,
       100.0*run_min/NULLIF(fund_min,0) AS load_pct
FROM sum_kpi ORDER BY period
"""
COMPARE = """
SELECT c.seq,c.area,c.good current_good,b.good previous_good,
       c.good-b.good AS good_change,100.0*(c.good-b.good)/NULLIF(b.good,0) AS good_change_pct,
       c.bad_pct-b.bad_pct AS bad_change_pp,
       c.dev_pct-b.dev_pct AS fulfillment_change_pp
FROM shift_kpi c LEFT JOIN shift_kpi b
  ON b.area=c.area AND b.kind=c.kind
 AND b.start=strftime('%Y-%m-%d %H:%M',c.start,'-7 days')
 AND b.end=strftime('%Y-%m-%d %H:%M',c.end,'-7 days')
WHERE c.period='current' ORDER BY c.seq,c.area
"""

def fill(db):
    db.executemany("INSERT INTO machine_ref VALUES(?,?)", [('S-102','А'),('S-205','Б')])
    db.executemany("INSERT INTO order_ref VALUES(?,?)", [('O-1','завершён'),('O-2','в работе')])
    for past in [False, True]:
        begin = datetime(2026,11,15,20)-timedelta(days=(7 if past else 0))
        good,bad,stops,setups = ((PREVIOUS_GOOD,PREVIOUS_BAD,PREVIOUS_STOP,PREVIOUS_SETUP) if past else
                                 (CURRENT_GOOD,CURRENT_BAD,CURRENT_STOP,CURRENT_SETUP))
        for i in range(5):
            seq = i+1
            sid = (100 if past else 0)+seq
            start = begin+timedelta(hours=12*i)
            end = start+timedelta(hours=12)
            db.execute("INSERT INTO shift_calendar VALUES(?,?,?,?,?,?)",
                       [sid,seq,dtstr(start),dtstr(end),'ночная' if i%2==0 else 'дневная',
                        'previous' if past else 'current'])
            for j,(machine,area) in enumerate([('S-102','А'),('S-205','Б')]):
                ix=2*i+j
                db.execute("INSERT INTO plan VALUES(?,?,?)",[sid,area,1200])
                db.execute("INSERT INTO downtime_coverage VALUES(?,?,1)",[sid,machine])
                is_a2 = not past and seq==2 and j==0
                hr_good = A2_HOURS if is_a2 else split_evenly(good[ix],12)
                hr_bad = A2_REJECT if is_a2 else split_evenly(bad[ix],12)
                for h,(g,r) in enumerate(zip(hr_good,hr_bad,strict=True)):
                    db.execute("INSERT INTO production VALUES(?,?,?,?,?,?)",
                               [sid,machine,dtstr(start+timedelta(hours=h)), 'O-2' if h>=6 else 'O-1',g,r])
                for key,mins in [('работа',720-stops[ix]-setups[ix]),('внеплановый простой',stops[ix]),
                                 ('плановая переналадка',setups[ix])]:
                    db.execute("INSERT INTO state_minutes VALUES(?,?,?,?)",[sid,machine,key,mins])
                if is_a2:
                    windows = [(370,415,'ожидание материала'),(426,446,'сброс ошибки датчика')]
                elif not past and seq==4 and j==1:
                    windows = [(125,175,'регулировка узла подачи'),(330,360,'осмотр оснастки')]
                else:
                    windows = [(120,120+stops[ix],'остановка по журналу')]
                for b,e,why in windows:
                    db.execute("INSERT INTO downtime(machine,start,end,reason) VALUES(?,?,?,?)",
                               [machine,dtstr(start+timedelta(minutes=b)),dtstr(start+timedelta(minutes=e)),why])
                if is_a2:
                    pieces = [90,50,25]
                elif not past and seq==4 and j==1:
                    pieces = [32,78,28]
                else:
                    pieces = split_evenly(bad[ix],3)
                for why,n in zip(['отклонение размера','дефект поверхности','прочее'],pieces,strict=True):
                    db.execute("INSERT INTO defect_detail VALUES(?,?,?,?)",[sid,machine,why,n])

def fetch(db,sql,**args):
    return [dict(row) for row in db.execute(sql,args).fetchall()]

def gather(db):
    selection = {'asof':ASOF,'num':5,'kind':None,'area':None}
    out = {'as_of':ASOF, 'current_sorted':fetch(db,SELECT_5,**selection),
           'night_sorted':fetch(db,SELECT_5,**(selection|{'kind':'ночная'})),
           'top':fetch(db,RANK,period='current',k=3),'hourly_a2':fetch(db,HOURLY,sid=2,machine='S-102'),
           'period_totals':fetch(db,PERIOD_TOTALS),'current_vs_previous':fetch(db,COMPARE),
           'active_a2':fetch(db,STATUS,sid=2,machine='S-102',status='в работе'),
           'assumptions':[
               'Из прежнего отчёта сохранены 10 групп текущего окна, их план, годный выпуск, брак, простои, 12 почасовых чисел годного выпуска А/2 и оба интервала остановок А/2.',
               'Добавлены учебные сведения за предыдущую неделю, плановые переналадки, зарегистрированное время работы, причины брака, классификация и времена прочих остановок, статусы заказов и почасовой брак А/2.',
               'Вне А/2 сменные количества выпуска равномерно распределены по 12 часовым слотам с остатком в первых часах. Такой профиль служит техническим заполнением, почасовые производственные выводы делаются только по А/2.',
               'Данные минутного баланса агрегированы за полную смену. В каждой смене по 720 доступных минут на станок. По учебной классификации плановая переналадка относится к доступному фонду и исключается из времени работы и внеплановых простоев.',
               'Часовой ориентир равен 100 годным изделиям. Допуск ±5 принят для учебного графика. Существенный недовыпуск определяется как отклонение ≤ −10 %.',
               'Все штучные единицы брака имеют одну основную причину. Один временной слот относится к одному заказу. Статус заказа задан на момент среза, а не на момент выпуска.',
               'Фильтр по простоям действует строго по длительности каждой записи журнала в пределах выбранной смены. Суммарные простои объединяют пересекающиеся временные интервалы по станку. Журнал в примере полный.',
               'Одна производственная строка содержит годные и бракованные изделия одного заказа, станка и часа. План задан отдельно на смену и участок.',
               'Станок S-205 на участке Б введён в расширенном примере. Исчерпывающий справочник текущего окна содержит два станка.']}
    for label,sid,machine in [('a2',2,'S-102'),('b4',4,'S-205')]:
        out['events_'+label]=fetch(db,LONG_STOPS,sid=sid,machine=machine,min=0)
        out['long_'+label]=fetch(db,LONG_STOPS,sid=sid,machine=machine,min=30)
        out['reasons_'+label]=fetch(db,REASONS,sid=sid,machine=machine)
    return out

def validate(db,out):
    tests=[]
    def check(title, predicate):
        assert predicate, title
        tests.append(title)
    all_current=out['current_sorted']
    a2=next(r for r in all_current if r['seq']==2 and r['area']=='А')
    b4=next(r for r in all_current if r['seq']==4 and r['area']=='Б')
    curr,prev=out['period_totals']
    check('Последние 5 завершённых смен образуют 10 пар',len(all_current)==10 and {r['seq'] for r in all_current}=={1,2,3,4,5})
    check('На срезе 17.11 в 19:59 незавершённая дневная смена исключается',
          db.execute("SELECT MAX(end) FROM shift_calendar WHERE end <= '2026-11-17 19:59'").fetchone()[0]=='2026-11-17 08:00')
    check('Контрольный суммарный план без размножения на часах',curr['plan_good']==12000 and curr['pairs']==10)
    check('Итоги всех 10 исходных записей по годным, браку и простоям сохранены',
          [(r['good'],r['reject'],r['stop_min']) for r in sorted(all_current,key=lambda x:(x['seq'],x['area']))]
          == list(zip(CURRENT_GOOD,CURRENT_BAD,CURRENT_STOP)))
    check('Период: выпуск 11328, брак 661, база 11989, недовыпуск 672', 
          (curr['good'],curr['reject'],curr['total'],curr['gap'])==(11328,661,11989,-672))
    check('Доля брака цеха — отношение сумм, а не средняя долей',
          abs(curr['bad_pct']-661/11989*100)<1e-10 and abs(curr['bad_pct']-sum(r['bad_pct'] for r in all_current)/10)>.1)
    check('В отставании 6 групп, в пороге от 10 % — только А/2 и Б/4',
          len([r for r in all_current if r['dev_pct']<0])==6 and [(r['seq'],r['area']) for r in all_current if r['dev_pct']<=-10]==[(2,'А'),(4,'Б')])
    check('Точные план/факт и доли двух проблемных групп',
          (a2['gap'],b4['gap'])==(-336,-276) and round(a2['bad_pct'],1)==16.0 and round(b4['bad_pct'],1)==13.0)
    check('Ночной срез содержит 6 групп, первая по недовыпуску Б/3',
          len(out['night_sorted'])==6 and (out['night_sorted'][0]['seq'],out['night_sorted'][0]['area'],out['night_sorted'][0]['dev_pct'])==(3,'Б',-4))
    check('Топ-3 при двух станках возвращает ровно два станка и устойчивый порядок',
          [(x['machine'],x['good'],x['reject']) for x in out['top']]==[('S-102',5628,338),('S-205',5700,323)])
    check('Часы А/2 согласованы с итогом 864 и 165; к 14:00 — 487 годных и 92 брака',
          [r['good'] for r in out['hourly_a2']]==A2_HOURS and sum(A2_HOURS)==864 and sum(A2_REJECT)==165 and
          out['hourly_a2'][5]['cum_good']==487 and sum(A2_REJECT[:6])==92)
    check('Фильтр дольше 30 мин оставляет 45 мин А/2 и 50 мин Б/4, случай ровно 30 мин исключён',
          [r['minutes'] for r in out['long_a2']]==[45] and [r['minutes'] for r in out['long_b4']]==[50] and
          [r['minutes'] for r in out['events_b4']]==[50,30])
    check('Выборка по статусу заказа, без сменного плана',
          (out['active_a2'][0]['good'],out['active_a2'][0]['reject'])==(377,73) and 'plan_good' not in out['active_a2'][0])
    check('Первичные причины брака сверяются с итогами 165 и 138',
          sum(r['pieces'] for r in out['reasons_a2'])==a2['reject'] and sum(r['pieces'] for r in out['reasons_b4'])==b4['reject'])
    check('Полный фонд 7200 станко-минут и корректная загрузка А/2 и Б/4',
          (curr['fund_min'],a2['run_min'],b4['run_min'])==(7200,635,610) and
          (round(a2['load_pct'],1),round(b4['load_pct'],1))==(88.2,84.7))
    check('Сравнение с неделей ранее: десять точных пар и правильные итоги',
          all(r['previous_good'] is not None for r in out['current_vs_previous']) and
          (prev['good'],prev['reject'],curr['good']-prev['good'])==(11928,498,-600) and
          round(curr['bad_pct']-prev['bad_pct'],2)==1.51)
    db.execute("SAVEPOINT edgecases")
    try:
        db.execute("DELETE FROM production WHERE shift_id=1 AND machine='S-102' AND hour_start='2026-11-15 23:00'")
        check('При отсутствии одного из 12 обязательных часов итоги смены и периода неизвестны',
              db.execute("SELECT good FROM shift_kpi WHERE shift_id=1 AND area='А'").fetchone()[0] is None
              and fetch(db,PERIOD_TOTALS)[0]['fulfillment_pct'] is None)
        db.execute("DELETE FROM downtime_coverage WHERE shift_id=1 AND machine='S-102'")
        check('Неполнота журнала простоев помечается как неизвестное время, включая общий итог',
              db.execute("SELECT stop_min FROM shift_kpi WHERE shift_id=1 AND area='А'").fetchone()[0] is None
              and fetch(db,PERIOD_TOTALS)[0]['stop_min'] is None)
        db.execute("UPDATE plan SET plan_good=0 WHERE shift_id=2 AND area='А'")
        db.execute("UPDATE production SET good=0,reject=0 WHERE shift_id=2 AND machine='S-102'")
        zero=db.execute("SELECT dev_pct,bad_pct FROM shift_kpi WHERE shift_id=2 AND area='А'").fetchone()
        check('При нулевом плане и нулевом выпуске обе доли NULL',tuple(zero)==(None,None))
        db.execute("DELETE FROM production WHERE shift_id=4 AND machine='S-205'")
        missing=db.execute("SELECT good,reject,bad_pct FROM shift_kpi WHERE shift_id=4 AND area='Б'").fetchone()
        check('Пропущенные факты не превращаются в нулевой выпуск',tuple(missing)==(None,None,None))
        db.execute("DELETE FROM state_minutes WHERE shift_id=2 AND machine='S-102' AND state='работа'")
        check('При отсутствии полного баланса состояний загрузка не вычисляется',
              db.execute("SELECT load_pct FROM shift_kpi WHERE shift_id=2 AND area='А'").fetchone()[0] is None)
        db.execute("DELETE FROM plan WHERE shift_id=102 AND area='А'")
        check('При отсутствии сопоставимой исторической группы разница NULL',any(r['area']=='А' and r['seq']==2 and
              r['good_change'] is None for r in fetch(db,COMPARE)))
        db.execute("INSERT INTO downtime(machine,start,end,reason) VALUES('S-102','2026-11-16 14:20','2026-11-16 14:30','test')")
        check('Вложенный интервал 10 минут не удваивает простой А/2',
              db.execute("SELECT SUM(minutes) FROM downtime_union WHERE shift_id=2 AND machine='S-102'").fetchone()[0]==65)
        db.execute("INSERT INTO downtime(machine,start,end,reason) VALUES('S-102','2026-11-16 19:50','2026-11-16 20:10','test')")
        check('Событие на границе смен даёт по 10 мин каждой, без двойного учёта',
              [r[0] for r in db.execute("SELECT (unixepoch(clip_end)-unixepoch(clip_start))/60 FROM downtime_clipped WHERE reason='test' AND clip_start >= '2026-11-16 19:50' ORDER BY shift_id")]==[10,10])
    finally:
        db.execute("ROLLBACK TO edgecases")
        db.execute("RELEASE edgecases")
    check('Целостность ключей и SQLite выдержана',db.execute("PRAGMA foreign_key_check").fetchall()==[] and
          db.execute("PRAGMA integrity_check").fetchone()[0]=='ok')
    return tests

def allocate(total, weights):
    """Integer allocation with the exact total and deterministic tie breaking."""
    weight = sum(weights)
    if not weight:
        return [0] * len(weights)
    pieces = [total * v // weight for v in weights]
    for i in sorted(range(len(weights)), key=lambda i: -(total * weights[i] % weight))[:total-sum(pieces)]:
        pieces[i] += 1
    return pieces


def expand_calendar(db):
    rng = random.Random(20261118)
    db.execute("""CREATE TABLE machine_plan(shift_id INTEGER REFERENCES shift_calendar,
        machine TEXT REFERENCES machine_ref, plan_good INTEGER NOT NULL CHECK(plan_good>=0),
        PRIMARY KEY(shift_id,machine))""")
    for area, machines in EQUIPMENT.items():
        db.executemany('INSERT INTO machine_ref VALUES(?,?)', [(m,area) for m in machines[1:]])
    anchor = datetime(2026,11,15,20)
    for i in range(SHIFT_COUNT):
        start = START + timedelta(hours=12*i)
        end = start + timedelta(hours=12)
        record = db.execute('SELECT shift_id FROM shift_calendar WHERE start=?',(dtstr(start),)).fetchone()
        sid = record[0] if record else 200+i
        if not record:
            seq = ((start-anchor)//timedelta(hours=12)) % 14 + 1
            db.execute('INSERT INTO shift_calendar VALUES(?,?,?,?,?,?)',
                       (sid,seq,dtstr(start),dtstr(end),'дневная' if start.hour==8 else 'ночная','history'))
        for area, machines in EQUIPMENT.items():
            targets = (600,360,240) if area=='А' else (540,396,264)
            db.executemany('INSERT INTO machine_plan VALUES(?,?,?)', [(sid,m,t) for m,t in zip(machines,targets)])
            if record:
                # Preserve the recorded area totals and their hourly shape, including the two incident shifts.
                incident = (sid,area) in ((2,'А'),(4,'Б'))
                weights = (34,39,27) if incident else targets
                original = db.execute('SELECT hour_start,order_id,good,reject FROM production WHERE shift_id=? AND machine=? ORDER BY hour_start',(sid,machines[0])).fetchall()
                reasons = db.execute('SELECT reason,pieces FROM defect_detail WHERE shift_id=? AND machine=? ORDER BY reason',(sid,machines[0])).fetchall()
                db.execute('DELETE FROM production WHERE shift_id=? AND machine=?',(sid,machines[0]))
                db.execute('DELETE FROM defect_detail WHERE shift_id=? AND machine=?',(sid,machines[0]))
                remaining = [0,0,0]
                for hour,order,good,reject in original:
                    accepted = allocate(good,weights)
                    rejected = allocate(reject,(7,2,1) if incident else (4,3,2))
                    for j,m in enumerate(machines):
                        db.execute('INSERT INTO production VALUES(?,?,?,?,?,?)',(sid,m,hour,order,accepted[j],rejected[j]))
                        remaining[j] += rejected[j]
                for reason,n in reasons:
                    for j,part in enumerate(allocate(n,remaining)):
                        db.execute('INSERT INTO defect_detail VALUES(?,?,?,?)',(sid,machines[j],reason,part))
                        remaining[j] -= part
                for m in machines[1:]:
                    db.execute('INSERT INTO downtime_coverage VALUES(?,?,1)',(sid,m))
                    db.executemany('INSERT INTO state_minutes VALUES(?,?,?,?)',
                        [(sid,m,'работа',706),(sid,m,'плановая переналадка',14),(sid,m,'внеплановый простой',0)])
                continue
            db.execute('INSERT INTO plan VALUES(?,?,?)',(sid,area,sum(targets)))
            for m,target in zip(machines,targets):
                stop = rng.choice([0,0,0,6,9,13,18,24,38,47])
                setup = rng.randrange(9,24)
                offset = rng.randrange(12)*60
                if stop:
                    db.execute('INSERT INTO downtime(machine,start,end,reason) VALUES(?,?,?,?)',
                        (m,dtstr(start+timedelta(minutes=offset)),dtstr(start+timedelta(minutes=offset+stop)),
                         rng.choice(['ожидание материала','осмотр оснастки','регулировка подачи'])))
                db.execute('INSERT INTO downtime_coverage VALUES(?,?,1)',(sid,m))
                db.executemany('INSERT INTO state_minutes VALUES(?,?,?,?)',[(sid,m,'работа',720-stop-setup),
                    (sid,m,'плановая переналадка',setup),(sid,m,'внеплановый простой',stop)])
                rejected=0
                for hour in range(12):
                    available=60-(stop if hour==offset//60 else 0)
                    good=round(target/12 * available/60 * rng.uniform(.86,1.15))
                    bad=round(good*rng.uniform(.012,.085))
                    rejected+=bad
                    db.execute('INSERT INTO production VALUES(?,?,?,?,?,?)',(sid,m,dtstr(start+timedelta(hours=hour)),
                        'O-2' if hour>=6 else 'O-1',good,bad))
                for reason,n in zip(('отклонение размера','дефект поверхности','прочее'),allocate(rejected,(4,rng.randrange(2,7),2))):
                    db.execute('INSERT INTO defect_detail VALUES(?,?,?,?)',(sid,m,reason,n))
    db.execute('CREATE INDEX production_by_shift ON production(shift_id,machine,hour_start)')
    db.execute('CREATE INDEX downtime_by_start ON downtime(machine,start,end)')


def main():
    db=sqlite3.connect(':memory:')
    db.row_factory=sqlite3.Row
    db.executescript(SCHEMA+VIEWS)
    fill(db)
    db.commit()
    out=gather(db)
    out['passed_checks']=validate(db,out)
    expand_calendar(db)
    build_batches(db)
    db.commit()
    out={'as_of':ASOF,'period_totals':fetch(db,PERIOD_TOTALS),'current_sorted':fetch(db,SELECT_5,asof=ASOF,num=5,area=None,kind=None),
         'top':fetch(db,RANK,period='current',k=3),'reference_checks':out['passed_checks']}
    out['schema_tables']={name:db.execute(f'SELECT COUNT(*) FROM {name}').fetchone()[0] for name in
        ['shift_calendar','machine_ref','plan','order_ref','production','production_batch','downtime','downtime_coverage','state_minutes','defect_detail']}
    out['sqlite_version']=sqlite3.sqlite_version
    with sqlite3.connect(DIR/'demo.sqlite3') as target:
        db.backup(target)
    (DIR/'results.json').write_text(json.dumps(out,ensure_ascii=False,indent=2), encoding='utf-8')
    templates={'latest shifts':SELECT_5,'ranking':RANK,'hourly':HOURLY,'stops':LONG_STOPS,
               'order status':STATUS,'defect reasons':REASONS,'period totals':PERIOD_TOTALS,'comparison':COMPARE}
    (DIR/'queries.sql').write_text(VIEWS+'\n'.join('-- '+k+'\n'+v.strip()+';\n' for k,v in templates.items()),encoding='utf-8')
    print(f"SQLite {sqlite3.sqlite_version} | reference checks {len(out['reference_checks'])} | records {out['schema_tables']}")
    print(out['period_totals'])

if __name__=='__main__':
    main()
