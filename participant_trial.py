"""Collect private, unprompted participant questions and review them locally."""
import argparse
import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app import ROOT, answer
from planner import ModelError


def collect(folder):
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/('session-'+uuid4().hex[:12]+'.jsonl')
    context={}
    print('Задайте до десяти собственных вопросов об учебном цехе. Можно уточнять предыдущий ответ.')
    print('Пустая строка завершает опрос. Команда /новый начинает отдельный диалог.')
    with path.open('x',encoding='utf-8') as out:
        n=0
        while n<10:
            q=input(f'{n+1}. ').strip()
            if not q: break
            if q=='/новый':context={};continue
            expected=input('Какой результат или уточнение вы ожидаете? ').strip()
            try:
                r=answer({'mode':'llm','question':q,'context':context},'qwen2.5:3b',11434)
                context=r['context']
                result={k:r.get(k) for k in ('status','plan','note','rows','chart','events','shift_count')}
            except (ModelError,ValueError) as exc:result={'status':'error','note':str(exc)}
            print(result['note'])
            out.write(json.dumps({'question':q,'expectation':expected,'result':result},ensure_ascii=False)+'\n')
            out.flush();n+=1
    print('Ответы сохранены:',path)


def grade(path):
    dimensions=['показатель','период','объекты','числа или уточнение']
    records=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    if not records:print('Нет вопросов для проверки.');return
    scores=[0]*4
    reviewed=[]
    print('Проверяйте числа независимым запросом к demo.sqlite3. Для уместного уточнения оцените его содержание.')
    for r in records:
        print(r['question'],'\nОжидание:',r['expectation'],'\nОтвет:',r['result']['note'],'\nПлан:',r['result'].get('plan'))
        print('Строки:',json.dumps(r['result'].get('rows'),ensure_ascii=False))
        print('Порядок оценок:',', '.join(dimensions))
        while True:
            marks=input('Четыре оценки 1 (верно) или 0 (ошибка), например 1110: ').strip()
            if len(marks)==4 and all(c in '01' for c in marks):break
        scores=[s+int(c) for s,c in zip(scores,marks)]
        reviewed.append({'question':r['question'],'scores':dict(zip(dimensions,map(int,marks)))})
    summary={k:f'{s}/{len(records)}' for k,s in zip(dimensions,scores)}
    out=path.with_name(path.stem+'-review-'+datetime.now().strftime('%Y%m%d-%H%M%S%f')+'.json')
    out.write_text(json.dumps({'summary':summary,'questions':reviewed},ensure_ascii=False,indent=2),encoding='utf-8')
    print(summary,'\n',out)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Локальная проверка на вопросах участников')
    parser.add_argument('--review',type=Path)
    parser.add_argument('--folder',type=Path,default=ROOT/'participant-results')
    args=parser.parse_args()
    if args.review:grade(args.review)
    else:collect(args.folder)
