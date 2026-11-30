# -*- coding: utf-8 -*-
"""Seed-VC v1 声質変換パイプライン

元の歌声の歌い方 (音程・タイミング・抑揚) をそのままに、
声色だけを参照音声 (ずんだもん) に変換する。
engine.py から呼ばれ、標準出力プロトコル (STATUS/PROGRESS) で進捗を流す。
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
VC_EXE = os.path.join(BASE, "venv", "Scripts", "seed-vc-infer-v1.exe")
VC_PKG = os.path.join(BASE, "venv", "Lib", "site-packages", "seed_vc")
VC_BIN = os.path.join(BASE, "vc_bin")
VC_SHIM = os.path.join(BASE, "vc_shim")
VC_REF = os.path.join(BASE, "vc_ref.wav")


def _log(msg):
    print(f"STATUS {msg}", flush=True)


def _progress(pct):
    print(f"PROGRESS {int(pct)}", flush=True)


def _ffmpeg():
    # v1.6.1: engine.py の ffmpeg_exe と同じ順序で実在するものを探す
    cands = []
    try:
        import imageio_ffmpeg
        cands.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    cands.append(os.path.join(BASE, "vc_bin", "ffmpeg.exe"))
    w = shutil.which("ffmpeg")
    if w:
        cands.append(w)
    for c in cands:
        if c and os.path.exists(c):
            return c
    return "ffmpeg"


def _duration_sec(path):
    try:
        import soundfile as sf
        info = sf.info(path)
        if info.samplerate:
            return float(info.duration)
    except Exception:
        pass
    return 0.0


def _codec_args(path):
    if path.lower().endswith(".wav"):
        return ["-codec:a", "pcm_s16le"]
    if path.lower().endswith(".flac"):
        return ["-codec:a", "flac"]
    return ["-codec:a", "libmp3lame", "-q:a", "2"]


def _run_ff(args, what):
    r = subprocess.run(args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"{what}に失敗しました: " + (r.stderr or "")[-300:])
    return r


def _probe_duration(path):
    """ffmpeg の表示から長さ (秒) を読む。形式を問わない。失敗時は 0。"""
    try:
        r = subprocess.run([_ffmpeg(), "-i", path], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr or "")
        if m:
            return (int(m.group(1)) * 3600 + int(m.group(2)) * 60
                    + float(m.group(3)))
    except Exception:
        pass
    return 0.0


def _ref_peak_db(path):
    try:
        r = subprocess.run([_ffmpeg(), "-i", path, "-af", "volumedetect",
                            "-f", "null", "-"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        for line in (r.stderr or "").splitlines():
            if "max_volume" in line:
                return float(line.rsplit(":", 1)[1].replace("dB", "").strip())
    except Exception:
        pass
    return None


def _ref_lead_silence(path):
    """先頭の無音が終わる位置 (秒)。検出できなければ 0。"""
    peak = _ref_peak_db(path)
    if peak is None:
        thr = -45.0
    else:
        thr = max(-60.0, min(-40.0, peak - 40.0))
    try:
        r = subprocess.run([_ffmpeg(), "-i", path, "-af",
                            f"silencedetect=noise={thr:.0f}dB:d=0.1",
                            "-f", "null", "-"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        text = r.stderr or ""
    except Exception:
        return 0.0
    first_start = None
    for line in text.splitlines():
        ms = re.search(r"silence_start: ([\d.]+)", line)
        if ms and first_start is None:
            first_start = float(ms.group(1))
        me = re.search(r"silence_end: ([\d.]+)", line)
        if me:
            if first_start is not None and first_start <= 0.05:
                return float(me.group(1))
            return 0.0
    return 0.0


def prepare_ref(ref_path, workdir):
    """ユーザー登録の参照ボイスを Seed-VC 用 WAV (モノラル 24kHz) に整える。
    元の形式 (mp3/m4a/wav等) は問わない。先頭の無音は飛ばし、
    長すぎる場合は声の始まりから最大 60 秒までを使う。"""
    if not os.path.exists(ref_path):
        raise RuntimeError("参照ボイスのファイルが見つかりません")
    out = os.path.join(workdir, "ref_prepped.wav")
    _log("参照ボイスを準備しています…")
    total = _probe_duration(ref_path)
    lead = _ref_lead_silence(ref_path)
    start = max(0.0, lead - 0.1) if lead > 0 else 0.0
    if total > 0 and start > total - 3.0:
        start = 0.0  # 安全装置: 声が残らない切り方はしない
    _run_ff([_ffmpeg(), "-y", "-v", "error",
             "-ss", f"{start:.2f}", "-i", ref_path,
             "-t", "60", "-ac", "1", "-ar", "24000", out], "参照ボイスの準備")
    dur = _duration_sec(out)
    if dur < 3.0:
        raise RuntimeError("参照ボイスが短すぎます（3秒以上の声が必要です）")
    _log(f"参照ボイスを準備しました（{dur:.0f}秒）")
    return out


def convert_vocal(source_wav, workdir, semi_tone_shift=0,
                  p_start=40, p_end=85, target_ref=None, diffusion_steps=25):
    """source_wav の声を target_ref (既定: ずんだもん vc_ref.wav) の声色に
    変換し、変換後 WAV のパスを返す。target_ref は WAV パスを渡すこと。"""
    if not os.path.exists(VC_EXE):
        raise RuntimeError("声質変換エンジン (Seed-VC) が見つかりません")
    ref = target_ref or VC_REF
    if not os.path.exists(ref):
        raise RuntimeError("参照用の音声が見つかりません")
    if not os.path.exists(source_wav):
        raise RuntimeError("変換する歌声が見つかりません")
    outdir = os.path.join(workdir, "vc_out")
    if os.path.isdir(outdir):
        shutil.rmtree(outdir, ignore_errors=True)
    os.makedirs(outdir, exist_ok=True)

    env = dict(os.environ)
    env["PYTHONPATH"] = VC_SHIM + os.pathsep + VC_PKG
    env["HYDRA_FULL_ERROR"] = "1"
    env["PATH"] = VC_BIN + os.pathsep + env.get("PATH", "")
    # Seed-VC (Python 製) がパス中の絵文字などを print しても
    # cp932 で落ちないよう、子の入出力エンコーディングを UTF-8 に固定
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    cmd = [VC_EXE,
           "--source", source_wav,
           "--target", ref,
           "--output", outdir,
           "--diffusion-steps", str(int(diffusion_steps)),
           "--length-adjust", "1.0",
           "--inference-cfg-rate", "0.7",
           "--f0-condition", "True",
           "--auto-f0-adjust", "False",
           "--semi-tone-shift", str(int(semi_tone_shift))]
    _log("声質変換をしています…（曲の長さくらい時間がかかります）")
    _progress(p_start)
    log_path = os.path.join(workdir, "vc_log.txt")
    dur = _duration_sec(source_wav)
    # 実測 RTF 約1.07 (25ステップ時) + モデル読み込み約40秒を見込む
    est = max(60.0, dur * 1.07 * (int(diffusion_steps) / 25.0) + 40.0) \
        if dur > 0 else 300.0
    started = time.time()
    with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
        proc = subprocess.Popen(
            cmd, cwd=VC_PKG, env=env,
            stdout=lf, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
        while proc.poll() is None:
            time.sleep(5)
            frac = min(0.95, (time.time() - started) / est)
            _progress(p_start + (p_end - p_start) * frac)
    if proc.returncode != 0:
        tail = ""
        try:
            tail = open(log_path, encoding="utf-8",
                        errors="replace").read()[-400:]
        except Exception:
            pass
        raise RuntimeError("声質変換に失敗しました: " + tail)
    cands = glob.glob(os.path.join(outdir, "*.wav"))
    if not cands:
        raise RuntimeError("声質変換の結果が見つかりませんでした")
    cands.sort(key=lambda p: os.path.getmtime(p))
    _progress(p_end)
    return cands[-1]


def _gate_head(converted_wav, source_wav, workdir, head_sec=3.0,
               thresh_db=-58.0):
    """変換後ボーカルの冒頭 head_sec 秒について、元の歌声が無音の区間を
    無音化して返す。Seed-VC は元の無音区間にも冒頭バーストや小さな
    幻聴ノイズを作り、それを後段の loudnorm が持ち上げてしまうため。
    音量だけを下げる (位置は変えない) ので伴奏との同期は崩れない。
    失敗時や対象区間がない場合は変換後ボーカルをそのまま返す。"""
    try:
        import numpy as np
        import soundfile as sf
        c, sr = sf.read(converted_wav, dtype="float32", always_2d=True)
        s, ssr = sf.read(source_wav, dtype="float32", always_2d=True)
        if sr != ssr or len(c) == 0 or len(s) == 0:
            return converted_wav
        n = int(min(head_sec * sr, len(c), len(s)))
        frame = max(1, int(0.01 * sr))  # 10ms
        nf = n // frame
        if nf < 4:
            return converted_wav
        src = s[:nf * frame].reshape(nf, frame, -1)
        rms = np.sqrt(np.mean(src ** 2, axis=(1, 2)) + 1e-12)
        gain = np.where(20.0 * np.log10(rms) < thresh_db, 0.0, 1.0)
        if not np.any(gain == 0.0):
            return converted_wav  # 冒頭に無音区間なし: 何もしない
        # ゲインの段差をならす (前後あわせて 50ms の移動平均)
        k = np.ones(5, dtype=np.float64) / 5.0
        gain = np.convolve(np.pad(gain, (2, 2), mode="edge"), k,
                           mode="valid")
        g = np.repeat(gain, frame).astype(np.float32)
        # 先頭 10ms はクリック防止に必ずフェードインさせる
        fi = min(int(0.01 * sr), len(g))
        if fi > 0:
            g[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)
        c = c.copy()
        c[:len(g)] *= g[:, None]
        out = os.path.join(workdir, "vc_vocal_gated.wav")
        sf.write(out, c, sr)
        _log("冒頭の無音区間に入っていたノイズを取り除きました")
        return out
    except Exception:
        return converted_wav


def finish(converted_wav, accomp_wav, out_mix, out_solo, workdir,
           source_wav=None):
    """変換後ボーカルに FX をかけ、ソロと (伴奏があれば) ミックスを作る。
    source_wav (変換前の歌声) があれば、冒頭の無音区間のノイズを
    先に取り除いてから FX に入る (loudnorm に持ち上げさせない)。"""
    ff = _ffmpeg()
    if source_wav and os.path.exists(source_wav):
        converted_wav = _gate_head(converted_wav, source_wav, workdir)
    fx = os.path.join(workdir, "vc_vocal_fx.wav")
    chain = ("highpass=f=80,equalizer=f=3200:g=3,equalizer=f=6200:g=2,"
             "acompressor=threshold=0.55:ratio=2.5:attack=10:release=200,"
             "loudnorm=I=-16:TP=-2:LRA=11,alimiter=limit=0.95")
    _log("声を聞きやすく整えています…")
    _run_ff([ff, "-y", "-v", "error", "-i", converted_wav, "-af", chain,
             "-ac", "2", "-ar", "44100", fx], "声の整形")
    _run_ff([ff, "-y", "-v", "error", "-i", fx] + _codec_args(out_solo) +
            [out_solo], "ソロの保存")
    if accomp_wav and os.path.exists(accomp_wav):
        _log("伴奏と合成しています…")
        _run_ff([ff, "-y", "-v", "error", "-i", accomp_wav, "-i", fx,
                 "-filter_complex",
                 "[0:a]volume=0.85[a];[1:a]volume=1.05[v];"
                 "[a][v]amix=inputs=2:duration=first:normalize=0,"
                 "alimiter=limit=0.94[out]",
                 "-map", "[out]"] + _codec_args(out_mix) + [out_mix],
                "合成")
    else:
        _run_ff([ff, "-y", "-v", "error", "-i", fx] +
                _codec_args(out_mix) + [out_mix], "保存")
    return out_mix, out_solo
