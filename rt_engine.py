# -*- coding: utf-8 -*-
"""VOXFORGE リアルタイム変換エンジン (v1.6.4 で追加)

マイク入力を RVC モデルでその場で変換し、選んだ出力デバイス
(想定: VB-CABLE の CABLE Input) へ流す。変換コアは Applio の
rvc.realtime.VoiceChanger (SOLA クロスフェード内蔵) をそのまま使う。
デバイス入出力は sounddevice (48kHz / float32 / mono)。

app.py から venv の Python でサブプロセス実行される前提。

使い方:
  python rt_engine.py --list-devices
  python rt_engine.py --selftest in.wav out.wav --pth M.pth [--index M.index]
  python rt_engine.py --pth M.pth [--index M.index]
      --input-device N --output-device N [--monitor-device N]
      [--pitch 0] [--index-rate 0.75] [--protect 0.5]
      [--gate -50] [--block 0.25]

stdout プロトコル (1行ずつ):
  RT_DEVICES <json>   --list-devices の結果
  RT_READY block_ms=250 infer_ms=xx  起動完了 (ウォームアップ済み)
  RT_STAT infer_ms=xx vol=x.xxx under=0  約2秒ごとの状態
  RT_LOADING <名前>   モデル切り替えの読み込み開始
  RT_MODEL <名前>     モデル切り替え完了
  RT_MODEL_ERROR <内容> モデル切り替え失敗 (前のモデルのまま継続)
  RT_MONITOR <番号>   モニター出力先の切り替え完了 (-1 はモニターなし)
  RT_MONITOR_ERROR <内容> モニター切り替え失敗
  RT_ERROR <内容>     致命的エラー (exit 1)
  RT_DONE ...         --selftest の結果
stdin コマンド (実行中に変更可):
  pitch=-2 / index_rate=0.5 / protect=0.5 / gate=-45 / stop
  model=<pth>|<index>  変換中モデルの切り替え (index は空でも可)
  monitor=<番号>       モニター出力先の変更 (-1 はモニターなし)
"""
import argparse
import json
import os
import sys
import threading
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
APPLIO_DIR = os.path.join(os.path.dirname(BASE), "rvc", "Applio")
SR = 48000  # Applio realtime の AUDIO_SAMPLE_RATE と一致させる


def eprint(*a):
    print(*a, file=sys.stderr, flush=True)


def fail(msg):
    print(f"RT_ERROR {msg}", flush=True)
    return 1


def make_changer(args):
    """Applio の VoiceChanger を作る。cwd と sys.path を Applio に合わせる。"""
    if not os.path.isdir(APPLIO_DIR):
        raise RuntimeError(f"Applio が見つかりません: {APPLIO_DIR}")
    os.chdir(APPLIO_DIR)
    if APPLIO_DIR not in sys.path:
        sys.path.insert(0, APPLIO_DIR)
    from rvc.realtime.core import VoiceChanger

    embedder = "contentvec"
    meta_path = os.path.join(os.path.dirname(os.path.abspath(args.pth)),
                             "model.json")
    if os.path.exists(meta_path):
        try:
            meta = json.load(open(meta_path, encoding="utf-8-sig"))
            if meta.get("embedder"):
                embedder = str(meta["embedder"])
        except Exception:
            pass
    block_frame = int(round(args.block * SR))
    extra = {}
    if getattr(args, "device", ""):
        extra["device"] = args.device
    changer = VoiceChanger(
        block_frame=block_frame,
        cross_fade_overlap_size=0.05,
        extra_convert_size=0.5,
        model_path=args.pth,
        index_path=args.index or None,
        f0_method="rmvpe",
        embedder_model=embedder,
        embedder_model_custom=None,
        silent_threshold=int(round(args.gate)),
        vad_enabled=False,
        vad_sensitivity=1,
        vad_frame_ms=30,
        sid=0,
        **extra,
    )
    return changer


def cmd_list_devices():
    try:
        import sounddevice as sd
    except Exception as e:
        return fail(f"sounddevice が使えません: {e}")
    hostapis = sd.query_hostapis()
    devs = []
    for i, d in enumerate(sd.query_devices()):
        devs.append({
            "index": i,
            "name": d["name"],
            "hostapi": hostapis[d["hostapi"]]["name"],
            "max_in": int(d["max_input_channels"]),
            "max_out": int(d["max_output_channels"]),
            "sr": int(d["default_samplerate"]),
        })
    try:
        default_in, default_out = sd.default.device
    except Exception:
        default_in, default_out = -1, -1
    print("RT_DEVICES " + json.dumps(
        {"devices": devs, "default_in": default_in,
         "default_out": default_out}, ensure_ascii=False), flush=True)
    return 0


def cmd_selftest(args):
    import numpy as np
    import soundfile as sf
    if not os.path.exists(args.pth):
        return fail(f"モデルが見つかりません: {args.pth}")
    audio, sr = sf.read(args.selftest[0], always_2d=False)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    audio = audio.astype(np.float32)
    if sr != SR:
        from scipy.signal import resample_poly
        from math import gcd
        g = gcd(SR, sr)
        audio = resample_poly(audio, SR // g, sr // g).astype(np.float32)
    changer = make_changer(args)
    block = int(round(args.block * SR))
    pad = (-len(audio)) % block
    if pad:
        audio = np.pad(audio, (0, pad))
    times = []
    outs = []
    t_all = time.perf_counter()
    for i in range(0, len(audio), block):
        chunk = audio[i:i + block]
        t0 = time.perf_counter()
        out, _vol = changer.process_audio(
            chunk, f0_up_key=int(args.pitch),
            index_rate=float(args.index_rate), protect=float(args.protect))
        times.append((time.perf_counter() - t0) * 1000)
        outs.append(np.asarray(out, dtype=np.float32))
    total_s = time.perf_counter() - t_all
    result = np.concatenate(outs)[:len(audio)]
    sf.write(args.selftest[1], result, SR)
    core = times[2:] if len(times) > 3 else times
    core_sorted = sorted(core)
    mean_ms = sum(core) / len(core)
    p95_ms = core_sorted[min(len(core_sorted) - 1, int(len(core_sorted) * 0.95))]
    in_rms = float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    out_rms = float(np.sqrt(np.mean(result ** 2))) if len(result) else 0.0
    print(f"RT_DONE out={args.selftest[1]} blocks={len(times)} "
          f"mean_ms={mean_ms:.1f} p95_ms={p95_ms:.1f} "
          f"max_ms={max(core):.1f} block_ms={args.block * 1000:.0f} "
          f"in_rms={in_rms:.4f} out_rms={out_rms:.4f} "
          f"total_s={total_s:.1f}", flush=True)
    return 0


class Streamer:
    def __init__(self, args, changer):
        import queue
        self.args = args
        self.changer = changer
        self.block = int(round(args.block * SR))
        self.in_q = queue.Queue(maxsize=6)
        self.out_q = queue.Queue(maxsize=6)
        self.mon_q = queue.Queue(maxsize=6) if args.monitor_device is not None \
            else None
        self.stop_event = threading.Event()
        self.pending_model = None  # (pth, index) 切り替え予約
        self.pending_monitor = None  # モニター device 番号 (-1 はなし)
        self.mon_stream = None
        self.mon_device = args.monitor_device
        self.pitch = int(args.pitch)
        self.index_rate = float(args.index_rate)
        self.protect = float(args.protect)
        self.bypass = False  # True の間は変換せず素の声をそのまま出す
        self._out_cur = None
        self._out_off = 0
        self._mon_cur = None
        self._mon_off = 0
        self.underruns = 0
        self.times = []

    # --- sounddevice callbacks (リアルタイムスレッド) ---
    def _in_cb(self, indata, frames, time_info, status):
        block = indata[:, 0].copy()
        try:
            self.in_q.put_nowait(block)
        except Exception:
            # 溜まりすぎたら古いものを捨てて遅延を膨らませない
            try:
                self.in_q.get_nowait()
                self.in_q.put_nowait(block)
            except Exception:
                pass

    def _pull(self, q, cur_attr, off_attr, frames):
        import numpy as np
        cur = getattr(self, cur_attr)
        off = getattr(self, off_attr)
        out = np.zeros(frames, dtype=np.float32)
        filled = 0
        while filled < frames:
            if cur is None or off >= len(cur):
                try:
                    cur = q.get_nowait()
                    off = 0
                except Exception:
                    cur = None
                    break
            take = min(frames - filled, len(cur) - off)
            out[filled:filled + take] = cur[off:off + take]
            off += take
            filled += take
        setattr(self, cur_attr, cur)
        setattr(self, off_attr, off)
        if filled < frames:
            self.underruns += 1
        return out

    def _out_cb(self, outdata, frames, time_info, status):
        outdata[:, 0] = self._pull(self.out_q, "_out_cur", "_out_off", frames)

    def _mon_cb(self, outdata, frames, time_info, status):
        outdata[:, 0] = self._pull(self.mon_q, "_mon_cur", "_mon_off", frames)

    # --- モデル切り替え (ワーカースレッドから呼ぶ) ---
    def _swap_model(self, pth, index):
        import copy
        name = os.path.basename(os.path.dirname(pth)) \
            or os.path.basename(pth)
        print(f"RT_LOADING {name}", flush=True)
        if not os.path.exists(pth):
            print(f"RT_MODEL_ERROR モデルが見つかりません: {pth}",
                  flush=True)
            return
        new_args = copy.copy(self.args)
        new_args.pth = pth
        new_args.index = index
        try:
            changer = make_changer(new_args)
        except Exception as e:
            print(f"RT_MODEL_ERROR モデルの読み込みに失敗しました: {e}",
                  flush=True)
            return
        try:
            changer.warmup(f0_up_key=self.pitch,
                           index_rate=self.index_rate,
                           protect=self.protect)
        except Exception:
            pass
        self.changer = changer
        print(f"RT_MODEL {name}", flush=True)

    # --- モニター出力先の切り替え (ワーカースレッドから呼ぶ) ---
    def _open_monitor(self, idx):
        import queue
        import sounddevice as sd
        q = queue.Queue(maxsize=6)
        stream = sd.OutputStream(
            samplerate=SR, blocksize=self.block, device=idx,
            channels=1, dtype="float32", latency="low",
            callback=self._mon_cb)
        self.mon_q = q
        self._mon_cur = None
        self._mon_off = 0
        stream.start()
        return stream

    def _swap_monitor(self, idx):
        old_stream, old_device = self.mon_stream, self.mon_device
        if old_stream is not None:
            try:
                old_stream.stop()
                old_stream.close()
            except Exception:
                pass
            self.mon_stream = None
        if idx is None or idx < 0:
            self.mon_q = None
            self.mon_device = None
            print("RT_MONITOR -1", flush=True)
            return
        try:
            self.mon_stream = self._open_monitor(idx)
            self.mon_device = idx
            print(f"RT_MONITOR {idx}", flush=True)
        except Exception as e:
            print(f"RT_MONITOR_ERROR {e}", flush=True)
            # 元のモニターに戻せるなら戻す
            self.mon_q = None
            if old_device is not None:
                try:
                    self.mon_stream = self._open_monitor(old_device)
                    self.mon_device = old_device
                except Exception:
                    self.mon_stream = None
                    self.mon_device = None

    # --- 変換ワーカー ---
    def _worker(self):
        n = 0
        while not self.stop_event.is_set():
            if self.pending_model is not None:
                pth, index = self.pending_model
                self.pending_model = None
                self._swap_model(pth, index)
            if self.pending_monitor is not None:
                idx = self.pending_monitor
                self.pending_monitor = None
                self._swap_monitor(idx)
            try:
                block = self.in_q.get(timeout=0.2)
            except Exception:
                continue
            t0 = time.perf_counter()
            if self.bypass:
                # 素の声パススルー: 変換せず入力をそのまま出力する。
                # 出力先は変換時と同じなので、Discord 側の設定は
                # 変えなくていい (v1.6.6、Suzu の要望)。
                import numpy as np
                out = block.astype("float32", copy=False)
                vol = float(np.sqrt(np.mean(block ** 2))) \
                    if len(block) else 0.0
                ms = 0.0
            else:
                try:
                    out, vol = self.changer.process_audio(
                        block, f0_up_key=self.pitch,
                        index_rate=self.index_rate, protect=self.protect)
                except Exception as e:
                    print(f"RT_ERROR 変換に失敗しました: {e}",
                          flush=True)
                    self.stop_event.set()
                    return
                ms = (time.perf_counter() - t0) * 1000
            self.times.append(ms)
            out = out.astype("float32", copy=False)
            for q in (self.out_q, self.mon_q):
                if q is None:
                    continue
                try:
                    q.put_nowait(out)
                except Exception:
                    try:
                        q.get_nowait()
                        q.put_nowait(out)
                    except Exception:
                        pass
            n += 1
            if n % 2 == 0:
                recent = self.times[-2:]
                print(f"RT_STAT infer_ms={sum(recent) / len(recent):.1f} "
                      f"vol={vol:.3f} under={self.underruns}", flush=True)

    def _stdin_watch(self):
        try:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                if line == "stop":
                    self.stop_event.set()
                    return
                if "=" in line:
                    key, _, val = line.partition("=")
                    try:
                        if key == "model":
                            pth, _, idx = val.partition("|")
                            self.pending_model = (pth.strip(), idx.strip())
                        elif key == "monitor":
                            self.pending_monitor = int(float(val))
                        elif key == "pitch":
                            self.pitch = int(float(val))
                        elif key == "index_rate":
                            self.index_rate = float(val)
                        elif key == "protect":
                            self.protect = float(val)
                        elif key == "gate":
                            self.changer.vc_model.input_sensitivity = \
                                10 ** (float(val) / 20)
                        elif key == "bypass":
                            self.bypass = val.strip() not in ("0", "")
                            print(f"RT_BYPASS "
                                  f"{1 if self.bypass else 0}",
                                  flush=True)
                    except Exception:
                        pass
        except Exception:
            pass
        # stdin が閉じたら (親が落ちた) 自分も終わる
        self.stop_event.set()

    def run(self):
        import sounddevice as sd
        block = self.block
        in_stream = sd.InputStream(
            samplerate=SR, blocksize=block, device=self.args.input_device,
            channels=1, dtype="float32", latency="low", callback=self._in_cb)
        out_stream = sd.OutputStream(
            samplerate=SR, blocksize=block, device=self.args.output_device,
            channels=1, dtype="float32", latency="low", callback=self._out_cb)
        if self.args.monitor_device is not None:
            self.mon_stream = sd.OutputStream(
                samplerate=SR, blocksize=block,
                device=self.args.monitor_device,
                channels=1, dtype="float32", latency="low",
                callback=self._mon_cb)
        worker = threading.Thread(target=self._worker, daemon=True)
        watcher = threading.Thread(target=self._stdin_watch, daemon=True)
        in_stream.start()
        out_stream.start()
        if self.mon_stream:
            self.mon_stream.start()
        worker.start()
        watcher.start()
        try:
            while not self.stop_event.is_set():
                time.sleep(0.1)
        finally:
            for s in (in_stream, out_stream, self.mon_stream):
                if s is not None:
                    try:
                        s.stop()
                        s.close()
                    except Exception:
                        pass
        return 0


def cmd_run(args):
    if not os.path.exists(args.pth):
        return fail(f"モデルが見つかりません: {args.pth}")
    try:
        import sounddevice  # noqa: F401
    except Exception as e:
        return fail(f"sounddevice が使えません: {e}")
    changer = make_changer(args)
    t0 = time.perf_counter()
    try:
        changer.warmup(f0_up_key=int(args.pitch),
                       index_rate=float(args.index_rate),
                       protect=float(args.protect))
    except Exception as e:
        eprint(f"warmup skipped: {e}")
    warm_ms = (time.perf_counter() - t0) * 1000
    print(f"RT_READY block_ms={args.block * 1000:.0f} warmup_ms={warm_ms:.0f}",
          flush=True)
    return Streamer(args, changer).run()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pth", default="")
    ap.add_argument("--index", default="")
    ap.add_argument("--pitch", type=int, default=0)
    ap.add_argument("--index-rate", type=float, default=0.75)
    ap.add_argument("--protect", type=float, default=0.5)
    ap.add_argument("--gate", type=float, default=-50.0)
    ap.add_argument("--block", type=float, default=0.25)
    ap.add_argument("--device", default="")
    ap.add_argument("--input-device", type=int, default=None)
    ap.add_argument("--output-device", type=int, default=None)
    ap.add_argument("--monitor-device", type=int, default=None)
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--selftest", nargs=2, metavar=("IN", "OUT"))
    args = ap.parse_args()
    try:
        if args.list_devices:
            return cmd_list_devices()
        if args.selftest:
            return cmd_selftest(args)
        return cmd_run(args)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return fail(str(e))


if __name__ == "__main__":
    sys.exit(main())
