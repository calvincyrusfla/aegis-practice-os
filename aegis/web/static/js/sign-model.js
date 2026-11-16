// Pure helpers for the public signing page. No DOM access here.

/** Token from a path like /sign/<token> (trailing slash tolerated); "" when absent. */
export function tokenFromPath(pathname) {
  const match = /^\/sign\/([^/?#]+)\/?$/.exec(String(pathname || ""));
  if (!match) return "";
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

export function apiPath(token, suffix = "") {
  return `/api/sign/${encodeURIComponent(token)}${suffix}`;
}

export function documentUrl(token) {
  return apiPath(token, "/document.pdf");
}

/** Which state the page is in: "open", "signed", "declined" or "unavailable". */
export function pageState(info) {
  if (!info) return "unavailable";
  const status = String(info.status || "").toUpperCase();
  if (status === "SIGNED") return "signed";
  if (status === "DECLINED") return "declined";
  if (status === "SENT" || status === "PENDING" || status === "OPEN") return "open";
  return "unavailable";
}

/** Message shown instead of the buttons once the link is no longer usable. */
export function stateMessage(state, info) {
  const when = info && info.completed_at ? ` on ${formatWhen(info.completed_at)}` : "";
  if (state === "signed") return `Thank you. This document was signed${when}. You can close this page.`;
  if (state === "declined") return `This document was declined${when}. You can close this page.`;
  if (state === "unavailable") return "This signing link is no longer valid. It may have been used or withdrawn.";
  return "";
}

export function formatWhen(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso || "");
  return d.toISOString().slice(0, 16).replace("T", " ") + " UTC";
}

/** Validate a typed name; returns {ok, value, error}. */
export function validateName(raw) {
  const value = String(raw || "").trim().replace(/\s+/g, " ");
  if (value.length < 2) return { ok: false, value, error: "Type your full name to sign." };
  return { ok: true, value, error: "" };
}

export function validateReason(raw) {
  const value = String(raw || "").trim();
  if (!value) return { ok: false, value, error: "Please give a reason for declining." };
  return { ok: true, value, error: "" };
}

export const DEMO_BANNER = "Demo e-signature: nothing leaves this computer";
