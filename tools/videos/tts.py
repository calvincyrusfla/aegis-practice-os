"""Offline narration for the tutorial videos with Piper TTS.

Usage: python tools/videos/tts.py --script-json scenes.json --out <dir>

scenes.json holds {"scenes": [{"id": "...", "narration": "..."}]}. For every scene this writes
<dir>/<id>.wav (22.05 kHz, mono, 16-bit) with a 250 ms pause between sentences, then
<dir>/durations.json mapping each scene id to its length in seconds.

The voice en_US-lessac-medium is downloaded once from the official rhasspy/piper-voices
repository on Hugging Face at a pinned revision, checked against its SHA-256, and cached under
~/.cache/aegis-videos. Nothing else touches the network.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import sys
import tempfile
import urllib.request
import wave
from pathlib import Path
from typing import Any

VOICE_NAME = "en_US-lessac-medium"
VOICE_REVISION = "v1.0.0"
VOICE_PATH = "en/en_US/lessac/medium"
VOICE_SHA256 = "5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f"
VOICE_BASE_URL = f"https://huggingface.co/rhasspy/piper-voices/resolve/{VOICE_REVISION}/{VOICE_PATH}"
SAMPLE_RATE = 22050
ESPEAK_VOICE = "en-us"
SENTENCE_PAUSE_SECONDS = 0.25
CACHE_DIR = Path.home() / ".cache" / "aegis-videos" / "piper" / VOICE_REVISION


class TtsError(Exception):
    """A problem the user must fix; printed without a traceback."""


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=target.parent, prefix=target.name, suffix=".part")
    os.close(handle)
    temp = Path(temp_name)
    try:
        print(f"Downloading {url}", file=sys.stderr)
        request = urllib.request.Request(url, headers={"User-Agent": "aegis-videos"})
        with urllib.request.urlopen(request, timeout=120) as response, temp.open("wb") as out:
            while True:
                block = response.read(1 << 20)
                if not block:
                    break
                out.write(block)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def check_config(path: Path) -> None:
    """The voice config has no published hash, so check what this pipeline relies on."""
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TtsError(f"The voice config {path} is not valid JSON: {error}") from error
    if not isinstance(config, dict):
        raise TtsError(f"The voice config {path} is not a JSON object")
    audio = config.get("audio")
    espeak = config.get("espeak")
    rate = audio.get("sample_rate") if isinstance(audio, dict) else None
    voice = espeak.get("voice") if isinstance(espeak, dict) else None
    if rate != SAMPLE_RATE:
        raise TtsError(f"The voice config {path} has sample rate {rate!r}, expected {SAMPLE_RATE}")
    if voice != ESPEAK_VOICE:
        raise TtsError(f"The voice config {path} has espeak voice {voice!r}, expected {ESPEAK_VOICE!r}")


def fetch_voice(cache_dir: Path = CACHE_DIR) -> tuple[Path, Path]:
    """Returns (model, config) paths, downloading them once into the cache."""
    model = cache_dir / f"{VOICE_NAME}.onnx"
    config = cache_dir / f"{VOICE_NAME}.onnx.json"
    if not model.exists() or sha256_of(model) != VOICE_SHA256:
        _download(f"{VOICE_BASE_URL}/{VOICE_NAME}.onnx", model)
        actual = sha256_of(model)
        if actual != VOICE_SHA256:
            model.unlink(missing_ok=True)
            raise TtsError(
                f"The downloaded voice {model.name} has SHA-256 {actual}, expected {VOICE_SHA256}"
            )
    if not config.exists():
        _download(f"{VOICE_BASE_URL}/{VOICE_NAME}.onnx.json", config)
    try:
        check_config(config)
    except TtsError:
        config.unlink(missing_ok=True)
        raise
    return model, config


def load_scenes(path: Path) -> list[dict[str, str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TtsError(f"Could not read {path}: {error}") from error
    scenes = data.get("scenes") if isinstance(data, dict) else None
    if not isinstance(scenes, list) or not scenes:
        raise TtsError(f"{path} has no scenes")
    result: list[dict[str, str]] = []
    for index, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            raise TtsError(f"Scene {index} is not an object")
        scene_id = scene.get("id")
        narration = scene.get("narration")
        if not isinstance(scene_id, str) or not scene_id or "/" in scene_id or "\\" in scene_id:
            raise TtsError(f"Scene {index} has no usable id")
        if not isinstance(narration, str) or not narration.strip():
            raise TtsError(f"Scene {scene_id} has no narration")
        result.append({"id": scene_id, "narration": " ".join(narration.split())})
    return result


def wav_seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def split_sentences(text: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text.strip())]
    return [part for part in parts if part]


def synthesize(scenes: list[dict[str, str]], out_dir: Path, model: Path, config: Path) -> dict[str, float]:
    piper: Any = importlib.import_module("piper")
    voice = piper.PiperVoice.load(str(model), config_path=str(config), use_cuda=False)
    out_dir.mkdir(parents=True, exist_ok=True)
    durations: dict[str, float] = {}
    for scene in scenes:
        target = out_dir / f"{scene['id']}.wav"
        sentences = split_sentences(scene["narration"])
        rate = int(voice.config.sample_rate)
        silence = b"\x00\x00" * round(SENTENCE_PAUSE_SECONDS * rate)
        with wave.open(str(target), "wb") as wav_file:
            for position, sentence in enumerate(sentences):
                if position:
                    wav_file.writeframes(silence)
                voice.synthesize_wav(sentence, wav_file, set_wav_format=position == 0)
        with wave.open(str(target), "rb") as check:
            if check.getframerate() != SAMPLE_RATE or check.getnchannels() != 1:
                raise TtsError(f"{target} is not {SAMPLE_RATE} Hz mono")
        durations[scene["id"]] = round(wav_seconds(target), 3)
        print(f"Narrated {scene['id']}: {durations[scene['id']]} s", file=sys.stderr)
    return durations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline narration for the Aegis tutorial videos.")
    parser.add_argument("--script-json", required=True, type=Path, help="JSON file with the scenes.")
    parser.add_argument("--out", required=True, type=Path, help="Folder for the WAV files.")
    args = parser.parse_args(argv)
    try:
        scenes = load_scenes(args.script_json)
        model, config = fetch_voice()
        durations = synthesize(scenes, args.out, model, config)
    except TtsError as error:
        print(f"tts.py: {error}", file=sys.stderr)
        return 1
    (args.out / "durations.json").write_text(json.dumps(durations, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
