"use strict";
const $ = id => document.getElementById(id);
const fmt = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 2});
const names = {shift:"Смена", shift_start:"Начало смены", area:"Участок", plan:"План, шт.", good:"Годные, шт.",
  reject:"Брак, шт.", deviation_pct:"Отклонение, %", defect_pct:"Доля брака, %", stop_min:"Простой, мин",
  previous_good:"Годные неделю назад, шт.", change_good:"Изменение, шт.", change_defect_pp:"Изменение брака, п. п.",
  machine:"Станок", start:"Начало", end:"Окончание", reason:"Причина по журналу", minutes:"Длительность, мин",
  hour:"Начало часа", load_pct:"Загрузка, %"};
let config, context = {}, sequence = 0, mode = "example", lastExample = "lag";
function element(tag, value) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  return node;
}
function display(value) {
  return value == null ? "Нет данных" : typeof value === "number" ? fmt.format(value) : value;
}
Object.assign(names,{day:"Дата начала смены",net_loss:"План − факт, шт.",contribution_pct:"Вклад в недовыпуск, %",defect_reason:"Причина брака",pieces:"Изделия, шт.",share_pct:"Доля среди брака, %"});
Object.assign(names,{hour_plan:"План, шт./ч",delta_hour:"К предыдущему часу, шт.",cumulative_good:"С начала смены, шт.",
  interval_start:"С",interval_end:"До",indicator:"Объект / период",prior_value:"Неделей раньше",current_value:"Выбранный период",
  batches:"Завершено партий",batch_id:"№ партии",completed_at:"Время завершения",order_id:"Заказ",
  event_start:"Начало по журналу",event_end:"Конец по журналу"});
function showTable(id, rows) {
  const table = $(id);
  table.replaceChildren();
  if (!rows.length) return;
  const keys = Object.keys(rows[0]);
  const head = table.createTHead().insertRow();
  for (const key of keys) {
    const th = element("th", names[key] || key);
    th.scope = "col";
    head.append(th);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const key of keys) tr.insertCell().textContent = display(row[key]);
  }
}
function hourlyPlot(data,host) {
  const rows=data.rows, hour=3600000;
  const metric=data.chart?.metric;
  const focused=metric==="defect_pct" || metric==="reject" || (metric==="good" && data.chart?.single);
  const field=focused ? metric : "good";
  const stamp=t=>Date.parse(t.replace(" ","T")+":00Z");
  const begin=stamp(rows[0].hour), end=stamp(rows.at(-1).hour)+hour;
  const high=Math.max(1,...rows.map(r=>focused ? r[field]||0 : Math.max(r.good,1.05*(r.hour_plan||0))));
  const x=t=>50+625*(t-begin)/(end-begin), y=v=>183-145*v/high;
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 705 225"); svg.setAttribute("role","img");
  svg.setAttribute("aria-label",focused ? names[field]+" по часам" : "Почасовой выпуск, учебная зона плана и остановки");
  function draw(tag,attrs,label) {
    const node=document.createElementNS(svg.namespaceURI,tag);
    for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v);
    if (label) {const title=document.createElementNS(svg.namespaceURI,"title");title.textContent=label;node.append(title);}
    svg.append(node);return node;
  }
  for (const f of [0,.5,1]) {
    const v=f*high;
    draw("line",{x1:50,x2:675,y1:y(v),y2:y(v),stroke:"#dce3e6"});
    draw("text",{x:45,y:y(v)+4,"text-anchor":"end","font-size":11}).textContent=display(v);
  }
  rows.forEach((r,i)=>{
    const left=x(stamp(r.hour)), right=x(stamp(r.hour)+hour);
    if(!focused && r.hour_plan!=null)draw("rect",{x:left,y:y(r.hour_plan*1.05),width:right-left,height:y(r.hour_plan*.95)-y(r.hour_plan*1.05),fill:"#8ebfa5",opacity:.55});
    if (i%Math.max(1,Math.ceil(rows.length/5))===0) {
      draw("text",{x:left,y:207,"font-size":11}).textContent=r.hour.slice(5,16);
    }
  });
  for (const e of focused ? [] : data.events||[]) draw("rect",{x:x(stamp(e.start)),y:33,width:x(stamp(e.end))-x(stamp(e.start)),height:150,fill:"#be7854",opacity:.28},
    e.machine+" · "+e.start+" – "+e.end+" · "+e.reason);
  rows.forEach((r,i)=>{
    const t=stamp(r.hour);
    if(r[field]==null)return;
    const tip=r.hour+" · "+names[field]+" · "+display(r[field]);
    if(data.chart?.kind==="bar"){
      draw("rect",{x:x(t),y:y(r[field]),width:.8*(x(t+hour)-x(t)),height:y(0)-y(r[field]),fill:"#34639a"},tip);
      return;
    }
    if(i && rows[i-1][field]!=null && t-stamp(rows[i-1].hour)===hour)draw("line",{x1:x(t-hour),y1:y(rows[i-1][field]),x2:x(t),y2:y(r[field]),stroke:"#34639a","stroke-width":2});
    draw("circle",{cx:x(t),cy:y(r[field]),r:3,fill:"#34639a"},tip);
  });
  host.replaceChildren(svg);
}
function showChart(data) {
  Object.assign(names,{series:"Объект / период",days:"Дней",shifts:"Смен",avg_good:"Среднесуточный выпуск, шт.",overlap_min:"Минут в интервале",clip_start:"С",clip_end:"До"});
  const view = data.plan.view, rows = [...data.rows];
  const configs = {
    compare:["Сравнение показателей",[data.plan.measure]],incident:["Выпуск в выбранном часу",["good","reject"]],
    summary: ["Выпуск по сменам и участкам", ["good", data.plan.previous_week ? "previous_good" : "plan"]],
    hourly: ["Выпуск по часам", ["good","reject"]], stops: ["Длительность остановок", ["minutes"]],
    ranking: ["Доля брака по станкам", ["defect_pct"]], load: ["Загрузка оборудования", ["load_pct"]],
    totals: ["Выпуск за период", ["good","reject"]], daily:["Выпуск по дате начала смены",["good","reject"]],
    machines:["Недовыпуск по станкам",["net_loss"]],machine_load:["Загрузка по станкам",["load_pct"]],
    daily_load:["Загрузка по дням",["load_pct"]],daily_stops:["Простои по дням",["stop_min"]],
    loss:["Недовыпуск и перевыпуск, шт.",["net_loss"]], defects:["Причины брака",["pieces"]]
  };
  $("chartbox").hidden = !rows.length || data.chart_hidden;
  $("hourbox").hidden = $("chartbox").hidden || !data.hourly_preview;
  if ($("chartbox").hidden) return;
  if (data.hourly_preview) {
    const h=data.hourly_preview.plan;
    $("hourtitle").textContent="Выпуск по часам · "+(h.machine||h.area)+" · смена "+h.shift+" · "+h.date;
    hourlyPlot(data.hourly_preview,$("hourgraph"));
  }
  if (view==="hourly") {
    $("chartname").textContent="Выпуск по часам";
    $("legend").textContent="Годные, шт. · зелёная зона — учебный план ±5% · оранжевые отметки — простои";
    if (["defect_pct","reject"].includes(data.chart?.metric) || data.chart?.single) {
      $("chartname").textContent=names[data.chart.metric]+" по часам";
      $("legend").textContent=names[data.chart.metric];
    }
    hourlyPlot(data,$("chart"));return;
  }
  const [title, keys] = configs[view];
  if (view === "summary") rows.sort((a,b) => a.shift_start.localeCompare(b.shift_start) || a.area.localeCompare(b.area));
  const peak = keys.includes("load_pct") ? 100 : Math.max(1, ...rows.flatMap(r => keys.map(k => Math.abs(r[k] || 0))));
  $("chartname").textContent = title;
  $("legend").textContent = keys.map((k,i) => (keys.length===2 ? (i===0 ? "Верхняя полоса · " : "Нижняя полоса · ") : "") + names[k]).join("    /    ");
  const chart = $("chart");
  chart.replaceChildren();
  for (const row of rows) {
    const label = ["summary","loss"].includes(view) ? row.shift_start.slice(5,10) + " · См. " + row.shift + " · " + row.area :
      view === "hourly" ? row.hour.slice(5) : view === "stops" ? row.machine + " · " + row.start.slice(5) :
      (row.series ? [row.series,row.day].filter(Boolean).join(" · ") : null) || row.day || row.hour || row.defect_reason || row.machine || data.plan.machine || "Весь срез";
    const line = element("div"); line.className = "barrow";
    const bars = element("div"); bars.className = "bars";
    for (const [i,key] of keys.entries()) {
      const series = element("div"); series.className = "series" + (i ? " secondary" : "");
      const track = element("div"); track.className = "track";
      const bar = element("div"); bar.className = "bar";
      bar.style.width = (100 * Math.abs(row[key] || 0) / peak) + "%";
      const value = element("span", display(row[key])); value.className = "value";
      series.title = names[key] + " · " + display(row[key]); track.append(bar); series.append(track,value); bars.append(series);
    }
    line.append(element("span",label), bars); chart.append(line);
  }
}
function tags(plan) {
  return [plan.date_from ? plan.date_from+" — "+plan.date_to : plan.period && "Последние смены · " + plan.period,
    plan.second_from && plan.second_from+" — "+plan.second_to, plan.subjects?.join(", "),plan.at_hour,plan.area && "Участок " + plan.area, plan.machine,
    plan.shift && "Смена " + plan.shift, plan.date, plan.kind && (plan.kind === "night" ? "Ночные" : "Дневные"),
    plan.lag_op && "Отклонение " + plan.lag_op + " " + plan.lag_pct + " %",
    plan.minutes_op && "Простой " + plan.minutes_op + " " + plan.minutes + " мин",
    plan.week && (plan.week==="previous"?"Прошлая календарная неделя":"Текущая календарная неделя"),
    (plan.previous_week||plan.week_baseline) && "Сравнение с прошлой неделей",plan.until,plan.shifts?.join(" и "),
    plan.defect_reason,plan.order_status, plan.top && "Топ-" + plan.top].filter(Boolean);
}
function render(data) {
  $("output").hidden = false;
  $("question").textContent = data.request;
  $("origin").textContent = mode === "llm" ? "Запрос разобрала модель " + config.model : "Готовый пример · расчёт по SQLite";
  $("note").textContent = data.note+(data.recommendation?" Рекомендация. "+data.recommendation:"");
  $("filters").replaceChildren(...tags(data.plan).map(t => element("span", t)));
  if(data.selected_shifts?.length){
    const shifts=data.selected_shifts, calendar=element("details");
    calendar.append(element("summary","Смены по учебной базе · "+shifts.length+" · с "+shifts[0].start+" по "+shifts.at(-1).end));
    const list=element("ul");
    for (const s of shifts) list.append(element("li","Смена "+s.shift+" · "+s.kind+" · "+s.start+" — "+s.end));
    calendar.append(list);
    $("filters").append(calendar);
  }
  $("followups").replaceChildren();
  for (const text of data.suggestions||[]) {
    const pick=element("button",text);
    pick.onclick=()=>{
      if(mode!=="llm")switchMode("llm");
      ask({mode:"llm",question:text,context:data.context});
    };
    $("followups").append(pick);
  }
  for (const start of data.choices || []) {
    const pick=element("button",start);
    pick.onclick=()=>ask({mode:"llm",question:start.slice(0,10),context:data.context});
    $("filters").append(pick);
  }
  showChart(data);
  $("tablebox").hidden = !data.rows.length;
  showTable("table", data.rows);
  const pairs=data.baseline?.comparison_rows||[];
  $("weekbox").hidden=!pairs.length;
  showTable("weektable",pairs);
  $("eventbox").hidden = !data.events?.length;
  showTable("events",data.events || []);
  $("batchbox").hidden=!data.batch_rows;
  $("batchcount").textContent=data.batch_rows?"Всего партий: "+data.rows[0].batches+". Показано: "+data.batch_rows.length+".":"";
  showTable("batchtable",data.batch_rows || []);
  $("audit").hidden = !data.sql;
  $("plan").textContent = JSON.stringify(data.plan,null,2);
  $("params").textContent = JSON.stringify(data.bindings,null,2);
  $("sql").textContent = data.sql || "";
}
function status(text, error=false) {
  $("state").textContent = text; $("state").className = error ? "error" : "";
}
function busy(value) {
  $("result").setAttribute("aria-busy", String(value));
  $("send").disabled = value;
}
async function ask(args) {
  const id = ++sequence;
  busy(true); $("output").hidden = true;
  status(mode === "llm" ? "Модель разбирает запрос. Первый ответ может занять несколько минут…" : "Выполняется расчёт…");
  try {
    const response = await fetch("/api/ask", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(args)});
    const data = await response.json();
    if (id !== sequence) return;
    if (!response.ok) throw new Error(data.error || "Сервер не смог обработать запрос.");
    if (mode === "llm") {
      context = data.context; $("messages").append(element("li", data.request + " — " + data.note));
      $("prompt").value = "";
    }
    status(""); render(data);
  } catch (error) {
    if (id === sequence) status(error.message, true);
  } finally {
    if (id === sequence) busy(false);
  }
}
function example(id) {
  lastExample = id;
  for (const b of $("presets").children) b.setAttribute("aria-current",String(b.dataset.id === id));
  return ask({mode:"example", id});
}
function switchMode(next) {
  sequence++; mode=next; busy(false);
  $("examples").setAttribute("aria-pressed",String(next==="example")); $("live").setAttribute("aria-pressed",String(next==="llm"));
  $("demo").hidden=next!=="example"; $("chat").hidden=next!=="llm"; $("output").hidden=true;
  if (next==="example") example(lastExample);
  else {status("Введите вопрос. Следующей репликой можно уточнить период, участок или порог."); $("prompt").focus();}
}
async function start() {
  config = await (await fetch("/api/config")).json();
  $("model").textContent = "Локальная модель " + config.model + " · Данные рассчитывает SQLite.";
  for (const [id,label] of Object.entries(config.examples)) {
    const b = element("button",label); b.dataset.id = id; b.onclick = () => example(id); $("presets").append(b);
  }
  $("examples").onclick=()=>switchMode("example"); $("live").onclick=()=>switchMode("llm");
  $("form").onsubmit=e=>{e.preventDefault(); if ($("prompt").value.trim()) ask({mode:"llm",question:$("prompt").value.trim(),context});};
  $("reset").onclick=()=>{context={}; $("messages").replaceChildren(); $("prompt").value=""; switchMode("llm");};
  await example(lastExample);
}
start().catch(e=>status("Не удалось открыть приложение. " + e.message,true));
