import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_ACCENT,
  DEFAULT_BAR,
  DEFAULT_MINUTES,
  DEFAULT_PRIMARY,
  activityKindLabel,
  activityRows,
  brandingPayload,
  bytesLabel,
  checkPair,
  contrastRatio,
  darken,
  dateTimeText,
  errorMessage,
  expiresInLabel,
  isHex,
  lengthOptions,
  linesFromText,
  minutesLabel,
  minutesUntil,
  normalizeHex,
  parseRoute,
  previewColors,
  ratioLabel,
  readableOn,
  relativeLuminance,
  sessionStatusLabel,
  text,
  textFromLines,
  validateSupportRequest,
} from "../../aegis/web/static/js/tech/tech-model.js";

test("text never shows null, undefined or None", () => {
  assert.equal(text(null), "");
  assert.equal(text(undefined, "x"), "x");
  assert.equal(text("None"), "");
  assert.equal(text("null", "-"), "-");
  assert.equal(text("  Rowan  "), "Rowan");
  assert.equal(text(0), "0");
});

test("hex validation and normalising", () => {
  assert.equal(isHex("#1E3A5F"), true);
  assert.equal(isHex("#1e3a5f"), true);
  assert.equal(isHex("1E3A5F"), false);
  assert.equal(isHex("#1E3A5"), false);
  assert.equal(isHex("#1E3A5G"), false);
  assert.equal(isHex(null), false);
  assert.equal(normalizeHex(" 1e3a5f "), "#1E3A5F");
  assert.equal(normalizeHex("#abc"), "");
  assert.equal(normalizeHex(42), "");
});

test("relative luminance and contrast ratio follow WCAG", () => {
  assert.equal(relativeLuminance("#000000"), 0);
  assert.equal(relativeLuminance("#FFFFFF"), 1);
  assert.equal(contrastRatio("#000000", "#FFFFFF"), 21);
  assert.equal(contrastRatio("#FFFFFF", "#000000"), 21);
  assert.equal(contrastRatio("#777777", "#777777"), 1);
  // #767676 on white is the classic 4.54:1 grey.
  assert.equal(ratioLabel(contrastRatio("#767676", "#FFFFFF")), "4.54:1");
  assert.throws(() => contrastRatio("blue", "#FFFFFF"));
});

test("readableOn picks white or the dark text colour", () => {
  assert.equal(readableOn(DEFAULT_PRIMARY), "#FFFFFF");
  assert.equal(readableOn(DEFAULT_ACCENT), "#0F1E36");
  assert.equal(readableOn("#FFFF00"), "#0F1E36");
});

test("checkPair has no warnings for the default colours", () => {
  assert.deepEqual(checkPair(DEFAULT_PRIMARY, DEFAULT_ACCENT), []);
});

test("checkPair warns below 4.5:1 and for similar colours", () => {
  const warnings = checkPair("#7C7C7C", "#7D7D7D");
  assert.equal(warnings.length, 3);
  assert.match(warnings[0], /^Text on the primary colour #7C7C7C has a contrast of \d\.\d\d:1/);
  assert.match(warnings[1], /accent colour #7D7D7D/);
  assert.match(warnings[2], /too similar/);
});

test("checkPair reports bad colours instead of throwing", () => {
  const warnings = checkPair("navy", DEFAULT_ACCENT);
  assert.equal(warnings.length, 1);
  assert.match(warnings[0], /primary colour is not a colour/);
});

test("darken lowers lightness like colorsys", () => {
  assert.equal(darken("#FFFFFF", 0.5), "#808080");
  assert.equal(darken("#000000", 0.2), "#000000");
  const darker = darken("#3366CC", 0.1);
  assert.ok(relativeLuminance(darker) < relativeLuminance("#3366CC"));
});

test("previewColors uses the default bar for the default primary", () => {
  const colors = previewColors(DEFAULT_PRIMARY, DEFAULT_ACCENT);
  assert.equal(colors.bar, DEFAULT_BAR);
  assert.equal(colors.primaryInk, "#FFFFFF");
  assert.equal(colors.accentInk, "#0F1E36");
  const other = previewColors("#3366CC", "bad");
  assert.notEqual(other.bar, "#3366CC");
  assert.equal(other.accent, DEFAULT_ACCENT);
});

test("minutes labels", () => {
  assert.equal(minutesLabel(1), "1 minute");
  assert.equal(minutesLabel(30), "30 minutes");
  assert.equal(minutesLabel(60), "1 hour");
  assert.equal(minutesLabel(90), "1 hour 30 minutes");
  assert.equal(minutesLabel(240), "4 hours");
  assert.equal(minutesLabel(0), "0 minutes");
  assert.equal(minutesLabel(null), "0 minutes");
});

test("length options run from 30 minutes to 8 hours and include the default", () => {
  const options = lengthOptions();
  assert.equal(options[0].value, 30);
  assert.equal(options.at(-1).value, 480);
  assert.equal(options.at(-1).label, "8 hours");
  assert.ok(options.some((o) => o.value === DEFAULT_MINUTES));
});

test("expires in", () => {
  const now = new Date("2026-11-17T10:00:00Z");
  assert.equal(minutesUntil("2026-11-17T10:45:00Z", now), 45);
  assert.equal(minutesUntil("2026-11-17T10:44:30Z", now), 45);
  assert.equal(minutesUntil("2026-11-17T09:00:00Z", now), 0);
  assert.equal(minutesUntil(null, now), null);
  assert.equal(expiresInLabel("2026-11-17T12:05:00Z", now), "Expires in 2 hours 5 minutes");
  assert.equal(expiresInLabel("2026-11-17T09:00:00Z", now), "Expired");
  assert.equal(expiresInLabel("", now), "");
});

test("support request validation", () => {
  assert.match(validateSupportRequest("short", 240), /at least 10 characters/);
  const tooShort = validateSupportRequest("Fix the invoice template", 20);
  assert.match(tooShort, /between 30 minutes and 8 hours/);
  assert.match(validateSupportRequest("Fix the invoice template", 481), /between/);
  assert.equal(validateSupportRequest("Fix the invoice template", 240), "");
  assert.equal(validateSupportRequest("  Fix it now  ", "30"), "");
});

test("route parsing", () => {
  assert.deepEqual(parseRoute(""), { name: "branding" });
  assert.deepEqual(parseRoute("#/support"), { name: "support" });
  assert.deepEqual(parseRoute("#/Health"), { name: "health" });
  assert.deepEqual(parseRoute("#/activity?limit=5"), { name: "activity" });
  assert.deepEqual(parseRoute("#firm"), { name: "firm" });
  assert.deepEqual(parseRoute("#/nowhere"), { name: "branding" });
  assert.deepEqual(parseRoute(null), { name: "branding" });
});

test("lines helpers", () => {
  assert.deepEqual(linesFromText(" 12 Harbour Row \r\n\n Suite 4 "), ["12 Harbour Row", "Suite 4"]);
  assert.deepEqual(linesFromText(null), []);
  assert.equal(textFromLines(["12 Harbour Row", null, "Suite 4"]), "12 Harbour Row\nSuite 4");
  assert.equal(textFromLines(null), "");
});

test("labels", () => {
  assert.equal(sessionStatusLabel("REQUESTED"), "Waiting for approval");
  assert.equal(sessionStatusLabel(null), "Unknown");
  assert.equal(activityKindLabel("SIGN_IN_FAILED"), "Sign-in failed");
  assert.equal(activityKindLabel("NEW_KIND"), "NEW_KIND");
  assert.equal(dateTimeText(null), "");
  assert.notEqual(dateTimeText("2026-11-17T10:00:00Z"), "");
});

test("bytes labels", () => {
  assert.equal(bytesLabel(512), "512 bytes");
  assert.equal(bytesLabel(1536), "1.5 KB");
  assert.equal(bytesLabel(50 * 1024 * 1024), "50 MB");
  assert.equal(bytesLabel(null), "");
  assert.equal(bytesLabel(-1), "");
});

test("error messages", () => {
  assert.equal(errorMessage({ code: "SIGN_IN_FAILED", message: "Not right." }), "Not right.");
  assert.equal(errorMessage({ detail: "Bad" }), "Bad");
  assert.match(errorMessage({ detail: [{}] }), /Check the form/);
  assert.match(errorMessage(null), /Something went wrong/);
});

test("activity rows accept a list or a wrapped list", () => {
  assert.deepEqual(activityRows([{ kind: "SIGN_IN" }]), [{ kind: "SIGN_IN" }]);
  assert.deepEqual(activityRows({ activity: [1] }), [1]);
  assert.deepEqual(activityRows({ entries: [2] }), [2]);
  assert.deepEqual(activityRows(null), []);
});

test("branding payload", () => {
  const body = brandingPayload({
    app_name: " Harbour Legal ",
    short_name: "Harbour",
    primary_color: "1e3a5f",
    accent_color: "#c8a464",
    firm_name: "Harbour & Finch LLP",
    address_lines: "12 Harbour Row\n\nPortland, ME 04101",
    phone: "",
    email: "office@harbourfinch.example",
    website: null,
    portal_name: "Harbour Client Portal",
    email_sender_name: "Harbour & Finch",
    hide_powered_by: true,
  });
  assert.equal(body.app_name, "Harbour Legal");
  assert.equal(body.primary_color, "#1E3A5F");
  assert.equal(body.accent_color, "#C8A464");
  assert.deepEqual(body.letterhead.address_lines, ["12 Harbour Row", "Portland, ME 04101"]);
  assert.equal(body.letterhead.website, "");
  assert.equal(body.hide_powered_by, true);
});
