"""Ground explicit Russian quantities, shift numbers and names in a model plan."""
import re
from datetime import date, timedelta
from workshop import AS_OF, MACHINES, SHIFT_COUNT, WEEK_SHIFTS
from chart_request import CHART_WORD


_COUNTS = ['од(?:ну|на|ин|ной)', 'дв(?:е|а|ух)', 'тр(?:и|ех)', 'четыр(?:е|ех)',
           'пят[ьи]', 'шест[ьи]', 'сем[ьи]', 'вос(?:емь|ьми)', 'девят[ьи]', 'десят[ьи]']
_ORDINALS = [r'перв\w*',r'втор\w*',r'трет\w*',r'четверт\w*',r'пят(?:ая|ой|ую|ом|ое)']
_COUNT = r'(?:\d+|'+'|'.join(_COUNTS)+')'
_ORD = r'(?:\d+-(?:й|ю|я|ой)|'+'|'.join(_ORDINALS)+')'
_ADJ = r'(?:последн\w*|завершенн\w*|прошедш\w*)'


def as_number(token, words):
    if token[0].isdigit():
        return int(token.split('-')[0])
    return next(i for i,pattern in enumerate(words,1) if re.fullmatch(pattern,token))


def dates_in(text):
    found=re.findall(r'(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)',text)
    for day,month,year in re.findall(r'(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)',text):
        found.append(f'{year}-{int(month):02}-{int(day):02}')
    months='января февраля марта апреля мая июня июля августа сентября октября ноября декабря'.split()
    for day,month,year in re.findall(r'\b(\d{1,2})\s+('+'|'.join(months)+r')(?:\s+(\d{4}))?\b',text.lower()):
        found.append(f'{year or AS_OF[:4]}-{1+months.index(month):02}-{int(day):02}')
    for word,offset in [('сегодня',0),('вчера',1),('позавчера',2)]:
        if re.search(r'\b'+word+r'\b',text.lower()):
            found.append((date.fromisoformat(AS_OF[:10])-timedelta(days=offset)).isoformat())
    return list(dict.fromkeys(found))


def clarify(message):
    return {'view':'clarify','question':message}


def intent(text):
    over_days=bool(re.search(r'по дням|по датам|день за днем|ежедневн|подневн',text))
    if over_days and 'загруз' in text: return 'daily_load'
    if over_days and re.search(r'просто[йяеив]|останов',text) and not re.search(r'дольше|длиннее|ровно|свыше|не менее',text):
        return 'daily_stops'
    if re.search(r'остановк|простаива|простой|простоя|простои|стоял[аи]? без дела',text):
        return 'stops'
    by_machine=bool(re.search(r'по станкам|кажд\w* стан|сравни станк',text))
    if by_machine and 'загруз' in text: return 'machine_load'
    if by_machine and re.search(r'дол\w* брака|процент\w* брака',text): return 'ranking'
    if re.search(r'по дням|по датам|кажд\w* д(?:ень|ня)|день за днем|ежедневн|подневн',text):
        if not re.search(r'загрузк|просто|план|останов',text):
            return 'daily'
    if (by_machine or re.search(r'стан\w*.*(?:тянет|подвел|сорвал|отста|недовып)|(?:тянет|подвел|сорвал).*стан',text)) and not re.search(r'просто|остан|загрузк|процент брака|дол[яеию] брака',text):
        return 'machines'
    if re.search(r'стан\w*.*(?:чаще|больше всего)\s+(?:браку|гонит брак)|кто .*гонит брак',text):
        return 'ranking'
    if re.search(r'(?:почем[уы]|из.за чего).*стоя|сколько стоял|стоял[аи]? без дела|простои|журнал останов',text):
        return 'stops'
    if re.search(r'по часам|почасов|часовой выпуск|час за часом',text):
        return 'hourly'
    if re.search(r'(причин\w*|вид\w*|структур\w*|тип\w*|категори\w*).{0,26}(брак|дефект)|како\w* дефект|каки\w* дефект|каких дефект|из-за чего.{0,30}брак',text):
        return 'defects'
    if re.search(r'недовыпуск|недовыпуст|потерял|потер[ияю]|не хватило до плана|вклад.{0,36}(отстав|недовып|дефицит)',text) and not re.search(r'%|процент|сильно|существенно',text):
        return 'loss'
    if re.search(r'план\s*[-–—/]\s*факт|план и факт|план.{0,15}фактическ|отставани.{0,60}(план|процент|%)',text):
        return 'summary'
    if re.search(r'по часам|почасов|часовой выпуск',text):
        return 'hourly'
    if 'загрузк' in text or re.search(r'долю смены.{0,35}работал',text):
        return 'load'
    if re.search(r'(лидер|расставь|рейтинг|топ|наибольш|самым высоким).{0,65}(станк|брака)|(станки|станок).{0,65}(лидер|наибольш|высоким процентом)',text):
        return 'ranking'
    if re.search(r'суммарн|в сумме|всего годных|сколько годных и|сколько (?:мы )?(?:сделали|выпустил|изготовил|произвел)',text):
        return 'totals'
    return None


def explicit_scope(raw, question, context):
    if not isinstance(raw,dict):
        return raw
    text=question.lower().replace('ё','е')
    prior=(context or {}).get('plan') or {}
    follow=bool(prior and re.search(r'^(а\s|и\s|теперь|тогда|оставь|порог|с этим|тот же|только|сохрани|сними|давай|то же|так же|аналогично|покажи это|убери|без |вместо|разбей|разложи|построй по этим|изобрази это)',text.strip()))
    if re.search(r'новая задача|новый вопрос',text):
        follow=False
    if re.search(r'\b(рубл\w*|зарплат\w*|стоимост\w*|выручк\w*|прибыл[ьи])\b',text) or 'сколько стоил' in text:
        return clarify('В базе нет денежных показателей. Посчитать потери в штуках?')
    if re.search(r'\b(?:расход\w*|потреблен\w*|израсход\w*|потребил\w*)\b',text):
        return clarify('В базе нет измерений расхода материалов и энергоресурсов. Показать выпуск или время работы оборудования?')
    view=intent(text)
    if re.search(CHART_WORD,text) and not view:
        if re.search(r'по сменам|план.{0,12}факт',text): view='summary'
        elif re.search(r'выпуск|годн|брак',text) and not re.search(r'стоим|энерг|расход|заказчик|продаж',text):
            view='totals' if 'кругов' in text else 'daily'
    if follow and not view and not re.search(r'брак|загрузк|просто|выпуск|сравн|дефект|план|рубл',text):
        view=prior['view']
    if follow and not view and re.search(r'^(а\s+)?(?:за |в |во |только |теперь )',text) and re.search(r'смен|недел',text):
        if not re.search(r'брак|загрузк|просто|выпуск|сравн|дефект|план',text):
            view=prior.get('view')
    if follow and not view and prior.get('view') in ('loss','defects') and 'где больше' in text:
        view=prior['view']
    if not view and raw.get('view')=='clarify':
        return raw
    plan=dict(raw)
    if view:
        plan['view']=view
        plan.pop('question',None)
        for key in ('summary','explanation','comment'):
            if isinstance(plan.get(key),str):
                plan.pop(key)
    if plan.get('view')=='clarify':
        return plan
    plan.pop('question',None)
    if view in ('loss','defects') and re.search(r'по часам|по заказам|только.{0,16}заказ',text):
        return clarify('Для этого отчёта есть данные по смене и станку. Выбрать смену целиком?')
    counts=re.search(r'\b('+_COUNT+r')\s+(?:'+_ADJ+r'\s+)*смен(?:ы|у|ам|ах|е)?\b',text)
    # Ordinals explicitly name one shift. Counts before the plural name a window.
    before=re.search(r'\b('+_ORD+r')\s+смен\w*',text)
    after=re.search(r'\bсмен(?:а|у|ы|е|ой)?\s*(?:№\s*|номер\s+)?(\d{1,2})(?!\d|\.\d|[%\-])\b',text)
    numeric_ordinal=re.search(r'\b(?:во?|за|по)\s+(\d{1,2})\s+смен[еу]\b',text)
    shift=as_number(before[1],_ORDINALS) if before else int(after[1]) if after else int(numeric_ordinal[1]) if numeric_ordinal else None
    count=as_number(counts[1],_COUNTS) if counts else (1 if re.search(r'последн(?:яя|юю|ей|ей завершенной) смен',text) else None)
    if numeric_ordinal or (shift and count==1 and re.search(r'выбер\w* одну смену',text)):
        count=None
    if count is not None and not 1<=count<=SHIFT_COUNT:
        return clarify(f'В учебной базе {SHIFT_COUNT} смены. Укажите окно от 1 до {SHIFT_COUNT} смен.')
    if shift is not None and not 1<=shift<=WEEK_SHIFTS:
        return clarify(f'В календаре номера смен от 1 до {WEEK_SHIFTS}. Какую выбрать?')
    day_count=re.search(r'(?:за|последни\w*)\s+(\d+)\s+(?:дн(?:я|ей)|суток)',text)
    if day_count:
        count=int(day_count[1])*2
        if not 1<=count<=SHIFT_COUNT: return clarify('В учебной базе есть 31 день. За сколько последних дней нужен отчёт?')
    if re.search(r'за (?:последн\w* |весь )?месяц|за вс[её] время|за всю историю|весь период',text): count=SHIFT_COUNT
    fortnight=bool(re.search(r'об(?:е|еим|оих)\w* недел|за две недели',text))
    if fortnight and not count: count=28
    if not count and re.search(r'за (?:последнюю )?неделю',text): count=WEEK_SHIFTS
    both=bool(re.search(r'без даты|дату.{0,8}не помню',text)) or fortnight
    compare=bool(re.search(r'сравн|сопостав|относительно',text))
    week=None
    if not compare:
        if re.search(r'(прошл|предыдущ)\w* недел',text): week='previous'
        if re.search(r'(эт|текущ)\w* недел',text): week='current'
    dates=dates_in(text)
    if len(dates)>1:
        return clarify('Для фильтра по дате выберите одну дату начала смены.')
    if dates:
        try: date.fromisoformat(dates[0])
        except ValueError: return clarify('Укажите существующую календарную дату начала смены.')
    # Use explicit names and the previous scope only in genuine follow-up turns.
    for key in ('period','shift','date','week','area','machine','kind','order_status'):
        plan.pop(key,None)
        if follow and key in prior:
            plan[key]=prior[key]
    if count is not None:
        plan['period']=count
        if shift is None: plan.pop('shift',None)
        if not dates: plan.pop('date',None)
    if shift is not None: plan['shift']=shift
    if dates: plan['date']=dates[0]
    if week:
        if not dates and week!=prior.get('week'): plan.pop('date',None)
        plan['week']=week
    if both: plan.pop('week',None)
    if count is None and (both or (dates and not week) or (shift and not week and 'period' not in plan)):
        plan['period']=SHIFT_COUNT
    if week and not count: plan['period']=WEEK_SHIFTS
    if count and not week: plan.pop('week',None)
    if not compare and not (follow and prior.get('previous_week')):
        plan.pop('previous_week',None)
    if compare and re.search(r'недел',text) and plan.get('view')=='summary': plan['previous_week']=True
    if 'ночн' in text: plan['kind']='night'
    elif 'дневн' in text: plan['kind']='day'
    if re.search(r'все типы смен|и дневн\w*,? и ночн|без фильтра по типу',text): plan.pop('kind',None)
    area=re.search(r'(?:участ(?:ок|к\w*)|лини[ияю]\w*)\s+(?![ивс]\s+\w)[«"]?([а-яa-z])\b',text)
    if not area and follow:
        area=re.search(r'\b(?:по|на|для)\s+([абab])(?=\s*[?!.]?$)',text)
    if area:
        name={'a':'А','b':'Б'}.get(area[1],area[1].upper())
        if name not in ('А','Б'):
            return clarify('В справочнике участки А и Б. Какой участок нужен?')
        plan['area']=name
        if prior.get('area')!=name: plan.pop('machine',None)
    if re.search(r'по (?:обоим|всем) участкам|по всему цеху',text):
        plan.pop('area',None);plan.pop('machine',None)
    machine=re.search(r'(?:\b[sсc]\s*[-–‑]?\s*|\bстан(?:ок|к[аеу])\s*(?:№\s*)?)(\d{3,})\b',text)
    if machine:
        name='S-'+machine[1]
        if name not in MACHINES: return clarify('В справочнике станки '+', '.join(MACHINES)+'. Какой станок нужен?')
        plan['machine']=name
        if not area: plan.pop('area',None)
    if follow and view==prior.get('view') and not re.search(r'порог|сними|убери|ровно|дольше|минут|процент|%',text):
        for key in ('minutes','minutes_op','lag_pct','lag_op','top','previous_week'):
            if key in prior: plan[key]=prior[key]
    if 'заказ' in text:
        if 'в работе' in text or 'активн' in text: plan['order_status']='в работе'
        elif 'заверш' in text or 'закрыт' in text: plan['order_status']='завершён'
    if plan.get('view')=='ranking' and re.search(r'лидер|только перв|один станок|назови станок',text):
        plan['top']=1
    elif plan.get('view')=='ranking' and re.search(r'по (?:всем )?станкам|кажд\w* стан',text) and not re.search(r'топ|перв|лидер',text):
        plan['top']=len(MACHINES)
    if view:
        # A recognized report may override a different guessed grouping.
        if view!='summary':
            for k in ('lag_op','lag_pct','previous_week'): plan.pop(k,None)
        if view!='ranking': plan.pop('top',None)
        if view!='stops':
            for k in ('minutes','minutes_op'): plan.pop(k,None)
    return plan
