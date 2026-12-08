"""Ground explicit ranges, comparison subjects and requested measures in Russian."""
import calendar
import re
from datetime import date, timedelta

from question_scope import clarify, explicit_scope
from workshop import AS_OF, START, MACHINES, EQUIPMENT, SHIFT_COUNT

FIRST = START.date()
LAST = date.fromisoformat(AS_OF[:10]) - timedelta(days=1)
MONTHS = 'января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
MONTH = '(?:'+'|'.join(MONTHS)+')'
TOKEN = rf'(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}\.\d{{1,2}}(?:\.\d{{4}})?|\d{{1,2}}(?:\s+{MONTH}(?:\s+\d{{4}})?)?)'
SPAN = re.compile(rf'\b(?:с|со|от)\s+({TOKEN})\s+(?:по|до)\s+({TOKEN})(?![\d.])|(?<![\d-])({TOKEN})\s*[–—]\s*({TOKEN})(?![\d.])')
MACHINE = re.compile(r'\b[sсc]\s*[-–‑]?\s*(\d{3,})\b')
METRICS = {'good':'Годные, шт.','reject':'Брак, шт.','defect_pct':'Доля брака, %','avg_good':'Среднесуточный выпуск, шт.',
           'stop_min':'Суммарный простой, станко-мин','load_pct':'Загрузка, %','plan':'План, шт.','net_loss':'Недовыпуск, шт.'}
EXTENSIONS = {'date_from','date_to','second_from','second_to','subjects','dimension','measure','by_day','at_hour','until','shifts','shift_metric','defect_reason','week_baseline','excluded'}


def parse_date(token, default=None):
    if '-' in token: return date.fromisoformat(token)
    if '.' in token:
        day,month,*year=map(int,token.split('.'))
        return date(year[0] if year else LAST.year,month,day)
    day,*parts=token.split()
    if not parts and default is None: raise ValueError('Укажите месяц для границ периода.')
    month=1+MONTHS.index(parts[0]) if parts else default.month
    year=int(parts[1]) if len(parts)>1 else (default.year if default else LAST.year)
    return date(year,month,int(day))


def extract_ranges(text):
    text=re.sub(r'(?<![\d-])(\d{1,2})\s*-\s*(\d{1,2}\s+'+MONTH+r'\b)',r'с \1 по \2',text)
    text=re.sub(r'\b(\d{1,2})-(?:го|е|ое|й)\b',r'\1',text)
    ranges=[]
    for m in SPAN.finditer(text):
        a,b=m.groups()[:2] if m[1] else m.groups()[2:]
        if b.isdigit():
            left=parse_date(a);right=parse_date(b,left)
        else:
            right=parse_date(b);left=parse_date(a,right)
        ranges.append((left,right))
    rest=SPAN.sub(' ',text)
    halves='половин' in rest and ('месяц' in rest or re.search(MONTH,rest))
    if halves:
        month=re.search(MONTH,rest)
        calendar_month=month or re.search(r'(?:этого|текущего|прошлого|предыдущего) месяца',rest)
        if calendar_month and 'учебн' not in rest:
            first=date(LAST.year,1+MONTHS.index(month[0]) if month else LAST.month,1)
            if not month and re.search(r'(?:прошлого|предыдущего) месяца',rest):first=(first-timedelta(days=1)).replace(day=1)
            end=first.replace(day=calendar.monthrange(first.year,first.month)[1])
        else: first,end=FIRST,LAST
        first_length=((end-first).days+1)//2
        mid=first+timedelta(days=first_length-1)
        if first.day==1 and calendar_month: mid=first.replace(day=15)
        if re.search(r'перв\w*',rest): ranges.append((first,mid))
        if re.search(r'втор\w*',rest): ranges.append((mid+timedelta(days=1),end))
        if not ranges: raise ValueError('Какую половину месяца взять — первую или вторую?')
    weekdays=['понедельник','вторник','сред','четверг','пятниц','суббот','воскресень']
    words='|'.join(w+r'\w*' for w in weekdays)
    week=re.search(rf'\b(?:с|со)\s+({words})\s+(?:по|до)\s+({words})',rest)
    if week:
        a,b=[next(i for i,w in enumerate(weekdays) if s.startswith(w)) for s in week.groups()]
        anchor=date.fromisoformat(AS_OF[:10])
        monday=anchor-timedelta(days=anchor.weekday());start=monday+timedelta(days=a)
        end=start+timedelta(days=(b-a)%7)
        if 'прошл' in rest or 'предыдущ' in rest or (end>LAST and 'этой недел' not in rest):
            start-=timedelta(days=7);end-=timedelta(days=7)
        ranges.append((start,end))
    if len(ranges)>2: raise ValueError('За один раз можно сопоставить два периода. Какие два выбрать?')
    if ranges and re.search(r'не включ|исключая|кроме .*(?:суббот|воскресен|выходн)',text):
        raise ValueError('Уточните даты включительно. Для сравнения можно задать два отдельных интервала.')
    if len(ranges)==2 and ranges[0]==ranges[1]: raise ValueError('Оба периода совпадают. С каким другим периодом сравнить?')
    for start,end in ranges:
        if end<start: raise ValueError('Конец периода указан раньше начала. Какие даты использовать?')
        if start<FIRST or end>LAST: raise ValueError(f'В базе есть смены с {FIRST:%d.%m} по {LAST:%d.%m.%Y}. Уточните границы внутри этого интервала.')
    return [(a.isoformat(),b.isoformat()) for a,b in ranges],rest


def measure_in(text):
    pairs=[(r'среднесуточ|среднеднев|в среднем.{0,15}(?:день|сутки)|средн\w* (?:суточн|дневн)','avg_good'),
           (r'дол\w* брака|процент\w* брака|брак\w* в процент','defect_pct'),
           (r'просто[йияе]|простаива|останов','stop_min'),(r'загруз','load_pct'),
           (r'недовыпуск|отставан','net_loss'),(r'брак|забраков','reject'),(r'выпуск|выпуст|годны|изготов|выработк','good'),(r'план','plan')]
    return next((field for pattern,field in pairs if re.search(pattern,text)),None)


def verify_coverage(plan, question, context):
    """Reject partial plans before SQL, independently of the model's proposed view."""
    if plan['view']=='clarify':return plan
    text=question.lower().replace('ё','е')
    ranges,_=extract_ranges(text)
    for (a,b),(left,right) in zip(ranges,[('date_from','date_to'),('second_from','second_to')]):
        if (plan.get(left),plan.get(right))!=(a,b):
            return clarify('Не удалось сохранить обе границы периода. Уточните даты начала и окончания.')
    names={'S-'+m for m in MACHINE.findall(text)}
    if len(names)>1 and names!=set(plan.get('subjects',[])):
        return clarify('Нужно включить все указанные станки. Какие станки и показатель сравнить?')
    if measure_in(text)=='avg_good' and plan.get('measure')!='avg_good':
        return clarify('Уточните даты для расчёта среднего выпуска за один день.')
    previous=(context or {}).get('plan') or {}
    if previous.get('view')=='compare' and re.fullmatch(r'(?:а |и )?(?:теперь )?(?:покажи |разбей )?по дням[.!? ]*',text):
        inherited=('subjects','dimension','measure','date_from','date_to','second_from','second_to','period','area','machine','kind')
        if not plan.get('by_day') or any(previous.get(k)!=plan.get(k) for k in inherited):
            return clarify('Уточните, какие объекты и период нужно сохранить при разбивке по дням.')
    return plan


def ground(raw, question, context):
    text=question.lower().replace('ё','е').strip()
    prior=(context or {}).get('plan') or {}
    follow=bool(prior and re.search(r'^(а |и |теперь|тогда|покажи по|разбей|то же|только|оставь|построй по|почему|что произошло|что случилось|покажи график)',text))
    try:
        ranges,rest=extract_ranges(text)
    except ValueError as exc:
        return clarify(str(exc) if not str(exc).startswith(('day is','month must','Invalid')) else 'Укажите существующие даты начала и конца периода.')
    machines=list(dict.fromkeys('S-'+m for m in MACHINE.findall(text)))
    if len(machines)==1 and re.search(r'\b[sсc][- –]?\d{3}\s*(?:и|,|против|с)\s*\d{3}\b',text):
        machines=list(dict.fromkeys(machines+['S-'+m for m in re.findall(r'(?:и|,|против|с)\s*(\d{3})\b',text)]))
    if any(m not in MACHINES for m in machines): return clarify('В справочнике есть '+', '.join(MACHINES)+'. Уточните коды станков.')
    area_pair=re.search(r'(?:участ\w*|лини\w*)\s+([аaбb])\s*(?:и|с|,|против)\s*(?:(?:участ\w*|лини\w*)\s+)?([аaбb])\b',text)
    all_areas=bool(re.search(r'сравни\w*.{0,30}(?:оба участка|участки между собой)|по обоим участкам отдельно',text))
    areas=list(dict.fromkeys('А' if x in ('а','a') else 'Б' for x in area_pair.groups())) if area_pair else list(EQUIPMENT) if all_areas else []
    measure=measure_in(text)
    compare=bool(len(machines)>1 or len(areas)>1 or len(ranges)>1 or measure=='avg_good' or
                 (follow and prior.get('view')=='compare') or (ranges and measure=='stop_min' and not re.search(r'журнал|перечисли|дольше|свыше|ровно|событи',text)))
    enhanced=bool(compare or ranges or (follow and prior.get('date_from')))
    if not enhanced: return explicit_scope(raw,question,context)
    if re.search(r'рубл|выручк|стоимост|температур|киловатт|зарплат|энерги|расход|прибыл|продаж',text):
        return clarify('В базе есть выпуск, брак, загрузка и простои. Какой из этих показателей сравнить?')
    if re.search(r'медиан|дисперси|прогноз|среднечасов',text):
        return clarify('Для этого расчёта доступны итог и среднесуточный выпуск. Какой вариант выбрать?')
    if compare and re.search(r'по часам|почасов|по неделям|по сменам|по причин',text):
        return clarify('Для такого сравнения доступны общий итог и разбивка по дням. Какой вариант нужен?')
    if machines and re.search(r'кроме|исключ\w*|без станк',text):
        return clarify('Перечислите станки, которые нужно включить в сравнение.')
    requested=set()
    metric_words=[('load_pct',r'загруз'),('stop_min',r'просто[йияе]|простаива'),('defect_pct',r'дол\w* брака|процент\w* брака'),
                  ('avg_good',r'среднесуточ|среднеднев'),('net_loss',r'недовыпуск|отставан'),('plan',r'\bплан\w*')]
    for field,pattern in metric_words:
        if re.search(pattern,text): requested.add(field)
    if compare and len(requested-{'plan'} if 'net_loss' in requested else requested)>1:
        return clarify('Названы разные показатели. Какой поставить на ось сравнения: '+', '.join(METRICS[k] for k in sorted(requested))+'?')
    if ranges and re.search(r'за (?:последни\w* )?\d+ смен',rest):
        return clarify('В вопросе заданы и даты, и число последних смен. Как определить период?')
    base=explicit_scope(raw,rest,context)
    if base.get('view')=='clarify' and base.get('question','').startswith(('В справочнике','В учебной базе','В календаре')): return base
    if compare:
        measure=measure or (prior.get('measure') if follow else None)
        if not measure: return clarify('По какому показателю сравнить: выпуск, доля брака, простой или загрузка?')
        subjects=machines or areas or (prior.get('subjects',[]) if follow else [])
        dimension='machine' if machines else 'area' if areas else prior.get('dimension','total') if follow else 'total'
        if re.search(r'по всему цеху|без разделения|все вместе',text): dimension,subjects='total',[]
        p={'view':'compare','measure':measure,'dimension':dimension,'subjects':subjects,
           'by_day':bool(re.search(r'по дням|по датам|дневн\w* график|день за днем|ежедневн',text) or
                         (follow and prior.get('by_day') and not re.search(r'суммарно|общий итог|без разбивки',text)))}
        for key in ('period','kind','area','machine','shift','date','week','order_status'):
            if follow and key in prior: p[key]=prior[key]
            if key in base: p[key]=base[key]
        if len(areas)>1: p.pop('area',None)
        if machines or dimension=='machine': p.pop('machine',None)
        if p.get('order_status') and measure in ('stop_min','load_pct','plan','net_loss'):
            return clarify('Для статуса заказа доступны фактический выпуск и брак. Какой показатель выбрать?')
        if subjects and dimension=='machine' and p.get('area') and any(m not in EQUIPMENT[p['area']] for m in subjects):
            return clarify('Не все выбранные станки относятся к указанному участку. Уточните станки или участок.')
        if re.search(r'не менее|больше чем|свыше|дольше|топ[- ]?\d',text):
            return clarify('Для сравнения с порогом уточните запрос: сначала сравнить все значения или отдельно отобрать события?')
    else:
        p=base
        if p.get('view')=='clarify' and measure in ('good','reject','defect_pct'):
            p=explicit_scope({'view':'totals'},rest,context)
        if p.get('view')=='clarify': return p
        if measure=='good' and not re.search(r'план|\bчас|почас|по дням|сравн|рейтинг|по станкам',text):
            p={k:v for k,v in p.items() if k in ('period','kind','area','machine','shift','order_status')}
            p['view']='totals'
    if ranges:
        p['date_from'],p['date_to']=ranges[0]
        if len(ranges)==2: p['second_from'],p['second_to']=ranges[1]
        for key in ('date','week'):p.pop(key,None)
        p['period']=SHIFT_COUNT
    elif follow and prior.get('date_from') and not re.search(r'(?:за|последн\w*) .*(?:смен|месяц|недел)|вчера|сегодня',text):
        for key in ('date_from','date_to','second_from','second_to'):
            if key in prior:p[key]=prior[key]
        p['period']=SHIFT_COUNT
    if re.search(r'за (?:весь |учебный )?месяц',text): p['period']=SHIFT_COUNT
    return p
