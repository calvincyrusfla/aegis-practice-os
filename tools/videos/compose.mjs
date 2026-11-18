// Pure functions for the video pipeline: script checks, the timeline, captions (SRT), chapters,
// the transcript and the ffmpeg argument list. No file, process or network access happens here;
// render.mjs does the orchestration.

export const TITLE_SECONDS = 3;
export const END_SECONDS = 3;
export const LOWER_THIRD_SECONDS = 3;
export const SCENE_PADDING_SECONDS = 0.6;
export const FPS = 30;
export const WIDTH = 1920;
export const HEIGHT = 1080;
export const LOUDNESS_LUFS = -16;
export const DEMO_NOTE = 'Demo data: every name is fictional';

const TARGET_KEYS = ['role', 'text', 'selector'];

function fail(message) {
  throw new Error(message);
}

function isText(value) {
  return typeof value === 'string' && value.trim().length > 0;
}

function checkTarget(where, action, { allowRoleWithoutName = false } = {}) {
  const given = TARGET_KEYS.filter((key) => action[key] !== undefined);
  if (given.length !== 1) fail(`${where}: give exactly one of role, text or selector`);
  const key = given[0];
  if (!isText(action[key])) fail(`${where}: ${key} must be a non-empty string`);
  if (key === 'role' && !allowRoleWithoutName && !isText(action.name)) {
    fail(`${where}: a role target needs a name`);
  }
}

/** Checks one action and throws a readable error naming where it is. */
export function validateAction(action, where) {
  if (!action || typeof action !== 'object') fail(`${where}: an action must be an object`);
  switch (action.do) {
    case 'goto':
      if (!isText(action.hash) || !action.hash.startsWith('#')) {
        fail(`${where}: goto needs a hash like "#/review"`);
      }
      return;
    case 'click':
      checkTarget(where, action);
      return;
    case 'type':
      if (!isText(action.label)) fail(`${where}: type needs a label`);
      if (typeof action.text !== 'string') fail(`${where}: type needs text`);
      return;
    case 'press':
      if (!isText(action.key)) fail(`${where}: press needs a key`);
      return;
    case 'highlight':
      checkTarget(where, action);
      if (action.ms !== undefined && !(Number.isFinite(action.ms) && action.ms >= 0)) {
        fail(`${where}: highlight ms must be a positive number`);
      }
      return;
    case 'scroll': {
      const to = action.to;
      const ok = to === 'top' || to === 'bottom' || (to && typeof to === 'object' && isText(to.text));
      if (!ok) fail(`${where}: scroll to must be "top", "bottom" or {text}`);
      return;
    }
    case 'wait':
      if (!(Number.isFinite(action.ms) && action.ms >= 0)) fail(`${where}: wait needs ms`);
      return;
    case 'open':
      if (!isText(action.url) || !action.url.startsWith('/')) {
        fail(`${where}: open needs a url starting with /`);
      }
      return;
    default:
      fail(`${where}: unknown action "${action.do}"`);
  }
}

/** Checks a whole video script (the default export of tools/videos/scripts/<role>.mjs). */
export function validateScript(script) {
  if (!script || typeof script !== 'object') fail('The script must export a default object');
  if (!isText(script.id) || !/^[a-z0-9][a-z0-9-]*$/.test(script.id)) {
    fail('Script id must be lower case letters, digits and dashes');
  }
  for (const key of ['title', 'role', 'sign_in_as']) {
    if (!isText(script[key])) fail(`Script ${key} is missing`);
  }
  const viewport = script.viewport ?? { width: WIDTH, height: HEIGHT };
  if (viewport.width !== WIDTH || viewport.height !== HEIGHT) fail('Script viewport must be 1920x1080');
  if (!Array.isArray(script.scenes) || script.scenes.length === 0) fail('Script has no scenes');
  const seen = new Set();
  script.scenes.forEach((scene, index) => {
    const where = `Scene ${scene?.id ?? index + 1}`;
    if (!isText(scene?.id) || !/^[A-Za-z0-9_-]+$/.test(scene.id)) {
      fail(`Scene ${index + 1}: id must be letters, digits, dashes or underscores`);
    }
    if (seen.has(scene.id)) fail(`${where}: duplicate scene id`);
    seen.add(scene.id);
    if (!isText(scene.chapter)) fail(`${where}: chapter is missing`);
    if (!isText(scene.narration)) fail(`${where}: narration is missing`);
    if (!Array.isArray(scene.actions)) fail(`${where}: actions must be a list`);
    scene.actions.forEach((action, i) => validateAction(action, `${where}, action ${i + 1}`));
  });
  return script;
}

/** Splits narration into sentences on . ! or ? followed by white space. */
export function splitSentences(text) {
  return String(text)
    .replace(/\s+/g, ' ')
    .trim()
    .split(/(?<=[.!?]["')\]]?)\s+/)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
}

function pad(value, width = 2) {
  return String(value).padStart(width, '0');
}

/** Seconds to the SRT time form HH:MM:SS,mmm. */
export function formatSrtTime(seconds) {
  const totalMs = Math.max(0, Math.round(seconds * 1000));
  const ms = totalMs % 1000;
  const totalSeconds = Math.floor(totalMs / 1000);
  const s = totalSeconds % 60;
  const m = Math.floor(totalSeconds / 60) % 60;
  const h = Math.floor(totalSeconds / 3600);
  return `${pad(h)}:${pad(m)}:${pad(s)},${pad(ms, 3)}`;
}

/** Seconds to the YouTube chapter form MM:SS (H:MM:SS from one hour). */
export function formatChapterTime(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const s = total % 60;
  const m = Math.floor(total / 60) % 60;
  const h = Math.floor(total / 3600);
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

/** Rounds seconds to whole video frames so audio and video stay aligned after concat. */
export function toFrames(seconds, fps = FPS) {
  return Math.round(seconds * fps) / fps;
}

/** The shortest a scene may last: its narration plus a short pause. */
export function minimumSceneSeconds(audioSeconds) {
  return (Number(audioSeconds) || 0) + SCENE_PADDING_SECONDS;
}

/**
 * Places scenes on the final video timeline.
 * recorded: [{id, start, end}] in seconds of the raw recording.
 * audio: {scene_id: seconds}.
 * Returns {scenes: [{id, start, duration, audio, recStart, recEnd}], total}.
 */
export function buildTimeline(script, recorded, audio, options = {}) {
  const { titleSeconds = TITLE_SECONDS, endSeconds = END_SECONDS } = options;
  const byId = new Map(recorded.map((segment) => [segment.id, segment]));
  let cursor = titleSeconds;
  const scenes = script.scenes.map((scene) => {
    const segment = byId.get(scene.id);
    if (!segment) fail(`Scene ${scene.id} was not recorded`);
    const audioSeconds = Number(audio[scene.id]);
    if (!Number.isFinite(audioSeconds)) fail(`Scene ${scene.id} has no narration length`);
    const length = Math.max(segment.end - segment.start, minimumSceneSeconds(audioSeconds));
    const duration = toFrames(length);
    const placed = {
      id: scene.id,
      start: cursor,
      duration,
      audio: audioSeconds,
      recStart: segment.start,
      recEnd: segment.start + duration,
    };
    cursor += duration;
    return placed;
  });
  return { scenes, titleSeconds, endSeconds, total: toFrames(cursor + endSeconds) };
}

/** Captions: one per sentence, timed by the sentence's share of the scene audio by characters. */
export function buildSrt(script, timeline) {
  const cues = [];
  script.scenes.forEach((scene, index) => {
    const placed = timeline.scenes[index];
    const sentences = splitSentences(scene.narration);
    const totalChars = sentences.reduce((sum, sentence) => sum + sentence.length, 0);
    if (totalChars === 0) return;
    let before = 0;
    for (const sentence of sentences) {
      const start = placed.start + (placed.audio * before) / totalChars;
      before += sentence.length;
      const end = placed.start + (placed.audio * before) / totalChars;
      cues.push({ start, end, text: sentence });
    }
  });
  return cues
    .map((cue, i) => `${i + 1}\n${formatSrtTime(cue.start)} --> ${formatSrtTime(cue.end)}\n${cue.text}\n`)
    .join('\n');
}

/** Chapters, one line per change of chapter; the first always starts at 00:00. */
export function buildChapters(script, timeline) {
  const lines = [];
  let previous = null;
  script.scenes.forEach((scene, index) => {
    if (scene.chapter === previous) return;
    previous = scene.chapter;
    const start = lines.length === 0 ? 0 : timeline.scenes[index].start;
    lines.push(`${formatChapterTime(start)} ${scene.chapter}`);
  });
  return lines.join('\n') + '\n';
}

/** A Markdown transcript with each chapter's start time. */
export function buildTranscript(script, timeline) {
  const out = [`# ${script.title}`, '', `Role: ${script.role}`, '', `${DEMO_NOTE}.`, ''];
  let previous = null;
  script.scenes.forEach((scene, index) => {
    if (scene.chapter !== previous) {
      previous = scene.chapter;
      out.push(`## ${scene.chapter} (${formatChapterTime(timeline.scenes[index].start)})`, '');
    }
    out.push(splitSentences(scene.narration).join(' '), '');
  });
  return out.join('\n');
}

/**
 * The text files drawtext reads (textfile= with expansion=none, so no escaping is needed).
 * render.mjs writes them into the ffmpeg working directory.
 */
export function cardTextFiles(script) {
  const files = {
    'title.txt': script.title,
    'role.txt': script.role,
    'note.txt': DEMO_NOTE,
    'end.txt': 'Thanks for watching',
    'end-title.txt': `${script.title} (${script.role})`,
  };
  script.scenes.forEach((scene, index) => {
    files[`chapter-${index}.txt`] = scene.chapter;
  });
  return files;
}

function seconds(value) {
  return Number(value).toFixed(3);
}

function fontOption(fontFile) {
  return fontFile ? `fontfile=${fontFile}` : 'font=Sans';
}

function drawtext(file, fontFile, options) {
  return `drawtext=textfile=${file}:expansion=none:${fontOption(fontFile)}:${options}`;
}

function cardChain(label, duration, texts, fontFile) {
  const source = `color=c=0x0B1F33:s=${WIDTH}x${HEIGHT}:r=${FPS}:d=${seconds(duration)}`;
  const draws = texts.map(({ file, size, y, color = 'white' }) =>
    drawtext(file, fontFile, `fontcolor=${color}:fontsize=${size}:x=(w-text_w)/2:y=${y}`),
  );
  return `${source},${draws.join(',')},format=yuv420p,setsar=1[${label}]`;
}

/** The ffmpeg filter graph that builds the whole video and its audio. */
export function buildFilterGraph(timeline, { fontFile = null } = {}) {
  const n = timeline.scenes.length;
  const parts = [];
  parts.push(
    cardChain(
      'vtitle',
      timeline.titleSeconds,
      [
        { file: 'title.txt', size: 80, y: '(h/2)-160' },
        { file: 'role.txt', size: 48, y: '(h/2)-20', color: '0xC9D6E3' },
        { file: 'note.txt', size: 36, y: '(h/2)+100', color: '0xF2C94C' },
      ],
      fontFile,
    ),
  );
  const raw = timeline.scenes.map((_, i) => `[r${i}]`).join('');
  parts.push(`[0:v]split=${n}${raw}`);
  timeline.scenes.forEach((scene, i) => {
    const lower = drawtext(
      `chapter-${i}.txt`,
      fontFile,
      'fontcolor=white:fontsize=44:x=96:y=h-200:box=1:boxcolor=0x0B1F33@0.85:boxborderw=24'
        + `:enable='lt(t,${LOWER_THIRD_SECONDS})'`,
    );
    parts.push(
      `[r${i}]trim=start=${seconds(scene.recStart)}:end=${seconds(scene.recEnd)},setpts=PTS-STARTPTS,`
        + `scale=${WIDTH}:${HEIGHT},fps=${FPS},`
        + `tpad=stop_mode=clone:stop_duration=${seconds(scene.duration)},`
        + `trim=duration=${seconds(scene.duration)},setsar=1,format=yuv420p,${lower}[v${i}]`,
    );
  });
  parts.push(
    cardChain(
      'vend',
      timeline.endSeconds,
      [
        { file: 'end.txt', size: 72, y: '(h/2)-100' },
        { file: 'end-title.txt', size: 44, y: '(h/2)+10', color: '0xC9D6E3' },
        { file: 'note.txt', size: 36, y: '(h/2)+110', color: '0xF2C94C' },
      ],
      fontFile,
    ),
  );
  const videos = ['[vtitle]', ...timeline.scenes.map((_, i) => `[v${i}]`), '[vend]'].join('');
  parts.push(`${videos}concat=n=${n + 2}:v=1:a=0[vout]`);
  timeline.scenes.forEach((scene, i) => {
    const delay = Math.round(scene.start * 1000);
    parts.push(
      `[${i + 1}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,`
        + `adelay=${delay}|${delay}[a${i}]`,
    );
  });
  const audios = timeline.scenes.map((_, i) => `[a${i}]`).join('');
  parts.push(
    `${audios}amix=inputs=${n}:duration=longest:normalize=0,apad,atrim=end=${seconds(timeline.total)},`
      + `loudnorm=I=${LOUDNESS_LUFS}:TP=-1.5:LRA=11,aresample=48000[aout]`,
  );
  return parts.join(';\n');
}

/**
 * The ffmpeg arguments (without the program name). Run ffmpeg with the working directory that
 * holds the card text files (and font.ttf when fontFile is given).
 */
export function buildFfmpegArgs({ recording, sceneAudio, timeline, output, fontFile = null }) {
  if (sceneAudio.length !== timeline.scenes.length) fail('One narration file is needed per scene');
  const args = ['-y', '-hide_banner', '-loglevel', 'error', '-i', recording];
  for (const wav of sceneAudio) args.push('-i', wav);
  args.push(
    '-filter_complex', buildFilterGraph(timeline, { fontFile }),
    '-map', '[vout]', '-map', '[aout]',
    '-t', seconds(timeline.total),
    '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p', '-r', String(FPS),
    '-c:a', 'aac', '-b:a', '160k', '-ar', '48000',
    '-movflags', '+faststart',
    output,
  );
  return args;
}
