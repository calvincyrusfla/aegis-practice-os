import test from "node:test";
import assert from "node:assert/strict";
import {
  apiPath,
  documentUrl,
  formatWhen,
  pageState,
  stateMessage,
  tokenFromPath,
  validateName,
  validateReason,
} from "../../aegis/web/static/js/sign-model.js";

test("tokenFromPath reads the token", () => {
  assert.equal(tokenFromPath("/sign/abc123"), "abc123");
  assert.equal(tokenFromPath("/sign/abc123/"), "abc123");
  assert.equal(tokenFromPath("/sign/"), "");
  assert.equal(tokenFromPath("/other/abc"), "");
  assert.equal(tokenFromPath(undefined), "");
});

test("api paths", () => {
  assert.equal(apiPath("t"), "/api/sign/t");
  assert.equal(documentUrl("t"), "/api/sign/t/document.pdf");
  assert.equal(apiPath("a b", "/sign"), "/api/sign/a%20b/sign");
});

test("pageState", () => {
  assert.equal(pageState({ status: "SENT" }), "open");
  assert.equal(pageState({ status: "signed" }), "signed");
  assert.equal(pageState({ status: "DECLINED" }), "declined");
  assert.equal(pageState({ status: "VOID" }), "unavailable");
  assert.equal(pageState(null), "unavailable");
});

test("stateMessage", () => {
  assert.match(stateMessage("signed", { completed_at: "2026-11-16T10:30:00Z" }), /2026-11-16 10:30 UTC/);
  assert.match(stateMessage("declined", null), /declined/);
  assert.match(stateMessage("unavailable", null), /no longer valid/);
  assert.equal(stateMessage("open", null), "");
});

test("formatWhen falls back on bad input", () => {
  assert.equal(formatWhen("nope"), "nope");
});

test("validators", () => {
  assert.equal(validateName("  Ada   Lovelace ").value, "Ada Lovelace");
  assert.equal(validateName(" ").ok, false);
  assert.equal(validateReason("  ").ok, false);
  assert.deepEqual(validateReason(" no ").value, "no");
});
