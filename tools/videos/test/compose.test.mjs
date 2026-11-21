import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  DEMO_NOTE,
  buildChapters,
  buildFfmpegArgs,
  buildFilterGraph,
  buildSrt,
  buildTimeline,
  buildTranscript,
  cardTextFiles,
  formatChapterTime,
  formatSrtTime,
  minimumSceneSeconds,
  splitSentences,
  toFrames,
  validateScript,
} from '../compose.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));

function sampleScript() {
  return {
    id: 'associate',
    title: 'A day as an Associate',
    role: 'Associate',
    sign_in_as: 'Elena Vance',
    viewport: { width: 1920, height: 1080 },
    scenes: [
      {
        id: 'intro',
        chapter: 'Your home page',
        narration: 'Welcome to Aegis. This is your home page!',
        actions: [{ do: 'goto', hash: '#/' }, { do: 'highlight', text: 'Today', ms: 1000 }],
      },
      {
        id: 'time',
        chapter: 'Recording time',
        narration: 'Start a timer. Then write a narrative?',
        actions: [
          { do: 'click', role: 'button', name: 'Start timer' },
          { do: 'type', label: 'Narrative', text: 'Drafted motion' },
          { do: 'press', key: 'Control+K' },
        ],
      },
      {
        id: 'time-2',
        chapter: 'Recording time',
        narration: 'Save it.',
        actions: [{ do: 'scroll', to: 'bottom' }, { do: 'wait', ms: 200 }, { do: 'open', url: '/m/' }],
      },
    ],
  };
}

const RECORDED = [
  { id: 'intro', start: 1.2, end: 6.0 },
  { id: 'time', start: 6.0, end: 8.0 },
  { id: 'time-2', start: 8.0, end: 70.0 },
];
const AUDIO = { intro: 4.0, time: 3.0, 'time-2': 1.0 };

test('splitSentences splits on sentence ends and collapses white space', () => {
  const parts = splitSentences('  One two.  Three?\nFour! Five');
  assert.deepEqual(parts, ['One two.', 'Three?', 'Four!', 'Five']);
  assert.deepEqual(splitSentences('He said "stop." Then left.'), ['He said "stop."', 'Then left.']);
  assert.deepEqual(splitSentences(''), []);
});

test('formatSrtTime uses HH:MM:SS,mmm', () => {
  assert.equal(formatSrtTime(0), '00:00:00,000');
  assert.equal(formatSrtTime(3.0456), '00:00:03,046');
  assert.equal(formatSrtTime(3725.5), '01:02:05,500');
  assert.equal(formatSrtTime(-1), '00:00:00,000');
});

test('formatChapterTime uses MM:SS and H:MM:SS', () => {
  assert.equal(formatChapterTime(0), '00:00');
  assert.equal(formatChapterTime(65.9), '01:05');
  assert.equal(formatChapterTime(3661), '1:01:01');
});

test('buildTimeline places scenes after the title card and keeps the narration length', () => {
  const timeline = buildTimeline(sampleScript(), RECORDED, AUDIO);
  assert.equal(timeline.scenes[0].start, 3);
  assert.equal(timeline.scenes[0].duration, toFrames(4.8));
  // The recorded 2 s is shorter than narration + 0.6 s, so the scene is padded.
  assert.equal(timeline.scenes[1].duration, toFrames(minimumSceneSeconds(3.0)));
  assert.equal(timeline.scenes[1].start, 3 + timeline.scenes[0].duration);
  assert.equal(timeline.scenes[1].recStart, 6.0);
  const last = timeline.scenes[2];
  assert.equal(timeline.total, toFrames(last.start + last.duration + 3));
  assert.throws(() => buildTimeline(sampleScript(), RECORDED.slice(0, 2), AUDIO), /not recorded/);
  assert.throws(() => buildTimeline(sampleScript(), RECORDED, { intro: 1, time: 1 }), /narration length/);
});

test('buildSrt times each sentence by its share of the scene audio', () => {
  const script = sampleScript();
  const timeline = buildTimeline(script, RECORDED, AUDIO);
  const srt = buildSrt(script, timeline);
  const blocks = srt.trim().split('\n\n');
  assert.equal(blocks.length, 5);
  const first = 'Welcome to Aegis.';
  const second = 'This is your home page!';
  const split = 3 + (4.0 * first.length) / (first.length + second.length);
  assert.equal(blocks[0], `1\n00:00:03,000 --> ${formatSrtTime(split)}\n${first}`);
  assert.equal(blocks[1], `2\n${formatSrtTime(split)} --> 00:00:07,000\n${second}`);
  const third = timeline.scenes[1].start;
  assert.ok(blocks[2].startsWith(`3\n${formatSrtTime(third)} --> `));
  assert.ok(blocks[4].endsWith('\nSave it.'));
});

test('buildChapters starts at 00:00 and merges repeated chapters', () => {
  const script = sampleScript();
  const timeline = buildTimeline(script, RECORDED, AUDIO);
  const chapters = buildChapters(script, timeline);
  const second = formatChapterTime(timeline.scenes[1].start);
  assert.equal(chapters, `00:00 Your home page\n${second} Recording time\n`);
});

test('buildTranscript lists chapters with times and the narration', () => {
  const script = sampleScript();
  const text = buildTranscript(script, buildTimeline(script, RECORDED, AUDIO));
  assert.ok(text.startsWith('# A day as an Associate\n'));
  assert.ok(text.includes(`${DEMO_NOTE}.`));
  assert.ok(text.includes('## Your home page (00:03)'));
  assert.equal(text.match(/## Recording time/g).length, 1);
  assert.ok(text.includes('Welcome to Aegis. This is your home page!'));
});

test('cardTextFiles holds the card texts and one chapter file per scene', () => {
  const files = cardTextFiles(sampleScript());
  assert.equal(files['title.txt'], 'A day as an Associate');
  assert.equal(files['role.txt'], 'Associate');
  assert.equal(files['note.txt'], 'Demo data: every name is fictional');
  assert.equal(files['chapter-2.txt'], 'Recording time');
});

test('buildFilterGraph builds cards, trims, lower-thirds and the audio mix', () => {
  const timeline = buildTimeline(sampleScript(), RECORDED, AUDIO);
  const graph = buildFilterGraph(timeline);
  assert.match(graph, /color=c=0x0B1F33:s=1920x1080:r=30:d=3\.000/);
  assert.match(graph, /drawtext=textfile=title\.txt:expansion=none:font=Sans/);
  assert.match(graph, /\[0:v\]split=3\[r0\]\[r1\]\[r2\]/);
  assert.match(graph, /\[r0\]trim=start=1\.200:end=6\.000,setpts=PTS-STARTPTS/);
  assert.match(graph, /textfile=chapter-1\.txt.*enable='lt\(t,3\)'\[v1\]/);
  assert.match(graph, /\[vtitle\]\[v0\]\[v1\]\[v2\]\[vend\]concat=n=5:v=1:a=0\[vout\]/);
  assert.match(graph, /\[1:a\].*adelay=3000\|3000\[a0\]/);
  const delay = Math.round(timeline.scenes[1].start * 1000);
  assert.match(graph, new RegExp(`\\[2:a\\].*adelay=${delay}\\|${delay}\\[a1\\]`));
  assert.match(graph, /amix=inputs=3:duration=longest:normalize=0/);
  assert.match(graph, /loudnorm=I=-16:TP=-1\.5:LRA=11/);
  assert.match(buildFilterGraph(timeline, { fontFile: 'font.ttf' }), /fontfile=font\.ttf/);
});

test('buildFfmpegArgs maps inputs and encodes H.264, AAC with faststart', () => {
  const timeline = buildTimeline(sampleScript(), RECORDED, AUDIO);
  const args = buildFfmpegArgs({
    recording: '/w/raw.webm',
    sceneAudio: ['/w/a/intro.wav', '/w/a/time.wav', '/w/a/time-2.wav'],
    timeline,
    output: '/out/associate.mp4',
  });
  assert.deepEqual(args.slice(0, 6), ['-y', '-hide_banner', '-loglevel', 'error', '-i', '/w/raw.webm']);
  const inputs = ['-i', '/w/a/intro.wav', '-i', '/w/a/time.wav', '-i', '/w/a/time-2.wav'];
  assert.deepEqual(args.slice(6, 12), inputs);
  const value = (flag) => args[args.indexOf(flag) + 1];
  assert.equal(value('-c:v'), 'libx264');
  assert.equal(value('-c:a'), 'aac');
  assert.equal(value('-movflags'), '+faststart');
  assert.equal(value('-pix_fmt'), 'yuv420p');
  assert.equal(value('-t'), timeline.total.toFixed(3));
  assert.equal(args.at(-1), '/out/associate.mp4');
  const noAudio = { recording: 'r', sceneAudio: [], timeline, output: 'o' };
  assert.throws(() => buildFfmpegArgs(noAudio), /per scene/);
});

test('validateScript accepts the sample and rejects bad scripts', () => {
  assert.ok(validateScript(sampleScript()));
  const bad = (change, pattern) => {
    const script = sampleScript();
    change(script);
    assert.throws(() => validateScript(script), pattern);
  };
  bad((s) => { s.id = 'Bad Id'; }, /id/);
  bad((s) => { delete s.sign_in_as; }, /sign_in_as/);
  bad((s) => { s.viewport = { width: 1280, height: 720 }; }, /1920x1080/);
  bad((s) => { s.scenes = []; }, /no scenes/);
  bad((s) => { s.scenes[1].id = 'intro'; }, /duplicate/);
  bad((s) => { s.scenes[0].actions.push({ do: 'fly' }); }, /unknown action/);
  bad((s) => { s.scenes[0].actions.push({ do: 'click', role: 'button' }); }, /needs a name/);
  bad((s) => { s.scenes[0].actions.push({ do: 'click', text: 'a', selector: 'b' }); }, /exactly one/);
  bad((s) => { s.scenes[0].actions.push({ do: 'goto', hash: '/review' }); }, /hash/);
  bad((s) => { s.scenes[0].actions.push({ do: 'scroll', to: 'middle' }); }, /scroll/);
  bad((s) => { s.scenes[0].actions.push({ do: 'open', url: 'http://x' }); }, /url/);
});

test('pipeline files keep lines under 110 characters', () => {
  const root = path.join(HERE, '..');
  const files = ['render.mjs', 'recorder.mjs', 'compose.mjs', 'cursor.js', 'tts.py', 'README.md'];
  files.push(...readdirSync(HERE).map((name) => path.join('test', name)));
  const long = [];
  for (const file of files) {
    readFileSync(path.join(root, file), 'utf8').split('\n').forEach((line, i) => {
      if (line.length >= 110) long.push(`${file}:${i + 1} is ${line.length} characters`);
    });
  }
  assert.deepEqual(long, []);
});
