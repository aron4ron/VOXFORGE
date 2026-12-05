# -*- coding: utf-8 -*-
"""VOXFORGE 録音専用エンジン (rec_engine.py)

マイク入力またはアプリ音声 (appcap.exe 経由) をそのまま録音して
ファイルに保存する。app.py の「録音」モードからサブプロセスで使う。

使い方:
  python rec_engine.py --list-devices
  python rec_engine.py --input-device <index> --out <path> --format wav
  python rec_engine.py --app-pid <pid> --out <path> --format mp3

stdout プロトコル (1行ずつ):
  REC_DEVICES <json>   --list-devices の結果 (rt_engine と同形式)
  REC_READY            録音開始
  REC_STAT sec=<f> vol=<f>   約0.5秒ごとの経過と音量 (RMS)
  REC_WARN <msg>       警告 (録音は継続/別形式で保存した等)
  REC_ERROR <msg>      致命的エラー
  REC_DONE <path>      保存完了 (最終保存パス)

stdin コマンド:
  stop                 録音を終えて保存する (EOF でも同じ)
"""
import argparse
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time

BASE = os.path.dirname(os.path.abspath(__file__))
SR = 48000
BLOCK = 1024


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.isfile(p):
            return p
    except Exception:
        pass
    p = os.path.join(BASE, "vc_bin", "ffmpeg.exe")
    if os.path.isfile(p):
        return p
    return shutil.which("ffmpeg")


def cmd_list_devices():
    import sounddevice as sd
    devs = []
    for i, d in enumerate(sd.query_devices()):
        try:
            api = sd.query_hostapis(d["hostapi"])["name"]
        except Exception:
            api = ""
        devs.append({
            "index": i, "name": d["name"], "hostapi": api,
            "max_in": d["max_input_channels"],
            "max_out": d["max_output_channels"],
        })
    try:
        default = {"in": sd.default.device[0],
                   "out": sd.default.device[1]}
    except Exception:
        default = {"in": None, "out": None}
    print("REC_DEVICES " + json.dumps(
        {"devices": devs, "default_in": default["in"],
         "default_out": default["out"]}, ensure_ascii=False),
        flush=True)
    return 0


class Recorder:
    def __init__(self, args):
        self.args = args
        self.q = queue.Queue(maxsize=200)
        self.stop_event = threading.Event()
        self.app_proc = None
        self.app_error = None
        self.app_ended = threading.Event()
        self.frames = 0
        self.vol = 0.0

    # ---------- 入力: マイク ----------
    def start_mic(self):
        import sounddevice as sd

        def cb(indata, frames, time_info, status):
            try:
                self.q.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass

        # プロ向けIF等はモノラルで開けないことがあるため最大chで開く。
        # 逆に最大ch表示と実際の受付chが食い違う環境もあるため、
        # チャンネル数エラー時は 1ch/2ch/実最大ch を順に試す。
        preferred = 1
        actual_max = 1
        try:
            actual_max = int(sd.query_devices(
                self.args.input_device)["max_input_channels"])
            preferred = max(1, min(2, actual_max))
        except Exception:
            pass
        candidates = [preferred, 1, 2]
        if actual_max > 2:
            candidates.append(actual_max)
        seen = set()
        last_error = None
        for ch in candidates:
            if ch in seen or ch < 1:
                continue
            seen.add(ch)
            stream = None
            try:
                stream = sd.InputStream(
                    samplerate=SR, channels=ch, dtype="float32",
                    blocksize=BLOCK, device=self.args.input_device,
                    callback=cb)
                stream.start()
                self.stream = stream
                return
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

    # ---------- 入力: アプリ (appcap.exe) ----------
    def start_app(self, pid):
        exe = os.path.join(BASE, "appcap.exe")
        proc = subprocess.Popen(
            [exe, str(pid)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.app_proc = proc
        threading.Thread(target=self._app_stderr, args=(proc,),
                         daemon=True).start()
        threading.Thread(target=self._app_read, args=(proc,),
                         daemon=True).start()

    def _app_stderr(self, proc):
        try:
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("APPCAP_ERROR"):
                    self.app_error = line
                    self.app_ended.set()
        except Exception:
            pass

    def _app_read(self, proc):
        import numpy as np
        buf = np.zeros(0, dtype=np.float32)
        try:
            while not self.stop_event.is_set():
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                a = np.frombuffer(chunk, dtype=np.int16)
                a = a[: len(a) // 2 * 2].reshape(-1, 2)
                mono = a.astype(np.float32).mean(axis=1) / 32768.0
                buf = np.concatenate([buf, mono])
                while len(buf) >= BLOCK:
                    try:
                        self.q.put_nowait(buf[:BLOCK].copy())
                    except queue.Full:
                        pass
                    buf = buf[BLOCK:]
        except Exception:
            pass
        self.app_ended.set()

    # ---------- stdin ----------
    def stdin_watch(self):
        try:
            for line in sys.stdin:
                if line.strip() == "stop":
                    break
        except Exception:
            pass
        self.stop_event.set()

    # ---------- 本体 ----------
    def run(self):
        import numpy as np
        import soundfile as sf
        args = self.args
        out_path = args.out
        fmt = (args.format or "wav").lower()
        part_path = out_path + ".part.wav"
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        if args.app_pid:
            self.start_app(args.app_pid)
        else:
            self.start_mic()
        threading.Thread(target=self.stdin_watch, daemon=True).start()
        f = sf.SoundFile(part_path, mode="w", samplerate=SR,
                         channels=1, subtype="PCM_16")
        print("REC_READY", flush=True)
        last_stat = time.time()
        try:
            while not self.stop_event.is_set():
                if self.app_error:
                    print(f"REC_ERROR アプリ音声の取得に失敗しました "
                          f"({self.app_error})", flush=True)
                    f.close()
                    try:
                        os.remove(part_path)
                    except Exception:
                        pass
                    return 1
                if (self.app_ended.is_set() and self.q.empty()
                        and args.app_pid):
                    break  # 対象アプリが終了した
                try:
                    block = self.q.get(timeout=0.2)
                except queue.Empty:
                    continue
                f.write(block)
                self.frames += len(block)
                self.vol = float(np.sqrt(np.mean(block ** 2))) \
                    if len(block) else 0.0
                now = time.time()
                if now - last_stat >= 0.5:
                    last_stat = now
                    print(f"REC_STAT sec={self.frames / SR:.1f} "
                          f"vol={self.vol:.4f}", flush=True)
            # 残りを吸い出してから閉じる
            while True:
                try:
                    block = self.q.get_nowait()
                except queue.Empty:
                    break
                f.write(block)
                self.frames += len(block)
        finally:
            f.close()
            if getattr(self, "stream", None) is not None:
                try:
                    self.stream.stop()
                    self.stream.close()
                except Exception:
                    pass
            if self.app_proc is not None:
                try:
                    self.app_proc.stdin.close()
                except Exception:
                    pass
                try:
                    self.app_proc.wait(timeout=2)
                except Exception:
                    try:
                        self.app_proc.terminate()
                    except Exception:
                        pass
        final = self._finalize(part_path, out_path, fmt)
        print(f"REC_DONE {final}", flush=True)
        return 0

    def _finalize(self, part_path, out_path, fmt):
        if fmt == "wav":
            os.replace(part_path, out_path)
            return out_path
        ff = ffmpeg_exe()
        if ff:
            if fmt == "mp3":
                cmd = [ff, "-y", "-i", part_path, "-codec:a",
                       "libmp3lame", "-b:a", "192k", out_path]
            else:  # flac
                cmd = [ff, "-y", "-i", part_path, "-codec:a", "flac",
                       out_path]
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL,
                               creationflags=getattr(
                                   subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0 and os.path.isfile(out_path):
                try:
                    os.remove(part_path)
                except Exception:
                    pass
                return out_path
        # 変換できなかったら WAV のまま保存する (録音は失わない)
        wav_path = os.path.splitext(out_path)[0] + ".wav"
        os.replace(part_path, wav_path)
        print(f"REC_WARN {fmt} への変換ができなかったので WAV で"
              f"保存しました", flush=True)
        return wav_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-devices", action="store_true")
    ap.add_argument("--input-device", type=int, default=None)
    ap.add_argument("--app-pid", type=int, default=None)
    ap.add_argument("--out", default="")
    ap.add_argument("--format", default="wav")
    args = ap.parse_args()
    if args.list_devices:
        return cmd_list_devices()
    if not args.out:
        print("REC_ERROR 保存先が指定されていません", flush=True)
        return 1
    try:
        return Recorder(args).run()
    except Exception as e:
        print(f"REC_ERROR {e}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
