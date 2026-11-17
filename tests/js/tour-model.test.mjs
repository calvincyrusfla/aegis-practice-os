import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  ARROW_INSET,
  BUBBLE_GAP,
  VIEWPORT_MARGIN,
  bubblePosition,
  centredPosition,
  clampStep,
  cutoutPanels,
  doneStep,
  hasTarget,
  parseProgress,
  progressRecord,
  stepLabel,
  text,
  toursForRoles,
  tourSteps,
  validateTour,
  waitTimeout,
} from "../../aegis/web/static/js/tour/tour-model.js";

const tour = {
  id: "associate-basics",
  role_keys: ["associate"],
  title: "Your day at Hale & Whitcombe LLP",
  summary: "Timer, calendar and matters.",
  steps: [
    {
      route: "#/my-day",
      target: "#timer",
      title: "Timer",
      body: "Start the clock here.",
      placement: "bottom",
    },
    {
      route: "#/calendar/month",
      targetText: { selector: "h2", text: "Westmark deadlines" },
      title: "Deadlines",
      body: "Court dates for the State of Westmark.",
      placement: "auto",
      wait_ms: 1200,
    },
    { route: null, target: null, title: "That is it", body: "Ask a partner if anything is unclear." },
  ],
};

const viewport = { width: 1280, height: 800 };
const bubble = { width: 320, height: 160 };

test("text never shows null, undefined or None", () => {
  assert.equal(text(null), "");
  assert.equal(text(undefined, "-"), "-");
  assert.equal(text("undefined"), "");
  assert.equal(text(" Timer "), "Timer");
});

test("a well-formed tour has no problems", () => {
  assert.deepEqual(validateTour(tour), []);
});

test("validation reports missing tour, title, body and empty steps", () => {
  assert.deepEqual(validateTour(null), ["The tour is missing."]);
  assert.ok(validateTour({ id: "x", title: "X", steps: [] }).includes("The tour has no steps."));
  const untitled = validateTour({ id: "x", steps: [{ title: "a", body: "b" }] });
  assert.ok(untitled.includes("The tour has no title."));
  const problems = validateTour({ id: "x", title: "X", steps: [{ body: "b" }, { title: "a", body: "  " }] });
  assert.ok(problems.includes("Step 1 has no title."));
  assert.ok(problems.includes("Step 2 has no body."));
});

test("validation reports bad placement, wait_ms out of range, bad route and target text", () => {
  const steps = [
    { title: "a", body: "b", placement: "middle" },
    { title: "a", body: "b", wait_ms: 6000 },
    { title: "a", body: "b", wait_ms: -1 },
    { title: "a", body: "b", wait_ms: "fast" },
    { title: "a", body: "b", route: "/calendar" },
    { title: "a", body: "b", targetText: { selector: "h2" } },
  ];
  const problems = validateTour({ id: "x", title: "X", steps });
  assert.ok(problems.some((p) => p.startsWith("Step 1 has an unknown placement")));
  assert.ok(problems.some((p) => p.startsWith("Step 2 waits")));
  assert.ok(problems.some((p) => p.startsWith("Step 3 waits")));
  assert.ok(problems.some((p) => p.startsWith("Step 4 waits")));
  assert.ok(problems.some((p) => p.startsWith("Step 5 has a route")));
  assert.ok(problems.some((p) => p.startsWith("Step 6 needs both")));
  for (const p of problems) assert.doesNotMatch(p, /null|undefined/);
  const longest = { title: "a", body: "b", wait_ms: 5000 };
  assert.deepEqual(validateTour({ id: "x", title: "X", steps: [longest] }), []);
});

test("wait timeout is wait_ms times five, defaulting to 600 and capped at 5000", () => {
  assert.equal(waitTimeout({}), 3000);
  assert.equal(waitTimeout({ wait_ms: 1200 }), 6000);
  assert.equal(waitTimeout({ wait_ms: 90000 }), 25000);
  assert.equal(waitTimeout(null), 3000);
});

test("steps end with a Done card and labels count it", () => {
  const steps = tourSteps(tour);
  assert.equal(steps.length, 4);
  assert.equal(steps[3].done, true);
  assert.match(doneStep(tour).body, /Hale & Whitcombe LLP/);
  assert.doesNotMatch(doneStep({}).body, /null|undefined/);
  assert.equal(stepLabel(0, 4), "Step 1 of 4");
  assert.equal(stepLabel(3, 4), "Step 4 of 4");
  assert.equal(hasTarget(tour.steps[0]), true);
  assert.equal(hasTarget(tour.steps[1]), true);
  assert.equal(hasTarget(tour.steps[2]), false);
  assert.equal(clampStep(9, 4), 3);
  assert.equal(clampStep(-2, 4), 0);
  assert.equal(clampStep("2", 4), 0);
});

test("bubble sits below, above, left and right of a target as asked", () => {
  const target = { top: 300, left: 500, width: 200, height: 40 };
  const below = bubblePosition({ target, bubble, viewport, placement: "bottom" });
  assert.equal(below.placement, "bottom");
  assert.equal(below.top, 340 + BUBBLE_GAP);
  assert.equal(below.left, 600 - 160);
  assert.deepEqual(below.arrow, { edge: "top", offset: 160 });

  const above = bubblePosition({ target, bubble, viewport, placement: "top" });
  assert.equal(above.placement, "top");
  assert.equal(above.top, 300 - BUBBLE_GAP - 160);
  assert.equal(above.arrow.edge, "bottom");

  const right = bubblePosition({ target, bubble, viewport, placement: "right" });
  assert.equal(right.placement, "right");
  assert.equal(right.left, 700 + BUBBLE_GAP);
  assert.equal(right.top, 320 - 80);
  assert.deepEqual(right.arrow, { edge: "left", offset: 80 });

  const left = bubblePosition({ target, bubble, viewport, placement: "left" });
  assert.equal(left.placement, "left");
  assert.equal(left.left, 500 - BUBBLE_GAP - 320);
  assert.equal(left.arrow.edge, "right");
});

// The side used for a target at (top, left) of the given size on the 1280 x 800 viewport.
function sideFor(top, left, placement, width = 100, height = 30) {
  return bubblePosition({ target: { top, left, width, height }, bubble, viewport, placement }).placement;
}

test("bubble flips away from each viewport edge", () => {
  assert.equal(sideFor(10, 500, "top"), "bottom");
  assert.equal(sideFor(760, 500, "bottom"), "top");
  assert.equal(sideFor(300, 10, "left"), "right");
  assert.equal(sideFor(300, 1170, "right"), "left");
});

test("auto prefers below, then above, then the sides", () => {
  assert.equal(sideFor(300, 500, undefined), "bottom");
  assert.equal(sideFor(700, 500, "auto"), "top");
  assert.equal(sideFor(50, 100, "auto", 100, 700), "right");
  assert.equal(sideFor(50, 1080, "auto", 100, 700), "left");
  assert.equal(sideFor(300, 500, "sideways"), "bottom");
});

test("bubble is clamped inside a 360px viewport and the arrow still points at the target", () => {
  const phone = { width: 360, height: 640 };
  const wide = { width: 340, height: 180 };
  const nearRight = bubblePosition({ target: { top: 100, left: 320, width: 32, height: 32 }, bubble: wide,
    viewport: phone, placement: "bottom" });
  assert.equal(nearRight.placement, "bottom");
  assert.equal(nearRight.left, 360 - 340 - VIEWPORT_MARGIN);
  assert.ok(nearRight.left + nearRight.width <= 360 - VIEWPORT_MARGIN);
  assert.equal(nearRight.arrow.offset, 336 - nearRight.left);

  const nearLeft = bubblePosition({ target: { top: 100, left: 0, width: 10, height: 32 }, bubble: wide,
    viewport: phone, placement: "bottom" });
  assert.equal(nearLeft.left, VIEWPORT_MARGIN);
  assert.equal(nearLeft.arrow.offset, ARROW_INSET);

  const tooWide = bubblePosition({
    target: { top: 100, left: 150, width: 60, height: 32 },
    bubble: { width: 500, height: 180 },
    viewport: phone,
    placement: "right",
  });
  assert.equal(tooWide.width, 360 - 2 * VIEWPORT_MARGIN);
  assert.equal(tooWide.left, VIEWPORT_MARGIN);
  assert.ok(["bottom", "top"].includes(tooWide.placement));

  const tall = bubblePosition({
    target: { top: 300, left: 100, width: 60, height: 30 },
    bubble: { width: 300, height: 900 },
    viewport: phone,
  });
  assert.equal(tall.top, VIEWPORT_MARGIN);
});

test("steps without a target get a centred card with no arrow", () => {
  const card = bubblePosition({ target: null, bubble, viewport });
  assert.deepEqual(card, { top: 320, left: 480, width: 320, placement: "center", arrow: null });
  const phone = centredPosition({ width: 400, height: 200 }, { width: 360, height: 640 });
  assert.equal(phone.left, VIEWPORT_MARGIN);
  assert.equal(phone.width, 344);
});

test("cut-out panels surround the padded target and stay inside the viewport", () => {
  const { hole, panels } = cutoutPanels({ top: 100, left: 200, width: 50, height: 20 }, viewport, 6);
  assert.deepEqual(hole, { top: 94, left: 194, width: 62, height: 32 });
  assert.deepEqual(panels[0], { top: 0, left: 0, width: 1280, height: 94 });
  assert.deepEqual(panels[1], { top: 126, left: 0, width: 1280, height: 674 });
  assert.deepEqual(panels[2], { top: 94, left: 0, width: 194, height: 32 });
  assert.deepEqual(panels[3], { top: 94, left: 256, width: 1024, height: 32 });
  const edge = cutoutPanels({ top: -20, left: -10, width: 40, height: 40 }, viewport, 6);
  assert.equal(edge.hole.top, 0);
  assert.equal(edge.hole.left, 0);
});

test("progress is saved as {tour_id, step, saved_at} and read back", () => {
  const now = new Date("2026-11-17T09:00:00Z");
  const record = progressRecord("associate-basics", 2, now);
  assert.deepEqual(record, { tour_id: "associate-basics", step: 2, saved_at: "2026-11-17T09:00:00.000Z" });
  assert.deepEqual(parseProgress(JSON.stringify(record), new Date("2026-11-17T10:00:00Z")), record);
  assert.deepEqual(parseProgress(record, now), record);
  assert.equal(progressRecord("x", -3, now).step, 0);
});

test("progress older than 12 hours, from the future or malformed is ignored", () => {
  const record = progressRecord("associate-basics", 1, new Date("2026-11-17T09:00:00Z"));
  assert.ok(parseProgress(record, new Date("2026-11-17T20:59:00Z")));
  assert.equal(parseProgress(record, new Date("2026-11-17T21:00:01Z")), null);
  assert.equal(parseProgress(record, new Date("2026-11-17T08:00:00Z")), null);
  assert.equal(parseProgress("{not json", new Date()), null);
  assert.equal(parseProgress(null), null);
  assert.equal(parseProgress({ tour_id: "", step: 1, saved_at: record.saved_at }), null);
  assert.equal(parseProgress({ tour_id: "a", step: 1.5, saved_at: record.saved_at }), null);
  assert.equal(parseProgress({ tour_id: "a", step: 1, saved_at: "yesterday" }), null);
});

test("tours are filtered by role keys", () => {
  const tours = [
    { id: "partner", role_keys: ["managing_partner", "partner"], title: "Partner", steps: [] },
    { id: "associate", role_keys: ["associate"], title: "Associate", steps: [] },
    { id: "everyone", role_keys: [], title: "Welcome", steps: [] },
    null,
  ];
  assert.deepEqual(toursForRoles(tours, ["associate"]).map((t) => t.id), ["associate", "everyone"]);
  assert.deepEqual(toursForRoles(tours, ["partner", "associate"]).map((t) => t.id),
    ["partner", "associate", "everyone"]);
  assert.deepEqual(toursForRoles(tours, []).map((t) => t.id), ["everyone"]);
  assert.deepEqual(toursForRoles(null, ["associate"]), []);
  assert.deepEqual(toursForRoles(tours, null).map((t) => t.id), ["everyone"]);
});

test("the engine module loads without a DOM and exports the contract", async () => {
  const engine = await import("../../aegis/web/static/js/tour/tour.js");
  assert.equal(typeof engine.startTour, "function");
  assert.equal(typeof engine.resumeTour, "function");
  assert.equal(typeof engine.TOUR_STORAGE_KEY, "string");
  const stopped = engine.startTour({ id: "empty", title: "Empty", steps: [] });
  assert.equal(typeof stopped.stop, "function");
});

test("tour sources keep lines under 110 characters and load the stylesheet", () => {
  const read = (file) => readFileSync(fileURLToPath(new URL(file, import.meta.url)), "utf8");
  const files = [
    "../../aegis/web/static/js/tour/tour.js",
    "../../aegis/web/static/js/tour/tour-model.js",
    "../../aegis/web/static/css/tour.css",
    "./tour-model.test.mjs",
  ];
  for (const file of files) {
    read(file)
      .split("\n")
      .forEach((line, i) => assert.ok(line.length < 110, file + ":" + (i + 1) + " is too long"));
  }
  const engine = read("../../aegis/web/static/js/tour/tour.js");
  assert.match(engine, /ensureStylesheet\(STYLESHEET\)/);
  assert.match(engine, /role: 'dialog'/);
  assert.match(engine, /'aria-live': 'polite'/);
  const css = read("../../aegis/web/static/css/tour.css");
  assert.match(css, /prefers-reduced-motion/);
  assert.doesNotMatch(css.replace(/\/\*[\s\S]*?\*\//g, ""), /#[0-9a-fA-F]{3,6}\b|rgba?\(/);
  assert.doesNotMatch(css.match(/\.tour-bubble \{[\s\S]*?\}/)[0], /overflow:\s*(auto|hidden|scroll)/);
});
