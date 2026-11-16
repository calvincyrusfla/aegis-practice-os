import {
  DEMO_BANNER,
  apiPath,
  documentUrl,
  pageState,
  stateMessage,
  tokenFromPath,
  validateName,
  validateReason,
} from "/js/sign-model.js";

const $ = (id) => document.getElementById(id);
const token = tokenFromPath(window.location.pathname);

async function request(path, options) {
  const res = await fetch(path, options);
  let body = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) {
    const detail = body && (body.detail || body.message);
    throw new Error(typeof detail === "string" ? detail : "Something went wrong. Please try again.");
  }
  return body;
}

function post(suffix, payload) {
  return request(apiPath(token, suffix), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

function showDone(state, info) {
  $("actions").hidden = true;
  const msg = $("message");
  msg.textContent = stateMessage(state, info);
  msg.className = `done ${state}`;
}

function render(info) {
  $("firm").textContent = info.firm_name || "";
  $("doc-title").textContent = info.title || "Document";
  document.title = info.title ? `Sign: ${info.title}` : "Sign document";
  if (info.demo) {
    $("demo-banner").textContent = DEMO_BANNER;
    $("demo-banner").hidden = false;
  }
  const state = pageState(info);
  if (state === "unavailable") {
    showDone(state, info);
    return;
  }
  $("viewer").src = documentUrl(token);
  $("download").href = documentUrl(token);
  $("viewer-section").hidden = false;
  if (state === "open") {
    $("signer-name").value = info.signer_name || "";
    $("message").textContent = "";
    $("actions").hidden = false;
  } else {
    showDone(state, info);
  }
}

function setBusy(busy) {
  for (const id of ["sign-btn", "decline-btn", "decline-confirm", "decline-cancel"]) $(id).disabled = busy;
}

async function submit(action) {
  setBusy(true);
  try {
    const info = await action();
    const state = pageState(info) === "open" ? null : pageState(info);
    return state;
  } finally {
    setBusy(false);
  }
}

async function onSign(event) {
  event.preventDefault();
  const check = validateName($("signer-name").value);
  $("name-error").textContent = check.error;
  if (!check.ok) return;
  try {
    await submit(() => post("/sign", { signer_name: check.value }));
    showDone("signed", { completed_at: new Date().toISOString() });
  } catch (err) {
    $("name-error").textContent = err.message;
  }
}

async function onDecline() {
  const check = validateReason($("decline-reason").value);
  $("reason-error").textContent = check.error;
  if (!check.ok) return;
  try {
    await submit(() => post("/decline", { reason: check.value }));
    showDone("declined", { completed_at: new Date().toISOString() });
  } catch (err) {
    $("reason-error").textContent = err.message;
  }
}

async function init() {
  if (!token) {
    $("doc-title").textContent = "Signing link";
    showDone("unavailable", null);
    return;
  }
  try {
    render(await request(apiPath(token)));
  } catch {
    $("doc-title").textContent = "Signing link";
    showDone("unavailable", null);
  }
}

$("actions").addEventListener("submit", onSign);
$("decline-btn").addEventListener("click", () => {
  $("decline-box").hidden = false;
  $("decline-reason").focus();
});
$("decline-cancel").addEventListener("click", () => {
  $("decline-box").hidden = true;
});
$("decline-confirm").addEventListener("click", onDecline);
init();
