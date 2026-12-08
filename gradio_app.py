"""Local Gradio interface for the workshop BI project."""
import argparse
import json
import os
import webbrowser
from urllib.error import URLError
from urllib.request import urlopen

os.environ.setdefault('GRADIO_ANALYTICS_ENABLED', 'False')

import gradio as gr
import plotly.graph_objects as go
from report_visuals import hourly_chart



TITLE = 'Цех / Производственная аналитика'
NAMES = {
    'shift': 'Смена', 'shift_start': 'Начало смены', 'area': 'Участок', 'plan': 'План, шт.',
    'good': 'Годные, шт.', 'reject': 'Брак, шт.', 'deviation_pct': 'Отклонение, %',
    'defect_pct': 'Доля брака, %', 'stop_min': 'Простой, мин', 'previous_good': 'Неделю назад, шт.',
    'change_good': 'Изменение, шт.', 'change_defect_pp': 'Изменение брака, п. п.', 'machine': 'Станок',
    'start': 'Начало', 'end': 'Окончание', 'reason': 'Причина по журналу', 'minutes': 'Длительность, мин',
    'hour': 'Начало часа', 'load_pct': 'Загрузка, %',
    'net_loss':'План − факт, шт.','contribution_pct':'Вклад в недовыпуск, %',
    'defect_reason':'Причина брака','pieces':'Изделия, шт.','share_pct':'Доля среди брака, %',
    'day':'Дата начала смены',
}
TITLES = {'summary':'План и факт по сменам', 'hourly':'Выпуск по часам', 'stops':'Длительность остановок',
          'load':'Загрузка оборудования', 'ranking':'Станки по доле брака', 'totals':'Суммарный выпуск',
          'clarify':'Уточнение запроса','loss':'Недовыпуск по сменам и участкам','defects':'Причины брака',
          'daily':'Выпуск по дням','machines':'План и выпуск по станкам','machine_load':'Загрузка по станкам',
          'daily_load':'Загрузка по дням','daily_stops':'Простои по дням'}
COLORS = ['#34639a', '#a5b1bd', '#b36d3b']
TITLES.update(compare='Сравнение показателей',incident='Разбор интервала')
NAMES.update(batches='Завершено партий',hour_plan='План, шт./ч',delta_hour='К предыдущему часу, шт.',cumulative_good='С начала смены, шт.',
             interval_start='С',interval_end='До',indicator='Показатель / объект',current_value='Выбранный период',
             prior_value='Неделей раньше')
NAMES.update(series='Объект / период',days='Дней',shifts='Смен',avg_good='Среднесуточный выпуск, шт.',
             overlap_min='Минут в интервале',clip_start='Начало пересечения',clip_end='Конец пересечения',
             event_start='Начало по журналу',event_end='Окончание по журналу')
CSS = """
.gradio-container {width:100% !important; max-width:1100px !important; min-width:0 !important; margin:auto; padding:16px clamp(12px,4vw,36px) !important}
#workspace {gap:12px}
#chat-nav {align-items:center; justify-content:space-between; margin-bottom:4px}
#chat-nav h1 {font-size:1.16rem;font-weight:650;letter-spacing:-.025em;margin:.4rem 0}
#dialogue {border:0;box-shadow:none;background:var(--body-background-fill)}
#dialogue a[href*="#report-"] {display:inline-block;padding:4px 12px;border:1px solid var(--border-color-primary);border-radius:8px;color:var(--body-text-color);text-decoration:none;font-weight:600}
#dialogue a[href*="#report-"]:hover, #dialogue a[href*="#report-"]:focus-visible {text-decoration:underline}
#composer {align-items:center;border:1px solid var(--border-color-primary);border-radius:20px;padding:8px;gap:8px}
#composer textarea {box-shadow:none;border:0;background:transparent}
#composer button {border-radius:14px}
#starters {gap:8px}
#starters button {flex:0 1 auto;min-width:100px;border-radius:20px}
#report-tools {margin-top:4px}
#result-panel {min-width:0;gap:12px}
#result-panel .js-plotly-plot {max-width:100%}
#dialogue .js-plotly-plot {min-width:0;max-width:100%}
#result-title h2, #shift-detail h3 {font-weight: 600; margin: 0 0 .35rem; letter-spacing: -.02em}
#result-title p, #shift-detail p {margin: .35rem 0}
.conditions {font-size: .94rem; padding: .5rem 0; border-top: 1px solid #8494a2}
.proof {border-top: 1px solid #8291a24d; padding: .48rem .1rem; margin: .15rem 0}
.proof summary {cursor:pointer; font-weight:600; color:var(--body-text-color)}
.records {max-height:240px; overflow:auto; margin: .5rem 0; max-width:100%}
.records table {border-collapse:collapse; font-size:.88rem; font-variant-numeric:tabular-nums}
.records th,.records td {padding:.35rem .65rem; border:1px solid #8291a255; text-align:left}
#workspace > .column {min-width:0}
#bi-table [data-editable=false] {cursor:pointer}
.dark .js-plotly-plot .main-svg text {fill:#dce4ec !important}
@media (max-width: 900px) {
    #workspace {min-width:0}
    #bi-chart, #bi-table {max-width: 100%; min-width: 0}
}
@media (max-width: 600px) {
    .gradio-container {padding:8px !important}
    .gradio-container .main {padding:0 !important}
    #chat-nav h1 {margin-left:2px}
}
"""


def grid(rows):
    if not rows:
        return {'headers': [], 'data': []}
    keys = list(rows[0])
    if 'event_start' in keys and all(r['event_start']==r['start'] and r['event_end']==r['end'] for r in rows):
        keys=[k for k in keys if k not in ('event_start','event_end')]
    if 'shift_start' in keys and 'deviation_pct' in keys:
        first=['shift','shift_start','area','machine','good','plan','deviation_pct','reject','defect_pct','stop_min']
        keys=[k for k in first if k in keys]+[k for k in keys if k not in first]
    return {'headers': [NAMES.get(k,k) for k in keys],
            'data': [[round(r[k], 2) if isinstance(r[k], float) else r[k] for k in keys] for r in rows]}


def chart(result):
    rows = result['rows']
    if not rows:
        return None
    view = result['plan']['view']
    if view=='hourly':
        return hourly_chart(result)
    if view in ('compare','incident'):
        from comparison_charts import report_chart
        return report_chart(result)
    if result.get('chart') or view in ('machines','daily','machine_load','daily_load','daily_stops'):
        return requested_chart(result)
    fig = go.Figure()
    unit = 'Изделия, шт.'
    if view == 'summary':
        rows = sorted(rows, key=lambda r:(r['shift_start'],r['area']))
        labels = [f"{r['shift_start'][8:10]}.{r['shift_start'][5:7]} · см. {r['shift']} · {r['area']}" for r in rows]
        fields = ['good','plan']
        if result['plan'].get('previous_week'):
            fields.append('previous_good')
        metric=result['plan'].get('shift_metric')
        if metric in ('reject','defect_pct','load_pct','stop_min'):
            fields,unit=[metric],NAMES[metric]
    elif view == 'totals':
        fig.add_bar(x=['Годные','Брак'], y=[rows[0]['good'],rows[0]['reject']], marker_color=[COLORS[0],COLORS[2]])
        fields = []
    elif view == 'stops':
        labels = [r['machine']+' · '+r['start'][5:] for r in rows]
        fields, unit = ['minutes'], 'Время, мин'
    elif view == 'ranking':
        labels = [r['machine'] for r in rows]
        fields, unit = ['defect_pct'], 'Доля брака, %'
    elif view == 'loss':
        labels=[f"{r['shift_start'][8:10]}.{r['shift_start'][5:7]} · см. {r['shift']} · {r['area']}" for r in rows]
        fields,unit=['net_loss'],'План − факт, шт.'
    elif view == 'defects':
        labels=[r['defect_reason'] for r in rows]
        fields,unit=['pieces'],'Брак, шт.'
    else:
        labels = [result['plan'].get('machine') or result['plan'].get('area') or 'Цех']
        fields, unit = ['load_pct'], 'Загрузка, %'
    for i, field in enumerate(fields):
        fig.add_bar(x=labels, y=[r[field] for r in rows], name=NAMES[field], marker_color=COLORS[i])
    fig.update_layout(height=300, barmode='group', showlegend=view in ('summary','hourly'),
                      legend={'orientation':'h','y':1.03,'yanchor':'bottom'}, template='plotly_white',
                      margin={'l':55,'r':55 if view=='hourly' else 14,'b':55,'t':38}, hovermode='x unified',
                      font={'family':'Segoe UI, Arial, sans-serif','color':'#465b6c'},
                      paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)',legend_bgcolor='rgba(0,0,0,0)')
    fig.update_yaxes(title=unit, rangemode='tozero', gridcolor='#e1e9e5')
    if view == 'load':
        fig.update_yaxes(range=[0,100])
    return fig


def requested_chart(result):
    rows=result['rows']
    if not rows: return None
    view=result['plan']['view']
    spec=result.get('chart') or {}
    kind,metric=spec.get('kind','auto'),spec.get('metric')
    ordered=sorted(rows,key=lambda x:(x.get('shift_start',''),x.get('area',''))) if view=='summary' else rows
    default={'summary':['good','plan'],'hourly':['good','reject'],'daily':['good','reject'],'machines':['net_loss'],
             'loss':['net_loss'],'ranking':['defect_pct'],'stops':['minutes'],'defects':['pieces'],'load':['load_pct'],'machine_load':['load_pct'],
             'daily_load':['load_pct'],'daily_stops':['stop_min']}
    fields=default.get(view,[])
    if metric=='plan_good' and 'plan' in rows[0]: fields=['good','plan']
    elif metric in rows[0] and metric in NAMES: fields=[metric]
    if view=='summary' and result['plan'].get('previous_week') and 'good' in fields:fields=[*fields,'previous_good']
    if kind=='auto': kind='line' if view in ('daily','hourly','daily_load','daily_stops') else 'bar'
    if view=='totals':
        fields=['good','reject'] if metric not in ('good','reject','defect_pct') or kind=='pie' else [metric]
        labels=[NAMES[f] for f in fields]
        series=[('Итого',[rows[0][f] for f in fields])]
    else:
        def category(r):
            if view in ('summary','loss'): return f"{r['shift_start']} · {r['area']}"
            if view=='stops': return f"{r['start']} · {r['machine']}"
            return next((r[k] for k in ('day','hour','defect_reason','machine') if k in r),'Цех')
        labels=[category(r) for r in ordered]
        series=[(NAMES[f],[r[f] for r in ordered]) for f in fields]
    unit='%' if fields and fields[0] in ('defect_pct','load_pct','share_pct') else 'Станко-минуты' if fields==['stop_min'] else 'Минуты' if fields==['minutes'] else 'Изделия, шт.'
    fig=go.Figure()
    if kind=='pie':
        if len(series)!=1 or view not in ('defects','totals','machines') or fields[0] in ('net_loss','defect_pct','load_pct') or not sum(series[0][1]):
            raise ValueError('Для круговой диаграммы нужны части одного целого. Попробуйте «Покажи причины брака круговой диаграммой» или выберите столбцы.')
        fig.add_pie(labels=labels,values=series[0][1],hole=.35,sort=False,textinfo='label+percent')
    else:
        for i,(name,values) in enumerate(series):
            if kind=='line': fig.add_scatter(x=labels,y=values,mode='lines+markers',name=name,line={'color':COLORS[i]})
            else: fig.add_bar(x=labels,y=values,name=name,marker_color=COLORS[i])
        fig.update_yaxes(title=unit,rangemode='tozero',gridcolor='#d9dfe5')
    fig.update_layout(title={'text':TITLES[view],'font':{'size':16}},height=320,barmode='group',
        template='plotly_white',margin={'l':52,'r':14,'b':55,'t':65},showlegend=len(series)>1,
        legend={'orientation':'h','y':1.02,'yanchor':'bottom'},hovermode='closest',
        paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)')
    return fig




def audit_text(result):
    parts = [json.dumps(result['plan'], ensure_ascii=False, indent=2)]
    if result.get('sql'):
        parts += [json.dumps(result['bindings'], ensure_ascii=False, indent=2), result['sql']]
    if result.get('log_sql'):
        parts += [json.dumps(result['log_bindings'],ensure_ascii=False,indent=2),result['log_sql']]
    baseline=result.get('baseline',{})
    if baseline.get('sql'):
        parts += ['Сопоставимый период',json.dumps(baseline['bindings'],ensure_ascii=False,indent=2),baseline['sql']]
    return '\n\n'.join(parts)


def make_ui(model, ollama_port):
    from shift_screen import build
    return build(model, ollama_port, chart, grid, audit_text, TITLES, TITLE,NAMES)


def main():
    parser = argparse.ArgumentParser(description=TITLE)
    parser.add_argument('--port',type=int,default=7860)
    parser.add_argument('--model',default='qwen2.5:3b')
    parser.add_argument('--ollama-port',type=int,default=11434)
    parser.add_argument('--open',action='store_true',help='Открыть интерфейс в браузере')
    args = parser.parse_args()
    if args.open:
        address = f'http://127.0.0.1:{args.port}'
        try:
            with urlopen(address+'/config',timeout=1) as r:
                if json.load(r).get('title') == TITLE:
                    webbrowser.open(address)
                    return
        except (URLError,ValueError,TimeoutError):
            pass
    ui = make_ui(args.model,args.ollama_port)
    theme = gr.themes.Base(primary_hue='slate',neutral_hue='slate',radius_size='lg',
                           font=['Segoe UI','Arial','sans-serif'],font_mono=['Consolas','monospace'])
    ui.launch(server_name='127.0.0.1', server_port=args.port, share=False, inbrowser=args.open,
              theme=theme, css=CSS, footer_links=[], enable_monitoring=False, ssr_mode=False)


if __name__ == '__main__':
    main()
