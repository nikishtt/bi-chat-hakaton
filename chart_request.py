"""Separate the requested visual encoding from the SQL calculation."""
import re

CHART_WORD = r'график\w*|диаграмм\w*|гистограмм\w*|визуализ\w*|нарису\w*|построй|построить|столбик\w*|столбц\w*|столбчат\w*|линией|линейн\w*|кругов\w*'
HIDE = re.compile(
    r'\b(?:(?:без|убери(?:те)?|скрой(?:те)?|не\s+(?:рисуй(?:те)?|строй(?:те)?|показывай(?:те)?))'
    r'\s+(?:эт\w+\s+)?(?:график|диаграмм)\w*|'
    r'(?:только|оставь(?:те)?|оставим)\s+(?:(?:только|одну?|лишь)\s+)*(?:таблиц\w*|текст\w*)|'
    r'(?:график|диаграмм)\w*\s+не\s+нуж\w*|'
    r'(?:в\s+виде\s+таблицы|в\s+табличном\s+виде|таблицей)(?=[\s?!.]*$))\b', re.I)
PERCENT_DEFECT = r'(?:дол\w*|процент\w*|%)\s+брака|брак\w*\s+в\s+процентах'
HOURLY = r'по\s+часам|почасов\w*|кажд\w+\s+час'
OUTPUT_DROP = re.compile(r'(?:а\s+)?(?:когда|в\s+како[йм]\s+час)\s+(?:(?:сильнее\s+всего\s+)?(?:упал|снизился|просел)\s+выпуск|выпуск\s+(?:упал|снизился|просел))[?!.\s]*',re.I)

def hides_chart(question):
    return bool(HIDE.search(question))


def chart_request(question, context):
    text=question.lower().replace('ё','е').strip()
    previous=context.get('chart') or {}
    if hides_chart(text):
        return (previous.copy() if only_presentation(text) else {}),True
    percent=bool(re.search(PERCENT_DEFECT,text))
    requested=bool(re.search(CHART_WORD,text) or (percent and re.search(HOURLY,text)))
    continuing=bool(re.search(r'^(а |теперь|только|оставь|разбей|то же|давай|сделай|по этим|покажи это)',text))
    if not requested and not (previous and (continuing or context.get('clarification'))):
        return {},False
    kind=next((k for pattern,k in [(r'кругов|сектор','pie'),(r'столб|гистограмм','bar'),(r'линейн|линией|кривой','line')]
               if re.search(pattern,text)),None)
    metric=None
    if percent: metric='defect_pct'
    elif re.search(r'причин|вид\w* брака|структур\w* брака',text): metric='pieces'
    elif re.search(r'недовыпуск|не хватило|отставани',text): metric='net_loss'
    elif 'план' in text: metric='plan_good'
    elif re.search(r'брак|забраков',text) and not re.search(r'годн|выпуск',text): metric='reject'
    elif re.search(r'годн|выпуск|выпустил',text) and not re.search(r'брак',text): metric='good'
    same_series=continuing or only_presentation(question)
    spec={'kind':kind or (previous.get('kind','auto') if same_series else 'auto'),
          'metric':metric or (previous.get('metric') if same_series else None)}
    if (metric and re.search(r'\b(?:только|лишь)\b',text)) or (not metric and same_series and previous.get('single')):
        spec['single']=True
    return spec,requested


def only_presentation(question):
    text=question.lower().replace('ё','е').strip()
    remainder=re.sub(CHART_WORD,' ',HIDE.sub(' ',text))
    remainder=re.sub(r'\b(а|и|в|виде|на|по|это|эти|этим|теперь|только|лишь|к|же|этого|этот|мне|его|ее|покажи|покажите|сделай|давай|пожалуйста|результат\w*|данны\w*|предыдущ\w*|ответ\w*|таблиц\w*|для|без|убери|оставь|как|текст\w*|того|что|выше)\b',' ',remainder)
    return not re.search(r'[а-яa-z0-9]',remainder)


def hourly_percent_only(question):
    """A metric and grain alone can reuse the conversation's selected shifts."""
    text=question.lower().replace('ё','е')
    if not re.search(PERCENT_DEFECT,text) or not re.search(HOURLY,text):
        return False
    return only_presentation(re.sub(HOURLY+'|'+PERCENT_DEFECT,' ',text))
