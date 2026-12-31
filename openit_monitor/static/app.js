"use strict";
const $ = id => document.getElementById(id);
const CATEGORIES = ["CCTV","Access point","Router","Server","Internet","PC / Workstation","Printer","Other"];
let devices = [], previous = new Map(), initialized = false, audioContext = null, soundEnabled = false, history = [], historyRequest = 0;
function option(select,value,label=value){const o=document.createElement("option");o.value=value;o.textContent=label;select.append(o);}
document.querySelectorAll(".category-options").forEach(s=>CATEGORIES.forEach(c=>option(s,c)));
option($("category-filter"),"","All categories");CATEGORIES.forEach(c=>option($("category-filter"),c));
function cell(row, value) {const td=row.insertCell();td.textContent=value;return td;}
function stateLabel(s){return s==="offline"?"Unreachable":s.charAt(0).toUpperCase()+s.slice(1);}
function statusCell(row,status){const td=cell(row,stateLabel(status));td.className="status "+status;}
function time(value){return value?new Date(value).toLocaleString():"—";}
async function api(path,method="GET",data){
  const opts={method,headers:{"X-OpenIT-Local":"1"}};
  if(data!==undefined){opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(data);}
  const res=await fetch(path,opts);
  if(!res.ok){const e=await res.json();throw new Error(typeof e.detail==="string"?e.detail:"Check the device fields or settings.");}
  return res.json();
}
function message(text){$("message").textContent=text;}
function beep(){
  if(!soundEnabled || !audioContext || audioContext.state!=="running")return;
  const osc=audioContext.createOscillator(),gain=audioContext.createGain(),now=audioContext.currentTime;
  osc.frequency.value=750;gain.gain.setValueAtTime(.08,now);gain.gain.exponentialRampToValueAtTime(.001,now+.24);
  osc.connect(gain);gain.connect(audioContext.destination);osc.start(now);osc.stop(now+.25);
}
$("sound").onclick=async()=>{
  try{
    if(!soundEnabled){const Audio=window.AudioContext||window.webkitAudioContext;if(!Audio)throw Error("Audio not supported");audioContext ||= new Audio();await audioContext.resume();soundEnabled=true;beep();}
    else {soundEnabled=false;await audioContext.suspend();}
    $("sound").textContent=soundEnabled?"Sound on":"Sound off";$("sound").setAttribute("aria-pressed",String(soundEnabled));
  }catch(e){soundEnabled=false;message("Sound unavailable: "+e.message);}
};
function button(label,handler,cls="secondary"){const b=document.createElement("button");b.type="button";b.className=cls;b.textContent=label;b.onclick=handler;return b;}
function startEdit(d){const f=$("edit-form");for(const k of ["id","name","address","category"])f.elements[k].value=d[k];$("edit-error").textContent="";$("edit-dialog").showModal();}
$("edit-cancel").onclick=()=>$("edit-dialog").close();
$("edit-form").onsubmit=async e=>{e.preventDefault();const f=e.currentTarget;const b=f.querySelector("[type=submit]");const data=Object.fromEntries(new FormData(f));const id=data.id;delete data.id;b.disabled=true;try{await api("/api/devices/"+id,"PUT",data);$("edit-dialog").close();await refresh();message("Device updated.");}catch(err){$("edit-error").textContent=err.message;}finally{b.disabled=false;}};
function render(){
  $("total").textContent=devices.length;
  for(const s of ["online","offline","maintenance"])$(s).textContent=devices.filter(d=>d.status===s).length;
  $("unknown").textContent=devices.filter(d=>["unknown","pending"].includes(d.status)).length;
  $("categories").replaceChildren();
  for(const c of CATEGORIES){
    const list=devices.filter(d=>d.category===c);
    const b=button("",()=>{$("category-filter").value=$("category-filter").value===c?"":c;render();},"category-card");
    b.setAttribute("aria-pressed",String($("category-filter").value===c));
    const strong=document.createElement("strong");strong.textContent=c+" · "+list.length;
    const small=document.createElement("small");small.textContent=list.filter(d=>d.status==="online").length+" online · "+list.filter(d=>d.status==="offline").length+" unreachable";b.append(strong,small);$("categories").append(b);
  }
  const filtered=devices.filter(d=>(d.name+" "+d.address+" "+d.category).toLowerCase().includes($("search").value.toLowerCase())&&(!$("filter").value||d.status===$("filter").value)&&(!$("category-filter").value||d.category===$("category-filter").value));
  $("devices").replaceChildren();$("empty").hidden=filtered.length>0;
  $("empty").textContent=devices.length?"No devices match your filters.":"Add a device to start monitoring. Only monitor authorized devices.";
  for(const d of filtered){
    const row=$("devices").insertRow(),td=cell(row,d.name),address=document.createElement("small");address.textContent=d.address;td.append(address);
    cell(row,d.category);statusCell(row,d.status);cell(row,d.latency==null?"—":d.latency.toFixed(1)+" ms");cell(row,time(d.checked_at));
    const actions=document.createElement("div");actions.className="actions";
    actions.append(button("Edit",()=>startEdit(d)),button(d.paused?"Resume":"Pause",async()=>{try{await api("/api/devices/"+d.id+"/maintenance","PUT",{paused:!Boolean(d.paused)});await refresh();message(d.paused?"Monitoring resumed; awaiting next check.":"Device paused for maintenance.");}catch(e){message(e.message);}}),button("History",()=>{$("history-device").value=String(d.id);loadHistory();$("history-device").scrollIntoView({behavior:"smooth",block:"center"});}),button("Remove",async()=>{if(!confirm("Remove this device and its history?"))return;try{await api("/api/devices/"+d.id,"DELETE");await refresh();message("Device removed.");}catch(e){message(e.message);}},"remove"));
    row.insertCell().append(actions);
  }
  const selected=$("history-device").value;
  $("history-device").replaceChildren();option($("history-device"),"","Choose a device");
  devices.forEach(d=>option($("history-device"),String(d.id),d.name+" ("+d.address+")"));
  if(devices.some(d=>String(d.id)===selected))$("history-device").value=selected;
  else if(devices.length)$("history-device").value=String(devices[0].id);
}
function drawHistory(){
  const canvas=$("chart"),size=canvas.getBoundingClientRect(),ratio=window.devicePixelRatio||1;
  if(!size.width||!size.height)return;
  canvas.width=Math.round(size.width*ratio);canvas.height=Math.round(size.height*ratio);const ctx=canvas.getContext("2d");ctx.scale(ratio,ratio);
  const w=size.width,h=size.height, left=48,right=w-14,top=15,bottom=h-28;
  ctx.font="11px system-ui";ctx.fillStyle="#a4b2c4";
  const valid=history.filter(r=>r.latency!==null&&r.status==="online");
  if(!valid.length){ctx.textAlign="center";ctx.fillText("No successful latency samples yet",w/2,h/2);return;}
  const max=Math.max(5,Math.ceil(Math.max(...valid.map(r=>r.latency))/5)*5);
  for(let i=0;i<=4;i++){const y=bottom-(bottom-top)*i/4;ctx.strokeStyle="#304156";ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke();ctx.textAlign="right";ctx.fillText((max*i/4).toFixed(1),left-6,y+4);}
  const start=Date.parse(history[0].at),end=Date.parse(history.at(-1).at);
  const x=(r,i)=>left+(right-left)*(end>start?(Date.parse(r.at)-start)/(end-start):history.length===1?.5:i/(history.length-1));
  ctx.strokeStyle="#63e3b3";ctx.lineWidth=2;let last=false;
  for(let i=0;i<history.length;i++){const r=history[i];if(r.latency===null||r.status!=="online"){last=false;continue;}const px=x(r,i),py=bottom-(bottom-top)*r.latency/max; if(last){ctx.lineTo(px,py);ctx.stroke();}ctx.beginPath();ctx.moveTo(px,py);last=true;}
  ctx.fillStyle="#63e3b3";history.forEach((r,i)=>{if(r.latency!==null&&r.status==="online"){ctx.beginPath();ctx.arc(x(r,i),bottom-(bottom-top)*r.latency/max,2.5,0,Math.PI*2);ctx.fill();}});
  ctx.fillStyle="#a4b2c4";ctx.textAlign="left";ctx.fillText(new Date(start).toLocaleTimeString(),left,h-8);ctx.textAlign="right";ctx.fillText(new Date(end).toLocaleTimeString(),right,h-8);
}
async function loadHistory(){
  const seq=++historyRequest,id=$("history-device").value;
  if(!id){history=[];$("history-info").textContent="Choose a device to view recorded response times.";drawHistory();return;}
  try{const rows=await api("/api/devices/"+id+"/history");if(seq!==historyRequest)return;history=rows;const values=rows.filter(x=>x.latency!==null&&x.status==="online").map(x=>x.latency);$("history-info").textContent=values.length?"Latest "+rows.length+" checks · average "+(values.reduce((a,b)=>a+b,0)/values.length).toFixed(1)+" ms · gaps indicate unavailable latency.":"No successful latency samples yet.";drawHistory();}
  catch(e){if(seq===historyRequest){history=[];drawHistory();$("history-info").textContent="History unavailable.";}}
}
$("history-device").onchange=loadHistory;window.addEventListener("resize",drawHistory);
let refreshing=false;
async function refresh(){
  if(refreshing)return;refreshing=true;
  try{const [list,events,settings]=await Promise.all([api("/api/devices"),api("/api/events"),api("/api/settings")]);
    if(initialized && list.some(d=>d.status==="offline" && previous.get(d.id)==="online"))beep();
    previous=new Map(list.map(d=>[d.id,d.status]));initialized=true;devices=list;render();$("interval").value=String(settings.interval);
    $("events").replaceChildren();$("no-events").hidden=events.length>0;for(const e of events){const row=$("events").insertRow();cell(row,time(e.at));cell(row,e.name+" ("+e.address+")");statusCell(row,e.status);}
    $("refresh").textContent="Updated "+new Date().toLocaleTimeString();await loadHistory();
  }catch(e){$("refresh").textContent="Connection unavailable";}finally{refreshing=false;}
}
$("device-form").onsubmit=async e=>{e.preventDefault();const form=e.currentTarget,b=form.querySelector("button");b.disabled=true;try{await api("/api/devices","POST",Object.fromEntries(new FormData(form)));form.reset();await refresh();message("Device added. Awaiting next check.");}catch(err){message(err.message);}finally{b.disabled=false;}};
$("interval").onchange=async()=>{try{await api("/api/settings","PUT",{interval:Number($("interval").value)});message("Interval saved; applied after the current wait and round.");}catch(e){message(e.message);await refresh();}};
$("scan").onclick=async()=>{$("scan").disabled=true;message("Checking devices…");try{await api("/api/scan","POST");await refresh();message("Check completed.");}catch(e){message(e.message);}finally{$("scan").disabled=false;}};
$("import-open").onclick=()=>{$("import-error").textContent="";$("import-dialog").showModal();};
$("import-cancel").onclick=()=>$("import-dialog").close();
$("sample").onclick=()=>{$("csv-text").value="name,address,category\nLocal Computer,127.0.0.1,PC / Workstation";};
$("csv-file").onchange=async()=>{const f=$("csv-file").files[0];if(f){if(f.size>50000){$("import-error").textContent="File must be under 50 KB.";return;}try{$("csv-text").value=await f.text();$("import-error").textContent="";}catch(e){$("import-error").textContent="Could not read file.";}}};
$("import-form").onsubmit=async e=>{e.preventDefault();const b=e.currentTarget.querySelector("[type=submit]");b.disabled=true;try{const result=await api("/api/devices/import","POST",{csv_text:$("csv-text").value});$("import-dialog").close();$("import-form").reset();await refresh();message("Imported "+result.imported+" device(s).");}catch(err){$("import-error").textContent=err.message;}finally{b.disabled=false;}};
$("search").oninput=render;$("filter").onchange=render;$("category-filter").onchange=render;
refresh();setInterval(refresh,5000);
