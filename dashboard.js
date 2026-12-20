"use strict";
const el = id => document.getElementById(id);
const count = n => Number(n || 0).toLocaleString("en-US");
const percentage = (n, d) => d ? (100 * n / d).toFixed(1) + "%" : "—";
const create = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
};
const clear = id => el(id).replaceChildren();
let data, page = 0, filtered = [], sourceMode = "";
const pageSize = 10;
const service = () => el("service").value;
function selected(rows) { return rows.filter(row => service() === "all" || row.service === service()); }
function sum(rows, field) { return rows.reduce((acc, row) => acc + Number(row[field] || 0), 0); }
function empty(parent, message) { parent.append(create("div", message, "empty")); }

async function load() {
  el("refresh").disabled = true;
  el("notice").textContent = "Loading telemetry…";
  try {
    let response;
    if (!location.hostname.endsWith("github.io")) {
      try {
        response = await fetch("./api/snapshot", {cache:"no-store"});
        if (response.ok && (response.headers.get("content-type") || "").includes("application/json")) {
          data = await response.json(); sourceMode = "Local API · SQLite";
        } else response = null;
      } catch (_) { response = null; }
    }
    if (!response) {
      response = await fetch("./snapshot.json", {cache:"no-store"});
      if (!response.ok) throw new Error("Snapshot could not be loaded");
      data = await response.json(); sourceMode = "Synthetic data · static demo";
    }
    if (data.schema_version !== 1) throw new Error("Unsupported snapshot schema");
    const oldService = service();
    el("service").replaceChildren(new Option("All services", "all"));
    data.services.forEach(row => el("service").append(new Option(row.service[0].toUpperCase()+row.service.slice(1),row.service)));
    if ([...el("service").options].some(option => option.value === oldService)) el("service").value = oldService;
    el("mode").textContent = sourceMode;
    const date = data.generated_at ? new Date(data.generated_at).toISOString().slice(0,19).replace("T"," ")+" UTC" : "No runs yet";
    el("notice").textContent = "Last ingestion: " + date + " · Anomalies are model flags, not confirmed incidents.";
    render();
  } catch (error) {
    data = null;
    el("mode").textContent = "Data unavailable";
    el("notice").textContent = "Unable to load the dashboard. Start the local API or serve snapshot.json via HTTP, then retry.";
    el("export").disabled = true;
    console.error(error.message);
  } finally { el("refresh").disabled = false; }
}

function render() {
  if (!data) return;
  const rows = selected(data.services);
  const total = sum(rows,"events"), anomalies = sum(rows,"anomalies");
  el("events").textContent = count(total);
  el("flagged").textContent = count(anomalies);
  el("flagged-rate").textContent = percentage(anomalies,total) + " of validated events";
  el("latency").textContent = total ? (rows.reduce((acc,r)=>acc+r.avg_latency*r.events,0)/total).toFixed(1)+" ms" : "—";
  el("error-rate").textContent = percentage(sum(rows,"errors"),total);
  renderChart(); renderServices(); renderQuality(); renderEvaluation();
  page = 0; filterAnomalies();
}
function renderChart() {
  const byDay = new Map();
  selected(data.daily).forEach(row => {
    const day = byDay.get(row.day) || {events:0,anomalies:0};
    day.events += row.events; day.anomalies += row.anomalies; byDay.set(row.day,day);
  });
  clear("daily-chart");
  const pairs = [...byDay.entries()].sort(([a],[b])=>a.localeCompare(b));
  if (!pairs.length) { empty(el("daily-chart"),"No data for this selection."); el("date-range").textContent="—"; return; }
  const max = Math.max(1,...pairs.map(([,d])=>d.events));
  for (const [date,item] of pairs) {
    const bar = create("div",undefined,"day");
    bar.title = date + ": " + item.events + " events, " + item.anomalies + " flagged";
    bar.setAttribute("aria-label",bar.title); bar.setAttribute("role","img");
    const col = create("div",undefined,"column-bar");
    col.style.height = Math.max(2,item.events/max*160)+"px";
    const flagged = create("div",undefined,"column-anomaly"), normal = create("div",undefined,"column-normal");
    flagged.style.flex = String(item.anomalies);
    normal.style.flex = String(item.events-item.anomalies);
    col.append(flagged,normal);
    bar.append(create("span",count(item.events),"day-total"),col,create("span",date.slice(8),"day-label"));
    el("daily-chart").append(bar);
  }
  el("date-range").textContent = pairs[0][0]+" to "+pairs.at(-1)[0]+" · UTC · Daily observed event counts";
}
function renderServices() {
  clear("service-breakdown");
  for (const row of data.services) {
    const wrapper = create("div"), header = create("div",undefined,"service-line");
    header.append(create("strong",row.service),create("span",percentage(row.anomalies,row.events)));
    const track = create("div",undefined,"service-track"), fill=create("div");
    fill.style.width=(row.events?row.anomalies/row.events*100:0)+"%";
    track.append(fill);
    wrapper.append(header,track,create("div",count(row.events)+" events · "+row.avg_latency.toFixed(1)+" ms avg · "+count(row.anomalies)+" flagged","service-meta"));
    el("service-breakdown").append(wrapper);
  }
  if (!data.services.length) empty(el("service-breakdown"),"No services in this dataset.");
}
function filterAnomalies() {
  if (!data) return;
  const q=el("query").value.trim().toLowerCase(), signal=el("signal").value, sort=el("sort").value;
  filtered=selected(data.anomalies).filter(row=>(signal==="all"||row.signal.includes(signal)) &&
    (!q||[row.event_id,row.service,row.signal].some(s=>String(s).toLowerCase().includes(q))));
  filtered.sort((a,b)=>sort==="recent"?b.timestamp.localeCompare(a.timestamp):sort==="latency"?b.latency_ms-a.latency_ms:b.anomaly_score-a.anomaly_score);
  renderTable();
}
function renderTable() {
  const tbody=el("anomaly-rows"); tbody.replaceChildren();
  const total = filtered.length, maxPage = Math.max(0,Math.ceil(total/pageSize)-1);
  page = Math.min(Math.max(0,page),maxPage);
  el("anomaly-count").textContent = count(total)+" shown in selection";
  el("export").disabled = total===0;
  el("previous").disabled=page===0; el("next").disabled=page===maxPage;
  el("page-info").textContent=total?(page*pageSize+1)+"–"+Math.min((page+1)*pageSize,total)+" of "+count(total)+" flagged events":"0 matching events";
  if (data.anomalies.length===data.anomaly_limit) el("page-info").textContent+=" · Snapshot capped at "+count(data.anomaly_limit);
  if (!total) { const tr=create("tr"), td=create("td","No events match the current filters.","empty"); td.colSpan=7; tr.append(td); tbody.append(tr); return; }
  for(const row of filtered.slice(page*pageSize,(page+1)*pageSize)) {
    const tr=create("tr"), event=create("td"), svc=create("td");
    event.append(create("span",row.event_id,"event-id"),create("span",row.timestamp.slice(0,19).replace("T"," "),"event-time"));
    svc.append(create("span",row.service,"service-pill"));
    tr.append(event,svc,create("td",row.latency_ms.toFixed(1)+" ms"),create("td",count(row.payload_bytes)+" B"),
      create("td",String(row.status_code),row.status_code>=500?"http-error":undefined),
      create("td",row.anomaly_score.toFixed(4),"score"),create("td",row.signal,"signal"));
    tbody.append(tr);
  }
}
function renderQuality() {
  const q=data.quality;
  for(const id of ["quality-grid","quality-track","rejection-reasons","runs"]) clear(id);
  for(const [label,key] of [["Received","received"],["Accepted","accepted"],["Duplicates","duplicate"],["Rejected","rejected"]]) {
    const box=create("div");box.append(create("small",label),create("strong",count(q[key])));el("quality-grid").append(box);
  }
  for(const key of ["accepted","duplicate","rejected"]) {
    const segment=create("div",undefined,"segment-"+key);segment.style.width=(q.received?q[key]/q.received*100:0)+"%";
    segment.title=count(q[key])+" "+key;el("quality-track").append(segment);
  }
  const list=create("div",undefined,"reason-list");
  data.rejection_reasons.forEach(row=>{const chip=create("span",row.reason.replaceAll("_"," "),"reason");chip.append(create("b",count(row.count)));list.append(chip)});
  if(data.rejection_reasons.length)el("rejection-reasons").append(list);else empty(el("rejection-reasons"),"No rejected records.");
  for(const run of data.runs.slice(0,5)) {
    const line=create("div",undefined,"run-row"), name=create("div");
    name.append(create("strong","Batch #"+run.id+" · "+run.source),create("span",count(run.received)+" received"));
    line.append(name,create("span",count(run.accepted)+" accepted · "+count(run.duplicate)+" duplicate · "+count(run.rejected)+" rejected"));
    el("runs").append(line);
  }
  if(!data.runs.length) empty(el("runs"),"No pipeline runs.");
}
function renderEvaluation() {
  clear("evaluation");const e=data.evaluation;
  if(!e){empty(el("evaluation"),"No labeled synthetic evaluation stored.");return}
  const top=create("div",undefined,"eval-grid"), matrix=create("div",undefined,"matrix");
  for(const [name,key] of [["Precision","precision"],["Recall","recall"],["F1 score","f1"]]) {
    const item=create("div");item.append(create("small",name),create("strong",(e[key]*100).toFixed(1)+"%"));top.append(item);
  }
  for(const [name,key,style] of [["True positives","true_positive","correct"],["False positives","false_positive","incorrect"],["False negatives","false_negative","incorrect"],["True negatives","true_negative","correct"]]) {
    const item=create("div",undefined,style);item.append(create("small",name),create("strong",count(e[key])));matrix.append(item);
  }
  el("evaluation").append(top,create("p",count(e.count)+" labeled examples · confusion matrix"),matrix);
}
function csvCell(value) {
  let s=String(value);
  // Prevent spreadsheet formulas from executing if a source event ID is untrusted.
  if (typeof value==="string"&&/^[=+\-@\t\r]/.test(s)) s="'"+s;
  return '"'+s.replaceAll('"','""')+'"';
}
el("export").addEventListener("click",()=>{
  const fields=["event_id","timestamp","service","latency_ms","payload_bytes","status_code","anomaly_score","signal"];
  const csv=[fields.join(","),...filtered.map(row=>fields.map(key=>csvCell(row[key])).join(","))].join("\r\n");
  const url=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8;"})), link=create("a");
  link.href=url;link.download="pipelinepulse-anomalies.csv";document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
});
el("refresh").addEventListener("click",load);
el("service").addEventListener("change",render);
for(const id of ["query","signal","sort"])el(id).addEventListener(id==="query"?"input":"change",()=>{page=0;filterAnomalies()});
el("previous").addEventListener("click",()=>{page--;renderTable()});
el("next").addEventListener("click",()=>{page++;renderTable()});
load();
