"use strict";
const zh = document.documentElement.lang.startsWith("zh");
const t = (en, tw) => zh ? tw : en;
const byId = id => document.getElementById(id);
const names = {us:t("United States","美國市場"),tw:t("Taiwan","台灣市場"),jp:t("Japan","日本市場"),kr:t("South Korea","韓國市場"),eu:t("Euro area","歐元區市場")};
const driverNames = {rsi:t("14-session RSI","14 交易日 RSI"),vs_high:t("Close as % of recent high","收盤占近期高點"),momentum:t("20-session price change","20 交易日漲跌幅")};
const bands = [
  {start:0, label:t("Cold","低迷")},
  {start:25, label:t("Cool","偏冷")},
  {start:40, label:t("Neutral","中性")},
  {start:55, label:t("Warm","偏熱")},
  {start:75, label:t("Hot","過熱")}
];
const moodFor = score => bands.findLast(band => score >= band.start).label;
const make = (tag, value) => {const node=document.createElement(tag); node.textContent=value; return node;};
const num = x => typeof x==="number" && Number.isFinite(x);
const fmt = x => num(x) ? x.toFixed(1) : "—";
const percent = (x,digits=2) => num(x) ? (x>0?"+":"")+x.toFixed(digits)+"%" : "—";
const fmtDateTime = value => new Intl.DateTimeFormat(zh?"zh-TW":"en-GB",{timeZone:"UTC",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).format(new Date(value))+" UTC";
function marketTime(value, zone){
  return new Intl.DateTimeFormat(zh?"zh-TW":"en-GB", {timeZone:zone, year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23",timeZoneName:"shortOffset"}).format(new Date(value));
}
const query=new URLSearchParams(location.search).get("market");
const key=Object.hasOwn(names,query) ? query : zh ? "tw" : "us";
let currentSnapshots={};
const marketTabs={us:"美國",tw:"台灣",jp:"日本",kr:"韓國",eu:"歐洲"};
// A single stroke style for actions and status. Accessible names stay on the controls.
const paths={
  mix:"M10 3a9 9 0 1 0 11 11H10Z M14 2v8h8a9 9 0 0 0-8-8Z",
  shield:"M12 2.5 3.5 6v5c0 5.5 3.5 9 8.5 11 5-2 8.5-5.5 8.5-11V6Z M7.5 12h2.6l1.5-3.3 1.6 6.5 1.3-3.2h2",
  pulse:"M2 12h5l3.5-9 4 18 3.5-9h4",
  play:"M8 4.5v15l12-7.5z M3 5v14",
  info:"M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20 M12 11v5 M12 7.5v.2",
  globe:"M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20 M2 12h20 M12 2c-5 5-5 15 0 20 5-5 5-15 0-20",
  calendar:"M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2 M7 3v4 M17 3v4 M3 10h18",
  download:"M12 3v12 M7 10l5 5 5-5 M4 16v3q0 2 2 2h12q2 0 2-2v-3",
  check:"M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20 M7 12l3 3 7-7",
  closed:"M20.5 14a9 9 0 0 1-11-11A9.5 9.5 0 1 0 20.5 14Z",
  warning:"M10.4 4a1.8 1.8 0 0 1 3.2 0l8.2 14.4A1.8 1.8 0 0 1 20.2 21H3.8a1.8 1.8 0 0 1-1.6-2.6Z M12 9v5 M12 17.5v.1",
  left:"M15 6l-6 6 6 6",right:"M9 6l6 6-6 6",
  up:"M5 16 17 4 M6 4h11v11",down:"M5 6l12 12 M6 18h11V7",
  sideways:"M3 12h18 M7 8l-4 4 4 4 M17 8l4 4-4 4",
  external:"M10 5H5q-2 0-2 2v12q0 2 2 2h12q2 0 2-2v-5 M10 14 21 3 M14 3h7v7",
  sliders:"M3 6h4m4 0h10 M3 12h11m4 0h3 M3 18h4m4 0h10 M9 4a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M16 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M9 16a2 2 0 1 0 0 4 2 2 0 0 0 0-4",
  target:"M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20 M12 17a5 5 0 1 0 0-10 5 5 0 1 0 0 10 M12 12h.1",
  people:"M9 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8 M2 20c0-7 14-7 14 0 M16 4a4 4 0 0 1 0 8 M18 15q4 1 4 5",
  news:"M4 20V4h13v13a3 3 0 0 0 6 0V8h-3 M4 20h16 M7 8h7 M7 12h4 M7 16h7",
  table:"M3 4h18v16H3Z M3 10h18 M3 15h18 M10 10v10",
  history:"M3 5v6h6 M3 11a9 9 0 1 1 2 7 M12 7v5l3 2"
};
function icon(name){
  const ns="http://www.w3.org/2000/svg";
  const svg=document.createElementNS(ns,"svg"), path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");
  svg.setAttribute("aria-hidden","true");
  svg.setAttribute("focusable","false");
  svg.classList.add("icon");
  path.setAttribute("d",paths[name]);
  svg.append(path);
  return svg;
}
for(const el of document.querySelectorAll("[data-icon]")){
  el.prepend(icon(el.dataset.icon));
  if(el.hasAttribute("aria-label"))el.title=el.getAttribute("aria-label");
}
function revealDetails(id){
  const panel=byId(id);
  panel.open=true;
  panel.querySelector("summary").focus({preventScroll:true});
  panel.scrollIntoView({block:"center"});
}
byId("quick-download").onclick=()=>revealDetails("download-details");

const contextDetails=byId("context-details");
if(location.hash==="#context-details")contextDetails.open=true;
for(const [code,name] of Object.entries(names)){
  const link=document.createElement("a");
  const abbreviation=make("span",code.toUpperCase()), fullName=make("span",zh?marketTabs[code]:name);
  abbreviation.className="market-code";fullName.className="market-name";
  const label=make("span","");
  label.append(abbreviation,fullName);
  const state=make("span","");
  state.className="market-state";
  link.append(label,make("b","—"),state);
  link.href="?market="+code;link.setAttribute("aria-label",name);link.dataset.market=code;
  link.addEventListener("click",()=>{link.hash=contextDetails.open?"context-details":"";});
  if(code===key) link.setAttribute("aria-current","page");
  byId("markets").append(link);
}
byId("lang").href=(zh?"index.html":"tw.html")+"?market="+key;

function detail(label,value) {
  const entry=make("dd",value);
  byId("metadata").append(make("dt",label),entry);
  return entry;
}
function alertText(message) {byId("alert").hidden=false;byId("alert").textContent=message;}
function table(target,headers,rows) {
  const tbl=document.createElement("table"), head=tbl.createTHead().insertRow();
  headers.forEach(h=>head.append(make("th",h)));
  const body=tbl.createTBody();
  for(const values of rows){const row=body.insertRow();values.forEach(v=>row.append(make("td",v)));}
  target.append(tbl);
}
function safeURL(value){
  if(typeof value!=="string" || !value.trim()) return null;
  try {const url=new URL(value,location.href);return ["http:","https:"].includes(url.protocol)?url.href:null;} catch {return null;}
}
function safeAssetName(value){return typeof value==="string" && /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(value)?value:null;}
function safeDataPath(value){
  if(typeof value!=="string" || !value || value.includes("\\") || value.startsWith("/") || value.includes("?") || value.includes("#")) return null;
  const parts=value.split("/");return parts.every(part=>part && part!=="." && part!==".." && /^[A-Za-z0-9._-]+$/.test(part))?value:null;
}
function sourceText(source){
  if(typeof source==="string") return source;
  if(!source || typeof source!=="object" || typeof source.provider!=="string") return "";
  const symbols=Array.isArray(source.symbols)?source.symbols.filter(x=>typeof x==="string"):[];
  return [source.provider,symbols.join(", ")].filter(Boolean).join(" · ");
}
function driverText(drivers){
  if(drivers && !Array.isArray(drivers) && typeof drivers==="object") drivers=Object.entries(drivers).map(([name,value])=>typeof value==="object"?{name,...value}:{name,value});
  if(!Array.isArray(drivers) || !drivers.length) return "";
  return drivers.map(driver=>{
    if(typeof driver==="string") return driver;
    if(!driver || typeof driver!=="object") return "";
    const name=driverNames[driver.name]||driver.label||driver.name;
    const contribution=num(driver.contribution)?driver.contribution:num(driver.component)&&num(driver.weight)?driver.component*driver.weight:null;
    return name+(num(contribution)?" · "+fmt(contribution)+t(" points"," 分"):"");
  }).filter(Boolean).join("; ");
}
function exactSnapshot(record,date,score){
  return record && record.observed_date===date && num(record.score) && Math.abs(record.score-score)<.0001 &&
    ["verified","closed"].includes(record.status) && Number.isFinite(Date.parse(record.available_at)) &&
    record.source && typeof record.source==="object" && typeof record.source.as_of==="string" && Number.isFinite(Date.parse(record.source.as_of)) &&
    sourceText(record.source) && driverText(record.drivers);
}
function renderSnapshotDetail(date,score,snapshots){
  const box=byId("snapshot-detail");box.replaceChildren();delete box.dataset.evidence;
  const snapshot=snapshots?.[date];
  if(!exactSnapshot(snapshot,date,score)){
    box.append(make("strong",date),make("p",t("Daily calculation details are unavailable.","暫無當天的計算明細。")));
    return;
  }
  box.dataset.evidence="verified";
  box.append(make("strong",date));
  box.append(make("p",t("Source: ","來源：")+sourceText(snapshot.source)+" · "+marketTime(snapshot.available_at,snapshot.source.timezone||"UTC")));
  box.append(make("p",t("Drivers: ","指標：")+driverText(snapshot.drivers)));
  const event=snapshot.event, href=safeURL(event?.url);
  if(event && typeof event.title==="string" && href){
    const line=make("p",t("Article: ","文章：")), link=make("a",event.title);link.href=href;link.rel="noopener noreferrer";line.append(link);
    if(typeof event.publisher==="string")line.append(" · "+event.publisher);box.append(line);
  }
  const behavior=snapshot.behavior;
  if(behavior && typeof behavior.label==="string" && (num(behavior.value)||typeof behavior.value==="string")) box.append(make("p",behavior.label+": "+behavior.value+(behavior.unit||"")));
}
function parseCSV(text){
  const rows=[];let row=[],field="",quoted=false;
  text=String(text).replace(/^\uFEFF/,"");
  for(let i=0;i<text.length;i++){
    const char=text[i];
    if(quoted){if(char==='"' && text[i+1]==='"'){field+='"';i++;}else if(char==='"')quoted=false;else field+=char;}
    else if(char==='"' && !field)quoted=true;
    else if(char===","){row.push(field);field="";}
    else if(char==="\n"){row.push(field.replace(/\r$/, ""));rows.push(row);row=[];field="";}
    else field+=char;
  }
  if(field || row.length){row.push(field.replace(/\r$/, ""));rows.push(row);}
  return rows;
}
const csvCell=value=>'"'+String(value??"").replaceAll('"','""')+'"';
function saveBlob(content,type,name){
  const url=URL.createObjectURL(new Blob([content],{type})),link=document.createElement("a");link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function renderContext(extension){
  const eventBox=byId("event-slot");
  eventBox.replaceChildren();
  const event=extension?.events?.[key], eventURL=safeURL(event?.url);
  const eventCard=document.createElement("div");eventCard.className="context-card";
  if(event && typeof event.title==="string" && eventURL && event.session_date && event.observed_at){
    const title=make("strong",event.title), link=make("a",t("Read source","閱讀來源")+" ↗");link.href=eventURL;link.rel="noopener noreferrer";
    eventCard.append(title);
    if(typeof event.description==="string" && event.description.trim())eventCard.append(make("p",event.description));
    if(typeof event.author_note==="string" && event.author_note.trim())eventCard.append(make("p",t("Research note: ","研究註記：")+event.author_note));
    if(num(event.daily_price_change_pct) && num(event.score)){
      const move=event.daily_price_change_pct;
      eventCard.append(make("p",t("Same session · price ", "同一交易日 · 收盤漲跌 ")+(move>0?"+":"")+move.toFixed(2)+"% · MoodRing "+fmt(event.score)));
    }
    const zone=key==="tw"?"Asia/Taipei":"America/New_York";
    const published=event.published_at_precision==="date"?event.published_at:marketTime(event.published_at,zone);
    eventCard.append(make("small",[event.publisher,published, t("first recorded ", "首次取得 ")+marketTime(event.observed_at,zone)].filter(Boolean).join(" · ")),link);
  }else{eventCard.classList.add("empty");eventCard.textContent=t("No verified market events to show.","暫無可核對的市場事件。");}
  eventBox.append(eventCard);
}
function renderRetail(observation, brief, behavior){
  const current=observation.observed_date;
  const retail=byId("retail-brief");
  const text=brief?.[zh?"text_zh":"text_en"];
  const evidence=brief?.evidence?.[0];
  const href=safeURL(evidence?.url);
  if(brief?.observation_date===current && typeof text==="string" && typeof evidence?.source==="string" &&
     typeof evidence.source_date==="string" && href){
    const kinds={survey:t("Survey","調查"),behavior:t("Trading activity","交易動向"),proxy:t("Market activity","市場動向")};
    const houseSurvey=evidence.source==="New York Fed SCE";
    const sourceDate=houseSurvey?evidence.source_date.slice(0,7):evidence.source_date;
    const category=houseSurvey?t("Household survey","家庭調查"):kinds[evidence.kind];
    const source=make("a",evidence.source+" · "+sourceDate+" ↗");
    source.href=href;source.rel="noopener noreferrer";
    const line=make("div","");
    line.className="retail-source";
    if(category)line.append(make("span",category));
    line.append(source);
    retail.replaceChildren(make("p",text),line);
    const release=evidence.facts?.release_date;
    if(houseSurvey && typeof release==="string"){
      const attribution=make("small",t("Released ","發布於 ")+release+" · © "+release.slice(0,4)+" Federal Reserve Bank of New York");
      const terms=make("a",t("Terms of use","資料使用條款"));
      terms.href="https://www.newyorkfed.org/privacy/termsofuse.html";
      terms.className="retail-terms";
      line.append(terms);retail.append(attribution);
    }
    if(brief.method==="nvidia_nim")retail.append(make("small",t("Summary assisted by NVIDIA NIM.","摘要由 NVIDIA NIM 協助整理。")));
    if(Date.now()>Date.parse(observation.next_due_at)){
      retail.append(make("small",t("Market update pending · dated retail evidence","行情等待更新 · 散戶資料按來源日期呈現")));
    }
    return;
  }
  const behaviorURL=safeURL(behavior?.url);
  if(key==="tw" && behavior?.session_date===current && behavior.source_session_date && behaviorURL &&
     num(behavior.value) && behavior.unit==="NT$ thousand"){
    const balance=(behavior.value/(zh?1e5:1e6)).toLocaleString(zh?"zh-TW":"en-US",{maximumFractionDigits:2});
    const change=num(behavior.change_5_sessions)?t(" · five sessions "," · 近五個交易日 ")+percent(behavior.change_5_sessions):"";
    const source=make("a",t("Taiwan Stock Exchange","台灣證交所")+" · "+behavior.source_session_date+" ↗");
    source.href=behaviorURL;source.rel="noopener noreferrer";
    const line=make("div","");
    line.className="retail-source";line.append(source);
    retail.replaceChildren(make("p",t("Margin financing balance NT$","融資餘額新台幣 ")+balance+t(" billion"," 億元")+change),line);
    return;
  }
  const sources={
    us:["AAII", "https://www.aaii.com/sentimentsurvey",t("Members’ six-month outlook","會員對未來半年的看法")],
    jp:["JPX", "https://www.jpx.co.jp/english/markets/statistics-equities/investor-type/index.html",t("Weekly trading by investor type","每週各類投資人的買賣金額")],
    kr:["Gallup Korea","https://www.gallup.co.kr/gallupdb/report.asp",t("Survey reports","歷次民意調查")],
    eu:["AMF","https://www.amf-france.org/en",t("French regulator’s retail investor reports","法國監管機構的散戶研究")]
  };
  if(sources[key]){
    const [source,href,kind]=sources[key];
    const link=make("a",source+" · "+kind+" ↗");
    link.href=href;
    retail.replaceChildren(link,make("p",t("Price heat uses closes. No survey or trading data enter it.",
      "熱度依收盤價計算。調查和交易動向可另查原始資料。")));
  }else retail.textContent=t("No verified retail data available for this market.","暫無可核對的散戶觀測。");
}

function renderRegimeResearch(observation, study){
  const current=observation.observed_date;
  const fresh=["verified","closed"].includes(observation.status) && Date.now()<=Date.parse(observation.next_due_at);
  const card=byId("regime-evidence");
  card.hidden=false;
  card.replaceChildren(make("strong",t("20-session predictive test by market trend","依行情檢驗 20 交易日預測力")));
  if(key!=="tw" || study?.observation_date!==current || !study.regimes){
    card.append(make("p",t("No verified out-of-sample results by market trend are available here.","此市場目前沒有分行情的樣本外結果。")));
    return;
  }
  const trendNames={up_or_flat:t("Flat or rising","持平或上漲"),down:t("Falling","下跌")};
  const trend=fresh?trendNames[study.current_regime]:null;
  if(trend)card.append(make("p",t("TAIEX over the prior 20 sessions · ","加權指數前 20 個交易日 · ")+trend));
  for(const [code,label] of Object.entries(trendNames)){
    const group=study.regimes[code];
    if(!Number.isInteger(group?.eligible_disjoint) || !Number.isInteger(group.required))continue;
    let status=t("Evidence insufficient","證據不足");
    if(group.status==="evaluated"){
      status=group.supports_prediction===true
        ? t("Met the study criteria","達預先設定的判準")
        : t("Did not meet the study criteria","未達預先設定的判準");
    }
    const count=group.eligible_disjoint+t(" matured windows (target "," 個已到期窗口（門檻 ")+group.required+t(")", "）");
    card.append(make("p",label+" · "+status+" · "+count));
  }
  if(study.contrast?.status==="evaluated"){
    const equal=study.contrast.baseline_results?.equal, mean=study.contrast.baseline_results?.mean;
    const agree=equal?.supports_difference && mean?.supports_difference &&
      num(equal.delta_gain_pp) && num(mean.delta_gain_pp) &&
      Math.sign(equal.delta_gain_pp)===Math.sign(mean.delta_gain_pp);
    const statement=agree
      ? (equal.delta_gain_pp>0
          ? t("Against both baselines, the score model's relative error performance was better in falling markets.","相對兩種基準，分數模型在下跌組的誤差表現較好。")
          : t("Against both baselines, the score model's relative error performance was better in flat or rising markets.","相對兩種基準，分數模型在持平或上漲組的誤差表現較好。"))
      : t("The two baselines did not agree on a difference between trends.","兩種基準尚未一致支持行情間的差異。");
    card.append(make("p",statement));
  }
}
function renderScoreDelta(m,snapshots){
  const node=byId("score-delta");node.hidden=true;node.textContent="";
  if(!["verified","closed"].includes(m.status))return;
  const prior=Object.values(snapshots||{}).filter(row=>row && row.observed_date<m.observed_date && num(row.score) && ["verified","closed"].includes(row.status) && Number.isFinite(Date.parse(row.available_at)))
    .sort((a,b)=>b.observed_date.localeCompare(a.observed_date))[0];
  if(!prior)return;
  const delta=m.score-prior.score;
  const change=make("b",(delta>0?"+":"")+delta.toFixed(1));
  if(delta)change.prepend(icon(delta>0?"up":"down"));
  const label=make("span",t("vs last","較前次"));
  if(zh)node.append(label,change);
  else node.append(change,label);
  node.hidden=false;
  node.title=prior.observed_date+" · "+fmt(prior.score);
}
function checkAge(health){
  const value=health?.last_attempt_at;
  if(typeof value!=="string" ||
    !/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value))return NaN;
  const stamp=Date.parse(value);
  if(!Number.isFinite(stamp) || new Date(stamp).toISOString().slice(0,10)!==value.slice(0,10))return NaN;
  const age=Date.now()-stamp;
  return age>=0?age:NaN;
}
const checkLimit=6*60*60*1000;
function releaseStatus(m,health){
  const labels={verified:t("Verified","已核對"),closed:t("Using last close","沿用前次收盤"),pending:t("Pending · last close","待更新，顯示前次收盤"),failed:t("Update failed · last reading","更新失敗，顯示前次資料"),archived:t("Historical reading","歷史觀測")};
  const verified=["verified","closed"].includes(m.status),overdue=Number.isFinite(Date.parse(m.next_due_at))&&Date.now()>Date.parse(m.next_due_at);
  if(health?.status==="failed")return labels.failed;
  if(!verified || health?.status==="archived")return labels.archived;
  if(overdue)return t("Update overdue · last reading","更新延遲，顯示前次資料");
  const age=checkAge(health);
  if(!Number.isFinite(age) || health?.status==="unknown")return t("Update status unavailable","更新狀態未知");
  if(age>checkLimit)return t("No check in 6h","已逾 6 小時未檢查");
  return ["verified","closed","pending"].includes(health?.status)?labels[health.status]:m.status==="closed"?labels.closed:t("Updated","已更新");
}
function renderMarkets(records,health){
  for(const link of byId("markets").querySelectorAll("[data-market]")){
    const code=link.dataset.market;
    const record=records[code];
    if(!record || !isChartDate(record.observed_date) || !isTrendScore(record.score))continue;
    const info=health[code] || {status:"unknown"};
    const archived=!["verified","closed"].includes(record.status) || info.status==="archived";
    const overdue=Date.now()>Date.parse(record.next_due_at);
    let state=info.status || "unknown";
    if(archived)state="archived";
    else if(overdue && state!=="failed")state="overdue";
    else if(state!=="failed"){
      const age=checkAge(info);
      if(!Number.isFinite(age))state="unknown";
      else if(age>checkLimit)state="stale";
    }
    const labels={pending:t("Pending","待更新"),failed:t("Failed","失敗"),archived:t("Archive","舊檔"),
      overdue:t("Late","延遲"),stale:t("6h+","逾 6h"),unknown:t("Unknown","待查")};
    const missing=info.recent?.missing_dates?.length || 0;
    const issue=labels[state] || "";
    link.dataset.state=state;
    link.toggleAttribute("data-warning",Boolean(issue || missing));
    link.querySelector("b").textContent=fmt(record.score);
    const status=link.querySelector(".market-state");
    const date=make("time",record.observed_date.slice(5).replace("-","/"));
    date.dateTime=record.observed_date;
    status.replaceChildren(date);
    if(issue){
      status.append(icon("warning"),make("span",issue));
      date.classList.add("sr-only");
    }else if(missing){
      status.prepend(icon("warning"));
    }
    const summary=[names[code],fmt(record.score),record.observed_date,releaseStatus(record,info)];
    if(missing)summary.push(t(missing+(missing===1?" missed receipt":" missed receipts"),"歷史漏收 "+missing+" 日"));
    link.title=summary.join(" · ");
    link.setAttribute("aria-label",link.title);
  }
}
function renderFreshness(m,health){
  const status=byId("freshness");
  const message=releaseStatus(m,health);
  const code=byId("markets").querySelector("[aria-current]").dataset.state;
  const normal=code==="verified" || code==="closed";
  status.classList.toggle("attention",!normal);
  status.replaceChildren(icon(normal?(code==="closed"?"closed":"check"):"warning"),message);
}
function renderCoverage(m,health){
  const failed={timeout:t("Provider timed out","來源連線逾時"),connection:t("Provider unavailable","來源連線失敗"),
    unverified:t("Close could not be verified","收盤資料未通過核對")};
  const zone=m.source.timezone||"UTC";
  if(m.source.reused_prior_close){
    detail(t("Prior close verified separately","前一日原價已核對"),m.source.reused_prior_close.session_date);
  }
  if(failed[health?.issue])detail(t("Last error","最近錯誤"),failed[health.issue]);
  if(Number.isFinite(Date.parse(health?.last_attempt_at))){
    detail(t("Last check","最近檢查"),marketTime(health.last_attempt_at,zone));
  }
  const stats=health?.recent;
  if(!Number.isInteger(stats?.sessions) || !stats.sessions || !Number.isInteger(stats.received))return;
  byId("coverage").textContent=t("Received ","已收 ")+stats.received+"/"+stats.sessions;
  detail(t("Latest completed session at check","檢查時最近收盤日"),stats.expected_date);
  const fields=[["missing_dates",t("No record by deadline","逾時未收")],["pending_dates",t("Awaiting source","等待來源")],
    ["late_dates",t("Received after next open","次一開盤後才收到")]];
  for(const [field,label] of fields){
    if(stats[field]?.length)detail(label,stats[field].join(", "));
  }
  if(stats.missing_dates?.length){
    byId("coverage").className="attention";
    const jump=make("button",t("Missed checks","漏收紀錄"));
    jump.type="button";jump.id="coverage-jump";
    jump.setAttribute("aria-controls","observation-details");
    jump.prepend(icon("warning"));
    jump.onclick=()=>revealDetails("observation-details");
    byId("freshness").after(jump);
  }
}
function renderQuote(m,snapshot){
  if(!exactSnapshot(snapshot,m.observed_date,m.score) || !num(snapshot.source_close))return;
  const box=byId("market-quote");
  const title=key==="us"?t("Adjusted close","調整後收盤"):t("Close","收盤");
  box.replaceChildren(make("span",title),make("b",priceText(snapshot.source_close)));
  if(num(snapshot.daily_price_change_pct)){
    const move=make("span",t("Day ","單日 ")+percent(snapshot.daily_price_change_pct));
    move.className="daily-move";
    box.append(move);
  }
  box.hidden=false;
}
function labNumber(parent,label,value){
  const cell=make("div","");
  cell.append(make("span",label),make("b",value));
  parent.append(cell);
}
function renderAlerts(study,labels,drop,settings){
  const panel=make("div",""), toggle=make("div",""), table=make("table","");
  toggle.className="lab-choices";
  toggle.setAttribute("role","group");
  toggle.setAttribute("aria-label",t("Historical alerts","歷史警報"));
  table.id="alert-outcomes";
  const caption=table.createCaption();
  const header=table.createTHead().insertRow();
  for(const text of [t("Outcome","警報結果"),...labels]){
    const cell=make("th",text);
    cell.scope="col";
    header.append(cell);
  }
  const rows=table.createTBody(), note=make("small",t(
    "The two models may flag different dates.","兩組發出警報的日期可能不同。"));
  function addRow(text){
    const row=rows.insertRow(), label=make("th",text);
    label.scope="row";
    row.append(label);
    return row;
  }
  function display(view){
    settings.alertView=view;
    for(const button of toggle.children)button.setAttribute("aria-pressed",String(button.value===view));
    rows.replaceChildren();
    const counts=view==="counts";
    note.hidden=counts;
    caption.textContent=t("Alert at ","預估機率達 ")+Math.round(100*study.threshold)+
      t("% · ","% 即警報 · ")+(counts?t("Historical windows","歷史區間數"):
        t("Share that fell ≥"+drop+"%","跌幅達 "+drop+"% 的比例"));
    if(counts){
      for(const [key,text] of [["alerts",t("Alerts","警報")],["hits",t("Hits","命中")],
        ["false_alarms",t("False alarms","誤報")],["missed",t("Misses","漏報")]]){
        const row=addRow(text);
        for(const item of study.alerts)row.insertCell().textContent=String(item[key]);
      }
      return;
    }
    for(const flagged of [true,false]){
      const row=addRow(flagged?t("Alert","有警報"):t("No alert","無警報"));
      for(const a of study.alerts){
        const n=flagged?a.alerts:study.n-a.alerts, hits=flagged?a.hits:a.missed;
        const cell=row.insertCell();
        if(n)cell.append(make("strong",(Math.round(1000*hits/n)/10).toFixed(1)+"%"),make("br",""),hits+" / "+n);
        else cell.textContent=t("No sample","無樣本");
      }
    }
  }
  for(const [id,text] of [["counts",t("Counts","警報次數")],["rates",t("Drop rates","下跌比例")]]){
    const button=make("button",text);
    button.type="button";
    button.value=id;
    button.setAttribute("aria-controls",table.id);
    button.onclick=()=>display(id);
    toggle.append(button);
  }
  display(settings.alertView);
  panel.append(toggle,table,note);
  return panel;
}

function behaviorOptions(market){
  const fund={tw:"EWT",us:"SPY",jp:"EWJ",kr:"EWY",eu:"EZU"}[market];
  const local={
    tw:{
      mini:[t("Mini TAIEX positioning","小台期貨部位"),
        t("Net longs outside the three institutional groups, including non-retail traders.","三大法人以外的淨多單占未平倉比，包含非散戶。")],
      puts:[t("TAIEX put option gap","台指買賣權落差"),
        t("Put share of trading volume minus put share of open interest.","賣權成交占比減去賣權未平倉占比。"),t("Put volume","賣權占比")],
      inverse:[t("Inverse ETF turnover","反向 ETF 交易熱度"),
        t("00632R share of 5-day turnover in 00631L and 00632R. Both sides of trades count.","反向 00632R 占正二與反向 ETF 五日成交金額的比例，含買賣雙方。")],
      repay:[t("Margin repayments","融資償還占比"),
        t("Sales and cash paydowns as a share of 5-day margin activity.","五日融資活動中，賣出與現金償還的金額占比。"),t("Debt growth","餘額增幅")]
    },
    us:{
      breadth:[t("Equal weight vs S&P 500","等權重相對強弱"),
        t("20-day RSP minus SPY log return. Lower ranks favor larger stocks.","RSP 減 SPY 的 20 日對數報酬。偏低代表權值股相對較強。")],
      term:[t("Short vs long volatility","短長期波動落差"),
        t("9-day vs 3-month implied volatility on the S&P 500.","標普 500 的 9 日與 3 個月隱含波動率之比。"),"VIX"],
      convexity:[t("Volatility of volatility","波動率的不確定性"),
        t("VVIX reflects uncertainty around future VIX levels.","VVIX 反映選擇權市場對 VIX 波動幅度的預期。"),"VIX"],
      small:[t("E-mini positioning","小型標普期貨部位"),
        t("Net longs below CFTC reporting thresholds, including non-retail traders.","未達 CFTC 申報門檻的淨多單占比，包含非散戶。")]
    }
  };
  return {...local[market],
    close:[t(fund+" closing pressure",fund+" 收盤強度"),
      t("Where the US ETF closed in its daily range, weighted by 5 days of turnover.","美國掛牌 ETF 收盤在當日高低區間的位置，按五日成交金額加權。")],
    credit:[t("High yield vs Treasuries","高收益債相對強弱"),
      t("20-day HYG minus IEF log return. Both rates and credit matter.","HYG 減 IEF 的 20 日對數報酬，受利率與信用風險影響。")],
    tension:[t("Rally under pressure","上漲背後的壓力"),
      t("Local prices rise as ETF closes and credit weaken.","當地股市上漲，但美國 ETF 收盤強度與信用市場同步轉弱。"),t("Both factors","兩項因子")],
    paths:[t("Volatility scenarios","波動情境"),
      t("Rescale past 20-day moves to match current price volatility.","依當時的價格波動，縮放過去 20 日的報酬路徑。")]
  };
}

function freshRank(row,id){
  if(row && Object.hasOwn(row,"provisional") &&
     (row.provisional!=="yahoo" || !["term","convexity"].includes(id)))return false;
  if(!Number.isInteger(row?.percentile) || row.percentile<0 || row.percentile>99 ||
    !/^\d{4}-\d{2}-\d{2}$/.test(row.period) ||
    !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$/.test(row.checked))return false;
  const day=Date.parse(row.period), checked=Date.parse(row.checked), now=Date.now();
  return Number.isFinite(day) && new Date(day).toISOString().slice(0,10)===row.period &&
    day<=checked && checked<=now && now-checked<=36*3600000 && now-day<(id==="small"?11:8)*86400000;
}

function showReading(id,description,row){
  const box=byId("behavior-observation");
  if(!box)return;
  box.replaceChildren();
  box.hidden=!description;
  if(!description)return;
  if(freshRank(row,id)){
    const level=make("div","");
    level.className="rank-row";
    level.append(make("span",t("Historical percentile","歷史百分位")),make("b",String(row.percentile)),
      make("time",row.period));
    const scale=make("div","");
    scale.className="rank-scale";
    scale.style.setProperty("--rank",row.percentile+"%");
    box.append(level,scale);
    if(row.provisional)box.append(make("small",t("Provisional Yahoo quote, awaiting Cboe","Yahoo 暫列，待 Cboe 核對")));
  }else if(!["tension","paths"].includes(id)){
    box.append(make("span",t("Current reading unavailable","本期讀數暫缺")));
  }
  box.append(make("small",description));
}

function validExecution(row,phases){
  return phases===21 && Number.isInteger(row?.all) && Number.isInteger(row.hold) &&
    row.all>=0 && row.all<=row.hold && row.hold<=phases && [row.control,row.model,row.windows].every(num);
}

function validTrade(study,market,hasReplay){
  const primary={tw:"0050",us:"SPY",jp:"EWJ",kr:"EWY",eu:"EZU"}[market];
  return (market==="tw"?[primary,"EWT"]:[primary]).every(symbol=>
    (symbol==="0050"?[10,30,60]:[10,30]).every(cost=>{
      const row=study.etf?.[symbol]?.[cost];
      if(!validExecution(row,row?.phases) || !Number.isInteger(row.missing) || row.missing<0)return false;
      if(!hasReplay || symbol!=="0050")return true;
      const audit=study.replay, pair=audit?.rates?.[cost];
      return [audit?.blocked,audit?.deferred].every(x=>Number.isInteger(x) && x>=0) &&
        audit.blocked+audit.deferred<row.missing && row.missing<=study.n &&
        validExecution(pair?.skip,row.phases) && validExecution(pair?.resume,row.phases);
    }));
}

function showTrading(study,market,settings){
  const funds=study?.etf;
  const box=byId("trade-view");
  if(!box)return;
  box.hidden=!funds;
  box.replaceChildren();
  if(!funds)return;
  const top=make("div","");
  top.className="trade-header";
  const title=make("strong",t("Round-trip cost","來回交易成本"));
  if(market==="tw"){
    const select=make("select","");
    select.id="trade-fund";
    select.setAttribute("aria-label",t("Trading ETF","交易標的"));
    for(const fund of ["0050","EWT"])select.add(new Option(fund,fund));
    select.value=settings.fund;
    select.onchange=()=>{
      settings.fund=select.value;
      if(!funds[settings.fund][settings.cost])settings.cost=30;
      showTrading(study,market,settings);
      byId("trade-fund").focus({preventScroll:true});
    };
    top.append(title,select);
  }else top.append(title,make("strong",settings.fund));
  const buttons=make("div",""), output=make("div","");
  buttons.className="lab-choices";
  buttons.setAttribute("role","group");
  buttons.setAttribute("aria-label",title.textContent);
  output.id="trade-outcome";
  output.setAttribute("role","status");
  const replay=settings.fund==="0050" && study.replay;
  function update(){
    for(const button of buttons.children)button.setAttribute("aria-pressed",String(+button.value===settings.cost));
    const first=funds[settings.fund][settings.cost];
    const row=replay && settings.policy!=="original" ? replay.rates[settings.cost][settings.policy] : first;
    let note=first.missing?t(first.missing+" windows unavailable.","缺 "+first.missing+" 期。"):"";
    if(replay){
      const {blocked,deferred}=replay, skipped=blocked+deferred, restored=first.missing-skipped;
      const notes={
        skip:t(restored+" restored · "+skipped+" halted windows excluded.",
          "補回 "+restored+" 期，略過停牌 "+skipped+" 期。"),
        resume:t(blocked+" blocked entries · "+deferred+" exits moved to the Jun 18, 2025 close.",
          blocked+" 期無法買入，"+deferred+" 期改用 2025/6/18 收盤價。"),
        original:t(first.missing+" excluded · "+skipped+" due to the halt.",
          "原版略過 "+first.missing+" 期，其中 "+skipped+" 期遇停牌。")
      };
      note=notes[settings.policy];
    }
    const stats=make("div","");
    stats.className="lab-numbers";
    for(const [name,val] of [[t("Model","新模型"),row.model],[t("Control","對照模型"),row.control],
      [t("Always in","每期進場"),row.windows]])labNumber(stats,name,percent(val,replay?3:2));
    const wins=make("div","");
    wins.className="trade-hold";
    wins.append(make("span",t("Start dates beating buy & hold","贏過一路持有的起點")),
      make("b",row.hold+" / "+first.phases));
    output.replaceChildren(make("small",t("Average net return per window","每期平均淨報酬")),stats,wins,
      make("small",[note,t("Staggered starts share data.","不同起點共用行情。")].filter(Boolean).join(" ")));
  }
  for(const bps of settings.fund==="0050"?[10,30,60]:[10,30]){
    const button=make("button",(bps/100).toFixed(2)+"%");
    button.type="button";
    button.value=String(bps);
    button.setAttribute("aria-controls","trade-outcome");
    button.onclick=()=>{settings.cost=bps;update();};
    buttons.append(button);
  }
  box.append(top,buttons);
  if(replay){
    const label=make("label",t("Trading halt","停牌處理"));
    label.className="trade-header";
    const policy=make("select","");
    policy.id="trade-policy";
    policy.setAttribute("aria-controls","trade-outcome");
    policy.add(new Option(t("Skip halts","略過停牌"),"skip"));
    policy.add(new Option(t("Delay sale","復牌再賣"),"resume"));
    policy.add(new Option(t("Original data","原始資料"),"original"));
    policy.value=settings.policy;
    policy.onchange=()=>{settings.policy=policy.value;update();};
    label.append(policy);
    box.append(label);
  }
  update();
  box.append(output);
}

function renderNewsStudy(previous,stress,signals,market,behavior,observations){
  const box=byId("news-study");
  if(!box)return;
  const valid=s=>Number.isInteger(s?.n) && s.n>0 && Number.isInteger(s.events) &&
    s.events>=0 && s.events<=s.n && [s.terminal,s.risk].every(pair=>
      num(pair?.control) && num(pair.model) && typeof pair.research_pass==="boolean");
  if(!valid(previous))return;
  const selection=byId("news-pair"), link=box.querySelector(".source-note");
  const labels={
    crowd:[t("Factors","原始因子"),t("Add chasing","加入追價")],
    hedge:[t("Factors","原始因子"),t("Add joint stress","加入同步壓力")],
    local:[t("Global news","國際新聞"),t("Add local","加入當地新聞")],
    tail:[t("Market state","市場狀態"),t("Add stress","加入壓力")],
    RX:[t("Market state","市場狀態"),t("State + news","加入新聞")],
    RS:[t("Market state","市場狀態"),t("Add shocks","加入衝擊")],
    SD:[t("With shocks","含新聞衝擊"),t("Add divergence","再加背離")],
    levels:[t("Price only","只看價格"),t("Price + news","加入新聞")]
  };
  const ready=selection && ["RX","RS","SD"].every(id=>{
    const s=stress?.[id];
    return valid(s) && s.threshold===.25 && Array.isArray(s.alerts) && s.alerts.length===2 &&
      s.alerts.every(a=>[a?.hits,a?.false_alarms,a?.missed,a?.alerts].every(v=>Number.isInteger(v) && v>=0) &&
        a.hits+a.missed===s.events && a.hits+a.false_alarms===a.alerts && a.alerts+a.missed<=s.n);
  });
  const returns=byId("news-return"), risk=byId("news-risk"), result=byId("news-result");
  const severe=byId("news-severe"), group=byId("signal-options");
  const comparable=series=>["terminal","risk","severe"].every(target=>{
    const s=series?.[target];
    return Number.isInteger(s?.n) && s.n>0 && num(s.control) && num(s.model) &&
      typeof s.research_pass==="boolean" && typeof s.start==="string" && typeof s.end==="string" &&
      (target==="terminal" || (s.threshold===(target==="risk" ? .25 : .10) &&
       Array.isArray(s.alerts) && s.alerts.length===2 &&
       s.alerts.every(a=>[a?.hits,a?.false_alarms,a?.missed,a?.alerts,s.events].every(v=>Number.isInteger(v) && v>=0) &&
         a.hits+a.missed===s.events && a.hits+a.false_alarms===a.alerts && a.alerts+a.missed<=s.n)));
  });
  const extended=ready && group && severe && ["crowd","hedge","local","tail"].every(k=>comparable(signals?.[k]));
  if(group)group.hidden=group.disabled=!extended;
  if(extended)selection.value="crowd";
  const choices=behaviorOptions(market), extra=byId("behavior-options");
  const settings={fund:{tw:"0050",us:"SPY",jp:"EWJ",kr:"EWY",eu:"EZU"}[market],cost:30,policy:"skip",alertView:"counts"};
  const hasReplay=market==="tw" && Object.keys(choices).some(k=>
    Object.values(behavior?.[k] || {}).some(s=>s && Object.hasOwn(s,"replay")));
  const added=extended && extra && Object.keys(choices).every(k=>comparable(behavior?.[k]) &&
    Object.values(behavior[k]).every(s=>num(s?.naive) && validTrade(s,market,hasReplay)));
  function reading(){
    const id=selection.value;
    const source=id==="credit"?"world-credit":market+"-"+id;
    showReading(id,added && choices[id]?.[1],observations?.[source]);
  }
  if(added){
    extra.hidden=extra.disabled=false;
    for(const [id,[name,,factor]] of Object.entries(choices)){
      extra.append(new Option(name,id));
      labels[id]=[factor?t("State + ","狀態＋")+factor:t("Market state","市場狀態"),
        id==="paths"?t("Scenarios","波動情境"):t("With signal","加入訊號")];
    }
    selection.value=Object.keys(choices)[0];
    const count=byId("study-count");
    if(count)count.textContent=t(selection.length+" tests",selection.length+" 項");
    setInterval(reading,60000);
    document.addEventListener("visibilitychange",reading);
  }
  function show(target){
    const id=ready?selection.value:"levels";
    const experiment=added && behavior[id];
    const recent=experiment || (extended && signals[id]);
    if(severe)severe.hidden=!recent;
    if(!recent && target==="severe")target="risk";
    const isRisk=target!=="terminal", drop=target==="severe"?10:5;
    const study=recent?recent[target]:(id==="levels"?previous:stress[id]);
    const n=study.n.toLocaleString(zh?"zh-TW":"en");
    if(link)link.href="https://github.com/WenyuChiou/moodring/blob/main/reports/"+
      (experiment?"behavior-data.md":recent?"signals-data.md":id==="levels"?"semantic-data.md":"stress-data.md");
    returns.setAttribute("aria-pressed",String(!isRisk));
    risk.setAttribute("aria-pressed",String(target==="risk"));
    if(severe)severe.setAttribute("aria-pressed",String(target==="severe"));
    const pair=recent?study:study[target], digits=isRisk?4:3;
    const numbers=make("div","");
    numbers.className="lab-numbers";
    if(experiment){
      labNumber(numbers,isRisk?t("Base model","歷史基準"):t("Median","歷史中位數"),study.naive.toFixed(digits));
      numbers.classList.add("with-reference");
    }
    labNumber(numbers,labels[id][0],pair.control.toFixed(digits));
    labNumber(numbers,labels[id][1],pair.model.toFixed(digits));
    const unit=isRisk?t("Brier score","風險預測誤差（Brier）"):
      t("Mean absolute error in percentage points","平均絕對誤差（百分點）");
    const verdict=recent && study.insufficient?t("Too little evidence","樣本不足"):
      pair.research_pass?t("Passed the historical test","通過歷史檢驗"):
      t("No reliable improvement","未見穩定改善");
    const caption=isRisk?
      t("A close fell ≥"+drop+"% below entry in "+study.events+" of "+n+" overlapping 20-session windows.",
        n+" 個重疊區間中，有 "+study.events+" 個在進場後 20 日內，收盤價曾比進場價低至少 "+drop+"%。"):
      t(n+" overlapping windows from entry at the next close to 20 sessions later.",
        n+" 個重疊區間，從次日收盤算到 20 個交易日後。");
    if(selection)reading();
    result.replaceChildren(make("small",unit+t(" · lower is better"," · 越低越準")),numbers,
      make("strong",verdict),make("small",caption));
    if(experiment && Number.isInteger(study.active)){
      const label=id==="small"?t(" distinct reports"," 期部位報告"):t(" active days"," 個符合條件的交易日");
      result.append(make("small",study.active+label));
    }
    if(recent && !experiment){
      const info={
        crowd:t("Rising prices and positions with net outflows","價格與部位上升，資金淨流出"),
        hedge:t("Chasing with outflows and option stress","追價、資金流出與選擇權壓力同時出現"),
        local:market==="tw"?t("Month-end Chinese headlines","月底中文財經標題"):t("Monthly newspaper policy uncertainty","報紙中的政策不確定性"),
        tail:t("Sharp declines and US ETF price impact","近期急跌與美國掛牌 ETF 的價格衝擊")
      };
      const note=make("small",info[id]+(Number.isInteger(study.active)?
        t(" · "+study.active+" active dates"," · 符合 "+study.active+" 日"):
        Number.isInteger(study.months)?t(" · "+study.months+" releases"," · "+study.months+" 期"):""));
      note.className="signal-note";
      result.append(note);
    }
    if(recent && isRisk)result.append(make("small",t(
      study.nonoverlap+" non-overlapping drop windows", "去除重疊後，有 "+study.nonoverlap+" 個下跌區間")));
    if(isRisk && id!=="levels")result.append(renderAlerts(study,labels[id],drop,settings));
    result.append(make("small",t("Historical tests · ","歷史檢驗 · ")+study.start.slice(0,7)+" – "+study.end.slice(0,7)));
    showTrading(experiment && study,market,settings);
  }
  if(ready){
    selection.hidden=false;
    selection.onchange=()=>show(severe?.getAttribute("aria-pressed")==="true"?"severe":
      risk.getAttribute("aria-pressed")==="true"?"risk":"terminal");
  }
  returns.onclick=()=>show("terminal");
  risk.onclick=()=>show("risk");
  if(severe)severe.onclick=()=>show("severe");
  show("terminal");
  box.hidden=false;
  if(location.hash==="#news-study"){
    box.open=true;
    box.scrollIntoView({block:"start"});
  }
}
function weightStudy(){
  // WX0 in reports/etf-rebalance.csv. Mean turnover rounds alike at all three fee rates.
  const equal={risk:"28.0%",weight:"20.0%",vol:"18.16%",draw:"4.68%",turn:"3.01%",
    net:{0:"0.696%",15:"0.691%",30:"0.687%"}};
  const fixed={risk:"29.1%",weight:"30.7%",vol:"17.52%",draw:"4.49%",turn:"2.88%",
    net:{0:"0.716%",15:"0.712%",30:"0.708%"}};
  const adjusted={risk:"25.7%",weight:"26.0%",vol:"17.49%",draw:"4.50%",turn:"7.91%",
    net:{0:"0.692%",15:"0.680%",30:"0.668%"}};
  const partial={risk:"25.8%",weight:"25.9%",vol:"17.51%",draw:"4.51%",turn:"3.70%",
    net:{0:"0.691%",15:"0.686%",30:"0.680%"}};
  const choices=[
    {button:t("20% each","各投 20%"),label:t("Equal","等額"),left:equal,right:adjusted,
      note:t("Smaller stakes in volatile ETFs spread risk more evenly.",
        "波動越大，投入越少。風險更分散。")},
    {button:t("Fixed mix","固定比重"),label:t("Fixed","固定"),left:fixed,right:adjusted,
      note:t("The fixed mix uses 2004–07 volatility. Both had similar drawdowns.",
        "固定比重以 2004–07 年波動計算。兩組回撤相近。")},
    {button:t("Trade less","少換手"),label:t("Full","每期調整"),left:adjusted,right:partial,
      note:t("Weights can drift up to 2 percentage points before a trade.",
        "偏離目標超過 2 個百分點才調整。")}
  ];
  const metrics={risk:t("Top risk share","最高風險占比"),weight:t("Top weight","最大投入占比"),
    vol:t("Annualized vol.","年化波動"),draw:t("Max drawdown","最大回撤"),
    turn:t("Buys + sells","雙邊換手率"),net:t("Net return","費後報酬")};
  const box=make("details","");
  box.id="mix-weights";box.className="quiet-details";
  const headline=make("summary",t("Five ETFs. How much to trade?","五檔 ETF 怎麼分、要常換嗎？"));
  headline.prepend(icon("mix"));
  const group=make("div","");
  group.className="lab-choices";
  group.setAttribute("role","group");
  group.setAttribute("aria-label",t("Compare with","選擇對照"));
  const view=make("div","");
  view.id="mix-comparison";
  view.setAttribute("aria-live","polite");
  view.setAttribute("aria-atomic","true");
  const fee=make("select","");
  fee.id="mix-fee";
  fee.setAttribute("aria-controls",view.id);
  for(const bp of [0,15,30])fee.add(new Option((bp/100).toFixed(2)+"%",String(bp),bp===15,bp===15));
  const rate=make("label",t("Fee per side","單邊費率"));
  rate.htmlFor=fee.id;
  rate.append(fee);
  let current=choices[0];
  fee.onchange=()=>show(current);
  const buttons=choices.map(row=>{
    const button=make("button",row.button);
    button.type="button";
    button.setAttribute("aria-controls",view.id);
    button.onclick=()=>show(row);
    group.append(button);
    return button;
  });
  function show(ref){
    current=ref;
    const less=ref.right===partial;
    buttons.forEach((button,i)=>button.setAttribute("aria-pressed",String(choices[i]===ref)));
    const table=make("table","");
    if(less)table.className="turnover";
    table.setAttribute("aria-label",t("Average results for 20 sessions","20 個交易日的平均結果"));
    const head=table.createTHead().insertRow();
    for(const label of [ref.label,t("20-day avg.","20 日平均"),less?t("Partial","部分調整"):t("Adjusted","按波動")]){
      const col=make("th",label);
      col.scope="col";
      head.append(col);
    }
    const body=table.createTBody();
    const order=less?["turn","risk","weight","vol","draw","net"]:Object.keys(metrics);
    order.forEach((key,i)=>{
      const title=make("th",metrics[key]);
      title.scope="row";
      const value=row=>key==="net"?row.net[fee.value]:row[key];
      const left=make("td",value(ref.left)), right=make("td",value(ref.right));
      if(i===0){
        // Within a pair both bars start at zero and share the same scale.
        for(const cell of [left,right]){
          cell.style.setProperty("--portion",less?parseFloat(cell.textContent)*10+"%":cell.textContent);
        }
      }
      body.insertRow().append(left,title,right);
    });
    view.replaceChildren(table);
    if(less){
      // One basis point on $10,000 costs $1 for each full turn.
      const saved=((parseFloat(adjusted.turn)-parseFloat(partial.turn))*Number(fee.value)/100).toFixed(2);
      view.append(make("p",fee.value==="0"?t("No fees on either side.","買賣都不計手續費。"):
        t("About $"+saved+" less per $10,000 each period.",
          "每 1 萬美元，每期約省 "+saved+" 美元手續費。")));
    }
    view.append(make("p",ref.note));
  }
  show(current);
  const link=make("a",t("Funds and calculations","各檔占比與算法"));
  link.href="https://github.com/WenyuChiou/moodring/blob/main/reports/etf-risk-share.md";
  link.className="source-note";
  link.prepend(icon("external"));
  const limits=make("small",t("4,508 overlapping periods from the next close. ","次日收盤起算，4,508 期有重疊。"));
  limits.append(make("span",t("No reliable return advantage.","未見穩定超額報酬。")));
  box.append(headline,make("small",t("2008–2025 · US-listed ETFs · USD","2008–2025 · 美國掛牌 ETF · 美元")),
    make("small","EWT · IVV · EWJ · EWY · EZU"),group,view,rate,limits,link);
  return box;
}
function setupMix(){
  const slider=byId("mix-correlation");
  const choices=Array.from(byId("mix-count").querySelectorAll("button"));
  const output=byId("mix-value");
  const draw=()=>{
    const count=Number(choices.find(button=>button.getAttribute("aria-pressed")==="true").value);
    const rho=slider.valueAsNumber;
    // All pairs have the same correlation. Both scales run from zero to a single ETF's volatility.
    const ratio=Math.sqrt((1+(count-1)*rho)/count);
    const independent=1/Math.sqrt(count);
    const volatility=fraction=>(20*fraction).toFixed(2)+"%";
    byId("mix-rho").textContent=rho.toFixed(2);
    byId("mix-independent").textContent=volatility(independent);
    byId("mix-base-bar").style.width=100*independent+"%";
    byId("mix-bar").style.width=100*ratio+"%";
    output.value=volatility(ratio);
  };
  for(const button of choices){
    button.onclick=()=>{
      for(const choice of choices)choice.setAttribute("aria-pressed",String(choice===button));
      draw();
    };
  }
  slider.oninput=draw;
  draw();
  byId("mix-panel").append(weightStudy());
  byId("mix").prepend(icon("mix"));
  byId("mix").hidden=false;
}
function renderLab(m,report){
  const current=report?.current, sample=current?.sample, cards=report?.cards;
  if(!sample || current.as_of!==m.observed_date || !Array.isArray(cards) || cards.length<3 ||
     !Number.isInteger(sample.n) || sample.n<60 || ![sample.low,sample.high,sample.median].every(num))return;
  const panel=byId("similar-panel"), game=byId("blind-panel");
  const metrics=make("div","");metrics.className="lab-numbers";
  labNumber(metrics,t("Median","報酬中位數"),percent(sample.median));
  labNumber(metrics,t("Positive","上漲占比"),fmt(100*sample.up/sample.n)+"%");
  labNumber(metrics,t("Lost ≥5%","跌幅 ≥5%"),fmt(100*sample.loss5/sample.n)+"%");
  const [trend,risk]=current.condition.split("_");
  const criteria=[trend==="up"?t("Flat or rising","持平或上漲"):t("Falling","下跌"),
    risk==="high"?t("Higher volatility","高波動"):t("Lower volatility","低波動")];
  if(current.split!=="pooled"){
    const cut=report.model.groups[current.condition].heat_cut;
    criteria.push(t("Heat ","熱度 ")+(current.split==="warm"?"≥ ":"< ")+String(cut));
  }
  const heading=make("strong",criteria.join(" · "));
  const baseline=make("small",t("Without heat, the median was ","同樣漲跌與波動條件，未分熱度時的中位數為 ")+percent(current.price_median));
  const cap=t(" past dates · 20 sessions from the next close"," 個歷史訊號日，從次一收盤起算 20 個交易日");
  panel.replaceChildren(heading,make("p",sample.n+cap),metrics,
    make("p",t("Middle 80% of returns ","中間八成報酬落在 ")+percent(sample.low)+" ～ "+percent(sample.high)),baseline,
    make("small",t("Overlapping samples through "+report.model.last_maturity+". Adding heat did not improve the 5% loss probability test.",
        "截至 "+report.model.last_maturity+"，樣本有重疊。這是歷史占比，加入熱度未能改善跌幅達 5% 的機率估計。")));
  const demo=cards.slice();
  for(let i=demo.length-1;i>0;i--){
    const j=Math.floor(Math.random()*(i+1));
    [demo[i],demo[j]]=[demo[j],demo[i]];
  }
  let round=0,hits=0,modelHits=0;
  const answer=make("div","");answer.setAttribute("role","status");
  function draw(){
    const row=demo[round];
    const prompt=make("strong",t("Will prices rise in the 20 sessions after the next close?","從次日收盤起，20 日後會漲嗎？"));
    const bar=make("div","");bar.className="lab-numbers";
    labNumber(bar,t("Heat","當天熱度"),fmt(row.heat));
    labNumber(bar,t("Prior 20","前 20 日"),percent(row.change));
    labNumber(bar,t("Daily volatility","日波動率"),row.vol.toFixed(2)+"%");
    const controls=make("div",""); controls.className="lab-choices";
    answer.replaceChildren();
    let locked=false;
    function reveal(up){
      if(locked)return;
      locked=true;
      const actual=row.actual>0;
      if(up===actual)hits++;
      if((row.aug>0)===actual)modelHits++;
      round++;
      const last=round===3;
      const next=make("button",last?t("Play again","再玩一次"):t("Next date","下一題"));
      next.type="button";next.id="next-case";next.append(icon("right"));
      next.onclick=()=>{
        if(last){
          round=hits=modelHits=0;
          demo.push(...demo.splice(0,3));
        }
        draw();
        byId("choose-up").focus({preventScroll:true});
      };
      const tally=t("You "+hits+" / "+round+"   ·   Model "+modelHits+" / "+round,
                    "你答對 "+hits+" / "+round+"   ·   模型 "+modelHits+" / "+round);
      controls.replaceChildren(make("strong",tally),next);
      const result=make("strong",t("Actual ","實際 ")+percent(row.actual));
      result.id="revealed-return";
      answer.replaceChildren(result,make("span",t("Group median ","模型中位數 ")+percent(row.aug)),
        make("small",t("Signal ","訊號日 ")+row.date+" · "+row.entry+" → "+row.end),
        make("small",last?t("Three rounds cannot establish predictive skill.","三題成績不足以判斷預測力。"):
          t("The model used only outcomes available before that quarter.","模型只用當季開始前已到期的歷史資料。")));
      next.focus({preventScroll:true});
    }
    for(const up of [true,false]){
      const btn=make("button",up?t("Higher","上漲"):t("Flat or lower","持平或下跌"));
      btn.type="button";btn.id=up?"choose-up":"choose-down";
      btn.prepend(icon(up?"up":"down"));
      btn.onclick=()=>reveal(up);
      controls.append(btn);
    }
    game.replaceChildren(make("small",names[key]+t(" · Historical replay "," · 歷史回放 ")+(round+1)+" / 3"),prompt,bar,controls,answer);
  }
  draw();
  const actions=["similar","blind"];
  if(byId("mix")){
    setupMix();
    actions.push("mix");
  }
  for(const id of actions){
    const btn=byId(id);
    btn.onclick=()=>{
      const open=btn.getAttribute("aria-expanded")!=="true";
      for(const name of actions){
        const show=name===id && open;
        byId(name).setAttribute("aria-expanded",String(show));
        byId(name+"-panel").hidden=!show;
      }
      if(open && id==="mix")byId("lab").scrollIntoView({block:"nearest"});
    };
  }
  byId("lab").hidden=false;
  const weights=location.hash==="#mix-weights";
  if((location.hash==="#mix" || weights) && byId("mix")){
    byId("mix").click();
    if(weights)byId("mix-weights").open=true;
    byId(weights?"mix-weights":"lab").scrollIntoView({block:"start"});
  }
}
function returnHistory(market){
  // Matched signal dates, lag 0, in reports/terminal-deviation.csv.
  // Each pair gives [mean absolute deviation in log percentage points, sessions].
  const us=market==="us";
  const periods=us ? {
    recent:[[5.12,1174],[2.62,3507]], early:[[3.95,1146],[3.98,722]], reduced:[[4.71,778],[2.50,3397]]
  } : {
    recent:[[6.22,776],[3.61,3794]], early:[[6.92,656],[6.23,1417]], reduced:[[5.58,524],[3.42,3552]]
  };
  const chart=document.createElement("figure");
  chart.id="risk-history";
  const label=us?"SPY":t("TAIEX","加權指數");
  chart.append(make("figcaption",label+t(" 20-day returns vs. the median"," 的 20 日報酬離中位數多遠？")));
  const controls=make("div","");
  controls.className="lab-choices";
  controls.setAttribute("role","group");
  controls.setAttribute("aria-label",t("Historical period","歷史時期"));
  const recent=make("button","2008–2026"), early=make("button","1995–2002");
  const toggle=make("label",""), omit=document.createElement("input");
  omit.type="checkbox";
  toggle.append(omit,t("Exclude starts in 2008 and 2020","排除 2008、2020 年起算日"));
  const results=make("div","");
  results.id="departure-results";
  results.setAttribute("aria-live","polite");
  results.setAttribute("aria-atomic","true");
  function draw(older){
    recent.setAttribute("aria-pressed",String(!older));
    early.setAttribute("aria-pressed",String(older));
    omit.disabled=older;
    toggle.hidden=older;
    const data=older?periods.early:omit.checked?periods.reduced:periods.recent;
    results.replaceChildren();
    data.forEach(([value,count],i)=>{
      const row=make("div","");
      row.className="departure-row";
      const group=make("span",i?t("Typical","一般"):t("High volatility","高波動"));
      group.append(make("small",count.toLocaleString(zh?"zh-TW":"en")+t(" starts"," 個起算日")));
      const bar=make("span","");
      bar.className="departure-bar";
      bar.style.setProperty("--length",value/8*100+"%");
      bar.setAttribute("aria-hidden","true");
      row.append(group,bar,make("b",value.toFixed(2)));
      results.append(row);
    });
    const note=us?t("The groups were almost identical in 1995–2002.","1995–2002 年兩組幾乎沒有差距。"):
      t("The gap was not statistically robust in Taiwan.","台股的差距未通過統計檢驗。");
    results.append(make("p",note+t(" This comparison cannot predict direction.","無法據此判斷漲跌。")));
  }
  for(const button of [recent,early]){
    button.type="button";
    button.setAttribute("aria-controls",results.id);
    button.onclick=()=>draw(button===early);
    controls.append(button);
  }
  omit.setAttribute("aria-controls",results.id);
  omit.onchange=()=>draw(false);
  chart.append(controls,toggle,make("small",t("Mean distance from the prior median in log percentage points. Windows overlap.",
    "平均距離以對數百分點計算，觀察期間有重疊。")),results);
  draw(false);
  return chart;
}
function moveBreakdown(high,low,asCounts,onChange){
  const section=make("div",""), table=make("table",""), units=make("div","");
  section.id="moves-breakdown";
  table.id="moves-distribution";
  const headers=table.createTHead().insertRow();
  for(const name of ["> 20%",t("End change","期末漲跌"),"≤ 20%"]){
    const th=make("th",name);
    th.scope="col";
    headers.append(th);
  }
  table.tHead.className="sr-only";
  const body=table.createTBody();
  const outcomes=[
    ["up",t("Up ≥5%","漲 ≥5%"),g=>g[1]],
    ["sideways",t("|Move| <5%","漲跌 <5%"),g=>g[0]-g[1]-g[2]],
    ["down",t("Down ≥5%","跌 ≥5%"),g=>g[2]]
  ];
  function update(counts){
    table.setAttribute("aria-label",counts?t("Windows by end change","各組期末漲跌次數"):t("Share of all windows in each group","占各組全部區間的比例"));
    for(const button of units.children)button.setAttribute("aria-pressed",String((button.value==="counts")===counts));
    body.replaceChildren();
    for(const [direction,label,amount] of outcomes){
      const row=body.insertRow(), name=make("th",label);
      name.scope="row";
      name.prepend(icon(direction));
      row.append(name);
      for(const group of [high,low]){
        const n=amount(group), percent=100*n/group[0];
        const cell=make("td",counts?n.toLocaleString(zh?"zh-TW":"en"):percent.toFixed(1)+"%");
        // A count must have the same width in both columns.
        const width=counts?100*n/Math.max(high[0],low[0]):percent;
        cell.style.setProperty("--portion",width+"%");
        if(group===high)row.prepend(cell);
        else row.append(cell);
      }
    }
  }
  units.className="lab-choices";
  units.setAttribute("role","group");
  units.setAttribute("aria-label",t("Display end changes as","期末漲跌顯示方式"));
  for(const [value,label] of [["share",t("Share","占比")],["counts",t("Count","次數")]]){
    const button=make("button",label);
    button.type="button";
    button.value=value;
    button.setAttribute("aria-controls",table.id);
    button.onclick=()=>{
      onChange(value==="counts");
      update(value==="counts");
    };
    units.append(button);
  }
  update(asCounts);
  section.append(table,units);
  return section;
}
function spyHistory(distance){
  // Matched SPY windows, lag 0 in reports/spy-movement.csv.
  // Each group lists windows, up moves, down moves and high future volatility.
  const periods={
    all:["1997–2026",[1860,516,269,1108],[5588,466,408,752]],
    long:["1993–2025",[1861,516,269,1108],[6386,492,416,753]],
    omit:[t("Skip 2008 & 2020","排除 2008、2020"),[1552,440,200,911],[5348,445,355,638]],
    recent:["2022–2026",[237,76,43,150],[918,103,66,87]],
    "2018on":["2018–2026",[482,162,63,262],[1681,165,124,220]],
    "2008to2017":["2008–2017",[542,135,90,365],[1955,121,123,169]],
    pre2008:["1997–2007",[818,219,103,476],[1928,173,158,360]]
  };
  const box=make("section",""), heading=make("strong",t("SPY · 20-session history","SPY · 20 個交易日回顧"));
  box.id="risk-moves";
  heading.prepend(icon("history"));
  box.setAttribute("aria-label",heading.textContent);
  const event=make("select",""), period=make("select","");
  event.id="moves-event";
  event.setAttribute("aria-label",t("Compare outcomes","比較項目"));
  event.setAttribute("aria-controls","moves-period moves-study risk-history");
  event.add(new Option(t("End gain or loss ≥5%","期末漲跌至少 5%"),"movement"));
  event.add(new Option(t("Annualized volatility >20%","期間年化波動 >20%"),"stress"));
  event.add(new Option(t("Distance from median","報酬與中位數的距離"),"distance"));
  period.id="moves-period";
  period.setAttribute("aria-label",t("Historical period","歷史時期"));
  period.setAttribute("aria-controls","moves-results");
  for(const [id,[label]] of Object.entries(periods))period.add(new Option(label,id));
  const study=make("div",""), result=make("div","");
  study.id="moves-study";
  result.id="moves-results";
  result.setAttribute("aria-live","polite");
  result.setAttribute("aria-atomic","true");
  const link=make("a",t("Counts and method","次數與算法"));
  link.href="https://github.com/WenyuChiou/moodring/blob/main/reports/spy-movement.md";
  link.className="source-note";
  link.append(icon("external"));
  study.append(make("p",t("Annualized volatility in the prior 20 sessions","過去 20 日年化波動率")),result,link);
  box.append(heading,event,period,study,distance);
  const rate=(n,total)=>(100*n/total).toFixed(1)+"%";
  const count=n=>n.toLocaleString(zh?"zh-TW":"en");
  let asCounts=false;
  function draw(){
    period.hidden=study.hidden=event.value==="distance";
    distance.hidden=!study.hidden;
    if(study.hidden)return;
    const moves=event.value==="movement";
    const [,high,low]=periods[period.value];
    const hits=([,up,down,stress])=>moves?up+down:stress;
    const pair=make("div","");
    pair.className="lab-numbers";
    for(const group of [high,low]){
      const n=hits(group), total=group[0];
      labNumber(pair,group===high?"> 20%":"≤ 20%",rate(n,total));
      const cell=pair.lastElementChild;
      cell.append(make("small",count(n)+" / "+count(total)));
    }
    const missed=rate(hits(low),hits(high)+hits(low)), quiet=rate(high[0]-hits(high),high[0]);
    const within=moves?t(quiet+" of high-volatility starts moved less than 5%.","高波動組有 "+quiet+" 漲跌不到 5%。"):
      t(quiet+" of high-volatility starts ended up at or below 20%.","高波動組有 "+quiet+" 後來沒超過 20%。");
    const outside=moves?t(missed+" of big moves came from the other group.",missed+" 的大幅漲跌發生在另一組。"):
      t(missed+" of high-volatility outcomes came from the other group.",missed+" 的高波動結果來自另一組。");
    const end=({long:"2025-12-31",pre2008:"2007-12-31","2008to2017":"2017-12-29"})[period.value]||"2026-09-10";
    result.replaceChildren(pair);
    if(moves)result.append(moveBreakdown(high,low,asCounts,value=>{asCounts=value;}));
    result.append(make("p",within),make("p",outside),
      make("small",t("Next close to 20 sessions later. Overlapping windows through "+end+". No direction forecast.",
        "次一收盤起算，期間重疊。資料截至 "+end+"，無法預測漲跌方向。")));
  }
  if(location.hash==="#risk-history")event.value="distance";
  event.onchange=period.onchange=draw;
  draw();
  return box;
}
function renderVolatility(m,validation,health){
  const box=byId("risk-outlook"), brief=byId("risk-brief"), panel=byId("risk-summary");
  const audit=validation.volatility?.[key], current=audit?.current, errors=audit?.mae;
  if(!box || !brief || !panel || !["us","tw"].includes(key) || !current ||
    current.as_of!==m.observed_date || !num(current.trailing_pct) || current.trailing_pct<0 ||
    !Number.isInteger(audit.n) || ![errors?.historical,errors?.price,errors?.trailing].every(num))return;
  const us=key==="us", ledger=validation.forward?.[key]||{};
  const forecasts=Object.values(ledger).filter(r=>num(r.volatility?.forecast_pct));
  const settled=forecasts.filter(r=>num(r.realized_volatility_pct));
  const scale=byId("risk-scale"), title=byId("risk-title");
  if(!scale || !title)return;
  let factor=1;
  const pct=value=>(factor*value).toFixed(1)+"%";
  const historical=t("Past 20 days","近 20 日");
  let previous;
  Array.from(scale.children).forEach((button,i)=>{
    button.onclick=()=>{
      factor=i===0?1:Math.sqrt(20/252);
      for(const item of scale.children)item.setAttribute("aria-pressed",String(item===button));
      previous=undefined;
      refresh();
    };
  });
  function refresh(){
    const timely=["verified","closed"].includes(m.status) && Date.now()<=Date.parse(m.next_due_at) &&
      ["closed","verified","pending"].includes(health?.status) && checkAge(health)<=checkLimit;
    const show=us && audit.replicated===true && timely && current.status==="estimated" &&
      num(current.forecast_pct) && current.forecast_pct>0;
    if(show===previous)return;
    previous=show;
    const headline=show?t("Est. ","估計 "):t("Past ","過去 ");
    brief.replaceChildren(headline,make("b",pct(show?current.forecast_pct:current.trailing_pct)));
    title.textContent=factor===1?t("Annualized volatility","年化波動率"):t("20-day volatility","20 日波動率");
    panel.replaceChildren(make("small",current.as_of));
    if(show){
      const pair=make("div","");
      pair.className="lab-numbers risk-now";
      labNumber(pair,historical,pct(current.trailing_pct));
      labNumber(pair,t("Next 20 days","未來 20 日估計"),pct(current.forecast_pct));
      panel.append(pair,make("p",t("From the next close. Moves can be larger in either direction.",
        "從次日收盤起算。漲跌都可能超過這個幅度。")));
      if(current.clipped)panel.append(make("small",t("Extreme inputs were capped.","模型已限制極端數值的影響。")));
      if(ledger[current.as_of]?.volatility?.forecast_pct!==current.forecast_pct){
        panel.append(make("small",t("Preview outside the forward sample.","本次試算未列入前瞻紀錄。")));
      }
    }else{
      const past=make("div","");
      past.className="lab-numbers risk-now risk-single";
      labNumber(past,historical,pct(current.trailing_pct));
      panel.append(past);
      panel.append(make("p",us?t("No current forecast. The dated reading covers the last 20 sessions.",
        "暫無可用預測，上方是該日往前 20 個交易日的波動。"):
        t("The recent sample was inconclusive. Only past volatility is shown.",
          "近期樣本未通過檢驗，目前只顯示過去波動。")));
    }
    const caption=make("small",t("Historical forecast errors · percentage points","歷史預測誤差 · 百分點，越低越準"));
    caption.className="risk-context";
    const stats=make("div","");
    stats.className="lab-numbers risk-errors";
    labNumber(stats,t("Long run","長期平均"),(errors.historical*factor).toFixed(2));
    labNumber(stats,t("Trailing 20","沿用近 20 日"),(errors.trailing*factor).toFixed(2));
    labNumber(stats,t("Model","波動模型"),(errors.price*factor).toFixed(2));
    panel.append(caption,stats,make("small",t("2022–26 · "+audit.n.toLocaleString("en")+" overlapping windows",
      "2022–26 年 · "+audit.n.toLocaleString("zh-TW")+" 個重疊區間")));
    if(us){
      panel.append(make("p",t("The model beat the long-run average. The trailing 20 days had the smallest absolute error.",
        "模型優於長期平均。這段期間沿用近 20 日波動的平均絕對誤差最小。")));
      panel.append(make("small",forecasts.length?
        t("Forward check · ","前瞻檢驗 · ")+settled.length+" / "+forecasts.length+t(" settled"," 筆已到期"):
        t("No live forecasts recorded yet.","尚無正式前瞻紀錄。")));
      if(settled.length){
        const mae=k=>(factor*settled.reduce((sum,r)=>sum+Math.abs(r.realized_volatility_pct-r.volatility[k]),0)/settled.length).toFixed(2);
        panel.append(make("small",t("Forward error in pp · trailing / model ","前瞻誤差（百分點）· 近 20 日 / 模型 ")+
          mae("trailing_pct")+" / "+mae("forecast_pct")));
      }
    }
  }
  refresh();
  // Keep this historical comparison independent of live status and annualization.
  const history=returnHistory(key);
  const comparison=us?spyHistory(history):history;
  panel.after(comparison);
  if(us){
    setInterval(refresh,60000);
    document.addEventListener("visibilitychange",refresh);
  }
  box.hidden=false;
  if(location.hash==="#risk-outlook" || location.hash==="#risk-history" || (us && location.hash==="#risk-moves")){
    box.open=true;
    (location.hash==="#risk-outlook"?box:comparison).scrollIntoView({block:"start"});
  }
}

function receiptStats(items,css){
  const list=make("dl","");
  list.className=css;
  for(const [title,value] of items){
    const group=make("div","");
    group.append(make("dt",title),make("dd",String(value)));
    list.append(group);
  }
  return list;
}
function hasSettlement(row){
  return num(row.return_pct) && Date.parse(row.entry_date)<Date.parse(row.end_date) &&
    Date.parse(row.end_date)<=Date.parse(row.settled_at);
}
function receiptDate(entries,zone){
  const lookup=make("div","");
  lookup.className="receipt-date";
  const label=make("label",t("Signal date","訊號日")), select=make("select","");
  label.prepend(icon("calendar"));
  select.id="signal-day";
  label.htmlFor=select.id;
  for(const day of Object.keys(entries).sort().reverse())select.add(new Option(day,day));
  const info=make("div","");
  info.setAttribute("aria-live","polite");
  info.setAttribute("aria-atomic","true");
  function inspect(){
    const row=entries[select.value];
    const at=make("time",marketTime(row.recorded_at,zone));
    at.dateTime=row.recorded_at;
    at.title=row.recorded_at;
    const received=make("small",t("Recorded ","收件時間 "));
    received.append(at);
    const result=hasSettlement(row)?
      row.entry_date+" – "+row.end_date+" · "+percent(row.return_pct):
      t("20-session return pending","20 日報酬待確認");
    info.replaceChildren(received,make("p",result));
  }
  select.addEventListener("change",inspect);
  inspect();
  lookup.append(label,select,info);
  return lookup;
}
function forwardCheck(m,validation){
  const entries=validation?.forward?.[key];
  if(!entries || typeof entries!=="object" || Array.isArray(entries))return;
  const view=make("div","");
  view.id="prediction-live";
  const rows=Object.values(entries);
  if(rows.some(row=>!row?.recorded_at || !Number.isFinite(Date.parse(row.recorded_at))))return;
  const settled=rows.filter(hasSettlement);
  const models=["history","price","heat"];
  const paired=settled.filter(row=>models.every(k=>num(row.estimates?.[k])));
  view.append(receiptStats([
    [t("Received","已收件"),rows.length],
    [t("Settled","已結算"),settled.length],
    [t("Matched","可比較"),paired.length]
  ],"receipt-counts"));
  if(paired.length){
    const mae=k=>(paired.reduce((sum,row)=>sum+Math.abs(row.return_pct-row.estimates[k]),0)/paired.length).toFixed(2);
    view.append(make("p",t("Mean absolute error in pp. Lower is better.","平均絕對誤差（百分點），愈小愈好。")),
      receiptStats([[t("History","歷史"),mae("history")],[t("Price","價格"),mae("price")],
        [t("With heat","加入熱度"),mae("heat")]],"receipt-errors"));
  }else if(settled.length){
    view.append(make("p",t("No settled date has all three estimates.","尚無同時具備三種預估的結算日。")));
  }
  if(rows.length)view.append(receiptDate(entries,m.source?.timezone||"UTC"));
  else view.append(make("p",t("No scores recorded before the next open yet.","還沒有收到符合時限的分數。")));
  // A provisional close and its verified replacement can share a signal date.
  const skipped=Object.keys(validation.excluded_forward?.[key]||{}).sort();
  if(skipped.length){
    const missing=skipped.filter(day=>!Object.hasOwn(entries,day));
    const note=make("details","");
    note.id="receipt-exclusions";
    const title=t("Provisional closes · "+missing.length+" of "+skipped.length+" unverified",
      "暫報共 "+skipped.length+" 天，"+missing.length+" 天未確認");
    note.append(make("summary",title),make("small",missing.length?
      t("Provisional closes excluded. Still unverified on these dates.","不採用暫報收盤價。下列日期仍無確認版本。"):
      t("Each provisional close was replaced by a verified record.","暫報都已有確認版本，不重複計算。")));
    if(missing.length)note.append(make("p",missing.join(", ")));
    view.append(note);
  }
  const since=validation.start?t("Since "+validation.start+". ","自 "+validation.start+" 起，"):"";
  view.append(make("small",since+t(
    "Scores are recorded before the next open. Returns start at the next close. Return windows can overlap.",
    "只計下次開盤前收到的分數。報酬從下次收盤起算，期間可能重疊。")));
  if(paired.length)view.append(make("small",t("Matched dates have a return and all three estimates.",
    "可比較的日期都有結算報酬和三種預估。")));
  return {view,verdict:t(settled.length+" settled","已結算 "+settled.length+" 筆")};
}
function predictionHistory(m,study,validation){
  if(!study || study.calibration!==m.calibration?.sha256 || !Number.isInteger(study.n))return;
  const {ic,ic_ci95:icCI,low_minus_high_pp:spread,spread_ci95_pp:spreadCI}=study;
  if(![icCI,spreadCI].every(ci=>Array.isArray(ci) && ci.length===2 && ci.every(num)) || !num(ic) || !num(spread))return;
  const signed=(x,n)=>(x>0?"+":"")+x.toFixed(n);
  const range=(ci,n)=>ci.map(x=>signed(x,n)).join(" … ");
  const box=make("div","");
  box.id="prediction-history";
  const verdict=spreadCI[0]<=0 && spreadCI[1]>=0?t("Inconclusive","證據不足"):t("View results","查看結果");
  const n=study.n.toLocaleString(zh?"zh-TW":"en");
  box.replaceChildren(make("strong",t("Do lower scores precede higher returns?","低分之後，報酬比較高嗎？")),
    make("p",t("We compared the average 20-session returns after the lowest and highest 20% of scores. Returns start at the next close.",
      "我們比較最低和最高兩成分數的平均報酬，從下一個交易日收盤起算 20 個交易日。")));
  if(spreadCI[0]<=0 && spreadCI[1]>=0){
    box.append(make("p",t("The gap could go either way. The 95% interval includes zero.","報酬差的 95% 信賴區間包含零，兩組誰表現較好還沒有定論。")));
  }
  table(box,[t("Measure","統計量"),t("Estimate","估計值"),t("95% interval","95% 信賴區間")],[
    [t("Low minus high (pp)","低減高（百分點）"),signed(spread,2),range(spreadCI,2)],
    [t("Rank correlation","排名相關"),signed(ic,3),range(icCI,3)]]);
  box.append(make("small",t(
    n+" dates, Jan 2022 to 10 Sep 2026. Replayed with the current formula. Quarterly cutoffs use only completed past returns. Overlapping windows, 1,600 resamples in 42-session blocks. Chart returns start at the selected close.",
    "2022 年 1 月至 2026 年 9 月 10 日，共 "+n+" 個訊號日。用現行公式回算，每季只依先前已到期的紀錄分組。報酬期間重疊，以 42 個交易日為一組重抽 1,600 次。走勢圖從所選日收盤起算。")));
  if(validation){
    const extra=validation.heat?.markets?.[key]?.audit;
    if(extra){
      box.append(make("strong",t("Does heat add to trend and volatility?","已知漲跌與波動，熱度還有幫助嗎？")),
        make("p",t("Change in accuracy (MAE reduction) ","平均絕對誤差改善量 ")+signed(extra.gain.price,3)+
          t(" pp. Adjusted interval "," 個百分點。多重比較校正區間 ")+range(extra.intervals["42"].price.family_ci,2)),
        make("small",t("Adding heat can increase error. Negative values mean worse performance.",
          "改善量為負，代表加入熱度後誤差變大。")));
    }
    const comparison=validation.comparison?.markets?.[key];
    const error=comparison?.mae;
    if(num(error?.scaled) && num(error?.baseline) && Array.isArray(error.ci95_pp) && error.ci95_pp.length===2 && error.ci95_pp.every(num)){
      box.append(make("strong",t("Can volatility improve the estimate?","考慮波動後，預測有比較準嗎？")));
      box.append(make("p",t("Mean absolute error over "+comparison.n+" days (percentage points). Historical median ",
        "回測 "+comparison.n+" 個訊號日，平均絕對誤差愈小愈好。歷史中位數為 ")+error.baseline.toFixed(2)+
        t(", volatility model ","，波動模型為 ")+error.scaled.toFixed(2)+t(". 95% interval for improvement "," 個百分點。改善量的 95% 區間為 ")+range(error.ci95_pp,2)+
        (error.ci95_pp[0]<=0 && error.ci95_pp[1]>=0?t(". No clear advantage.","，尚無明確優勢。"):"")));
    }
    box.append(make("small",t("Price heat is not a probability or a trading recommendation.","價格熱度無法直接換算成上漲機率，也不代表買賣建議。")));
  }
  return {view:box,verdict};
}
function renderPrediction(m,study,validation){
  const live=forwardCheck(m,validation), past=predictionHistory(m,study,validation);
  const box=byId("comparison"), verdict=byId("verdict"), section=byId("prediction");
  box.replaceChildren();
  verdict.textContent="";
  section.hidden=!live && !past;
  if(section.hidden)return;
  if(live && past){
    const actions=make("div","");
    actions.className="prediction-views";
    actions.setAttribute("role","group");
    actions.setAttribute("aria-label",t("Return evidence","報酬檢驗方式"));
    const choices=[live,past];
    const buttons=choices.map(({view},i)=>{
      const label=i?t("Backtest","歷史回測"):t("Forward check","前瞻追蹤");
      const button=make("button",label);
      button.type="button";
      button.setAttribute("aria-controls",view.id);
      button.addEventListener("click",()=>show(i));
      return button;
    });
    function show(selected){
      choices.forEach(({view},i)=>{
        view.hidden=i!==selected;
        buttons[i].setAttribute("aria-pressed",String(i===selected));
      });
      verdict.textContent=choices[selected].verdict;
    }
    actions.append(...buttons);
    box.append(actions,live.view,past.view);
    show(0);
  }else{
    const only=live||past;
    if(validation && !live)box.append(make("small",t("Forward records unavailable.","前瞻資料暫缺。")));
    verdict.textContent=only.verdict;
    box.append(only.view);
  }
  if(location.hash==="#prediction"){
    section.open=true;
    section.scrollIntoView({block:"start"});
  }
}
function setupDownloads(m,extension,releaseDir,version){
  const observations=safeAssetName(extension?.observations_csv), candidateBundle=safeAssetName(extension?.bundle), bundle=candidateBundle?.toLowerCase().endsWith(".zip")?candidateBundle:null;
  const observationURL=observations?"data/"+releaseDir+observations:null;
  const bundleURL=bundle?"data/"+releaseDir+bundle:null;
  const button=byId("download-observations"), bundleLink=byId("download-bundle"), analogue=byId("download-analogue"), note=byId("download-note");
  button.onclick=null;bundleLink.hidden=true;bundleLink.removeAttribute("href");
  byId("download-market").textContent=key.toUpperCase();
  if(bundleURL){bundleLink.href=bundleURL;bundleLink.download=bundle;bundleLink.hidden=false;}
  analogue.disabled=!m.analytics;
  analogue.onclick=()=>{
    const payload={market:key,date_range:{start:byId("range-start").value,end:byId("range-end").value},release_version:version,analytics:m.analytics||null};
    saveBlob(JSON.stringify(payload,null,2),"application/json",`moodring-${key}-analogue-${version}.json`);
  };
  if(!observationURL){
    note.textContent=t("Filtered CSV is unavailable for this release.","本版暫無可篩選的 CSV。");
    return;
  }
  button.disabled=false;
  note.textContent="";
  button.onclick=async()=>{
    const start=byId("range-start").value,end=byId("range-end").value;
    if(!start || !end || start>end){note.textContent=t("Choose both dates, with the start on or before the end.","請填起迄日，起日需早於或等於迄日。");return;}
    button.disabled=true;
    try{
      const rows=parseCSV(await getText(observationURL)),header=rows[0]||[],marketColumn=header.indexOf("market"),dateColumn=header.indexOf("session_date");
      if(marketColumn<0 || dateColumn<0)throw Error("invalid observations schema");
      const filtered=rows.slice(1).filter(row=>String(row[marketColumn]).toLowerCase()===key && row[dateColumn]>=start && row[dateColumn]<=end);
      const output=[header,...filtered].map(row=>row.map(csvCell).join(",")).join("\r\n")+"\r\n";
      saveBlob("\uFEFF"+output,"text/csv;charset=utf-8",`moodring-${key}-${start}-${end}-${version}.csv`);
      note.textContent=t("Exported "+filtered.length+" rows.","已匯出 "+filtered.length+" 筆。");
    }catch(e){note.textContent=t("Download failed. Try again.","下載失敗，請重試。");}
    finally{button.disabled=false;}
  };
}
function applyEnhancements(m,ptr,extension,health,releaseDir){
  currentSnapshots=extension?.snapshots?.[key]||{};
  renderQuote(m,currentSnapshots[m.observed_date]);
  renderCoverage(m,health);
  for(const row of extension?.trends?.[key]?.rows||[]){
    if(row.score_status==="recomputed" && health?.recent?.missing_dates?.includes(row.date)){
      detail(t("Recalculated later","事後重算"),row.date+" · "+fmt(row.score)+t(" · Excluded from forward check"," · 不列入前瞻"));
    }
  }
  renderScoreDelta(m,currentSnapshots);
  renderTrend(m.trend,m.observed_date,extension?.trends?.[key]);
  if(extension?.local_trend_sha256?.[key]){
    optionalJSON("data/local-history/"+key+".json").then(local=>{
      if(local?.version===ptr.version && marketTrendData(local.trend))renderTrend(m.trend,m.observed_date,local.trend);
    });
  }
  renderContext(extension);setupDownloads(m,extension,releaseDir,ptr.version);
  renderFreshness(m,health);
  if(health?.reason){
    const attempt=Number.isFinite(Date.parse(health.last_attempt_at))?" · "+marketTime(health.last_attempt_at,m.source.timezone||"UTC"):"";
    detail(t("Release health","版本狀態"),String(health.reason)+attempt);
  }
}
function canvasContext(canvas, width, height) {
  const density=window.devicePixelRatio || 1;
  canvas.width=Math.round(width*density);
  canvas.height=Math.round(height*density);
  const ctx=canvas.getContext("2d");
  ctx.scale(density,density);
  return ctx;
}

function renderThermometer(score) {
  const canvas=byId("scale");
  function paint() {
    const width=canvas.clientWidth, height=canvas.clientHeight;
    if(width<=8 || height<=8) return;
    const ctx=canvasContext(canvas,width,height);
    const x=n=>6+(width-12)*n/100,mid=height/2,active=bands.findLast(b=>score>=b.start);
    for(const [i,band] of bands.entries()){
      ctx.fillStyle=band===active?"#f2ba75":"#46515f";
      ctx.fillRect(x(band.start)+1,mid-2,x(bands[i+1]?.start??100)-x(band.start)-2,4);
    }
    ctx.fillStyle="#161b22";
    ctx.beginPath();ctx.arc(x(score),mid,6,0,2*Math.PI);ctx.fill();
    ctx.fillStyle="#f2ba75";
    ctx.beginPath();ctx.arc(x(score),mid,4,0,2*Math.PI);ctx.fill();
  }
  new ResizeObserver(paint).observe(canvas);
  paint();
}

const trendView={listeners:false,observer:null,choose:null,paint:null,interaction:null,rangeStart:null,rangeEnd:null,period:12};
const trendPeriods=[[3,t("3M","近3月")],[12,t("1Y","1年")],[36,t("3Y","3年")],[0,t("All","全部")]];
const trendColors={text:"#a6b0bd",grid:"#30363d",card:"#161b22",score:"#f2ba75",archive:"#d4b38f",price:"#86bff1",marker:"#e6edf3"};
const trendStatuses=new Set(["verified","original","archived","recomputed","conflict","missing"]);
const isTrendScore=value=>num(value) && value>=0 && value<=100;
const isMissingTrendScore=status=>status==="missing" || status==="conflict";
const isOriginalTrendScore=status=>status==="verified" || status==="original";
const isChartDate=value=>typeof value==="string" && /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(Date.parse(value+"T00:00:00Z"));
function marketTrendData(trend){
  if(!trend || typeof trend!=="object" || !Array.isArray(trend.rows))return null;
  const sourceURL=safeURL(trend.source_url);
  if(!sourceURL || !trend.rows.length) return null;
  const suppliedName=typeof trend.series_name==="string"?trend.series_name.trim():"";
  const seriesName=key==="tw" && (!suppliedName || suppliedName==="TAIEX")?t("TAIEX","加權指數"):suppliedName;
  const closeLabel=seriesName?seriesName+(key==="us"?t(" adjusted close","調整後收盤"):t(" close","收盤")):t("Market close","市場收盤");
  const rows=[];
  for(const row of trend.rows){
    if(!row || typeof row!=="object")return null;
    const indexClose=Object.hasOwn(row,"index_close")?row.index_close:row.taiex_close;
    if(!isChartDate(row.date) ||
       !(row.score===null || isTrendScore(row.score)) ||
       !(indexClose===null || num(indexClose) && indexClose>0) ||
       !trendStatuses.has(row.score_status)) return null;
    if(isMissingTrendScore(row.score_status)!==(row.score===null)) return null;
    if(row.recomputed_score!=null && !isTrendScore(row.recomputed_score)) return null;
    if(row.original_score!=null && (!isTrendScore(row.original_score) || row.original_score!==row.score || !isOriginalTrendScore(row.score_status))) return null;
    if(row.price_status!=null && (row.price_status==="missing")!==(indexClose===null))return null;
    if(rows.length && row.date<=rows.at(-1).date) return null;
    const realized=indexClose!==null && row.forward_20d_status==="realized" && num(row.forward_20d_pct) &&
      isChartDate(row.forward_20d_end) && row.forward_20d_end>row.date;
    const pending=row.forward_20d_status==="pending" && row.forward_20d_pct==null;
    const peak=realized && num(row.peak_20d_pct) && row.peak_20d_pct>=row.forward_20d_pct &&
      isChartDate(row.peak_20d_date) && row.peak_20d_date>row.date && row.peak_20d_date<=row.forward_20d_end;
    rows.push({date:row.date,score:row.score,indexClose,status:row.score_status,sourceURL:safeURL(row.index_close_source_url),
      returnStatus:realized?"realized":pending?"pending":"unavailable",
      returnPct:realized?row.forward_20d_pct:null,returnEnd:realized?row.forward_20d_end:null,
      peakPct:peak?row.peak_20d_pct:null,peakDate:peak?row.peak_20d_date:null});
  }
  return {rows,sourceURL,closeLabel,hasPeak:rows.some(point=>point.peakPct!==null)};
}
function priceText(value){
  return num(value)?value.toLocaleString(zh?"zh-TW":"en-US",{minimumFractionDigits:2, maximumFractionDigits:2}):"—";
}
function priceTickText(value){
  return Math.round(value).toLocaleString(zh?"zh-TW":"en-US");
}
function updateTrendPeriods(official, points, releaseDate, marketTrend){
  const group=byId("trend-periods");
  if(!official){group.hidden=true;return;}
  if(!group.childElementCount){
    for(const [months,label] of trendPeriods){
      const button=make("button",label);
      button.type="button";
      button.dataset.months=months;
      group.append(button);
    }
  }
  group.hidden=false;
  for(const button of group.children){
    const months=Number(button.dataset.months);
    button.setAttribute("aria-pressed",String(months===trendView.period));
    button.onclick=()=>{
      if(months===trendView.period)return;
      trendView.period=months;
      renderTrend(points,releaseDate,marketTrend);
    };
  }
}
function trendPeriodRows(rows, months){
  if(!months)return rows;
  const cutoff=new Date(rows.at(-1).date+"T00:00:00Z");
  const day=cutoff.getUTCDate();
  cutoff.setUTCDate(1);
  cutoff.setUTCMonth(cutoff.getUTCMonth()-months);
  const lastDay=new Date(Date.UTC(cutoff.getUTCFullYear(),cutoff.getUTCMonth()+1,0)).getUTCDate();
  cutoff.setUTCDate(Math.min(day,lastDay));
  const first=cutoff.toISOString().slice(0,10);
  return rows.filter(row=>row.date>=first);
}
const archiveLabel=t("Archive","舊檔");
const archiveNote=t("Archived scores may use a different formula or observation time.","舊檔分數的算法或採計時間可能不同。");
function trendScoreText(point){
  const score=fmt(point.score);
  switch(point.status){
    case "archived":return score+" · "+archiveLabel;
    case "original":return score+t(" · Original"," · 原值");
    case "recomputed":return score+t(" · Recalculated"," · 重算");
    case "conflict":return t("Disputed","有爭議");
    default:return score;
  }
}
function renderTrendLegend(official,hasArchive){
  let legend=byId("trend-legend");
  if(!official){if(legend)legend.hidden=true;return;}
  if(!legend){
    legend=make("ul","");
    legend.id="trend-legend";
    byId("history-controls").append(legend);
  }
  legend.replaceChildren();
  function item(style,label,description){
    const entry=make("li",label);
    entry.dataset.style=style;
    if(description)entry.title=description;
    legend.append(entry);
  }
  item("score",t("Heat","熱度"));
  if(hasArchive)item("archive",archiveLabel,archiveNote);
  item("price",key==="us"?t("Adj. close","調整後收盤"):t("Close","收盤"),official.closeLabel);
  legend.hidden=false;
}
function actualReturnText(point,value=point.returnPct){
  if(num(value))return percent(value);
  return point.returnStatus==="pending"?t("Not yet due","未到期"):"—";
}
const actualReturnLabel=t("Actual return after 20 sessions","20 個交易日後實際報酬");
const peakReturnLabel=t("Peak closing return within 20 sessions","20 個交易日內最高收盤報酬");
function renderTrendDetail(point, official){
  const box=byId("snapshot-detail");
  if(point.status==="verified"){
    renderSnapshotDetail(point.date,point.score,currentSnapshots);
  }else{
    box.replaceChildren();delete box.dataset.evidence;
    box.append(make("strong",point.date));
    if(point.status==="archived"){
      box.append(make("p",archiveNote));
    }else if(point.status==="conflict"){
      box.append(make("p",t("Saved scores disagree. This date is left blank.","當天的分數紀錄互相衝突，保留空白。")));
    }else if(point.status==="recomputed"){
      box.append(make("p",t("This score was calculated later from historical data.","這筆分數由歷史資料補算。")));
    }else if(isMissingTrendScore(point.status)){
      box.append(make("p",t("No score is available for this date.","暫無當天的價格熱度分數。")));
    }
  }
  box.append(make("p",actualReturnLabel+" · "+actualReturnText(point)+(point.returnEnd?" · "+point.returnEnd:"")));
  if(official.hasPeak)box.append(make("p",peakReturnLabel+" · "+actualReturnText(point,point.peakPct)+(point.peakDate?" · "+point.peakDate:"")));
  box.append(make("p",t("These returns start at the selected close. Forward tests start at the next session’s close.",
    "這裡從所選日期收盤起算。前瞻檢驗從下一個交易日收盤起算。")));
}
function renderTrend(points, releaseDate, marketTrend) {
  const fallback=points.filter(p=>num(p.score) && p.score>=0 && p.score<=100 && Number.isFinite(Date.parse(p.date)))
    .sort((a,b)=>Date.parse(a.date)-Date.parse(b.date)).map(p=>({...p,status:"verified",indexClose:null}));
  const official=marketTrendData(marketTrend),data=official?trendPeriodRows(official.rows,trendView.period):fallback;
  const canvas=byId("trend"), select=byId("history-date");
  const previous=byId("history-prev"), next=byId("history-next");
  const caption=byId("trend-caption"), controls=byId("history-controls");
  const tooltip=byId("history-tooltip"), crosshair=byId("history-crosshair");
  tooltip.hidden=true;
  crosshair.hidden=true;
  trendView.interaction=null;
  caption.classList.toggle("sr-only",Boolean(official));
  controls.toggleAttribute("data-interactive",Boolean(official));
  byId("history-readout").hidden=Boolean(official);
  if(official){
    canvas.tabIndex=0;
    canvas.setAttribute("aria-describedby","trend-keyboard-help");
  }else{
    canvas.removeAttribute("tabindex");
    canvas.removeAttribute("aria-describedby");
  }
  updateTrendPeriods(official,points,releaseDate,marketTrend);
  const archived=data.filter(point=>point.status==="archived").length;
  renderTrendLegend(official,archived>0);
  if(!data.length){
    caption.textContent=t("No dated observations.","沒有可核對日期的觀測。");
    byId("trend-data").parentElement.hidden=true;return;
  }
  const previousDate=select.value;
  const count=new Intl.NumberFormat(zh?"zh-TW":"en-US");
  const coverage=[count.format(data.length)+(official?t(" trading days"," 個交易日"):t(" observations"," 筆觀測"))];
  const trendSource=byId("trend-source");
  trendSource.hidden=!official;
  if(official){
    trendSource.href=official.sourceURL;
    const gaps=data.filter(point=>point.score===null).length;
    const priceGaps=data.filter(point=>point.indexClose===null).length;
    const reconstructed=data.filter(point=>point.status==="recomputed").length;
    if(gaps)coverage.push(count.format(gaps)+t(gaps===1?" missing or disputed score":" missing or disputed scores"," 天分數缺漏或不一致"));
    if(priceGaps)coverage.push(count.format(priceGaps)+t(priceGaps===1?" missing close":" missing closes"," 天缺少收盤價"));
    if(reconstructed)coverage.push(count.format(reconstructed)+t(" recalculated later"," 天事後重算"));
    caption.classList.toggle("sr-only",!(gaps || priceGaps || reconstructed));
    trendSource.textContent=t("Price source","收盤價來源");
    byId("history-price-label").textContent=official.closeLabel;
    byId("history-tooltip-price-label").textContent=official.closeLabel;
    byId("history-tooltip-peak-label").hidden=!official.hasPeak;
    byId("history-tooltip-peak").hidden=!official.hasPeak;
  }
  caption.textContent=(official && coverage.length>1?coverage.slice(1):coverage).join(" · ");
  if(archived)coverage.push(count.format(archived)+t(" archived scores. "," 天舊檔。")+archiveNote);
  const accessibleCaption=data[0].date+" – "+data.at(-1).date+" · "+coverage.join(" · ");
  const expandedCoverage=byId("trend-coverage");
  expandedCoverage.hidden=!official;
  expandedCoverage.textContent=accessibleCaption;
  canvas.setAttribute("aria-label",accessibleCaption+(official?t(
    ". Left axis shows price heat from 0 to 100. Right axis shows "+official.closeLabel+". Open the table for daily values.",
    "。左軸為價格熱度 0–100，右軸為"+official.closeLabel+"。下方可展開逐日數值。"
  ) : t(". Dates and scores in table below.","。下方可展開逐筆資料。")));
  controls.hidden=false;
  const options=document.createDocumentFragment();
  data.forEach(point=>options.append(new Option(point.date,point.date)));
  select.replaceChildren(options);
  const rangeStart=byId("range-start"),rangeEnd=byId("range-end");
  const rangeChanged=trendView.rangeStart!==null && (rangeStart.value!==trendView.rangeStart || rangeEnd.value!==trendView.rangeEnd);
  if(!rangeChanged){
    const downloadData=official?official.rows:data;
    rangeStart.value=downloadData[0].date;
    rangeEnd.value=downloadData.at(-1).date;
    trendView.rangeStart=rangeStart.value;
    trendView.rangeEnd=rangeEnd.value;
  }
  let index=data.length-1;
  let tipIndex=null, pinned=false;
  const leftInset=29, rightInset=official?55:8;
  const plotX=(i,width)=>{
    const span=width-leftInset-rightInset;
    return data.length===1?leftInset+span/2:leftInset+span*i/(data.length-1);
  };
  const times=official?[]:data.map(p=>Date.parse(p.date)), start=times[0], end=times.at(-1);
  const prices=data.map(p=>p.indexClose).filter(num),priceMin=prices.length?Math.min(...prices):0,priceMax=prices.length?Math.max(...prices):0;
  const pricePadding=priceMax===priceMin?Math.max(priceMax*.02,1):(priceMax-priceMin)*.08;
  const priceLow=priceMin-pricePadding,priceHigh=priceMax+pricePadding;
  function paint(){
    const width=canvas.clientWidth, height=canvas.clientHeight;
    if(!width || !height) return;
    const ctx=canvasContext(canvas,width,height);
    const left=leftInset, right=width-rightInset, top=official?16:10, bottom=height-23;
    const x=i=>official?plotX(i,width):start===end?(left+right)/2:left+(right-left)*(times[i]-start)/(end-start);
    const y=n=>bottom-(bottom-top)*n/100;
    const priceY=n=>bottom-(bottom-top)*(n-priceLow)/(priceHigh-priceLow);
    ctx.font="11px Consolas, monospace";ctx.fillStyle=trendColors.text;ctx.textBaseline="middle";
    for(const n of [0,50,100]){
      ctx.strokeStyle=trendColors.grid;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(left,y(n));ctx.lineTo(right,y(n));ctx.stroke();ctx.fillText(n,0,y(n));
    }
    // Never join a legacy series to a current score, even on adjacent dates.
    const dense=official && data.length>(right-left)/5;
    function plotHeat(legacy){
      const belongs=p=>num(p?.score) && (p.status==="archived")===legacy;
      const connected=i=>belongs(data[i-1]) && belongs(data[i]) &&
        data[i-1].status!=="recomputed" && data[i].status!=="recomputed" &&
        (official || times[i]-times[i-1]<=7*86400000);
      ctx.strokeStyle=ctx.fillStyle=legacy?trendColors.archive:trendColors.score;
      ctx.lineWidth=2;
      ctx.setLineDash(legacy?[2,3]:[]);
      ctx.beginPath();
      data.forEach((point,i)=>{
        if(!belongs(point))return;
        if(connected(i))ctx.lineTo(x(i),y(point.score));
        else ctx.moveTo(x(i),y(point.score));
      });
      ctx.stroke();
      ctx.setLineDash([]);
      data.forEach((point,i)=>{
        if(!belongs(point))return;
        if((dense || legacy) && (connected(i) || connected(i+1)))return;
        ctx.beginPath();ctx.arc(x(i),y(point.score),2,0,2*Math.PI);ctx.fill();
      });
    }
    if(archived)plotHeat(true);
    plotHeat(false);
    if(official && prices.length){
      ctx.strokeStyle=trendColors.price;ctx.lineWidth=1.5;ctx.setLineDash([5,4]);ctx.beginPath();let prior=false;
      data.forEach((point,i)=>{const present=num(point.indexClose);if(present){if(prior)ctx.lineTo(x(i),priceY(point.indexClose));else ctx.moveTo(x(i),priceY(point.indexClose));}prior=present;});ctx.stroke();ctx.setLineDash([]);
      ctx.fillStyle=trendColors.price;ctx.textAlign="right";for(const n of [priceLow,(priceLow+priceHigh)/2,priceHigh])ctx.fillText(priceTickText(n),width-2,priceY(n));
      ctx.textAlign="left";
    }
    if(!official){
      const selectedX=x(index), selected=data[index];
      ctx.strokeStyle=trendColors.marker;ctx.fillStyle=trendColors.marker;ctx.lineWidth=1.5;ctx.setLineDash([3,3]);
      ctx.beginPath();ctx.moveTo(selectedX,top);ctx.lineTo(selectedX,bottom);ctx.stroke();ctx.setLineDash([]);
      if(num(selected.score)){ctx.beginPath();ctx.arc(selectedX,y(selected.score),4,0,2*Math.PI);ctx.fill();ctx.strokeStyle=trendColors.card;ctx.stroke();}
    }
    ctx.fillStyle=trendColors.text;ctx.textBaseline="bottom";ctx.fillText(data[0].date,left,height);
    if(data.length>1){ctx.textAlign="right";ctx.fillText(data.at(-1).date,right,height);}
    if(tipIndex!==null)placeTip();
  }
  function placeTip(){
    const width=canvas.clientWidth;
    const x=plotX(tipIndex,width);
    crosshair.style.left=x+"px";
    const boxWidth=tooltip.offsetWidth;
    const side=x+12+boxWidth<=width-4?x+12:x-12-boxWidth;
    tooltip.style.left=Math.max(4,Math.min(side,width-boxWidth-4))+"px";
  }
  function showTip(i){
    if(tipIndex===i)return;
    tipIndex=i;
    const point=data[i], dateLabel=byId("history-tooltip-date");
    dateLabel.dateTime=point.date;
    dateLabel.textContent=point.date;
    byId("history-tooltip-score").textContent=trendScoreText(point);
    byId("history-tooltip-price").textContent=priceText(point.indexClose);
    byId("history-tooltip-return").textContent=actualReturnText(point);
    byId("history-tooltip-peak").textContent=actualReturnText(point,point.peakPct);
    tooltip.dataset.date=point.date;
    tooltip.dataset.scoreStatus=point.status;
    tooltip.dataset.returnStatus=point.returnStatus;
    tooltip.hidden=false;
    crosshair.hidden=false;
    placeTip();
  }
  function dismissTip(){
    tipIndex=null;
    pinned=false;
    tooltip.hidden=true;
    crosshair.hidden=true;
  }
  function pointAt(clientX){
    const rect=canvas.getBoundingClientRect(), width=canvas.clientWidth;
    const ratio=((clientX-rect.left)*width/rect.width-leftInset)/(width-leftInset-rightInset);
    return Math.max(0,Math.min(data.length-1,Math.round(ratio*(data.length-1))));
  }
  function choose(i,show=false){
    index=Math.max(0,Math.min(i,data.length-1));const point=data[index];
    select.selectedIndex=index;previous.disabled=index===0;next.disabled=index===data.length-1;
    const mood=num(point.score)?moodFor(point.score):"";
    byId("history-score").textContent=fmt(point.score);
    byId("history-mood").textContent=mood;
    byId("history-mood").hidden=!mood;
    byId("history-price-box").hidden=!official;
    byId("history-price").textContent=priceText(point.indexClose);
    const close=official?official.closeLabel+" "+priceText(point.indexClose):"";
    if(show || !official){
      const realized=official?actualReturnLabel+" "+actualReturnText(point):"";
      const peak=official?.hasPeak?peakReturnLabel+" "+actualReturnText(point,point.peakPct):"";
      byId("history-announced-date").textContent=[
        point.date, t("Price heat ","價格熱度 ")+trendScoreText(point),close,realized,peak
      ].filter(Boolean).join(" · ");
    }
    if(official){
      trendSource.href=point.sourceURL||official.sourceURL;
      renderTrendDetail(point,official);
      if(show){pinned=true;showTip(index);}
    }else{
      renderSnapshotDetail(point.date,point.score,currentSnapshots);
      paint();
    }
  }
  trendView.choose=choose;trendView.paint=paint;
  if(official)trendView.interaction={
    move:event=>{
      if(!event.buttons && (event.pointerType==="mouse" || event.pointerType==="pen")){
        showTip(pointAt(event.clientX));
      }
    },
    leave:()=>{if(pinned)showTip(index);else dismissTip();},
    click:event=>{
      if(event.detail<=0)return;
      const selected=pointAt(event.clientX);
      if(pinned && selected===index)dismissTip();
      else choose(selected,true);
    },
    keyboard:event=>{
      if(!["ArrowLeft","ArrowRight","Enter"," "].includes(event.key))return;
      event.preventDefault();
      const step=event.key==="ArrowLeft"?-1:event.key==="ArrowRight"?1:0;
      choose(index+step,true);
    },
    dismiss:dismissTip
  };
  if(!trendView.listeners){
    select.addEventListener("change",()=>trendView.choose(select.selectedIndex,true));
    previous.addEventListener("click",()=>trendView.choose(select.selectedIndex-1,true));
    next.addEventListener("click",()=>trendView.choose(select.selectedIndex+1,true));
    canvas.addEventListener("pointermove",event=>trendView.interaction?.move(event));
    const plot=canvas.parentElement;
    plot.addEventListener("pointerleave",()=>trendView.interaction?.leave());
    canvas.addEventListener("click",event=>trendView.interaction?.click(event));
    tooltip.addEventListener("click",()=>trendView.interaction?.dismiss());
    canvas.addEventListener("keydown",event=>trendView.interaction?.keyboard(event));
    document.addEventListener("pointerdown",event=>{
      if(!plot.contains(event.target))trendView.interaction?.dismiss();
    });
    document.addEventListener("keydown",event=>{if(event.key==="Escape")trendView.interaction?.dismiss();});
    trendView.listeners=true;
  }
  const latest=data.findIndex(p=>p.date===releaseDate);
  const preserved=data.findIndex(p=>p.date===previousDate);choose(preserved>=0?preserved:latest<0?data.length-1:latest);
  if(official)paint();
  if(!trendView.observer){trendView.observer=new ResizeObserver(()=>trendView.paint?.());trendView.observer.observe(canvas);}
  const target=byId("trend-data"),details=target.parentElement;
  target.replaceChildren();
  details.hidden=false;
  function renderTable(){
    if(target.childElementCount)return;
    if(official)table(target,[t("Date","日期"),t("Price heat","價格熱度"),official.closeLabel],data.slice().reverse().map(p=>[p.date,trendScoreText(p),priceText(p.indexClose)]));
    else table(target,[t("Date","日期"),t("Base score","基礎分數")],data.slice().reverse().map(p=>[p.date,fmt(p.score)]));
  }
  details.ontoggle=()=>{if(details.open)renderTable();};
  if(data.length<=366 || details.open)renderTable();
}
function matchingLaterAudit(m,version){
  const block=byId("later-price-checks");
  if(!block || block.type!=="application/json") return null;
  let bundle;
  try {bundle=JSON.parse(block.textContent);} catch {return null;}
  const row=bundle?.markets?.[key];
  const audited=Date.parse(row?.audited_at);
  if(bundle?.version!==version || bundle?.language!==document.documentElement.lang || row?.market!==key ||
     !num(row.score) || row.score!==m.score || !row.observed_date || row.observed_date!==m.observed_date ||
     !row.archive_commit || row.archive_commit!==m.archive_commit || row.available_at!==m.available_at ||
     !(audited>Date.parse(m.available_at) && Date.now()>audited) ||
     typeof row.copy!=="string" || !row.copy.trim()) return null;
  return row;
}
function laterAuditDisclosure(audit){
  const panel=document.createElement("details");
  panel.id="later-price-audit";
  panel.append(make("summary",t("Show the later price check here","在這裡看事後核價")));
  const when=new Date(audit.audited_at).toISOString().slice(0,19).replace("T"," ")+" UTC";
  const time=make("time",when);
  time.dateTime=audit.audited_at;
  const stamp=make("small",t("20-trading-session returns · prices checked on ","20 個交易日報酬 · 起迄收盤核對於 "));
  stamp.append(time);
  const copy=make("p",audit.copy);copy.className="audit-copy";
  panel.append(stamp,copy);
  return panel;
}
function renderStats(m,version){
  const h=m.analytics,box=byId("stats");
  if(!h || !Number.isInteger(h.n) || h.query_score!==m.score){
    box.append(make("p",t("No matched historical study for this observation. Sample size unavailable.","此筆觀測尚無對應的歷史研究，樣本數未知。")));return;
  }
  if(h.study_kind!=="hosted_and_official_closes_v1"){
    box.append(make("strong",t("At release, the start and end prices were unverified","發布當時尚未核對起迄收盤")));
    box.append(make("p",t("The earlier archive found ","舊檔依分數篩出 ")+h.n+t(" non-overlapping matches. Their start and end prices had not been independently checked at the release time. Conditional returns are withheld."," 個互不重疊的類比。發布當時缺少獨立的起、迄收盤核對，因此此處暫不顯示條件報酬。")));
    const audit=matchingLaterAudit(m,version);
    if(audit) box.append(laterAuditDisclosure(audit));
    const link=make("a",audit?t("Sources and full price-check record","資料來源與完整查核紀錄"):t("See the subsequent price audit","查看後續的價格查核"));
    link.href=(zh?"evidence-tw.html":"evidence.html")+(audit?"#analogues-"+key:"");
    box.append(link);return;
  }
  box.append(make("strong",h.n+t(" non-overlapping analogues"," 個互不重疊的類比")));
  if(h.as_of)box.append(make("small",t("Historical archive through ","歷史樣本封存至 ")+fmtDateTime(h.as_of)));
  box.append(make("p",t("Within five score points. Both archived endpoints, 20 local sessions apart, match official closing values. Each endpoint has a timestamped Pages build.","取分數相差五分以內的舊觀測。起迄相隔 20 個當地交易日，兩端價格均吻合官方收盤，也都有可查建置時間的版本。")));
  if(!h.n){box.append(make("p",t("No archived examples meet the as-of and maturity checks. The mean and interval are unavailable.","目前沒有通過當時可用性與報酬到期檢查的樣本，無法估計平均值與區間。")));return;}
  box.append(make("b",(h.n===1?t("Return in the single episode ","唯一一筆的報酬 "):t("Mean return ","平均報酬 "))+percent(h.mean_return_pct)));
  if(h.n>1 && num(h.quantiles?.p25) && num(h.quantiles?.p75)) box.append(make("p",t("Middle 50% of outcomes ","報酬中間 50% 範圍 ")+percent(h.quantiles.p25)+" – "+percent(h.quantiles.p75)));
  const ci=h.uncertainty||{};
  box.append(make("p",num(ci.mean_ci_low_pct)&&num(ci.mean_ci_high_pct)?t("95% interval for mean ","平均值 95% 區間 ")+percent(ci.mean_ci_low_pct)+" – "+percent(ci.mean_ci_high_pct):t("Too few independent episodes for a precise mean interval.","獨立行情段不足以估計精確的平均值區間。")));
  const details=document.createElement("details");details.append(make("summary",t("View matched dates","查看類比日期")));
  table(details,[t("Start → end","起日 → 迄日"),t("Score","分數"),t("20-session return","20 日報酬")],h.analogues.map(a=>[a.date+" → "+a.label_date,fmt(a.score),percent(a.return_pct)]));box.append(details);
}
function renderStudy(study){
  const box=byId("backtest");
  if(!study?.folds?.length){
    box.append(make("p",t("No archived walk-forward study is attached to this release.","這版資料尚無對應的分段回測。")));return;
  }
  box.append(make("p",t("Compare 20-session returns after low and high historical readings. Cutoffs use only the preceding training period.","比較歷史低分與高分之後 20 個交易日的平均報酬。各期分組門檻取自更早的訓練資料。")));
  for(const fold of study.folds){
    const el=document.createElement("details");
    const spread=fold.spread_pp;
    const signed=x=>num(x)?(x>0?"+":"")+x.toFixed(2):"—";
    el.append(make("summary",fold.start.slice(0,7)+" – "+fold.end.slice(0,7)+" · "+signed(spread)+t(" pp"," 個百分點")));
    const fmtCI=ci=>ci?.length===2?signed(ci[0])+" … "+signed(ci[1]):"—";
    table(el,[t("Measure","統計量"),t("Historical estimate","回測估計")],[
      [t("Valid observations","有效觀測"),String(fold.n)],
      [t("Low group ≤ ","低分組 ≤ ")+fmt(fold.low_cut),percent(fold.low_mean_pct)+" (n="+fold.low_n+")"],
      [t("High group ≥ ","高分組 ≥ ")+fmt(fold.high_cut),percent(fold.high_mean_pct)+" (n="+fold.high_n+")"],
      [t("Low minus high · 95% interval (pp)","低減高 · 95% 區間（百分點）"),fmtCI(fold.spread_ci)],
      [t("Signed Spearman IC · 95% interval","有號 Spearman IC · 95% 區間"),signed(fold.ic)+" ("+fmtCI(fold.ic_ci)+")"]
    ]);
    box.append(el);
  }
  const containsZero=study.folds.filter(f=>f.spread_ci?.[0]<=0 && f.spread_ci?.[1]>=0).length;
  box.append(make("p",containsZero===study.folds.length?t("Both return-spread intervals include zero. The direction of the difference remains uncertain.","兩段報酬差的區間都包含零，現有資料無法確定差異方向。"):t("Interpret each interval within its own evaluation period. Results can change across periods.","請按各期的區間解讀；不同時期的差異可能改變。")));
  box.append(make("small",t("20-session moving blocks · 1,000 resamples · ex-post price archive. Final period held out from ","20 日移動區塊 · 1,000 次重抽樣 · 事後封存價格。保留區間始於 ")+study.holdout_start));
}
function render(m,ptr,attempt,unknownAttempt,extension,health,dashboardURL,releaseDir){
  if(!num(m?.score)||m.score<0||m.score>100||!m.observed_date||!m.source?.provider||!Array.isArray(m.trend)||!Array.isArray(m.drivers))throw Error("invalid market record");
  byId("observation").hidden=false; byId("loading").hidden=true;
  byId("market-title").textContent=names[key];const labels=m.source.symbols||[m.source.symbol||key.toUpperCase()];
  const observationDate=byId("observation-date");
  observationDate.dateTime=m.observed_date;
  observationDate.replaceChildren(icon("calendar"),m.observed_date);
  byId("ticker").textContent=labels.join(" · ");
  byId("score").textContent=fmt(m.score);
  byId("score").toggleAttribute("data-max",fmt(m.score)==="100.0");
  byId("quick-download").hidden=false;
  byId("mood").textContent=moodFor(m.score);
  renderThermometer(m.score);
  currentSnapshots=extension?.snapshots?.[key]||{};
  renderScoreDelta(m,currentSnapshots);
  const verified=m.status==="verified"||m.status==="closed";
  renderFreshness(m,health);
  detail(t("Observation date","觀測日期"),m.observed_date+" · "+(m.source.timezone||"UTC"));
  detail(t("Data availability","資料時間"),marketTime(m.available_at,m.source.timezone||"UTC"));
  detail(t("Source","資料來源"),m.source.provider+" · "+labels.join(", ")).id="observation-source";
  if(health?.reason){const attempted=Number.isFinite(Date.parse(health.last_attempt_at))?" · "+marketTime(health.last_attempt_at,m.source.timezone||"UTC"):"";detail(t("Release health","版本狀態"),String(health.reason)+attempted);}
  // Dated correction for the specific archived input, verified against the issuer on 1 December.
  if(!verified && key==="us" && m.archive_commit==="09ef94a745c7f9730e31d244906a32982408df9d" && m.observed_date==="2026-11-30"){
    detail(t("1 Dec price check","12 月 1 日查核"),t("Archive $731.66 · official close $732.92","封存價 731.66 · 官方收盤 732.92 美元"));
  }
  if(m.intraday) detail(t("Session","交易時段"),t("Saved before local close","封存時當地尚未收盤"));
  if(unknownAttempt)alertText(t("Latest update status unavailable. Showing the saved release.","無法確認最近更新狀態，目前顯示已保存的版本。"));
  if(attempt && (attempt.base_version===ptr.version || attempt.previous_version===ptr.version || attempt.published_version===ptr.version)){
    if(attempt.status==="failed" && (!attempt.published_version || attempt.market_results?.[key]?.status==="failed")) {
      alertText(t("Update failed. Showing the saved reading.", "更新失敗，畫面沿用上次保存的觀測。"));
    }else if(attempt.status==="running") alertText(t("Update in progress. Showing the saved release.","更新進行中，目前顯示已保存的版本。"));
  }
  const legacy=num(m.old_headline)?t(" Earlier adjusted score: "," 舊版調整後的分數為 ")+fmt(m.old_headline)+t(".","。"):"";
  const highWindow=(key==="us"||key==="tw")
    ? t("The high uses closing prices from the past 90 calendar days.","近期高點取過去 90 個日曆日內的最高收盤價。")
    : t("The high uses up to 252 recent closes.","近期高點取最近最多 252 個交易日的最高收盤價。");
  byId("formula-note").textContent=t("Multiply each component score by its weight. Add the unrounded contributions, then round once. ","各項分數乘上權重，將未取位的分項貢獻加總後再四捨五入。")+highWindow+legacy;
  const contribution=d=>d.component*d.weight;
  const total=m.drivers.reduce((sum,d)=>sum+contribution(d),0);
  const largest=Math.max(...m.drivers.map(contribution));
  const leaders=m.drivers.filter(d=>contribution(d)===largest);
  if(leaders.length && largest>0){
    const labels=leaders.map(d=>driverNames[d.name]||d.name);
    const points=fmt(largest)+t(" points"," 分");
    byId("lead-section").hidden=false;
    byId("lead-driver").textContent=t("Largest contribution from "+labels.join(" and ")+" ("+points+(leaders.length>1?" each":"")+").",
      labels.join("、")+"貢獻最多，"+(leaders.length>1?"各":"共")+points+"。");
  }
  const short={rsi:t("RSI (14)","14 日 RSI"),vs_high:t("Close / high","收盤占高點"),momentum:t("20-day change","20 日漲跌")};
  for(const d of m.drivers){
    const raw=d.name==="momentum"?percent(d.value):fmt(d.value)+(d.name==="vs_high"?"%":"");
    const metric=make("div","");
    metric.append(make("span",short[d.name]||d.name),make("b",raw));
    metric.title=driverNames[d.name]||d.name;
    byId("indicators").append(metric);
    const el=make("div","");el.className="driver";
    const weight=(d.weight*100).toLocaleString(zh?"zh-TW":"en",{maximumFractionDigits:2})+"%";
    el.append(make("span",driverNames[d.name]||d.name),make("b",fmt(contribution(d))+t(" points"," 分")),
      make("small",t("Input ","原始值 ")+raw+t(" · score "," · 計分 ")+fmt(d.component)+" × "+weight));
    const meter=make("i","");meter.className="driver-meter";meter.setAttribute("aria-hidden","true");
    meter.style.setProperty("--share",(total?100*contribution(d)/total:0)+"%");el.append(meter);
    byId("drivers").append(el);
  }
  renderStudy(m.backtest);renderTrend(m.trend,m.observed_date);renderStats(m,ptr.version);
  renderContext(extension);setupDownloads(m,extension,releaseDir,ptr.version);
  byId("version").textContent=t("Data version ","資料版本 ")+ptr.version.slice(0,16);
  const legacyScores=safeDataPath(ptr.scores);
  byId("csv").href=legacyScores?"data/"+legacyScores:"data/"+releaseDir+"scores.csv";
  byId("json").href=dashboardURL;
}
async function get(path){
  const response=await fetch(path,{cache:"no-store",signal:AbortSignal.timeout(15000)});
  if(!response.ok)throw Error("HTTP "+response.status);return response.json();
}
async function getText(path){
  const response=await fetch(path,{cache:"no-store",signal:AbortSignal.timeout(15000)});
  if(!response.ok)throw Error("HTTP "+response.status);return response.text();
}
async function optionalJSON(path){try{return await get(path);}catch{return null;}}
function watchRelease(version,records,health){
  let checking=false;
  const banner=make("div","");
  banner.id="refresh-note";
  banner.setAttribute("role","status");
  banner.hidden=true;
  byId("observation").before(banner);
  async function check(){
    if(document.hidden || checking)return;
    checking=true;
    try{
      renderMarkets(records,health);
      renderFreshness(records[key],health[key]||{status:"unknown"});
      const [pointer,latest]=await Promise.all([optionalJSON("data/current.json"),optionalJSON("data/market-health.json")]);
      if(!pointer?.version || !latest?.markets || latest.version!==pointer.version){
        banner.textContent=t("Could not check for updates. Showing the saved reading.","暫時無法確認更新，顯示已保存的觀測。");
        banner.hidden=false;
        return;
      }
      const changed=Object.keys(names).some(code=>latest.markets[code]?.last_attempt_at!==health[code]?.last_attempt_at ||
        latest.markets[code]?.status!==health[code]?.status);
      if(pointer.version===version && !changed){
        banner.hidden=true;
        return;
      }
      const busy=scrollY>0 || document.querySelector('details[open],main :focus,.lab [aria-expanded="true"]') ||
        byId("history-date").selectedIndex<byId("history-date").options.length-1 || trendView.period!==12;
      if(!busy){
        location.reload();
        return;
      }
      const button=make("button",t("Load update","載入更新"));
      button.onclick=()=>location.reload();
      const notice=pointer.version===version
        ?t("Update status changed. ","更新狀態有變動。")
        :t("New version available. ","已有新版本。");
      banner.replaceChildren(notice,button);
      banner.hidden=false;
    }finally{
      checking=false;
    }
  }
  setInterval(check,5*60*1000);
  document.addEventListener("visibilitychange",check);
}
async function load(){
  try {
    const p=await get("data/current.json");
    if(typeof p.version!=="string" || !/^[a-z0-9_-]{1,128}$/i.test(p.version))throw Error("invalid pointer");
    const dashboardPath=safeDataPath(p.dashboard);
    if(!dashboardPath)throw Error("invalid dashboard path");
    const slash=dashboardPath.lastIndexOf("/"),releaseDir=slash<0?"":dashboardPath.slice(0,slash+1),dashboardURL="data/"+dashboardPath;
    const extensionPromise=optionalJSON("data/"+releaseDir+"v1.json"),healthPromise=optionalJSON("data/market-health.json");
    const [v,a]=await Promise.all([get(dashboardURL),get("data/update_status.json").then(data=>({data})).catch(()=>({unknown:true}))]);
    if(v.version!==p.version)throw Error("release version mismatch");
    const status=a.data;
    const attempts=status?.published_version===p.version?status.market_results||{}:{};
    renderMarkets(v.markets,attempts);
    const market=v.markets[key];
    render(market,p,status,a.unknown,null,attempts[key]||{status:"unknown"},dashboardURL,releaseDir);
    Promise.all([extensionPromise,healthPromise]).then(([extensionDoc,healthDoc])=>{
      const extension=extensionDoc && extensionDoc.version===p.version?extensionDoc:null;
      const health=healthDoc?.version===p.version?healthDoc.markets||{}:extension?.health||{};
      const combined={...attempts,...health};
      for(const code of Object.keys(attempts)){
        if(attempts[code].status==="failed")combined[code]=attempts[code];
      }
      renderMarkets(v.markets,combined);
      applyEnhancements(market,p,extension,combined[key]||{status:"unknown"},releaseDir);
      watchRelease(p.version,v.markets,combined);
      if(extension?.public_validation){
        const validation=extension.public_validation;
        renderPrediction(market,validation.price_study?.[key],validation);
        renderVolatility(market,validation,combined[key]);
        renderRetail(market,null,extension?.behavior?.[key]);
        renderLab(market,validation.heat?.markets?.[key]);
        renderNewsStudy(validation.news?.[key],validation.stress?.[key],validation.signals?.[key],key,
          validation.behavior?.[key],extension.behavior_observations);
      }else if(extension?.local_research_sha256){
        optionalJSON("data/local-research.json").then(overlay=>{
          const research=overlay?.version===p.version && overlay.research?.schema_version===1?overlay.research:null;
          renderRetail(market,research?.retail?.[key],extension?.behavior?.[key]);
          renderPrediction(market,research?.price_study?.[key]);
          renderRegimeResearch(market,research?.taiwan_regimes);
        });
      }else renderRetail(market,null,extension?.behavior?.[key]);
    });
  }catch(e){
    byId("observation").hidden=true;byId("loading").hidden=true;
    alertText(t("Could not load a consistent market snapshot. ","無法載入版本一致的市場觀測。"));
    const retry=make("button",t("Retry","重新讀取"));retry.onclick=()=>location.reload();byId("alert").append(retry);
  }
}
load();
