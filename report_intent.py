"""Ground explicit shift comparisons and quality journal categories."""
import re
from comparison_scope import ground,measure_in
from question_scope import clarify
from workshop import WEEK_SHIFTS

REASONS=('отклонение размера','дефект поверхности','прочее')
PAIR=re.compile(r'\bсмен\w*\s*(?:№\s*)?(\d{1,2})\s*(?:и|с|против|,)\s*(?:смен\w*\s*)?(?:№\s*)?(\d{1,2})\b')
ORD='перв втор трет четверт пят шест седьм восьм девят десят'.split()


def report_plan(raw,question,context):
    text=question.lower().replace('ё','е')
    prior=(context or {}).get('plan') or {}
    pair=PAIR.search(text)
    shifts=list(map(int,pair.groups())) if pair else []
    if not shifts and re.search(r'сравн|сопостав',text):
        stems='|'.join(ORD)
        m=re.search(rf'\b({stems})\w*\s+(?:смен\w*\s+)?(?:и|со?)\s+({stems})\w*\s+смен',text)
        if m:shifts=[ORD.index(k)+1 for k in m.groups()]
    if shifts:
        if len(set(shifts))!=2 or any(not 1<=n<=WEEK_SHIFTS for n in shifts):return clarify('Укажите два разных номера смен от 1 до 14.')
        if re.search(r'рубл|стоимост|температур|выручк',text):return clarify('Какой производственный показатель нужен?')
        neutral=PAIR.sub(' ',text) if pair else re.sub(r'\b(?:'+'|'.join(ORD)+r')\w*',' ',text)
        p=ground({'view':'summary'},neutral,context)
        if p['view']=='clarify':return p
        p={k:v for k,v in p.items() if k in ('period','date_from','date_to','date','week','kind','area','machine')}
        p.update(view='summary',shifts=shifts)
        measure=measure_in(text)
        if measure in ('reject','defect_pct','stop_min','load_pct','net_loss'):
            p['shift_metric']=measure
        return p
    scope_keys=('period','date','shift','shifts','shift_metric','date_from','date_to','week','kind','area','machine','order_status','lag_pct','lag_op','defect_reason')
    if prior and re.fullmatch(r'\s*(?:а |теперь )?(?:покажи |оставь )?только (ночные|дневные)(?: смены)?[.!? ]*',text):
        if prior['view']!='incident':return {**prior,'kind':'night' if 'ночные' in text else 'day'}
    if prior and re.fullmatch(r'\s*(?:а |теперь )?(?:сравни|сопоставь) с (?:прошлой|предыдущей) неделей[.!? ]*',text):
        if prior['view']=='summary':
            return {**{k:v for k,v in prior.items() if k in scope_keys},'view':'summary','previous_week':True}
        if prior['view'] not in ('incident','compare'):return {**prior,'week_baseline':True}
    p=ground(raw,question,context)
    if prior.get('excluded') and p.get('view')=='ranking' and re.search(r'^(а |теперь |только |оставь |покажи только )',text):
        if not re.search(r'в(?:ерни|ключи) всех|без исключений',text):p['excluded']=prior['excluded']
    if re.search(r'брак|дефект|причин',text):
        reason=next((label for stem,label in [('отклонени[а-я]* размер',REASONS[0]),('дефект[а-я]* поверхност',REASONS[1]),('проч(?:ее|ие|им)',REASONS[2])]
                     if re.search(stem,text)),None)
        if reason:
            if re.search(r'по часам|заказ|по минутам',text):return clarify('Причина брака записана по станку и смене. Выбрать смены целиком?')
            scoped=ground({'view':'defects'},text,context)
            if scoped.get('view')=='clarify':return scoped
            return {**{k:v for k,v in scoped.items() if k in scope_keys and k not in ('lag_op','lag_pct','order_status','shift_metric')},
                    'view':'defects','defect_reason':reason}
        if re.search(r'по причин[еы]\s+[«"]',text):return clarify('В журнале есть причины «отклонение размера», «дефект поверхности» и «прочее». Какую выбрать?')
    return p
