// First-time setup page. The one-time token comes from the URL hash and stays in memory.
// All text from the server is shown with textContent; there are no external scripts.

const token = decodeURIComponent(window.location.hash.replace(/^#/, ""));
const MIN_PASSPHRASE = 14;

const $ = (id) => document.getElementById(id);
const show = (id, visible) => {
  $(id).hidden = !visible;
};

let state = null;
let firm = null;
let account = null;
let appName = "Aegis";
let edition = "demo";

function showError(message) {
  const box = $("error");
  box.textContent = message;
  box.hidden = !message;
}

async function call(method, url, body) {
  const options = { method, headers: { "X-Setup-Token": token } };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(url, options);
  } catch (error) {
    throw new Error("Could not reach the application. Close this page and start it again.");
  }
  let data = null;
  try {
    data = await response.json();
  } catch (error) {
    data = null;
  }
  if (!response.ok) {
    if (response.status === 404 && data && data.code === "SETUP_NOT_AVAILABLE") {
      throw new Error("Setup is closed. It was already finished, or this link is not the right one.");
    }
    if (response.status === 422) {
      throw new Error("Some of the details are missing. Fill in every box.");
    }
    throw new Error((data && data.message) || "Something went wrong. Try again.");
  }
  return data;
}

function strengthProblem(passphrase) {
  if (passphrase.length < MIN_PASSPHRASE) {
    return `The passphrase must be at least ${MIN_PASSPHRASE} characters long.`;
  }
  const kinds = new Set();
  for (const ch of passphrase) {
    if (ch !== ch.toUpperCase()) kinds.add("lower");
    else if (ch !== ch.toLowerCase()) kinds.add("upper");
    else if (/[0-9]/.test(ch)) kinds.add("digit");
    else kinds.add("other");
  }
  if (kinds.size < 2) {
    return "The passphrase must mix at least two kinds of characters (lower case, upper case, digits or symbols).";
  }
  return "";
}

function fillTimezones() {
  const list = $("timezones");
  let zones = [];
  if (typeof Intl.supportedValuesOf === "function") {
    try {
      zones = Intl.supportedValuesOf("timeZone");
    } catch (error) {
      zones = [];
    }
  }
  for (const zone of zones) {
    const option = document.createElement("option");
    option.value = zone;
    list.appendChild(option);
  }
  try {
    $("firm-timezone").value = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch (error) {
    $("firm-timezone").value = "";
  }
}

function showTechnicianStep() {
  show("step-firm", false);
  show("step-technician", true);
  show("back-to-firm", state.needs_firm);
  $("technician-heading").textContent = state.needs_firm
    ? "Step 2 of 3: the technician account"
    : "Step 1 of 2: the technician account";
  $("tech-username").focus();
}

async function load() {
  if (!token) {
    show("loading", false);
    showError("This page needs the setup link that the application opened. Start the application again.");
    return;
  }
  try {
    state = await call("GET", "/api/setup/state");
  } catch (error) {
    show("loading", false);
    showError(error.message);
    return;
  }
  show("loading", false);
  edition = state.edition;
  if (state.branding_file && state.branding_file.app_name) {
    appName = state.branding_file.app_name;
    document.title = `${appName}: first-time setup`;
    $("setup-title").textContent = `${appName}: first-time setup`;
  }
  if (state.needs_firm) {
    $("firm-name").value = state.firm_name || "";
    fillTimezones();
    show("step-firm", true);
    $("firm-name").focus();
  } else {
    showTechnicianStep();
  }
}

$("form-firm").addEventListener("submit", (event) => {
  event.preventDefault();
  showError("");
  const name = $("firm-name").value.trim();
  const timezone = $("firm-timezone").value.trim();
  if (!name) {
    showError("Enter the firm name.");
    return;
  }
  if (!timezone) {
    showError("Enter the firm's time zone, for example America/Chicago.");
    return;
  }
  firm = { name, timezone };
  showTechnicianStep();
});

$("back-to-firm").addEventListener("click", () => {
  showError("");
  show("step-technician", false);
  show("step-firm", true);
});

$("form-technician").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  const username = $("tech-username").value.trim();
  const displayName = $("tech-display").value.trim();
  const passphrase = $("tech-pass").value;
  if (!username || /\s/.test(username)) {
    showError("Enter a username with no spaces.");
    return;
  }
  if (!displayName) {
    showError("Enter the display name.");
    return;
  }
  if (passphrase !== $("tech-pass2").value) {
    showError("The two passphrases are not the same.");
    return;
  }
  const problem = strengthProblem(passphrase);
  if (problem) {
    showError(problem);
    return;
  }
  const button = $("create-account");
  button.disabled = true;
  try {
    const body = {
      token,
      technician: { username, display_name: displayName, passphrase },
    };
    if (state.needs_firm) body.firm = firm;
    const result = await call("POST", "/api/setup/complete", body);
    account = { username, passphrase };
    appName = result.app_name || appName;
    edition = result.edition || edition;
    $("secret").textContent = result.secret;
    $("otpauth").textContent = result.otpauth_uri;
    if (result.warnings && result.warnings.length) {
      $("warnings").textContent = result.warnings.join(" ");
      show("warnings", true);
    }
    $("open-app").textContent = `Open ${appName}`;
    $("tech-pass").value = "";
    $("tech-pass2").value = "";
    show("step-technician", false);
    show("step-authenticator", true);
    $("confirm-code").focus();
  } catch (error) {
    showError(error.message);
  } finally {
    button.disabled = false;
  }
});

$("form-confirm").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  const code = $("confirm-code").value.trim();
  if (!/^[0-9]{6}$/.test(code)) {
    showError("Enter the 6-digit code from your authenticator app.");
    return;
  }
  try {
    const response = await fetch("/api/technician/sign-in", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: account.username, passphrase: account.passphrase, code }),
    });
    if (!response.ok) {
      let message = "That code is not right. Check the app and try the new code.";
      try {
        const data = await response.json();
        if (data && data.message) message = data.message;
      } catch (error) {
        // keep the plain message
      }
      showError(message);
      return;
    }
  } catch (error) {
    showError("Could not reach the application. Try again.");
    return;
  }
  account.passphrase = "";
  show("confirmed", true);
  $("open-app").disabled = false;
  $("open-app").focus();
});

$("open-app").addEventListener("click", () => {
  window.location.assign(edition === "demo" ? "/" : "/tech/");
});

load();
