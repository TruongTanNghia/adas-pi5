"""Giọng nói tiếng Việt offline: Piper (tự nhiên) -> kho giọng Piper đọc sẵn (Pi OS 32-bit) -> espeak-ng -> chỉ ghi log.

- Hàng đợi ưu tiên: cảnh báo an toàn (priority 0–1: nguy hiểm, người phía trước, quá tốc độ nhiều) cắt ngang câu
  kém gấp hơn đang đọc (dẫn đường, mốc 500 m…); câu bị cắt được đọc lại ngay sau nếu còn hạn.
- Câu quá hạn (ttl) bị bỏ – không đọc "rẽ trái" khi đã qua ngã rẽ.
- Bộ đệm WAV theo nội dung câu: câu cố định chỉ tổng hợp một lần.
"""
from __future__ import annotations

import hashlib
import itertools
import logging
import math
import os
import queue
import shutil
import struct
import subprocess
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

from .config import resolve_path

log = logging.getLogger(__name__)


URGENT = 1   # priority <= URGENT: cảnh báo an toàn, được cắt ngang câu kém gấp hơn


@dataclass(order=True)
class Utterance:
    priority: int
    seq: int
    text: str = field(compare=False)
    expires: float = field(compare=False, default=0.0)
    beep: bool = field(compare=False, default=False)


class NullEngine:
    name = "none"

    def render(self, text: str, path: Path) -> bool:
        return False


class PiperEngine:
    name = "piper"

    def __init__(self, model_path: Path, length_scale=1.0, volume=1.0):
        from piper import PiperVoice
        from piper.config import SynthesisConfig

        self.voice = PiperVoice.load(str(model_path))
        self.syn = SynthesisConfig(length_scale=length_scale, volume=volume)
        self._lock = threading.Lock()

    def render(self, text: str, path: Path) -> bool:
        tmp = path.with_suffix(".tmp")
        with self._lock, wave.open(str(tmp), "wb") as wf:
            self.voice.synthesize_wav(text, wf, syn_config=self.syn)
        tmp.replace(path)
        return True


class EspeakEngine:
    name = "espeak"

    def __init__(self, voice="vi", speed=150):
        self.exe = shutil.which("espeak-ng") or shutil.which("espeak")
        if not self.exe:
            raise RuntimeError("Không có espeak-ng")
        self.voice, self.speed = voice, speed

    def render(self, text: str, path: Path) -> bool:
        subprocess.run([self.exe, "-v", self.voice, "-s", str(self.speed), "-w", str(path), text],
                       check=True, timeout=15, capture_output=True)
        return True


def make_engine(vcfg: dict):
    kind = vcfg.get("engine", "auto")
    errors = []
    if kind in ("auto", "piper"):
        mp = resolve_path(vcfg.get("piper_model"))
        try:
            if not mp or not mp.exists():
                raise FileNotFoundError(f"chưa có giọng Piper {mp}")
            return PiperEngine(mp, vcfg.get("length_scale", 1.0), vcfg.get("volume", 1.0))
        except Exception as e:
            errors.append(f"piper: {e}")
    espeak = None
    if kind in ("auto", "pack", "espeak"):
        try:
            espeak = EspeakEngine(vcfg.get("espeak_voice", "vi"), vcfg.get("espeak_speed", 150))
        except Exception as e:
            errors.append(f"espeak: {e}")
    if kind in ("auto", "pack"):
        try:
            from .voice_pack import PackEngine
            return PackEngine(resolve_path(vcfg.get("voice_pack", "models/voices/vi_pack.zip")), espeak,
                              vcfg.get("volume", 1.0))
        except Exception as e:
            errors.append(f"kho giọng: {e}")
    if espeak is not None:
        return espeak
    if errors:
        log.warning("Không có bộ đọc giọng nói (%s) – chỉ hiển thị chữ", "; ".join(errors))
    return NullEngine()


def pick_player(player=None) -> tuple[list[str], dict | None]:
    """Trình phát + biến môi trường cho nó. "auto": phát qua PipeWire/PulseAudio như trình duyệt -> ra đúng loa
    đang chọn trên desktop (aplay đi thẳng ALSA, dễ ra nhầm HDMI/jack hoặc không tới loa Bluetooth/USB)."""
    if player and player != "auto":
        return ([player] if isinstance(player, str) else list(player)), None
    env = None
    run = os.environ.get("XDG_RUNTIME_DIR")
    if not run and hasattr(os, "getuid"):              # chạy qua SSH/cron: vẫn tìm phiên âm thanh của user
        run = f"/run/user/{os.getuid()}"
        env = {**os.environ, "XDG_RUNTIME_DIR": run}
    if run:
        if shutil.which("pw-play") and Path(run, "pipewire-0").exists():
            return ["pw-play"], env
        if shutil.which("paplay") and Path(run, "pulse", "native").exists():
            return ["paplay"], env
    return ["aplay", "-q"], None


def wav_seconds(path: Path, default: float = 10.0) -> float:
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate() or 1)
    except Exception:
        return default


def write_beep(path: Path, freq=1000.0, dur=0.12, gap=0.06, repeats=2, rate=22050):
    frames = bytearray()
    for r in range(repeats):
        for i in range(int(rate * dur)):
            env = min(1.0, i / 200.0, (rate * dur - i) / 200.0)
            frames += struct.pack("<h", int(16000 * env * math.sin(2 * math.pi * freq * i / rate)))
        if r < repeats - 1:
            frames += b"\x00\x00" * int(rate * gap)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(bytes(frames))


class Speaker(threading.Thread):
    def __init__(self, vcfg: dict):
        super().__init__(name="speaker", daemon=True)
        self.cfg = vcfg
        self.engine = make_engine(vcfg)
        self.player, self._env = pick_player(vcfg.get("player", "auto"))
        self.can_play = shutil.which(self.player[0]) is not None
        if not self.can_play and not isinstance(self.engine, NullEngine):
            log.warning("Không tìm thấy trình phát âm thanh '%s'", self.player[0])
        log.info("Giọng đọc: %s, phát bằng %s", self.engine.name, " ".join(self.player))
        self._errors_seen: set[str] = set()
        self._killed = False
        self.cache = resolve_path(vcfg.get("cache_dir", "cache/tts"))
        self.cache.mkdir(parents=True, exist_ok=True)
        self.beep_path = self.cache / "_beep.wav"
        if not self.beep_path.exists():
            write_beep(self.beep_path)
        self.q: queue.PriorityQueue[Utterance] = queue.PriorityQueue()
        self._seq = itertools.count()
        self._proc: subprocess.Popen | None = None
        self._playing_prio: int | None = None
        self._preempted = False       # câu đang đọc bị cảnh báo gấp hơn cắt ngang -> đọc lại sau
        self._plock = threading.Lock()
        self._running = True
        self.history: list[tuple[float, str]] = []

    @property
    def engine_name(self) -> str:
        return self.engine.name

    def say(self, text: str, priority: int = 5, ttl: float = 5.0, beep: bool = False) -> None:
        if not text:
            return
        self.q.put(Utterance(priority, next(self._seq), text, time.monotonic() + ttl, beep))
        with self._plock:
            # cảnh báo an toàn không chờ câu dẫn đường 3–4 s đọc xong: nó chỉ sống 2–2,5 s, chờ là bị bỏ
            if (priority <= URGENT and self._proc and self._playing_prio is not None
                    and self._playing_prio > priority):
                self._preempted = True
                self._kill()

    def prewarm(self, texts) -> None:
        def work():
            for t in texts:
                try:
                    self._render(t)
                except Exception as e:
                    log.debug("prewarm lỗi %s: %s", t, e)
        threading.Thread(target=work, name="tts-prewarm", daemon=True).start()

    def _path_for(self, text: str) -> Path:
        tag = getattr(self.engine, "cache_tag", self.engine.name)     # đổi kho giọng -> không dùng lại WAV cũ
        h = hashlib.sha1(f"{tag}|{text}".encode("utf-8")).hexdigest()[:16]
        return self.cache / f"{h}.wav"

    def _render(self, text: str) -> Path | None:
        p = self._path_for(text)
        if p.exists() and p.stat().st_size > 44:
            return p
        if self.engine.render(text, p):
            return p
        return None

    def _kill(self):
        self._killed = True
        try:
            self._proc.terminate()
        except Exception:
            pass

    def _play(self, path: Path, prio: int):
        if not self.can_play:
            return
        with self._plock:
            self._killed = False
            proc = self._proc = subprocess.Popen(self.player + [str(path)], stdout=subprocess.DEVNULL,
                                                 stderr=subprocess.PIPE, env=self._env)
            self._playing_prio = prio
        err = b""
        limit = wav_seconds(path) + 5.0      # trình phát treo (không mở được loa) -> không chặn các câu sau
        try:
            _, err = proc.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            self._kill()
            proc.wait()
            msg = f"treo quá {limit:.0f} s"
            if msg not in self._errors_seen:
                self._errors_seen.add(msg)
                log.warning("Trình phát '%s' %s – đã dừng để đọc câu tiếp; kiểm tra đầu ra âm thanh",
                            self.player[0], msg)
        finally:
            with self._plock:
                self._proc, self._playing_prio = None, None
        if proc.returncode and not self._killed:
            # trước đây lỗi phát bị giấu -> loa im mà không biết vì sao; báo mỗi loại lỗi một lần
            msg = err.decode("utf-8", "replace").strip()[-300:] or f"mã lỗi {proc.returncode}"
            if msg not in self._errors_seen:
                self._errors_seen.add(msg)
                log.warning("Không phát được âm thanh bằng '%s': %s – kiểm tra loa / đầu ra âm thanh "
                            "(chuột phải biểu tượng loa trên desktop)", self.player[0], msg)

    def run(self):
        while self._running:
            try:
                u = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            if time.monotonic() > u.expires:
                log.info("Bỏ câu quá hạn: %s", u.text)     # đếm khi thử trên xe: grep -c "Bỏ câu quá hạn"
                continue
            log.info("🔊 %s", u.text)
            self.history.append((time.time(), u.text))
            self.history = self.history[-50:]
            try:
                wav = self._render(u.text)
            except Exception as e:
                log.warning("TTS lỗi: %s", e)
                wav = None
            # trong lúc tổng hợp có cảnh báo gấp hơn -> nhường
            try:
                head = self.q.queue[0] if self.q.queue else None
            except IndexError:
                head = None
            if head is not None and head.priority < u.priority and time.monotonic() < u.expires:
                self.q.put(u)
                continue
            self._preempted = False
            if u.beep and self.cfg.get("beep", True):
                self._play(self.beep_path, u.priority)
            if wav and not self._preempted:
                self._play(wav, u.priority)
            if self._preempted and self._running and time.monotonic() < u.expires:
                self.q.put(u)                     # bị cắt ngang -> đọc lại sau câu gấp hơn

    def stop(self):
        self._running = False
        with self._plock:
            if self._proc:
                self._kill()
