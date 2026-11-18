#!/usr/bin/env node
// Renders one narrated tutorial video. Orchestration only: the logic lives in compose.mjs
// (pure, tested), recorder.mjs (Playwright) and tts.py (Piper).
//
// node tools/videos/render.mjs --script tools/videos/scripts/<role>.mjs \
//   [--base http://127.0.0.1:8711] [--out dist/videos] [--font path/to/font.ttf] [--headed]

import { spawn } from 'node:child_process';
import { copyFile, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { fileURLToPath, pathToFileURL } from 'node:url';

import {
  buildChapters,
  buildFfmpegArgs,
  buildSrt,
  buildTimeline,
  buildTranscript,
  cardTextFiles,
  validateScript,
} from './compose.mjs';
import { record } from './recorder.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));

function run(command, args, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { stdio: 'inherit', ...options });
    child.on('error', (error) => reject(new Error(`Could not start ${command}: ${error.message}`)));
    child.on('exit', (code) => {
      if (code === 0) resolve();
      else reject(new Error(`${command} exited with code ${code}`));
    });
  });
}

function pythonCommand() {
  if (process.env.PYTHON) return process.env.PYTHON;
  return process.platform === 'win32' ? 'python' : 'python3';
}

async function main() {
  const { values } = parseArgs({
    options: {
      script: { type: 'string' },
      base: { type: 'string', default: 'http://127.0.0.1:8711' },
      out: { type: 'string', default: 'dist/videos' },
      font: { type: 'string' },
      headed: { type: 'boolean', default: false },
      keep: { type: 'boolean', default: false },
    },
  });
  if (!values.script) throw new Error('Give --script tools/videos/scripts/<role>.mjs');

  const scriptPath = path.resolve(values.script);
  const script = validateScript((await import(pathToFileURL(scriptPath).href)).default);
  const outDir = path.resolve(values.out);
  const workDir = path.join(outDir, `${script.id}.work`);
  const audioDir = path.join(workDir, 'audio');
  await rm(workDir, { recursive: true, force: true });
  await mkdir(audioDir, { recursive: true });

  console.log(`1/3 Narration for "${script.title}"`);
  const scenesJson = path.join(workDir, 'scenes.json');
  const scenes = script.scenes.map(({ id, narration }) => ({ id, narration }));
  await writeFile(scenesJson, JSON.stringify({ scenes }, null, 2));
  await run(pythonCommand(), [path.join(HERE, 'tts.py'), '--script-json', scenesJson, '--out', audioDir]);
  const audio = JSON.parse(await readFile(path.join(audioDir, 'durations.json'), 'utf8'));

  console.log('2/3 Recording the browser');
  const recording = await record({ script, base: values.base, workDir, audio, headless: !values.headed });

  console.log('3/3 Composing with ffmpeg');
  const timeline = buildTimeline(script, recording.segments, audio);
  for (const [name, text] of Object.entries(cardTextFiles(script))) {
    await writeFile(path.join(workDir, name), text, 'utf8');
  }
  let fontFile = null;
  if (values.font) {
    await copyFile(path.resolve(values.font), path.join(workDir, 'font.ttf'));
    fontFile = 'font.ttf';
  }
  const output = path.join(outDir, `${script.id}.mp4`);
  const args = buildFfmpegArgs({
    recording: recording.video,
    sceneAudio: script.scenes.map((scene) => path.join(audioDir, `${scene.id}.wav`)),
    timeline,
    output,
    fontFile,
  });
  await run(process.env.FFMPEG || 'ffmpeg', args, { cwd: workDir });

  const outputs = {
    [`${script.id}.srt`]: buildSrt(script, timeline),
    [`${script.id}.chapters.txt`]: buildChapters(script, timeline),
    [`${script.id}.transcript.md`]: buildTranscript(script, timeline),
  };
  for (const [name, text] of Object.entries(outputs)) {
    await writeFile(path.join(outDir, name), text, 'utf8');
  }
  if (!values.keep) await rm(workDir, { recursive: true, force: true });
  console.log(`Done: ${output} (${timeline.total.toFixed(1)} s)`);
}

main().catch((error) => {
  if (error?.name === 'ActionError') {
    console.error(`Render failed in scene "${error.sceneId}" at target: ${error.target}`);
  }
  console.error(error?.message ?? error);
  process.exit(1);
});
