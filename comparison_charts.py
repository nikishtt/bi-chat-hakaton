from datetime import datetime, timedelta
import plotly.graph_objects as go
from comparison_scope import METRICS


def report_chart(result):
    p=result['plan']
    rows=result['rows']
    fig=go.Figure()
    if p['view']=='incident':
        start=datetime.fromisoformat(p['at_hour'])
        end=datetime.fromisoformat(p['until']) if 'until' in p else start+timedelta(hours=1)
        fig.add_scatter(x=[start,end],y=['Интервал']*2,mode='lines',line={'width':4,'color':'#94a3b8'},showlegend=False)
        for event in result['events']:
            fig.add_scatter(x=[event['clip_start'],event['clip_end']],y=[event['machine']]*2,
                mode='lines+markers',line={'width':12,'color':'#a35b36'},name=event['reason'],
                text=[event['reason']]*2,hovertemplate='%{x|%H:%M} · %{text}<extra></extra>',showlegend=False)
        fig.update_xaxes(type='date',range=[start,end],tickformat='%H:%M')
        title='Остановки в выбранном интервале'
    else:
        metric=p['measure']
        kind=(result.get('chart') or {}).get('kind','auto')
        if kind=='pie':raise ValueError('Для сравнения показателей по объектам доступны линии и столбцы.')
        title=METRICS[metric]
        if p.get('by_day'):
            for label in dict.fromkeys(r['series'] for r in rows):
                group=[r for r in rows if r['series']==label]
                args={'x':[r['day'] for r in group],'y':[r[metric] for r in group],'name':label}
                if kind=='bar':fig.add_bar(**args)
                else:fig.add_scatter(**args,mode='lines+markers')
            fig.update_xaxes(title='Дата начала смены',type='date',tickformat='%d.%m')
        else:
            fig.add_bar(x=[r['series'] for r in rows],y=[r[metric] for r in rows],showlegend=False)
        fig.update_yaxes(title=title,rangemode='tozero')
    fig.update_layout(title=title,height=320,template='plotly_white',barmode='group',
                      legend={'orientation':'h'},margin={'l':52,'r':14,'b':48,'t':52},
                      paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)')
    return fig
