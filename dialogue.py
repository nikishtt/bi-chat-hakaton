"""Resolve follow-ups against the ordered rows of the preceding report."""
import re
from datetime import datetime, timedelta

from comparison_scope import measure_in
from workshop import MACHINES, SHIFT_COUNT
from question_scope import dates_in, explicit_scope

ORDINALS=('перв','втор','трет','четверт','пят','шест')
ENDING=r'(?:ый|ой|ая|яя|ое|ее|ий|ого|его|ому|ему|ую|юю|ом|ем|ым|им|ые|ие|ьего|ьему|ьем|ью|ья)'
ORD_WORD=r'(?:'+'|'.join((*ORDINALS,'последн'))+r')'+ENDING
OPEN_EVENT=r'(?:останов\w*|просто[яйею]\w*|не[ге]о|не[её]|не[йм]|этого|этой|этим|т[еэ]м)'
DUR=r'(полчаса|полтора\s+часа|четверть\s+часа|(?:(?:\d+|один|два|двух|три|пять|десять|пятнадцать|тридцать|сорок пять)\s+)?(?:час\w*|минут\w*|мин))'
AROUND=re.compile(r'\b'+DUR+r'\s+(?:сразу\s+)?(до|перед|после)\b')


def natural_text(question):
    text=question.lower().replace('ё','е').strip()
    text=re.sub(r'\b(?:эс|[сcs])\s*[-–—‑ ]\s*(\d{3})\b',r'S-\1',text,flags=re.I)
    def clock_range(m):
        begin,end=m[1],m[2]
        if ':' not in begin and ':' not in end:return m[0]
        return 'с '+(begin if ':' in begin else begin+':00')+' до '+(end if ':' in end else end+':00')
    text=re.sub(r'\b(?:с|между)\s+(\d{1,2}(?::\d{2})?)\s+(?:до|и|по)\s+(\d{1,2}(?::\d{2})?)(?![\d.])',clock_range,text)
    for pattern,value in (
        (r'\b(?:прс?отои|простои[и])\b','простои'),
        (r'\b(?:загруска|загрзка)\b','загрузка'),
        (r'\b(?:годняка|годняк|годных штук)\b','годных изделий'),
        (r'\b(?:некондици[яию]|отбраковк[аиу])\b','брак'),
        (r'\b(?:на ночниках|в ночнушку|в ночнушках)\b','в ночные смены'),
        (r'\b(?:косячит|гонит некондицию)\b','дает брак'),
        (r'\b(?:без учета|если убрать|если выкинуть)\s+(?:первое место|победителя|лидера)\b','исключить лидера'),
        (r'(?:того|тот),?\s+(?:кто|что)\s+(?:идет|стоит|расположен)\s+(?:следом|сразу) за (?:лидером|первым)','второго'),
    ):
        text=re.sub(pattern,value,text)
    return text.lower()


def ordinal(text):
    pos=re.search(r'\b('+'|'.join(ORDINALS)+r')'+ENDING+r'\b',text)
    if pos:return ORDINALS.index(pos[1])
    m=re.search(r'(?:^\s*|(?:номер|мест[ое]|позици[яию]|вариант|№)\s*)(\d+)(?:\s*[-–]?(?:й|я|ю|го|му))?(?:\s*$|\s+мест)',text.strip(' .!?'))
    return int(m[1])-1 if m else None


def minutes(token):
    if token=='полчаса':return 30
    if token=='четверть часа':return 15
    if token=='полтора часа':return 90
    words={'один':1,'два':2,'двух':2,'три':3,'пять':5,'десять':10,'пятнадцать':15,'тридцать':30,'сорок пять':45}
    amount=re.sub(r'\s*(?:час\w*|минут\w*|мин)$','',token).strip()
    n=int(amount) if amount.isdigit() else words.get(amount,1)
    return n*(60 if 'час' in token else 1)


def objects(report):
    p=report['plan']
    if p['view']=='compare' and p['dimension'] in ('machine','area'):
        labels=[r['series'].split(' · ')[0].removeprefix('Участок ') for r in report['rows']]
        return list(dict.fromkeys(labels))
    if p['view'] in ('ranking','machines','machine_load'):
        return [r['machine'] for r in report['rows']]
    return []


def event_rows(report):
    events=report['rows'] if report['plan']['view']=='stops' else report.get('events',[]) or (report.get('hourly_preview') or {}).get('events',[])
    output={}
    for e in events:
        start,end=e.get('event_start',e['start']),e.get('event_end',e['end'])
        key=(e['machine'],start,end,e['reason'])
        if key not in output:
            length=int((datetime.fromisoformat(end)-datetime.fromisoformat(start)).total_seconds()//60)
            output[key]={**e,'start':start,'end':end,'minutes':length}
    return list(output.values())


def event_label(e):
    return f"{e['machine']} · {e['start']}–{e['end'][11:]} · {e['reason']}"


def suggestions(report):
    p=report['plan']
    if report.get('choices'):return []
    if report['status']=='clarify':
        if report['question'].startswith('По какому показателю сравнить'):
            return ['По выпуску','По доле брака','По загрузке']
        return []
    if report['status']!='ready':return []
    if not report['rows']:return ['Снять порог'] if p.get('minutes_op') or p.get('lag_op') else []
    if p['view']=='ranking':
        hints=['А у второго?'] if len(report['rows'])>1 else []
        if not p.get('machine'):hints.append('А если исключить лидера?')
        return hints+([] if p.get('kind') else ['Покажи только ночные смены'])
    if p['view']=='compare':
        hints=['А у второго?'] if len(objects(report))>1 else []
        return hints+([] if p.get('by_day') else ['А теперь покажи по дням'])
    if event_rows(report):return ['Что было за час до остановки?','А за полчаса после неё?']
    if p['view']=='incident':return []
    if p['view'] in ('machine_load','machines') and len(objects(report))>1:return ['А у второго?']
    return [] if p.get('previous_week') or p.get('week_baseline') else ['Сравни с прошлой неделей']


def clarification(message,options=(),pending=None):
    return {'plan':{'view':'clarify','question':message},'options':list(options),'pending':pending}


def select_event(events,text):
    for e in events:
        if text==event_label(e).lower().replace('ё','е'):return [e]
    choices=events
    clock=re.search(r'\b\d{1,2}:\d{2}\b',text)
    if clock:
        hh=clock[0].zfill(5)
        choices=[e for e in choices if hh in (e['start'][11:],e['end'][11:])]
    machine=re.search(r'\bs-\d{3}\b',text,re.I)
    if machine:choices=[e for e in choices if e['machine']==machine[0].upper()]
    days=dates_in(text)
    if days:choices=[e for e in choices if e['start'][:10] in days]
    duration=re.search(r'(?:длилась|длиной|длительностью|на)\s+(\d+)\s*мин',text)
    if duration:choices=[e for e in choices if e['minutes']==int(duration[1])]
    idx=ordinal(text)
    if idx is not None:return choices[idx:idx+1] if idx>=0 else []
    if re.search(r'последн',text):return choices[-1:]
    if re.search(r'сам\w+ длинн|сам\w+ длительн',text) and choices:
        longest=max(e['minutes'] for e in choices)
        return [e for e in choices if e['minutes']==longest]
    words=set(re.findall(r'[а-я]{4,}',text))
    by_reason=[e for e in choices if any(w[:5] in e['reason'].lower() for w in words if len(w)>=5)]
    return by_reason or choices


def relative_event(question,selector,report,match):
    events=event_rows(report)
    if not events:return clarification('К какой остановке относится вопрос? Откройте журнал простоев за нужный период.')
    selected=select_event(events,selector)
    if len(selected)!=1:
        choices=selected or events
        message='Какую остановку взять за точку отсчёта?' if selected else 'Такой остановки в предыдущем отчёте нет. Какую выбрать?'
        return clarification(message+' Можно указать время, станок или номер строки.',
                             [event_label(e) for e in choices[:6]],question)
    event=selected[0]
    duration=minutes(match[1])
    if not 1<=duration<=1440:return clarification('Укажите длительность от одной минуты до суток.')
    after=match[2]=='после'
    anchor=datetime.fromisoformat(event['end'] if after else event['start'])
    span=timedelta(minutes=duration)
    begin,end=(anchor,anchor+span) if after else (anchor-span,anchor)
    p=report['plan']
    scope={'area':p['area']} if p.get('area') else {'machine':event['machine']}
    if p.get('machine') or re.search(r'на (?:этом |том же )?станке',question):scope={'machine':event['machine']}
    plan={'view':'incident','at_hour':begin.strftime('%Y-%m-%d %H:%M'),'until':end.strftime('%Y-%m-%d %H:%M'),'period':SHIFT_COUNT,**scope}
    return {'plan':plan,'anchor':'Остановка '+event_label(event)+'.',
            'event_source':p,'event_label':event_label(event),'window_minutes':duration,'after':after}


def resolve(question,context,replay,interpret=None):
    text=natural_text(question)
    prior=context.get('plan') or {}
    if re.fullmatch(r'(?:ну |так |и )?(?:как (?:там |вообще )?дела(?: (?:в цехе|на производстве))?|что (?:там |у нас )?(?:с цехом|на производстве|по цеху)|покажи аналитику)[?!. ]*',text):
        return clarification('Что посмотреть в первую очередь — выполнение плана, качество продукции или простои?',
                             ['Покажи план и факт за последние пять смен','Выведи топ-3 станка по доле брака','Покажи простои длиннее 30 минут с причиной'])
    pending=context.get('pending_reference')
    list_plan=context.get('list_source') or prior
    anchored=bool(context.get('event_source') and context.get('event_label'))
    if anchored and re.fullmatch(r'(?:а |теперь |а теперь )?(до|перед|после)(?: (?:нее|него|этого|этой остановки))?[?!. ]*',text):
        direction='после' if 'после' in text else 'до'
        text=f"за {context['window_minutes']} минут {direction} нее"
    # A new analytical question supersedes an unanswered choice.
    picking=bool(pending and (not re.search(r'сравни|построй|сколько|выведи|почему|покажи|како[йев]|новая задача',text)
                              or text.startswith('s-') and ' · ' in text
                              or re.fullmatch(r'(?:покажи|возьми|выбери)\s+'+ORD_WORD+r'(?: остановку| станок)?[.?! ]*',text)))
    request=pending if picking else text
    around=AROUND.search(request)
    if around and (picking or re.search(OPEN_EVENT,request[around.end():]) or re.search(r'перв|втор|последн',request[around.end():]) or request[around.end():].strip(' .?!')==''):
        if not prior:return clarification('Для отсчёта нужен журнал остановок. За какой период и по какому станку его открыть?')
        selector=text if picking else request[around.end():]
        if anchored and not picking and re.fullmatch(r'\s*(?:нее|него|этого|остановки|простоя)?[.?! ]*',selector):
            selector=context['event_label'].lower().replace('ё','е')
        return relative_event(request,selector,replay(context['event_source'] if anchored else prior),around)
    if picking and prior:
        obj=objects(replay(list_plan))
        idx=ordinal(text)
        name=next((x for x in obj if text.strip(' .!?') in (x.lower(),'у '+x.lower())),None)
        if name is None and idx is not None and 0<=idx<len(obj):name=obj[idx]
        if name:return select_object(list_plan,name,pending)
    if text.strip(' .!?') in ('снять порог','убери порог','без порога') and prior:
        return {'plan':{k:v for k,v in prior.items() if k not in ('lag_op','lag_pct','minutes_op','minutes')}}
    exclude=bool(re.search(r'(?:исключ\w*|уб(?:рать|ери|ерем)|без|не учитыва\w*)\s+(?:из (?:рейтинга|списка)\s+)?(?:лидер\w*|перв\w*|победител\w*)',text))
    idx=ordinal(text)
    if exclude and prior.get('view')=='ranking':
        obj=objects(replay(prior))
        if not obj:return clarification('В текущем рейтинге нет станков для исключения.')
        return {'plan':{**prior,'excluded':list(dict.fromkeys([*prior.get('excluded',[]),obj[0]]))},'anchor':f"Исключён {obj[0]}. Рейтинг пересчитан."}
    reference=re.search(r'\b(?:у|по|на|для|про|оставь|покажи|возьми)\s+(?:только\s+)?(?:'+ORD_WORD+r'|предпоследн'+ENDING+r'|лидер\w*|него|нему)\b',text)
    if not reference:reference=re.fullmatch(r'(?:а\s+)?'+ORD_WORD+r'(?: станок)?[?!. ]*',text)
    if not reference:
        elliptical=re.search(r'\b(?:чемпион\w*|призер\w*|замыка\w*|следом|предпоследн\w*|нему|него|этим|котор\w*|упомянут\w*)\b',text)
        if list_plan and elliptical and interpret and list_plan['view'] in ('ranking','machines','machine_load','compare'):
            report=replay(list_plan)
            obj=objects(report)
            if obj:
                action,position=interpret(text,obj)
                if action=='select' and 1<=position<=len(obj):return select_object(list_plan,obj[position-1],text)
                if action=='exclude' and prior['view']=='ranking' and 1<=position<=len(obj):
                    target=obj[position-1]
                    return {'plan':{**prior,'excluded':list(dict.fromkeys([*prior.get('excluded',[]),target]))},'anchor':'Исключён '+target+'.'}
                if action=='clarify':return clarification('Какой объект из предыдущего ответа выбрать?', ['У '+x for x in obj[:6]],text)
        return None
    if re.match(r'\s+(?:смен|половин|недел|дн|ден|час|период|месяц|\d+)',text[reference.end():]):return None
    if re.search(r'рубл|стоимост|температур|выручк',text):return None
    idx=ordinal(reference[0])
    if idx is None and re.search(r'\b(?:него|нему)\b',text) and list_plan!=prior:
        selected=objects(replay(prior))
        if len(selected)==1:return select_object(prior,selected[0],text)|{'list_source':list_plan}
    obj=objects(replay(list_plan)) if list_plan else []
    if not obj:return clarification('Уточните станок или участок. В предыдущем ответе нет списка объектов для выбора.')
    if idx is None and ('лидер' in text or len(obj)==1):idx=0
    if idx is None and 'предпоследн' in text:idx=len(obj)-2
    if idx is None and 'последн' in text:idx=len(obj)-1
    if idx is None or not 0<=idx<len(obj):
        return clarification('Какой объект из предыдущего ответа выбрать?', ['У '+x for x in obj[:6]],text)
    return select_object(list_plan,obj[idx],text)


def select_object(prior,obj,text):
    is_machine=obj in MACHINES
    metric=measure_in(text)
    if prior['view']=='compare':
        p={**prior,'subjects':[obj]}
        if metric:p['measure']=metric
    elif metric or prior['view']=='ranking':
        allowed=('area','kind','week','shift','shifts','date','date_from','date_to','period','order_status')
        p={k:v for k,v in prior.items() if k in allowed}
        p.update(view='compare',dimension='machine' if is_machine else 'area',subjects=[obj],measure=metric or 'defect_pct')
    else:
        p={**prior,'machine' if is_machine else 'area':obj}
    if re.search(r'по дням|по датам',text) and p['view']=='compare':p['by_day']=True
    if re.search(r'вчера|сегодня|позавчера|смен|недел|за месяц|по активным заказам',text) or dates_in(text):
        scope=explicit_scope({'view':'totals'},'а теперь '+text,{'plan':{}})
        if scope['view']=='clarify':return {'plan':scope}
        if any(k in scope for k in ('date','period','week')):
            for k in ('date','week','date_from','date_to','second_from','second_to','shift','shifts'):
                p.pop(k,None)
        p.update({k:scope[k] for k in ('period','date','week','shift','kind','order_status') if k in scope})
    return {'plan':p,'anchor':'Выбран '+('станок ' if is_machine else 'участок ')+obj+'.','list_source':prior}
