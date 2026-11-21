# Aegis tutorial videos

Narrated tutorial videos for the demo edition, one per demo role. A video script drives a real
browser through the demo with a visible cursor, Piper reads the narration offline, and ffmpeg puts
it together with a title card, chapter labels, captions and an end card.

| File | What it does |
|------|--------------|
| `render.mjs` | Command line entry point; only orchestrates the steps below. |
| `tts.py` | Offline narration with Piper: one WAV per scene plus `durations.json`. |
| `recorder.mjs` | Signs in, then records the scenes with Playwright at 1920x1080. |
| `cursor.js` | The cursor overlay injected into every page (arrow, click ripple, highlight). |
| `compose.mjs` | Pure functions: timeline, captions, chapters, transcript, ffmpeg arguments. |
| `scripts/<role>.mjs` | One video script per role. |

## Render locally

You need Node.js 20 or later, Python 3 with pip, and ffmpeg on the `PATH` (built with libx264 and
fontconfig, as the Linux and Windows release builds are).

1. Build fresh demo data and start the server on port 8711:

   ```bash
   python -m aegis demo reset --seed 2026 --anchor 2026-11-17
   python -m aegis serve --port 8711
   ```

   Leave the server running (with `AEGIS_EDITION=demo`) and use a second terminal for the rest.

2. Install the recorder and its browser:

   ```bash
   cd tools/videos
   npm install --no-audit --no-fund
   npx playwright install chromium
   cd ../..
   ```

3. Install the narration engine:

   ```bash
   pip install -r tools/videos/requirements.txt
   ```

   This pins `piper-tts` 1.3.0, which bundles the espeak-ng data (no `piper-phonemize`) and
   installs on Python 3.13. To use a separate virtual environment, point `PYTHON` at it (see below).

4. Render:

   ```bash
   node tools/videos/render.mjs --script tools/videos/scripts/associate.mjs \
     --base http://127.0.0.1:8711 --out dist/videos
   ```

The output in `dist/videos/` is `<id>.mp4` (H.264 and AAC, faststart), `<id>.srt` (one caption per
sentence), `<id>.chapters.txt` (YouTube chapter lines) and `<id>.transcript.md`.

Options:

| Option | Meaning |
|--------|---------|
| `--base URL` | Where the demo runs (default `http://127.0.0.1:8711`). |
| `--out DIR` | Output folder (default `dist/videos`). |
| `--font FILE` | A `.ttf` for the cards and chapter labels, when ffmpeg has no fontconfig. |
| `--headed` | Show the browser while recording (for writing scripts). |
| `--keep` | Keep the work folder `<out>/<id>.work` (raw recording, WAVs, card texts). |

Environment: `PYTHON` picks the Python that runs `tts.py`; `FFMPEG` picks the ffmpeg binary.

The first run downloads the voice once (about 63 MB) into `~/.cache/aegis-videos`. That is the
only network access; the recording talks to the local demo server only.

Tests for the pure parts: `node --test tools/videos/test/compose.test.mjs`.

## How a render works

1. `tts.py` makes one WAV per scene (22.05 kHz mono, 250 ms between sentences) and
   `durations.json`.
2. The recorder signs in on the demo sign-in screen as `sign_in_as` in a separate, unrecorded
   browser context, then opens a recording context with the same cookie. It closes the first-visit
   tour card if it shows and waits for the network to go quiet after every navigation. Each scene
   runs its actions while its narration plays and lasts at least the narration length plus 0.6 s.
3. ffmpeg joins a 3-second title card, the scenes (each with its chapter as a lower-third for its
   first 3 seconds), and a 3-second end card. Each scene's WAV starts at the scene's start; the
   mix is normalised to -16 LUFS.

If an action cannot find its element or fails, the render stops with exit code 1 and names the
scene and the target. Nothing is skipped silently.

## Writing a script

A script is an ES module in `tools/videos/scripts/<role>.mjs`:

```js
export default {
  id: 'associate',                  // file names: associate.mp4, associate.srt, ...
  title: 'Working as an Associate',
  role: 'Associate',
  sign_in_as: 'Elena Vance',        // the person as shown on the demo sign-in screen
  viewport: { width: 1920, height: 1080 },
  scenes: [
    {
      id: 'review',
      chapter: 'Reviewing time',      // lower-third label and video chapter
      narration: 'Every entry you record lands here first. Three hundred dollars is waiting.',
      actions: [
        { do: 'goto', hash: '#/review' },
        { do: 'highlight', text: 'Ready to bill', ms: 1800 },
        { do: 'click', role: 'button', name: 'Accept' },
      ],
    },
  ],
};
```

Narration rules: plain spoken English, no Markdown, numbers written as they are said ("three
hundred dollars", not "$300"). Each sentence becomes one caption, so keep sentences short. All
names must be the fictional demo names.

## Action reference

Actions run in order while the scene's narration plays. Every action that targets an element
first glides the cursor to it (500 ms); clicks show a ripple.

| Action | Does |
|--------|------|
| `{do: 'goto', hash: '#/review'}` | Goes to an in-app page and waits for the network. |
| `{do: 'open', url: '/m/'}` | Loads another page of the server (`/m/`, `/portal/...`) in the same tab. |
| `{do: 'click', role: 'button', name: 'Accept'}` | Clicks by ARIA role and accessible name. |
| `{do: 'click', text: 'Response to motion to compel due'}` | Clicks the first element with that text. |
| `{do: 'click', selector: '.css'}` | Clicks the first element matching a CSS selector. |
| `{do: 'type', label: 'Narrative', text: '...'}` | Clicks the labelled field and types, 25 ms a key. |
| `{do: 'press', key: 'Control+K'}` | Presses a key or shortcut. |
| `{do: 'highlight', text: 'Total', ms: 1800}` | Outlines an element (role, text or selector); no click. |
| `{do: 'scroll', to: 'bottom'}` | Scrolls to `'top'`, `'bottom'` or `{text: '...'}`. |
| `{do: 'wait', ms: 1000}` | Pauses. |

Element targets take exactly one of `role` (with `name`), `text` or `selector`. Text and names
match as substrings, ignoring case; the first match is used. Run with `--headed` to watch a script
while you write it.

## Changing the voice

The voice is pinned in `tts.py`: `VOICE_NAME`, `VOICE_REVISION`, `VOICE_PATH` and `VOICE_SHA256`.
To use another Piper voice from https://huggingface.co/rhasspy/piper-voices:

1. Pick the voice and a release tag of that repository, and set `VOICE_NAME`, `VOICE_PATH`
   (for example `en/en_US/lessac/medium`) and `VOICE_REVISION`.
2. Set `VOICE_SHA256` to the SHA-256 of the `.onnx` file (Hugging Face shows it as the LFS
   object id on the file page). The download fails if the hash does not match.
3. The `.onnx.json` config has no published hash; `tts.py` checks that it is JSON with
   `audio.sample_rate` 22050 and `espeak.voice` `en-us`. Change `SAMPLE_RATE` and `ESPEAK_VOICE`
   if the new voice differs.

Delete `~/.cache/aegis-videos` to force a fresh download.
