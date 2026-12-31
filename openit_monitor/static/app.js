"use strict";
const $ = id => document.getElementById(id);
let devices = [];
function cell(row, value) {
  const td = row.insertCell();
  td.textContent = value;
  return td;
}
function statusCell(row, status) {
  const td = cell(row, status === "offline" ? "Unreachable" : status.charAt(0).toUpperCase() + status.slice(1));
  td.className = "status " + status;
}
function time(value) { return value ? new Date(value).toLocaleString() : "—"; }
async function api(path, method = "GET", data) {
  const options = {method, headers: {"X-OpenIT-Local":"1"}};
  if (data) {options.headers["Content-Type"] = "application/json"; options.body = JSON.stringify(data);}
  const res = await fetch(path, options);
  if (!res.ok) {
    const err = await res.json();
    throw new Error(typeof err.detail === "string" ? err.detail : "Check the name, IPv4 address and category.");
  }
  return res.json();
}
function message(text) { $("message").textContent = text; }
function render() {
  $("total").textContent = devices.length;
  for (const state of ["online","offline"]) $(state).textContent = devices.filter(d => d.status === state).length;
  $("unknown").textContent = devices.filter(d => ["unknown","pending"].includes(d.status)).length;
  const filtered = devices.filter(d => (d.name + " " + d.address + " " + d.category).toLowerCase().includes($("search").value.toLowerCase()) && (!$("filter").value || d.status === $("filter").value));
  $("devices").replaceChildren();
  $("empty").hidden = filtered.length > 0;
  $("empty").textContent = devices.length ? "No devices match your filters." : "Add a device to start monitoring. Only monitor devices you are authorized to check.";
  for (const d of filtered) {
    const row = $("devices").insertRow();
    const td = cell(row,d.name); const address = document.createElement("small"); address.textContent=d.address; td.append(address);
    cell(row,d.category); statusCell(row,d.status); cell(row,d.latency == null ? "—" : d.latency.toFixed(1)+" ms"); cell(row,time(d.checked_at));
    const button = document.createElement("button"); button.className="remove"; button.textContent="Remove";
    button.onclick = async () => {if(!confirm("Remove this device and its history?")) return; try {await api("/api/devices/"+d.id,"DELETE"); await refresh(); message("Device removed.");} catch(e) {message(e.message);}};
    row.insertCell().append(button);
  }
}
let refreshing = false;
async function refresh() {
  if(refreshing) return;
  refreshing = true;
  try {
    const [list,events] = await Promise.all([api("/api/devices"),api("/api/events")]);
    devices=list; render(); $("events").replaceChildren(); $("no-events").hidden = events.length>0;
    for(const e of events) {const row=$("events").insertRow(); cell(row,time(e.at)); cell(row,e.name+" ("+e.address+")"); statusCell(row,e.status);}
    $("refresh").textContent="Updated "+new Date().toLocaleTimeString();
  } catch(e) {$("refresh").textContent="Connection unavailable";} finally {refreshing=false;}
}
$("device-form").onsubmit = async e => {e.preventDefault(); const button=e.currentTarget.querySelector("button"); const form=e.currentTarget; button.disabled=true; try {await api("/api/devices","POST",Object.fromEntries(new FormData(form))); form.reset(); await refresh(); message("Device added. It will be checked in the next round.");} catch(err){message(err.message);} finally {button.disabled=false;}};
$("scan").onclick = async () => {$("scan").disabled=true; message("Checking devices…"); try {await api("/api/scan","POST"); await refresh(); message("Check completed.");} catch(e){message(e.message);} finally {$("scan").disabled=false;}};
$("search").oninput=render; $("filter").onchange=render;
refresh(); setInterval(refresh,5000);
