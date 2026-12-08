"""Reproducible completion records for the synthetic workshop, generated once."""
from collections import defaultdict
from datetime import datetime, timedelta
import random


def build_batches(db):
    db.execute("""CREATE TABLE production_batch(
        batch_id INTEGER PRIMARY KEY, machine TEXT NOT NULL, hour_start TEXT NOT NULL,
        order_id TEXT NOT NULL, completed_at TEXT NOT NULL,
        good INTEGER NOT NULL CHECK(good>=0), reject INTEGER NOT NULL CHECK(reject>=0),
        CHECK(good+reject>0), CHECK(substr(completed_at,1,13)=substr(hour_start,1,13)),
        FOREIGN KEY(machine,hour_start,order_id) REFERENCES production(machine,hour_start,order_id))""")
    stopped=defaultdict(set)
    for machine,start,end in db.execute('SELECT machine,start,end FROM downtime'):
        t=datetime.fromisoformat(start)
        finish=datetime.fromisoformat(end)
        while t<finish:
            stopped[machine,t.strftime('%Y-%m-%d %H:00')].add(t.minute)
            t+=timedelta(minutes=1)
    rows=[]
    sources=db.execute('SELECT machine,hour_start,order_id,good,reject FROM production ORDER BY machine,hour_start,order_id')
    for machine,hour,order,good,reject in sources:
        if good+reject==0:continue
        minutes=[m for m in range(60) if m not in stopped[machine,hour]]
        if not minutes:raise ValueError(f'Выпуск при полном простое {machine}, {hour}')
        rng=random.Random(f'{machine}|{hour}|{order}')
        count=min(len(minutes),good+reject,rng.randint(2,5))
        # Each batch contains at least one piece. Sample distinct completion minutes
        # and split the accepted and rejected quantities without losing any pieces.
        times=sorted(rng.sample(minutes,count))
        cuts=[0,*sorted(rng.sample(range(1,good+reject),count-1)),good+reject]
        rejects=set(rng.sample(range(good+reject),reject))
        for i,minute in enumerate(times):
            bad=sum(n in rejects for n in range(cuts[i],cuts[i+1]))
            rows.append((machine,hour,order,hour[:14]+f'{minute:02d}',cuts[i+1]-cuts[i]-bad,bad))
    db.executemany('INSERT INTO production_batch(machine,hour_start,order_id,completed_at,good,reject) VALUES(?,?,?,?,?,?)',rows)
    db.execute('CREATE INDEX batch_by_time ON production_batch(completed_at,machine)')
    db.execute('CREATE INDEX batch_by_hour ON production_batch(machine,hour_start,order_id)')
    mismatch=db.execute("""SELECT 1 FROM production f LEFT JOIN production_batch b USING(machine,hour_start,order_id)
        GROUP BY f.machine,f.hour_start,f.order_id HAVING f.good<>COALESCE(SUM(b.good),0)
        OR f.reject<>COALESCE(SUM(b.reject),0) LIMIT 1""").fetchone()
    if mismatch:raise ValueError('Журнал партий расходится с почасовым выпуском.')
