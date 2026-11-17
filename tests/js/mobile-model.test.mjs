import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  dayTotal,
  draftCount,
  entryMinutes,
  entryTypeLabel,
  formatAmount,
  formatElapsed,
  formatInstant,
  formatLongDate,
  formatMinutes,
  matterLabel,
  releaseSummary,
  roundToStep,
  statusLabel,
  stepMinutes,
  tabFromHash,
  text,
  validateQuickEntry,
  visibleTabs,
} from "../../aegis/web/static/js/mobile/mobile-model.js";

test("text never shows null, undefined or None", () => {
  assert.equal(text(null), "");
  assert.equal(text(undefined, "-"), "-");
  assert.equal(text("None"), "");
  assert.equal(text("null"), "");
  assert.equal(text("  Harbor  "), "Harbor");
  assert.equal(text(0), "0");
});

test("visibleTabs shows Approvals only with trust_approve_disbursement", () => {
  assert.deepEqual(
    visibleTabs(["record_time"]).map((t) => t.key),
    ["timer", "today"],
  );
  assert.deepEqual(
    visibleTabs(["record_time", "trust_approve_disbursement"]).map((t) => t.key),
    ["timer", "today", "approvals"],
  );
  assert.deepEqual(
    visibleTabs(undefined).map((t) => t.label),
    ["Timer", "Today"],
  );
});

test("tabFromHash falls back to the first visible tab", () => {
  const tabs = visibleTabs([]);
  assert.equal(tabFromHash("#today", tabs), "today");
  assert.equal(tabFromHash("#approvals", tabs), "timer");
  assert.equal(tabFromHash("", tabs), "timer");
  const approver = visibleTabs(["trust_approve_disbursement"]);
  assert.equal(tabFromHash("#/Approvals", approver), "approvals");
});

test("formatMinutes", () => {
  assert.equal(formatMinutes(0), "0 min");
  assert.equal(formatMinutes(45), "45 min");
  assert.equal(formatMinutes(60), "1 h");
  assert.equal(formatMinutes(90), "1 h 30 min");
  assert.equal(formatMinutes(-5), "0 min");
  assert.equal(formatMinutes(null), "0 min");
  assert.equal(formatMinutes("abc"), "0 min");
});

test("formatElapsed", () => {
  assert.equal(formatElapsed(3725), "1:02:05");
  assert.equal(formatElapsed(-3), "0:00:00");
  assert.equal(formatElapsed(undefined), "0:00:00");
});

test("roundToStep rounds up to 6 minutes", () => {
  assert.equal(roundToStep(1), 6);
  assert.equal(roundToStep(6), 6);
  assert.equal(roundToStep(7), 12);
  assert.equal(roundToStep(0), 0);
  assert.equal(roundToStep(-4), 0);
  assert.equal(roundToStep("x"), 0);
});

test("stepMinutes moves to the next 6-minute mark", () => {
  assert.equal(stepMinutes(12, 1), 18);
  assert.equal(stepMinutes(14, 1), 18);
  assert.equal(stepMinutes(0, 1), 6);
  assert.equal(stepMinutes(14, -1), 12);
  assert.equal(stepMinutes(18, -1), 12);
  assert.equal(stepMinutes(6, -1), 6);
  assert.equal(stepMinutes("", -1), 6);
});

test("matterLabel joins number and title without blanks", () => {
  const label = "2025-0042 Harbor lease";
  assert.equal(matterLabel({ matter_number: "2025-0042", title: "Harbor lease" }), label);
  assert.equal(matterLabel({ matter_number: "2025-0042", matter_title: "Harbor lease" }), label);
  assert.equal(matterLabel({ matter_number: null, matter_title: null }), "");
  assert.equal(matterLabel(null), "");
});

test("statusLabel and entryTypeLabel", () => {
  assert.equal(statusLabel("DRAFT"), "Draft");
  assert.equal(statusLabel("RELEASED"), "Released");
  assert.equal(statusLabel(null), "");
  assert.equal(entryTypeLabel("TRANSFER_OUT"), "Transfer out");
});

test("entryMinutes, dayTotal and draftCount", () => {
  const entries = [
    { actual_minutes: 10, billable_minutes: 12, status: "DRAFT" },
    { actual_minutes: 30, billable_minutes: null, status: "RELEASED" },
  ];
  assert.equal(entryMinutes(entries[0]), 12);
  assert.equal(entryMinutes(entries[1]), 30);
  assert.equal(dayTotal(entries, null), 42);
  assert.equal(dayTotal(entries, { billable_minutes: 48 }), 48);
  assert.equal(dayTotal(undefined, undefined), 0);
  assert.equal(draftCount(entries), 1);
  assert.equal(draftCount(null), 0);
});

test("formatLongDate", () => {
  assert.equal(formatLongDate("2026-12-07"), "Mon 7 Dec 2026");
  assert.equal(formatLongDate("2026-02-30"), "");
  assert.equal(formatLongDate(null), "");
});

test("formatInstant uses the firm time zone", () => {
  assert.equal(formatInstant("2026-12-07T14:05:00Z"), "Mon 7 Dec 2026, 09:05");
  assert.equal(formatInstant("2026-12-08T02:30:00Z"), "Mon 7 Dec 2026, 21:30");
  assert.equal(formatInstant(null), "");
  assert.equal(formatInstant("not a date"), "");
});

test("formatAmount", () => {
  assert.equal(formatAmount("1234.5"), "$1,234.50");
  assert.equal(formatAmount(null), "");
  assert.equal(formatAmount("abc"), "");
});

test("validateQuickEntry", () => {
  const good = { matterId: "m-1", minutes: 12, narrative: "Draft lease amendment" };
  assert.equal(validateQuickEntry(good), "");
  assert.equal(validateQuickEntry({ ...good, matterId: "" }), "Choose a matter.");
  assert.match(validateQuickEntry({ ...good, minutes: 0 }), /minutes/);
  assert.match(validateQuickEntry({ ...good, minutes: 1.5 }), /minutes/);
  assert.match(validateQuickEntry({ ...good, narrative: "  " }), /narrative/);
  assert.equal(validateQuickEntry(), "Choose a matter.");
});

test("releaseSummary", () => {
  assert.equal(releaseSummary({ released: [{}, {}], blocked: [] }), "Released 2 entries.");
  assert.match(releaseSummary({ released: [{}], blocked: [{}] }), /^Released 1 entry\. 1 entry held back/);
  assert.equal(releaseSummary({ released: [], blocked: [] }), "There were no drafts to release.");
  assert.equal(releaseSummary(null), "There were no drafts to release.");
});

test("mobile files keep every line within 110 characters", () => {
  const files = [
    "../../aegis/web/static/js/mobile/mobile.js",
    "../../aegis/web/static/js/mobile/mobile-model.js",
    "../../aegis/web/static/css/mobile.css",
    "../../aegis/web/static/m/index.html",
    "./mobile-model.test.mjs",
  ];
  for (const file of files) {
    const path = fileURLToPath(new URL(file, import.meta.url));
    const lines = readFileSync(path, "utf8").split(/\r?\n/);
    lines.forEach((line, index) => {
      assert.ok(line.length <= 110, file + ":" + (index + 1) + " is " + line.length + " characters");
    });
  }
});
