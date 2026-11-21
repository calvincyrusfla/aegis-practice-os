// Records a video script with Playwright: one browser context with recordVideo at 1920x1080,
// the cursor overlay from cursor.js, and a scene timer that notes where each scene starts and
// ends in the raw recording. Sign-in happens first in a separate, unrecorded context whose
// cookies (and local storage) are handed to the recording context.

import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { chromium } from 'playwright';

import { HEIGHT, WIDTH, minimumSceneSeconds } from './compose.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CURSOR_MS = 500;
const TYPE_DELAY_MS = 25;
const ACTION_TIMEOUT_MS = 10_000;
const IDLE_TIMEOUT_MS = 20_000;
const IDLE_QUIET_MS = 500;
const SETTLE_MS = 400;

/** Thrown when an action fails; render.mjs logs it and exits with code 1. */
export class ActionError extends Error {
  constructor(sceneId, target, cause) {
    super(`Scene "${sceneId}": ${target} failed: ${cause?.message ?? cause}`);
    this.name = 'ActionError';
    this.sceneId = sceneId;
    this.target = target;
  }
}

/** A short description of an action for logs and errors. */
export function describeAction(action) {
  const parts = [action.do];
  if (action.role) parts.push(`role=${action.role}`, `name="${action.name}"`);
  if (action.text !== undefined && action.do !== 'type') parts.push(`text="${action.text}"`);
  if (action.selector) parts.push(`selector="${action.selector}"`);
  if (action.label) parts.push(`label="${action.label}"`);
  if (action.hash) parts.push(action.hash);
  if (action.url) parts.push(action.url);
  if (action.key) parts.push(action.key);
  if (action.to !== undefined) parts.push(`to=${JSON.stringify(action.to)}`);
  if (action.ms !== undefined) parts.push(`${action.ms} ms`);
  return parts.join(' ');
}

/** Notes scene start and end times, in seconds since the recording began. */
export class SceneTimer {
  constructor(now = () => Date.now()) {
    this.now = now;
    this.origin = now();
    this.segments = [];
    this.current = null;
  }

  elapsed() {
    return (this.now() - this.origin) / 1000;
  }

  start(id) {
    this.current = { id, start: this.elapsed() };
  }

  sceneSeconds() {
    return this.current ? this.elapsed() - this.current.start : 0;
  }

  end() {
    if (!this.current) return;
    this.segments.push({ ...this.current, end: this.elapsed() });
    this.current = null;
  }
}

/** Counts requests in flight so a navigation can wait until the network has been quiet. */
function networkWatcher(page) {
  let inflight = 0;
  let lastChange = Date.now();
  page.on('request', () => {
    inflight += 1;
    lastChange = Date.now();
  });
  const settle = () => {
    inflight = Math.max(0, inflight - 1);
    lastChange = Date.now();
  };
  page.on('requestfinished', settle);
  page.on('requestfailed', settle);
  return async function waitForIdle() {
    await page.waitForTimeout(SETTLE_MS);
    const started = Date.now();
    while (Date.now() - started < IDLE_TIMEOUT_MS) {
      if (inflight === 0 && Date.now() - lastChange >= IDLE_QUIET_MS) return;
      await page.waitForTimeout(100);
    }
    throw new Error(`the network did not go idle within ${IDLE_TIMEOUT_MS} ms`);
  };
}

/** Closes the first-visit tour card if it is showing. */
async function dismissTourOffer(page) {
  const card = page.locator('.tour-offer');
  if ((await card.count()) === 0 || !(await card.first().isVisible())) return;
  await card.getByRole('button', { name: 'Not now' }).click({ timeout: ACTION_TIMEOUT_MS });
}

function locate(page, action) {
  if (action.role) return page.getByRole(action.role, { name: action.name }).first();
  if (action.text !== undefined) return page.getByText(action.text).first();
  if (action.selector) return page.locator(action.selector).first();
  if (action.label) return page.getByLabel(action.label).first();
  throw new Error('no target given');
}

async function centreOf(locator) {
  await locator.waitFor({ state: 'visible', timeout: ACTION_TIMEOUT_MS });
  await locator.scrollIntoViewIfNeeded({ timeout: ACTION_TIMEOUT_MS });
  const box = await locator.boundingBox();
  if (!box) throw new Error('the element has no size on screen');
  return { box, x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

async function glideTo(page, locator) {
  const target = await centreOf(locator);
  await page.evaluate(
    ([x, y, ms]) => window.__aegisCursor?.moveTo(x, y, ms),
    [target.x, target.y, CURSOR_MS],
  );
  await page.mouse.move(target.x, target.y);
  return target;
}

async function ripple(page, target) {
  await page.evaluate(([x, y]) => window.__aegisCursor?.ripple(x, y), [target.x, target.y]);
}

async function scrollPage(page, where) {
  await page.evaluate((to) => {
    const boxes = [document.scrollingElement, document.getElementById('main')].filter(Boolean);
    for (const box of boxes) {
      box.scrollTo({ top: to === 'top' ? 0 : box.scrollHeight, behavior: 'smooth' });
    }
  }, where);
  await page.waitForTimeout(800);
}

async function runAction(page, action, ctx) {
  switch (action.do) {
    case 'goto':
      await page.evaluate((hash) => {
        window.location.hash = hash;
      }, action.hash);
      await ctx.afterNavigation();
      return;
    case 'open':
      await page.goto(new URL(action.url, ctx.base).href, { waitUntil: 'load' });
      await ctx.afterNavigation();
      return;
    case 'click': {
      const locator = locate(page, action);
      const target = await glideTo(page, locator);
      await ripple(page, target);
      await locator.click({ timeout: ACTION_TIMEOUT_MS });
      await ctx.afterNavigation();
      return;
    }
    case 'type': {
      const locator = page.getByLabel(action.label).first();
      const target = await glideTo(page, locator);
      await ripple(page, target);
      await locator.click({ timeout: ACTION_TIMEOUT_MS });
      await locator.pressSequentially(action.text, { delay: TYPE_DELAY_MS, timeout: 0 });
      return;
    }
    case 'press':
      await page.keyboard.press(action.key);
      await page.waitForTimeout(300);
      await ctx.afterNavigation();
      return;
    case 'highlight': {
      const ms = action.ms ?? 1800;
      const locator = locate(page, action);
      const target = await glideTo(page, locator);
      await page.evaluate(([rect, time]) => window.__aegisCursor?.highlight(rect, time), [target.box, ms]);
      await page.waitForTimeout(ms);
      return;
    }
    case 'scroll':
      if (typeof action.to === 'object') {
        await glideTo(page, page.getByText(action.to.text).first());
        await page.waitForTimeout(300);
      } else {
        await scrollPage(page, action.to);
      }
      return;
    case 'wait':
      await page.waitForTimeout(action.ms);
      return;
    default:
      throw new Error(`unknown action "${action.do}"`);
  }
}

async function signIn(browser, base, script) {
  const context = await browser.newContext({ viewport: { width: WIDTH, height: HEIGHT } });
  try {
    const page = await context.newPage();
    const waitForIdle = networkWatcher(page);
    await page.goto(new URL('/', base).href, { waitUntil: 'load' });
    await waitForIdle();
    const button = page.getByRole('button', { name: `Sign in as ${script.sign_in_as}` }).first();
    try {
      await button.click({ timeout: ACTION_TIMEOUT_MS });
      await page.locator('.signin').waitFor({ state: 'detached', timeout: ACTION_TIMEOUT_MS });
      await waitForIdle();
    } catch (error) {
      throw new ActionError('sign-in', `sign in as "${script.sign_in_as}"`, error);
    }
    return await context.storageState();
  } finally {
    await context.close();
  }
}

/**
 * Records every scene. audio is {scene_id: seconds}. Returns
 * {video: path of the raw .webm, segments: [{id, start, end}]}.
 */
export async function record({ script, base, workDir, audio, headless = true, log = console.log }) {
  const browser = await chromium.launch({ headless });
  try {
    const storageState = await signIn(browser, base, script);
    const context = await browser.newContext({
      storageState,
      viewport: { width: WIDTH, height: HEIGHT },
      deviceScaleFactor: 1,
      recordVideo: { dir: workDir, size: { width: WIDTH, height: HEIGHT } },
    });
    await context.addInitScript({ content: await readFile(path.join(HERE, 'cursor.js'), 'utf8') });
    const page = await context.newPage();
    const timer = new SceneTimer();
    const waitForIdle = networkWatcher(page);
    const ctx = {
      base,
      async afterNavigation() {
        await waitForIdle();
        await dismissTourOffer(page);
        await page.evaluate(() => window.__aegisCursor?.show());
      },
    };
    let ok = false;
    try {
      try {
        await page.goto(new URL('/', base).href, { waitUntil: 'load' });
        await ctx.afterNavigation();
      } catch (error) {
        throw new ActionError('start', 'open the app after sign-in', error);
      }
      for (const scene of script.scenes) {
        log(`Recording scene ${scene.id}`);
        timer.start(scene.id);
        for (const action of scene.actions) {
          try {
            await runAction(page, action, ctx);
          } catch (error) {
            throw new ActionError(scene.id, describeAction(action), error);
          }
        }
        const remaining = minimumSceneSeconds(audio[scene.id]) - timer.sceneSeconds();
        if (remaining > 0) await page.waitForTimeout(Math.ceil(remaining * 1000));
        timer.end();
      }
      await page.waitForTimeout(500);
      ok = true;
    } finally {
      await context.close();
    }
    const video = page.video();
    if (!ok || !video) throw new Error('No video was recorded');
    return { video: await video.path(), segments: timer.segments };
  } finally {
    await browser.close();
  }
}
