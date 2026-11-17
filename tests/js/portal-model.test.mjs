import test from "node:test";
import assert from "node:assert/strict";
import {
  DEMO_BANNER,
  appliedText,
  errorMessage,
  invoicePdfPath,
  invoicesPath,
  isDemo,
  isIsoDate,
  longDate,
  matterLabel,
  methodLabel,
  money,
  normalizeFilter,
  openBalanceTotal,
  openInvoices,
  overdueText,
  parseRoute,
  paymentMethodText,
  paymentStatusText,
  periodText,
  statusKind,
  statusLabel,
  sumMoney,
  tabForRoute,
  text,
  todayIso,
  trustEntryCells,
  trustPath,
  validateEmail,
} from "../../aegis/web/static/js/portal/portal-model.js";

const row = (over = {}) => ({
  invoice_id: "a1", invoice_number: "INV-2026-0142", invoice_date: "2026-10-31", due_date: "2026-11-30",
  matter_number: "2025-0042", matter_title: "Castellan lease review", total: "1840.00", paid: "500.00",
  balance: "1340.00", status: "OPEN", days_past_due: 0, ...over,
});

test("text never shows null, undefined or None", () => {
  assert.equal(text(null), "");
  assert.equal(text(undefined, "-"), "-");
  assert.equal(text("None", "x"), "x");
  assert.equal(text("null"), "");
  assert.equal(text("undefined"), "");
  assert.equal(text("  Nora  "), "Nora");
  assert.equal(text(0), "0");
});

test("money formats decimal strings and falls back", () => {
  assert.equal(money("1234.56"), "$1,234.56");
  assert.equal(money("1840"), "$1,840.00");
  assert.equal(money(null), "");
  assert.equal(money(undefined, "$0.00"), "$0.00");
  assert.equal(money("abc"), "");
});

test("longDate gives weekday, day, month and year", () => {
  assert.equal(longDate("2026-12-07"), "Mon 7 Dec 2026");
  assert.equal(longDate("2026-11-13T15:00:00Z"), "Fri 13 Nov 2026");
  assert.equal(longDate(null), "");
  assert.equal(longDate("2026-02-30", "?"), "?");
  assert.equal(isIsoDate("2026-11-16"), true);
  assert.equal(isIsoDate(""), false);
});

test("todayIso pads month and day", () => {
  assert.equal(todayIso(new Date(2026, 0, 5)), "2026-01-05");
});

test("sumMoney adds exactly in cents", () => {
  assert.equal(sumMoney(["0.10", "0.20"]), "0.30");
  assert.equal(sumMoney(["1340.00", "99.5", null]), "1439.50");
  assert.equal(sumMoney([]), "0.00");
  assert.equal(sumMoney(["-5.25", "1.00"]), "-4.25");
});

test("open balance total counts only open invoices with a balance", () => {
  const rows = [
    row(),
    row({ invoice_id: "a2", balance: "250.25" }),
    row({ invoice_id: "a3", status: "PAID", balance: "0.00" }),
    row({ invoice_id: "a4", balance: "0.00" }),
  ];
  assert.equal(openBalanceTotal(rows), "1590.25");
  assert.deepEqual(openInvoices(rows).map((r) => r.invoice_id), ["a1", "a2"]);
  assert.equal(openBalanceTotal(null), "0.00");
});

test("overdue text and status labels", () => {
  assert.equal(overdueText(0), "");
  assert.equal(overdueText(1), "Overdue by 1 day");
  assert.equal(overdueText(12), "Overdue by 12 days");
  assert.equal(overdueText(null), "");
  assert.equal(statusLabel(row()), "Open");
  assert.equal(statusLabel(row({ days_past_due: 3 })), "Overdue by 3 days");
  assert.equal(statusLabel(row({ status: "PAID", balance: "0.00" })), "Paid");
  assert.equal(statusLabel({}), "Unknown");
  assert.equal(statusKind(row({ days_past_due: 3 })), "overdue");
  assert.equal(statusKind(row({ status: "PAID" })), "paid");
  assert.equal(statusKind(row()), "open");
});

test("filters default to OPEN", () => {
  assert.equal(normalizeFilter("paid"), "PAID");
  assert.equal(normalizeFilter("ALL"), "ALL");
  assert.equal(normalizeFilter("void"), "OPEN");
  assert.equal(normalizeFilter(undefined), "OPEN");
  assert.equal(invoicesPath("all"), "/portal/api/invoices?status=ALL");
});

test("parseRoute reads every hash route", () => {
  assert.deepEqual(parseRoute(""), { name: "invoices" });
  assert.deepEqual(parseRoute("#/"), { name: "invoices" });
  assert.deepEqual(parseRoute("#/invoices"), { name: "invoices" });
  assert.deepEqual(parseRoute("#/invoices/abc-1"), { name: "invoice", id: "abc-1" });
  assert.deepEqual(parseRoute("#/payments"), { name: "payments" });
  assert.deepEqual(parseRoute("#/trust"), { name: "trust" });
  assert.deepEqual(parseRoute("#/checkout/c-9"), { name: "checkout", id: "c-9" });
  assert.deepEqual(parseRoute("#/signin/tok123"), { name: "signin", token: "tok123" });
  assert.deepEqual(parseRoute("#/activate/tok456"), { name: "activate", token: "tok456" });
  assert.deepEqual(parseRoute("#/signin"), { name: "notfound" });
  assert.deepEqual(parseRoute("#/elsewhere"), { name: "notfound" });
  assert.deepEqual(parseRoute("#/invoices/a/b"), { name: "notfound" });
});

test("parseRoute accepts the emailed activation path", () => {
  assert.deepEqual(parseRoute("", "/portal/activate/tok789"), { name: "activate", token: "tok789" });
  assert.deepEqual(parseRoute("#/payments", "/portal/activate/tok789"), { name: "payments" });
  assert.deepEqual(parseRoute("", "/portal/"), { name: "invoices" });
});

test("tabForRoute", () => {
  assert.equal(tabForRoute({ name: "invoice" }), "invoices");
  assert.equal(tabForRoute({ name: "checkout" }), "invoices");
  assert.equal(tabForRoute({ name: "trust" }), "trust");
  assert.equal(tabForRoute({ name: "signin" }), "");
});

test("payment helpers", () => {
  const payment = {
    method: "CHECK", reference_number: "1043", status: "POSTED", returned_on: null,
    applied: [
      { invoice_number: "INV-1", amount: "500.00" },
      { invoice_number: null, amount: "20" },
    ],
  };
  assert.equal(methodLabel("CARD"), "Card");
  assert.equal(methodLabel("ACH"), "ACH");
  assert.equal(methodLabel("BANK_TRANSFER"), "Bank Transfer");
  assert.equal(methodLabel(null), "");
  assert.equal(paymentMethodText(payment), "Check (ref 1043)");
  assert.equal(paymentMethodText({ method: "CARD", reference_number: null }), "Card");
  assert.equal(appliedText(payment), "INV-1 ($500.00), Invoice ($20.00)");
  assert.equal(appliedText({}), "");
  assert.equal(paymentStatusText(payment), "Posted");
  assert.equal(
    paymentStatusText({ status: "RETURNED", returned_on: "2026-11-09" }),
    "Returned on Mon 9 Nov 2026",
  );
  assert.equal(paymentStatusText({ status: "RETURNED" }), "Returned");
});

test("trust helpers", () => {
  const cells = trustEntryCells({
    entry_date: "2026-11-05", description: "Retainer top-up", deposit: "1000.00", withdrawal: null,
    balance: "3000.00",
  });
  assert.deepEqual(cells, {
    date: "Thu 5 Nov 2026", description: "Retainer top-up", deposit: "$1,000.00", withdrawal: "",
    balance: "$3,000.00",
  });
  assert.equal(periodText("2026-11-01", "2026-11-13"), "Sun 1 Nov 2026 to Fri 13 Nov 2026");
  assert.equal(periodText(null, "2026-11-13"), "As of Fri 13 Nov 2026");
  assert.equal(trustPath("2026-11-13"), "/portal/api/trust-statement?as_of=2026-11-13");
  assert.equal(trustPath(""), "/portal/api/trust-statement");
  assert.equal(matterLabel({ matter_number: "2025-0042", matter_title: null }), "2025-0042");
});

test("paths encode ids", () => {
  assert.equal(invoicePdfPath("a b"), "/portal/api/invoices/a%20b/pdf");
});

test("validateEmail", () => {
  assert.equal(validateEmail("").ok, false);
  assert.equal(validateEmail("nora").ok, false);
  assert.deepEqual(validateEmail(" nora@castellan-bakery.example "), {
    ok: true, value: "nora@castellan-bakery.example", error: "",
  });
});

test("errorMessage prefers the API message", () => {
  assert.equal(errorMessage({ code: "SIGN_IN_INVALID", message: "This link is no longer valid." }),
    "This link is no longer valid.");
  assert.equal(errorMessage({ detail: "Not found" }), "Not found");
  assert.equal(errorMessage({ detail: [{ msg: "Field required" }] }), "Field required");
  assert.equal(errorMessage(null, "fallback"), "fallback");
  assert.equal(errorMessage({ message: null }, "fallback"), "fallback");
});

test("demo edition", () => {
  assert.equal(isDemo({ edition: "demo" }), true);
  assert.equal(isDemo({ edition: "production" }), false);
  assert.equal(isDemo(null), false);
  assert.equal(DEMO_BANNER, "Demo client portal: fictional data, nothing is sent or charged");
});
