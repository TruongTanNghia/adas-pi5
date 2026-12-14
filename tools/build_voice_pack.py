#!/usr/bin/env python3
"""Tạo kho giọng đọc sẵn models/voices/vi_pack.zip bằng Piper (chạy trên PC 64-bit, KHÔNG chạy trên Pi 32-bit).

    pip install "piper-tts>=1.5"
    python tools/build_voice_pack.py

Chạy lại khi đổi câu nói trong adas/ hoặc thêm biển vào data/signs_vi.yaml.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import wave
import zipfile
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adas.voice_pack import RATE, key_of, level, phrases, trim, ulaw_encode  # noqa: E402


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", default=str(ROOT / "models/voices/vi_VN-vais1000-medium.onnx"))
    ap.add_argument("--out", default=str(ROOT / "models/voices/vi_pack.zip"))
    ap.add_argument("--length-scale", type=float, default=1.1, help="> 1 = đọc chậm, rõ hơn")
    a = ap.parse_args()
    try:
        from piper_tts import PiperVoice
        from piper_tts.config import SynthesisConfig
    except ImportError:
        from piper import PiperVoice
        from piper.config import SynthesisConfig

    labels = set()
    for meta in (ROOT / "models").glob("signs*_ncnn_model/metadata.yaml"):
        labels |= set(yaml.safe_load(meta.read_text(encoding="utf-8"))["names"].values())
    todo = phrases(labels=sorted(labels))
    voice = PiperVoice.load(a.voice)
    # nhiễu thấp: đọc rõ và đều, quan trọng hơn "diễn cảm" khi các cụm được nối với nhau
    syn = SynthesisConfig(length_scale=a.length_scale, noise_scale=0.33, noise_w_scale=0.33)
    clips, blobs, total = {}, {}, 0
    for i, text in enumerate(todo):
        s = text[:1].upper() + text[1:]
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            voice.synthesize_wav(s if s[-1] in ".,!?" else s + ".", wf, syn_config=syn)
        buf.seek(0)
        with wave.open(buf, "rb") as wf:
            assert wf.getframerate() == RATE
            x = np.frombuffer(wf.readframes(wf.getnframes()), "<i2").astype(np.float32) / 32768.0
        x = trim(level(x))
        total += len(x)
        name = f"{i:04d}.ul"
        clips[key_of(text)], blobs[name] = name, ulaw_encode(x)
        if i % 200 == 0:
            print(f"{i}/{len(todo)}  {text}", flush=True)
    version = hashlib.sha1(b"".join(blobs.values())).hexdigest()[:10]
    with zipfile.ZipFile(a.out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("index.json", json.dumps({"rate": RATE, "version": version, "clips": clips}, ensure_ascii=False))
        for name, data in blobs.items():
            z.writestr(name, data)
    print(f"{len(clips)} cụm, {total / RATE / 60:.1f} phút, {Path(a.out).stat().st_size / 1e6:.1f} MB -> {a.out}")


if __name__ == "__main__":
    main()
