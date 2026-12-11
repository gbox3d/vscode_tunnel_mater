"use strict";
const $ = id => document.getElementById(id);
let token = sessionStorage.getItem("vtm-token") || "";
let busy = false;
let authenticated = false;
let configured = false;
function notice(message = "") { $("notice").textContent = message; $("notice").hidden = !message; }
function setBusy(value) {
  busy = value;
  for (const button of document.querySelectorAll("button")) button.disabled = value;
  for (const button of document.querySelectorAll("[data-action]")) button.disabled = value || !configured;
}
async function api(path, action) {
  const response = await fetch(path, {method:action ? "POST" : "GET", headers:{Authorization:"Bearer " + token, ...(action ? {"Content-Type":"application/json"} : {})}, ...(action ? {body:JSON.stringify({action})} : {}), signal:AbortSignal.timeout(90000)});
  const data = await response.json();
  if (response.status === 401) lock();
  if (!response.ok) throw new Error(data.error || "작업을 완료하지 못했습니다.");
  return data;
}
function render(data) {
  authenticated = true; configured = Boolean(data.name);
  $("login").hidden = true; $("dashboard").hidden = false;
  $("state-label").textContent = data.label || data.state;
  $("state-label").dataset.state = data.state;
  $("tunnel-name").textContent = data.name || "아직 등록된 터널이 없습니다";
  $("detail").textContent = data.detail || "";
  $("service-state").textContent = data.service_active == null ? "확인 불가" : data.service_active ? "실행 중" : "실행되지 않음";
  $("process-count").textContent = data.process_count == null ? "확인 불가" : data.process_count + "개";
  $("socket-count").textContent = data.socket_count == null ? "확인 불가" : data.socket_count + "개";
  $("updated").textContent = "확인 " + new Date((data.updated_at || Date.now()/1000)*1000).toLocaleTimeString("ko-KR");
  const link = $("open-tunnel");
  const valid = data.state === "healthy" && /^https:\/\/vscode\.dev\/tunnel\/[a-z0-9-]+(?:\/.*)?$/.test(data.url || "");
  link.hidden = !valid; if (valid) link.href = data.url; else link.removeAttribute("href");
  const watch = data.watchdog || {};
  $("watchdog-detail").textContent = "연속 실패 " + (watch.strikes || 0) + "회 · 마지막 재시작 " + (watch.last_restart ? new Date(watch.last_restart*1000).toLocaleString("ko-KR") : "기록 없음");
  $("register-command").textContent = "~/.local/bin/vscode-tunnel-master register --name " + (data.name || "my-ubuntu") + " --provider " + (data.provider || "github") + " --accept-server-license-terms" + (data.state === "needs_login" ? " --reauth" : "");
  setBusy(busy);
}
function lock() { token = ""; authenticated = false; sessionStorage.removeItem("vtm-token"); $("token").value = ""; $("login").hidden = false; $("dashboard").hidden = true; }
function invalidateStatus() {
  $("state-label").textContent = "상태 확인 불가";
  $("state-label").dataset.state = "unknown";
  $("detail").textContent = "최근 상태 조회에 실패했습니다. 다시 확인해 주세요.";
  $("updated").textContent = "확인 실패";
  for (const id of ["service-state", "process-count", "socket-count"]) $(id).textContent = "확인 불가";
  $("open-tunnel").hidden = true;
  $("open-tunnel").removeAttribute("href");
}
async function refresh() {
  if (busy || !token) return;
  setBusy(true);
  try { render(await api("/api/status")); notice(); sessionStorage.setItem("vtm-token", token); $("token").value = ""; }
  catch (error) { invalidateStatus(); notice(error.name === "TimeoutError" ? "상태 확인 시간이 초과되었습니다. 잠시 후 다시 시도하세요." : error.message); }
  finally { setBusy(false); }
}
$("login-form").addEventListener("submit", event => { event.preventDefault(); token = $("token").value.trim(); refresh(); });
$("refresh").addEventListener("click", refresh);
$("logout").addEventListener("click", () => { lock(); notice(); });
function confirmAction(action) {
  return new Promise(resolve => {
    const dialog = $("confirm");
    $("confirm-title").textContent = action === "stop" ? "터널을 중지할까요?" : "터널을 재시작할까요?";
    dialog.returnValue = "cancel";
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "confirm"), {once:true});
    dialog.showModal();
  });
}
for (const button of document.querySelectorAll("[data-action]")) button.addEventListener("click", async () => {
  const action = button.dataset.action;
  if (busy || (action !== "start" && !await confirmAction(action))) return;
  setBusy(true); notice();
  try { render(await api("/api/action", action)); }
  catch (error) { invalidateStatus(); notice(error.name === "TimeoutError" ? "작업 시간이 초과되었습니다. 새로고침으로 결과를 확인하세요." : error.message); }
  finally { setBusy(false); }
});
setInterval(() => { if (authenticated && !document.hidden) refresh(); }, 15000);
if (token) refresh();
