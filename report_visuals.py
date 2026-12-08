"""Charts for the hourly plan and week-on-week comparisons."""
import plotly.graph_objects as go


def hourly_chart(result):
    rows=result['rows']
    p=result['plan']
    hours=[r['hour'] for r in rows]
    spec=result.get('chart') or {}
    if spec.get('kind')=='pie':
        raise ValueError('Для динамики по часам доступны линии и столбцы.')
    fig=go.Figure()
    metric=spec.get('metric')
    focused=metric in ('defect_pct','reject') or (metric=='good' and spec.get('single'))
    labels={'defect_pct':'Доля брака, %','reject':'Брак, шт.','good':'Годные, шт.'}
    targets=[r['hour_plan'] for r in rows]
    if not focused and any(v is not None for v in targets):
        for factor,upper in ((.95,False),(1.05,True)):
            fig.add_scatter(x=hours,y=[v*factor if v is not None else None for v in targets],
                mode='lines',line={'width':0},fill='tonexty' if upper else None,
                fillcolor='rgba(75,145,111,.24)',name='Плановая зона ±5%',showlegend=upper,
                hoverinfo='skip',legendgroup='plan')
        fig.add_scatter(x=hours,y=targets,mode='lines',line={'color':'#53846b','dash':'dash'},
                        name='План, шт./ч')
    field=metric if focused else 'good'
    color='#34639a' if field=='good' else '#a45a30'
    args=dict(x=hours,y=[r[field] for r in rows],name=labels[field])
    if spec.get('kind')=='bar':fig.add_bar(**args,marker_color=color)
    else:fig.add_scatter(**args,mode='lines+markers',line={'color':color,'width':2})
    show_defects=not focused and metric not in ('good','plan_good')
    if show_defects:
        fig.add_scatter(x=hours,y=[r['defect_pct'] for r in rows],name='Доля брака, %',
                        mode='lines+markers',line={'color':'#a45a30','dash':'dot'},yaxis='y2')
        fig.update_layout(yaxis2={'title':'Брак, %','overlaying':'y','side':'right','showgrid':False,'rangemode':'tozero'})
    events=[] if focused else result.get('events',[])
    for event in events:
        fig.add_vrect(x0=event['start'],x1=event['end'],fillcolor='#af673e',opacity=.11,line_width=0,layer='below')
    if events:
        fig.add_scatter(x=[e['start'] for e in events],y=[0]*len(events),name='Начало простоя',
            mode='markers',marker={'symbol':'triangle-up','size':10,'color':'#984522'},
            text=[f"{e['machine']} · {e['start'][11:]}–{e['end'][11:]} · {e['reason']}" for e in events],
            hovertemplate='%{text}<extra></extra>')
    title={'defect_pct':'Доля брака по часам','reject':'Брак по часам'}.get(field,'Выпуск по часам')
    if p.get('date') and p.get('shift'):
        title+=f" · {p.get('machine') or p.get('area','цех')} · смена {p['shift']} · {p['date'][8:10]}.{p['date'][5:7]}"
    fig.update_layout(title={'text':title,'font':{'size':15}},height=340,
        xaxis={'type':'date','tickformat':'%H:%M<br>%d.%m'},yaxis={'title':labels[field] if focused else 'Изделия, шт.','rangemode':'tozero'},
        legend={'orientation':'h','y':-.23},hovermode='closest',template='plotly_white',
        margin={'l':52,'r':54,'t':46,'b':70},paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)')
    return fig


def baseline_chart(baseline, names):
    rows=baseline['comparison_rows']
    fig=go.Figure()
    for key,label,color in [('current_value','Выбранный период','#34639a'),('prior_value','Неделей раньше','#99a7b5')]:
        fig.add_bar(x=[r['indicator'] for r in rows],y=[r[key] for r in rows],name=label,marker_color=color)
    fig.update_layout(title='Сравнение с прошлой неделей',height=330,barmode='group',template='plotly_white',
        yaxis_title=names.get(baseline.get('metric'),'Длительность, мин'),legend={'orientation':'h'},
        margin={'l':55,'r':14,'b':55,'t':45},paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)')
    return fig
