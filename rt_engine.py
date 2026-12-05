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


class _Reverb:
    """軽量リバーブ (Freeverb 風)。wet=0 のときは素通し。"""

    def __init__(self, sr=48000):
        from scipy.signal import lfilter  # noqa: F401 (存在確認)
        s = sr / 44100.0
        self.combs = []
        for dly in (1116, 1188, 1277, 1356):
            d = max(1, int(round(dly * s)))
            g, damp = 0.80, 0.30
            import numpy as np
            b = np.zeros(d + 2)
            b[0] = 1.0
            a = np.zeros(d + 2)
            a[0] = 1.0
            a[d] = -g * (1.0 - damp)
            a[d + 1] = -g * damp
            self.combs.append((b, a, np.zeros(d + 1)))
        self.allpasses = []
        for dly in (556, 441):
            d = max(1, int(round(dly * s)))
            g = 0.5
            import numpy as np
            b = np.zeros(d + 1)
            b[0] = -g
            b[d] = 1.0
            a = np.zeros(d + 1)
            a[0] = 1.0
            a[d] = -g
            self.allpasses.append((b, a, np.zeros(d)))

    def process(self, x, wet):
        import numpy as np
        from scipy.signal import lfilter
        if wet <= 0.001 or len(x) == 0:
            return x
        acc = np.zeros_like(x)
        new_combs = []
        for b, a, zi in self.combs:
            y, zf = lfilter(b, a, x, zi=zi)
            new_combs.append((b, a, zf))
            acc += y
        self.combs = new_combs
        acc *= 0.25
        new_aps = []
        for b, a, zi in self.allpasses:
            acc, zf = lfilter(b, a, acc, zi=zi)
            new_aps.append((b, a, zf))
        self.allpasses = new_aps
        return ((1.0 - wet) * x + wet * acc * 0.8).astype("float32")


class _SpectralNR:
    """ストリーミング型スペクトルゲート (雑音除去)。
    process(block) は入力と同長のブロックを返す (遅延 1024 サンプル)。
    ノイズ推定は「静かなフレームだけを集めた過去約1秒の最小スペクトル」
    にバイアス補正を掛けたもの。発話中は推定を凍結する。"""

    N = 2048
    HOP = 1024
    HIST = 48        # 約1秒分のフレーム
    BIAS = 1.35      # 25パーセンタイル→代表値への補正

    def __init__(self, strength=0.7):
        import numpy as np
        from collections import deque
        self.strength = float(strength)
        self.win = np.hanning(self.N).astype("float32")
        # 生産が発信に追いつくよう N-HOP 分だけ先行ゼロでプライミング
        self.in_buf = np.zeros(self.N - self.HOP, dtype="float32")
        self.out_buf = np.zeros(0, dtype="float32")
        self._frames = 0
        self._emitted = 0
        self.hist = deque(maxlen=self.HIST)
        self.noise = None
        self.noise_rms = None
        self.hang = 0
        self.g_prev = None

    def _frame(self, frame):
        import numpy as np
        spec = np.fft.rfft(frame * self.win)
        mag = np.abs(spec)
        frms = float(np.sqrt(np.mean(frame ** 2))) + 1e-9
        if self.noise_rms is None:
            self.noise_rms = frms
        if frms > 2.2 * self.noise_rms:
            self.hang = 8
        ingest = False
        if self.hang > 0:
            self.hang -= 1
        elif frms < 1.6 * self.noise_rms:
            ingest = True
        if ingest:
            self.noise_rms = 0.95 * self.noise_rms + 0.05 * frms
            self.hist.append(mag)
        elif self.noise is not None:
            self.hist.append(self.noise / self.BIAS)
        if self.hist:
            self.noise = np.percentile(
                np.stack(list(self.hist)), 25, axis=0) * self.BIAS
        if self.noise is None:
            return np.fft.irfft(spec, n=self.N).astype("float32")
        alpha = 1.0 + 0.8 * self.strength
        floor = 0.02 + 0.13 * (1.0 - self.strength)
        g = (mag - alpha * self.noise) / (mag + 1e-9)
        g = np.clip(g, floor, 1.0)
        if self.g_prev is not None:
            g = np.maximum(g, self.g_prev * 0.75)
        self.g_prev = g
        return np.fft.irfft(spec * g, n=self.N).astype("float32")

    def process(self, block):
        import numpy as np
        self.in_buf = np.concatenate([self.in_buf, block])
        while len(self.in_buf) >= self.N:
            frame = self.in_buf[:self.N]
            self.in_buf = self.in_buf[self.HOP:]
            out_frame = self._frame(frame)
            start = self._frames * self.HOP - self._emitted
            if start < 0:
                out_frame = out_frame[-start:]
                start = 0
            need = start + len(out_frame)
            if len(self.out_buf) < need:
                self.out_buf = np.concatenate(
                    [self.out_buf,
                     np.zeros(need - len(self.out_buf),
                              dtype="float32")])
            self.out_buf[start:need] += out_frame
            self._frames += 1
        n = len(block)
        if len(self.out_buf) >= n:
            out = self.out_buf[:n].copy()
            self.out_buf = self.out_buf[n:]
        else:
            out = np.zeros(n, dtype="float32")
            out[:len(self.out_buf)] = self.out_buf
            self.out_buf = np.zeros(0, dtype="float32")
        self._emitted += n
        return out.astype("float32")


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
        self.pending_input = None  # マイク device 番号への切替予約
        self.pending_output = None  # 出力 device 番号への切替予約
        self.pending_app = None  # アプリ pid への切替予約
        self.in_stream = None
        self.out_stream = None
        self.input_kind = "app" if getattr(
            args, "app_pid", None) else "mic"
        self.app_pid_cur = getattr(args, "app_pid", None)
        self.mon_stream = None
        self.mon_device = args.monitor_device
        self.pitch = int(args.pitch)
        self.index_rate = float(args.index_rate)
        self.protect = float(args.protect)
        self.bypass = False  # True の間は変換せず素の声をそのまま出す
        self.gain_db = float(getattr(args, "gain_db", 0.0))
        self.gain = 10 ** (self.gain_db / 20)
        self.reverb_wet = float(getattr(args, "reverb", 0.0))
        self._reverb = None
        try:
            self._reverb = _Reverb(SR)
        except Exception:
            self._reverb = None
        self.nr_on = bool(int(getattr(args, "nr", 0)))
        self.nr_strength = float(getattr(args, "nr_strength", 0.7))
        self._nr = None
        if self.nr_on:
            try:
                self._nr = _SpectralNR(self.nr_strength)
            except Exception:
                self._nr = None
                self.nr_on = False
        self._out_cur = None
        self._out_off = 0
        self._mon_cur = None
        self._mon_off = 0
        self.underruns = 0
        self.times = []
        self.app_proc = None  # appcap.exe subprocess (app input)
        self.rec_file = None  # soundfile handle (--record)
        if getattr(args, "record", ""):
            try:
                import soundfile as sf
                self.rec_file = sf.SoundFile(
                    args.record, mode="w", samplerate=SR,
                    channels=1, subtype="PCM_16")
                print(f"RT_REC {args.record}", flush=True)
            except Exception as e:
                print(f"RT_REC_ERROR {e}", flush=True)
                self.rec_file = None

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

    def _push_block(self, block):
        try:
            self.in_q.put_nowait(block)
        except Exception:
            try:
                self.in_q.get_nowait()
                self.in_q.put_nowait(block)
            except Exception:
                pass

    def _app_stderr(self, proc):
        try:
            for raw_line in proc.stderr:
                line = raw_line.decode("utf-8", "replace").strip()
                if line.startswith("APPCAP_ERROR"):
                    print(f"RT_ERROR アプリ音声の取得に失敗しました: "
                          f"{line}", flush=True)
                    self.stop_event.set()
                elif line.startswith("APPCAP_READY"):
                    print("RT_APP_READY", flush=True)
        except Exception:
            pass

    def _start_app_reader(self, pid):
        threading.Thread(target=self._app_read, args=(pid,),
                         daemon=True).start()

    def _stop_app_reader(self):
        proc = self.app_proc
        self.app_proc = None
        if proc is not None:
            try:
                proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass

    def _app_read(self, pid):
        # appcap.exe <pid>: PCM16/48k/stereo on stdout -> mono
        # float32 blocks of self.block frames into in_q.
        import subprocess
        import numpy as np
        exe = os.path.join(BASE, "appcap.exe")
        try:
            proc = subprocess.Popen(
                [exe, str(pid)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE)
        except Exception as e:
            print(f"RT_ERROR appcap.exe を起動できません: {e}",
                  flush=True)
            self.stop_event.set()
            return
        self.app_proc = proc
        threading.Thread(target=self._app_stderr, args=(proc,),
                         daemon=True).start()
        raw = proc.stdout
        buf = bytearray()
        frame_bytes = 4  # int16 x 2ch
        try:
            while not self.stop_event.is_set():
                chunk = raw.read(65536)
                if not chunk:
                    break
                buf += chunk
                while len(buf) >= self.block * frame_bytes:
                    n = self.block * frame_bytes
                    piece = bytes(buf[:n])
                    del buf[:n]
                    x = np.frombuffer(piece, dtype=np.int16) \
                        .astype(np.float32) / 32768.0
                    mono = x.reshape(-1, 2).mean(axis=1)
                    self._push_block(mono.copy())
        except Exception:
            pass
        # 自分が現在のリーダーでなくなっていたら (切替済み) 静かに終る
        if self.app_proc is not proc:
            return
        if not self.stop_event.is_set():
            print("RT_APP_END", flush=True)
            self.stop_event.set()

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
        data = self._pull(self.out_q, "_out_cur", "_out_off", frames)
        outdata[:] = data.reshape(-1, 1)

    def _mon_cb(self, outdata, frames, time_info, status):
        data = self._pull(self.mon_q, "_mon_cur", "_mon_off", frames)
        outdata[:] = data.reshape(-1, 1)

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
    # --- デバイスのネイティブなチャンネル数 ---
    # プロ向けオーディオIF (Audient 等) はモノラル (1ch) では開けず
    # "Invalid number of channels" になるため、デバイスの最大ch
    # (最大2) で開く。入力は ch0 を使い、出力は全chに同じ音を出す。
    def _in_ch(self, idx):
        try:
            import sounddevice as sd
            info = sd.query_devices(idx)
            return max(1, min(2, int(info["max_input_channels"])))
        except Exception:
            return 1

    def _out_ch(self, idx):
        try:
            import sounddevice as sd
            info = sd.query_devices(idx)
            return max(1, min(2, int(info["max_output_channels"])))
        except Exception:
            return 1

    def _open_stream(self, kind, idx, callback):
        """入出力ストリームを開く。チャンネル数エラー時は別chで再試行。

        query_devices の最大chと、Windows側の共有形式やドライバが
        実際に受け付けるchが食い違う環境がある (最大2ch表示でも
        2chで開けず Invalid number of channels になる等)。そのため
        推奨chで失敗したら 1ch/2ch (および実最大ch) を順に試す。
        入力は ch0 のみ使用し、出力は全chへ同じ音を出すため、
        どのch数で開けても処理は変わらない。"""
        import sounddevice as sd
        if kind == "input":
            cls = sd.InputStream
            preferred = self._in_ch(idx)
            key = "max_input_channels"
        else:
            cls = sd.OutputStream
            preferred = self._out_ch(idx)
            key = "max_output_channels"
        candidates = [preferred, 1, 2]
        try:
            actual_max = int(sd.query_devices(idx)[key])
            if actual_max > 2:
                candidates.append(actual_max)
        except Exception:
            pass
        seen = set()
        last_error = None
        for channels in candidates:
            if channels in seen or channels < 1:
                continue
            seen.add(channels)
            stream = None
            try:
                stream = cls(
                    samplerate=SR, blocksize=self.block, device=idx,
                    channels=channels, dtype="float32",
                    latency="low", callback=callback)
                stream.start()
                return stream
            except Exception as e:
                last_error = e
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
                msg = str(e).lower()
                if ("invalid number of channels" not in msg
                        and "-9998" not in msg):
                    raise
        raise last_error

    def _open_monitor(self, idx):
        import queue
        import sounddevice as sd
        q = queue.Queue(maxsize=6)
        self.mon_q = q
        self._mon_cur = None
        self._mon_off = 0
        return self._open_stream("output", idx, self._mon_cb)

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

    # --- 入力/出力のライブ切替 (ワーカースレッドから呼ぶ) ---
    def _swap_output(self, idx):
        import sounddevice as sd
        old_stream = self.out_stream
        old_device = self.args.output_device
        if old_stream is not None:
            try:
                old_stream.stop()
                old_stream.close()
            except Exception:
                pass
            self.out_stream = None
        try:
            stream = self._open_stream(
                "output", idx, self._out_cb)
            self.out_stream = stream
            self.args.output_device = idx
            print(f"RT_OUTPUT {idx}", flush=True)
        except Exception as e:
            print(f"RT_OUTPUT_ERROR {e}", flush=True)
            if old_device is not None:
                try:
                    stream = self._open_stream(
                        "output", old_device, self._out_cb)
                    self.out_stream = stream
                except Exception:
                    self.out_stream = None

    def _open_mic(self, idx):
        import sounddevice as sd
        return self._open_stream("input", idx, self._in_cb)

    def _swap_input_mic(self, idx):
        old_kind = self.input_kind
        old_dev = self.args.input_device
        old_pid = self.app_pid_cur
        if self.input_kind == "app":
            self._stop_app_reader()
        if self.in_stream is not None:
            try:
                self.in_stream.stop()
                self.in_stream.close()
            except Exception:
                pass
            self.in_stream = None
        try:
            self.in_stream = self._open_mic(idx)
            self.input_kind = "mic"
            self.args.input_device = idx
            self.app_pid_cur = None
            print(f"RT_INPUT {idx}", flush=True)
        except Exception as e:
            print(f"RT_INPUT_ERROR {e}", flush=True)
            if old_kind == "app" and old_pid:
                self.input_kind = "app"
                self.app_pid_cur = old_pid
                self._start_app_reader(old_pid)
            elif old_dev is not None:
                try:
                    self.in_stream = self._open_mic(old_dev)
                    self.input_kind = "mic"
                except Exception:
                    self.in_stream = None

    def _swap_input_app(self, pid):
        if self.in_stream is not None:
            try:
                self.in_stream.stop()
                self.in_stream.close()
            except Exception:
                pass
            self.in_stream = None
        self._stop_app_reader()
        self.input_kind = "app"
        self.app_pid_cur = pid
        self._start_app_reader(pid)
        print(f"RT_APP {pid}", flush=True)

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
            if self.pending_output is not None:
                idx = self.pending_output
                self.pending_output = None
                self._swap_output(idx)
            if self.pending_input is not None:
                idx = self.pending_input
                self.pending_input = None
                self._swap_input_mic(idx)
            if self.pending_app is not None:
                pid = self.pending_app
                self.pending_app = None
                self._swap_input_app(pid)
            try:
                block = self.in_q.get(timeout=0.2)
            except Exception:
                continue
            if self.gain != 1.0:
                block = block * self.gain
            if self.nr_on:
                if self._nr is None:
                    try:
                        self._nr = _SpectralNR(self.nr_strength)
                    except Exception:
                        self._nr = None
                        self.nr_on = False
                if self._nr is not None:
                    self._nr.strength = self.nr_strength
                    block = self._nr.process(block)
            if self.rec_file is not None:
                try:
                    self.rec_file.write(block)
                except Exception:
                    self.rec_file = None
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
            if self.reverb_wet > 0.001 and self._reverb is not None:
                try:
                    out = self._reverb.process(out, self.reverb_wet)
                except Exception:
                    pass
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
                        elif key == "input":
                            self.pending_input = int(float(val))
                        elif key == "output":
                            self.pending_output = int(float(val))
                        elif key == "app":
                            self.pending_app = int(float(val))
                        elif key == "pitch":
                            self.pitch = int(float(val))
                        elif key == "index_rate":
                            self.index_rate = float(val)
                        elif key == "protect":
                            self.protect = float(val)
                        elif key == "gate":
                            self.changer.vc_model.input_sensitivity = \
                                10 ** (float(val) / 20)
                        elif key == "reverb":
                            self.reverb_wet = float(val)
                        elif key == "nr":
                            self.nr_on = val.strip() not in ("0", "")
                        elif key == "nr_strength":
                            self.nr_strength = float(val)
                        elif key == "gain_db":
                            self.gain_db = float(val)
                            self.gain = 10 ** (self.gain_db / 20)
                        elif key == "record":
                            if self.rec_file is not None:
                                try:
                                    self.rec_file.close()
                                except Exception:
                                    pass
                                self.rec_file = None
                                print(f"RT_REC_DONE "
                                      f"{self.args.record}",
                                      flush=True)
                            if val.strip():
                                import soundfile as sf
                                self.rec_file = sf.SoundFile(
                                    val.strip(), mode="w",
                                    samplerate=SR, channels=1,
                                    subtype="PCM_16")
                                self.args.record = val.strip()
                                print(f"RT_REC {val.strip()}",
                                      flush=True)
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
        app_mode = getattr(self.args, "app_pid", None) is not None
        if not app_mode:
            self.in_stream = self._open_stream(
                "input", self.args.input_device, self._in_cb)
        self.out_stream = self._open_stream(
            "output", self.args.output_device, self._out_cb)
        if self.args.monitor_device is not None:
            self.mon_stream = self._open_stream(
                "output", self.args.monitor_device, self._mon_cb)
        worker = threading.Thread(target=self._worker, daemon=True)
        watcher = threading.Thread(target=self._stdin_watch, daemon=True)
        if app_mode:
            self._start_app_reader(self.args.app_pid)
        worker.start()
        watcher.start()
        try:
            while not self.stop_event.is_set():
                time.sleep(0.1)
        finally:
            for s in (self.in_stream, self.out_stream,
                      self.mon_stream):
                if s is not None:
                    try:
                        s.stop()
                        s.close()
                    except Exception:
                        pass
            if self.app_proc is not None:
                try:
                    self.app_proc.stdin.close()
                except Exception:
                    pass
                try:
                    self.app_proc.wait(timeout=3)
                except Exception:
                    try:
                        self.app_proc.terminate()
                    except Exception:
                        pass
                self.app_proc = None
            if self.rec_file is not None:
                try:
                    self.rec_file.close()
                except Exception:
                    pass
                self.rec_file = None
                print(f"RT_REC_DONE {self.args.record}", flush=True)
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
    ap.add_argument("--gain-db", type=float, default=0.0)
    ap.add_argument("--reverb", type=float, default=0.0)
    ap.add_argument("--nr", type=int, default=0)
    ap.add_argument("--nr-strength", type=float, default=0.7)
    ap.add_argument("--block", type=float, default=0.25)
    ap.add_argument("--device", default="")
    ap.add_argument("--input-device", type=int, default=None)
    ap.add_argument("--app-pid", type=int, default=None)
    ap.add_argument("--record", default="")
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
