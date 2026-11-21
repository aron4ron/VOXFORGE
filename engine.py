# -*- coding: utf-8 -*-
"""おとへん工房 - 変換エンジン (CLI worker)

GUI からサブプロセスとして呼ばれ、標準出力に進捗を流す。
プロトコル:
  STATUS <text>     状態メッセージ
  PROGRESS <0-100>  進捗パーセント
  DONE <path>       完成ファイル (複数行可)
  ERROR <text>      エラー
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import shutil

# GUI は UTF-8 で受け取るので、標準出力を UTF-8 に固定する (文字化け防止)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))


def status(msg):
    print(f"STATUS {msg}", flush=True)


def progress(pct):
    print(f"PROGRESS {int(pct)}", flush=True)


def done(path):
    print(f"DONE {path}", flush=True)


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg") or "ffmpeg"


def fluidsynth_exe():
    fs_dir = os.path.join(BASE, "assets", "fluidsynth")
    if os.path.isdir(fs_dir):
        for root, _dirs, files in os.walk(fs_dir):
            if "fluidsynth.exe" in files:
                return os.path.join(root, "fluidsynth.exe")
    return shutil.which("fluidsynth")


def soundfont_path():
    sf_dir = os.path.join(BASE, "assets", "soundfonts")
    if os.path.isdir(sf_dir):
        for f in sorted(os.listdir(sf_dir)):
            if f.lower().endswith((".sf2", ".sf3")):
                return os.path.join(sf_dir, f)
    return None


def child_env(extra=None):
    """子プロセス用 env を作る。

    Demucs や Seed-VC など Python 製の子プロセスは、標準出力の
    エンコーディングが cp932 のままだと、パスに含まれる絵文字
    (♡ など cp932 で表せない文字) を print しただけで
    UnicodeEncodeError で落ちる。子にも UTF-8 を強制して防ぐ。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if extra:
        env.update(extra)
    return env


def run(cmd, **kw):
    kw.setdefault("env", child_env())
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def extract_audio(src, workdir):
    """入力ファイル (音楽/動画) から WAV を取り出す。"""
    status("音声を取り出しています…")
    progress(5)
    out = os.path.join(workdir, "input.wav")
    ff = ffmpeg_exe()
    r = run([ff, "-y", "-v", "error", "-i", src, "-vn",
             "-ac", "2", "-ar", "44100", out])
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("音声の取り出しに失敗しました: " + (r.stderr or "")[-300:])
    progress(15)
    return out


def to_mp3(wav_path, out_path):
    ff = ffmpeg_exe()
    r = run([ff, "-y", "-v", "error", "-i", wav_path,
             "-codec:a", "libmp3lame", "-q:a", "2", out_path])
    if r.returncode != 0:
        raise RuntimeError("MP3変換に失敗しました: " + (r.stderr or "")[-300:])


def encode_audio(wav_path, out_path):
    """WAV を out_path の拡張子 (mp3 / wav / flac) に合わせて保存する。"""
    ext = os.path.splitext(out_path)[1].lower()
    if ext == ".wav":
        shutil.copyfile(wav_path, out_path)
    elif ext == ".flac":
        ff = ffmpeg_exe()
        r = run([ff, "-y", "-v", "error", "-i", wav_path,
                 "-codec:a", "flac", out_path])
        if r.returncode != 0 or not os.path.exists(out_path):
            raise RuntimeError("FLAC変換に失敗しました: " +
                               (r.stderr or "")[-300:])
    else:
        to_mp3(wav_path, out_path)


def _fingerprint(path):
    """入力ファイルの同一性チェック用 (サイズ:更新時刻)。"""
    try:
        st = os.stat(path)
        return f"{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        return ""


def separate_stems(wav, workdir, shifts=1, fingerprint=""):
    """Demucs で分離し (vocals.wav, no_vocals.wav) のパスを返す。
    同じ入力が同等以上の精度で分離済みなら、その音声を再利用する。"""
    demucs_out = os.path.join(workdir, "demucs")
    track_dir = os.path.join(demucs_out, "htdemucs", "input")
    vocals = os.path.join(track_dir, "vocals.wav")
    accomp = os.path.join(track_dir, "no_vocals.wav")
    marker = os.path.join(demucs_out, "source.txt")
    want = max(1, int(shifts))
    if fingerprint and os.path.exists(vocals) and os.path.exists(accomp) \
            and os.path.exists(marker):
        try:
            parts = open(marker, encoding="utf-8").read().strip().split(":")
            if len(parts) == 3 \
                    and parts[0] + ":" + parts[1] == fingerprint \
                    and int(parts[2]) >= want:
                status("分離済みの音声を使います")
                return vocals, accomp
        except Exception:
            pass
    cmd = [sys.executable, "-m", "demucs", "-n", "htdemucs",
           "--two-stems", "vocals", "--shifts", str(want),
           "-o", demucs_out, wav]
    r = run(cmd)
    if r.returncode != 0:
        raise RuntimeError("分離に失敗しました: " + (r.stderr or "")[-400:])
    if fingerprint:
        try:
            with open(marker, "w", encoding="utf-8") as f:
                f.write(f"{fingerprint}:{want}")
        except Exception:
            pass
    return (vocals, accomp)


def do_sep_preview(args):
    """冒頭30秒だけ仮分離して試聴用ステムを返す (分離モードの試聴用)。"""
    if not args.input:
        raise RuntimeError("入力ファイルが必要です")
    stem_name = work_stem(os.path.splitext(os.path.basename(args.input))[0])
    workdir = os.path.join(BASE, "work", stem_name)
    os.makedirs(workdir, exist_ok=True)
    status("試聴用に冒頭を取り出しています…")
    progress(10)
    wav = extract_audio(args.input, workdir)
    seg = os.path.join(workdir, "preview_src.wav")
    r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", wav,
             "-t", "30", "-ac", "2", "-ar", "44100", seg])
    if r.returncode != 0:
        raise RuntimeError("冒頭の取り出しに失敗しました")
    status("試聴用に声と音楽を分けています…")
    progress(30)
    demucs_out = os.path.join(workdir, "sep_preview")
    r = run([sys.executable, "-m", "demucs", "-n", "htdemucs",
             "--two-stems", "vocals", "--shifts", "1",
             "-o", demucs_out, seg])
    if r.returncode != 0:
        raise RuntimeError("仮分離に失敗しました: " + (r.stderr or "")[-300:])
    track = os.path.join(demucs_out, "htdemucs", "preview_src")
    vocals = os.path.join(track, "vocals.wav")
    accomp = os.path.join(track, "no_vocals.wav")
    if not (os.path.exists(vocals) and os.path.exists(accomp)):
        raise RuntimeError("仮分離の結果が見つかりませんでした")
    progress(100)
    done(vocals)
    done(accomp)


def do_zunda(wav, workdir, outdir, stem_name, fmt, shifts=1,
             style_key="zunda_normal", fingerprint="", lyrics_file="",
             whisper="normal"):
    status("まず声と音楽を分けます…")
    progress(10)
    vocals, accomp = separate_stems(wav, workdir, shifts, fingerprint)
    if not os.path.exists(vocals) or not os.path.exists(accomp):
        raise RuntimeError("分離結果が見つかりませんでした")
    progress(35)
    import zunda
    lyrics_text = None
    if lyrics_file and os.path.exists(lyrics_file):
        try:
            t = open(lyrics_file, encoding="utf-8").read()
            if t.strip():
                lyrics_text = t
        except Exception:
            pass
    out = os.path.join(outdir, f"{stem_name}_ずんだもん.{fmt}")
    solo = os.path.join(outdir, f"{stem_name}_ずんだもんボーカル.{fmt}")
    zunda.make_zundamon(vocals, accomp, out, solo_mp3=solo,
                        style_key=style_key, lyrics_text=lyrics_text,
                        whisper=whisper)
    progress(100)
    done(out)
    done(solo)
    lp = zunda.lyrics_path_for(out)
    if os.path.exists(lp):
        done(lp)


def _peak_db(wav):
    """ファイル全体の最大音量 (dB) を測る。測れなければ None。"""
    r = run([ffmpeg_exe(), "-i", wav, "-af", "volumedetect",
             "-f", "null", "-"])
    for line in (r.stderr or "").splitlines():
        if "max_volume" in line:
            try:
                return float(line.rsplit(":", 1)[1].replace("dB", "").strip())
            except Exception:
                return None
    return None


def _wav_duration(wav):
    try:
        import soundfile as sf
        return float(sf.info(wav).duration)
    except Exception:
        return 0.0


TRIM_CAP_SEC = 8.0  # 片側の切り取り上限 (静かな歌い出しを守るため)


def _silence_edges(wav, thr):
    """silencedetect で先頭の無音が終わる位置・末尾の無音が始まる位置・
    全長 (秒) を返す。検出できなければ (0.0, 全長, 全長)。"""
    r = run([ffmpeg_exe(), "-i", wav, "-af",
             f"silencedetect=noise={thr:.0f}dB:d=0.1",
             "-f", "null", "-"])
    text = r.stderr or ""
    dur = _wav_duration(wav)
    if dur <= 0:
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
        if m:
            dur = (int(m.group(1)) * 3600 + int(m.group(2)) * 60
                   + float(m.group(3)))
    if dur <= 0:
        return 0.0, 0.0, 0.0
    spans = []  # (silence_start, silence_end or None)
    cur = None
    for line in text.splitlines():
        ms = re.search(r"silence_start: ([\d.]+)", line)
        if ms:
            cur = float(ms.group(1))
        me = re.search(r"silence_end: ([\d.]+)", line)
        if me:
            spans.append((cur if cur is not None else 0.0,
                          float(me.group(1))))
            cur = None
    if cur is not None:
        spans.append((cur, None))  # 末尾まで無音
    lead = 0.0
    if spans and spans[0][0] <= 0.05:
        lead = spans[0][1] if spans[0][1] is not None else dur
    trail_start = dur
    if spans:
        ls, le = spans[-1]
        if le is None or le >= dur - 0.05:
            trail_start = ls
    return lead, trail_start, dur


def trim_silence_edges(wav, workdir):
    """録音の前後にある無音を切り取る (スマホ録音の頭の空白対策)。
    しきい値はファイルの最大音量から決める (静かな録音でも声を消さない)。
    安全上限: 片側の切り取りは最大 TRIM_CAP_SEC 秒まで。静かな歌い出しが
    「無音」と誤判定されても、実音声を大きく食べないようにするため。
    切りすぎた場合や失敗した場合は元のファイルをそのまま返す。"""
    peak = _peak_db(wav)
    if peak is None:
        thr = -45.0
    else:
        thr = max(-60.0, min(-40.0, peak - 40.0))
    try:
        lead, trail_start, dur = _silence_edges(wav, thr)
    except Exception:
        return wav
    if dur <= 0:
        return wav
    trail = max(0.0, dur - trail_start)
    capped = lead > TRIM_CAP_SEC + 0.05 or trail > TRIM_CAP_SEC + 0.05
    cut_lead = min(lead, TRIM_CAP_SEC)
    cut_trail = min(trail, TRIM_CAP_SEC)
    # 声の頭・尻は少し (0.1秒) 残して不自然な切れ目を避ける
    start = max(0.0, cut_lead - 0.1) if cut_lead > 0 else 0.0
    end = dur - max(0.0, cut_trail - 0.1) if cut_trail > 0 else dur
    keep = end - start
    if dur - keep < 0.3:
        return wav  # 切るほどの無音がない
    if keep < 1.0 or keep < dur * 0.25:
        return wav  # 安全装置: 切りすぎは採用しない
    out = os.path.join(workdir, "own_trimmed.wav")
    r = run([ffmpeg_exe(), "-y", "-v", "error",
             "-ss", f"{start:.2f}", "-t", f"{keep:.2f}",
             "-i", wav, "-ac", "2", "-ar", "44100", out])
    if r.returncode != 0 or not os.path.exists(out) \
            or os.path.getsize(out) < 10000:
        return wav
    if capped:
        status("無音が長かったので、切り取りは片側8秒までにしました")
    else:
        status("録音の前後の無音を切りました")
    return out


def _f0_median_pyin(y, sr):
    """librosa.pyin で F0 中央値を測るフォールバック。

    torchcrepe の periodicity がほぼ 0 になってしまう音声がある
    (VOICEVOX のトーク系内蔵参照で実測: crepe では有声 0 フレーム、
    pyin では正常に測れた)。そういう時の保険として使う。"""
    import numpy as np
    import librosa
    seg = y[:60 * sr]
    f0, voiced, _prob = librosa.pyin(
        seg, fmin=50, fmax=1200, sr=sr, frame_length=2048)
    if f0 is None or voiced is None:
        return None
    vals = f0[voiced]
    vals = vals[np.isfinite(vals)]
    if len(vals) < 30:
        return None
    return float(np.median(vals))


def measure_f0_median(wav_path, max_sec=180):
    """F0 を測り、有声フレームの中央値 (Hz) を返す。測れなければ None。
    まず torchcrepe (zunda.py の CREPE 方式: 16kHz / hop160 / full /
    viterbi / periodicity>0.5 / RMS>0.012 / 50〜1200Hz) で測り、
    有声フレームが足りなければ pyin にフォールバックする。
    長い曲でも max_sec 秒までで測る (中央値は安定しているため)。"""
    y = None
    sr = 16000
    try:
        import librosa
        import numpy as np
        import torch
        import torchcrepe
        y, sr = librosa.load(wav_path, sr=16000, mono=True,
                             duration=max_sec)
        if len(y) < 16000:
            return None
        device = "cuda" if torch.cuda.is_available() else "cpu"
        audio = torch.tensor(y, dtype=torch.float32,
                             device=device).unsqueeze(0)
        f0, pd = torchcrepe.predict(
            audio, sr, hop_length=160, model="full",
            decoder=torchcrepe.decode.viterbi,
            return_periodicity=True, device=device, batch_size=1024)
        f0 = f0[0].float().cpu().numpy()
        pd = pd[0].float().cpu().numpy()
        n = len(f0)
        rms = np.zeros(n, dtype=np.float32)
        for i in range(n):
            seg = y[i * 160:(i + 1) * 160]
            if len(seg):
                rms[i] = float(np.sqrt(np.mean(seg ** 2) + 1e-12))
        voiced = (pd > 0.50) & (rms > 0.012) & (f0 > 50) & (f0 < 1200)
        if int(voiced.sum()) >= 30:
            return float(np.median(f0[voiced]))
    except Exception:
        pass
    try:
        if y is None:
            import librosa
            y, sr = librosa.load(wav_path, sr=16000, mono=True,
                                 duration=60)
        if len(y) < 16000:
            return None
        return _f0_median_pyin(y, sr)
    except Exception:
        return None


def _shift_from_f0(src_hz, ref_hz):
    """元の歌声と参照ボイスの F0 中央値から半音シフトを決める
    ([-12, 12] にクランプ)。"""
    raw = 12.0 * math.log2(ref_hz / src_hz)
    return max(-12, min(12, int(round(raw))))


def _shift_disp(shift):
    return "±0" if shift == 0 else f"{shift:+d}"


def _auto_shift(source_wav, target_ref):
    """キー自動調整: 元の歌声と参照ボイスの F0 中央値から
    Seed-VC に渡す半音シフトを決める。測れなければ 0 で続行する
    (変換自体は落とさない)。"""
    ref_file = target_ref or os.path.join(BASE, "vc_ref.wav")
    src_hz = measure_f0_median(source_wav)
    ref_hz = measure_f0_median(ref_file)
    if not src_hz or not ref_hz:
        status("キーの自動調整はできませんでした（そのまま変換します）")
        return 0
    status(f"声の高さを測りました（元の歌声 約{src_hz:.0f}Hz"
           f"／選んだ声 約{ref_hz:.0f}Hz）")
    shift = _shift_from_f0(src_hz, ref_hz)
    status(f"キー調整 {_shift_disp(shift)}（声に合わせました）")
    return shift


def clean_recording(wav, workdir):
    """自分の歌声の録音を軽くクリーニングする (own 方式用)。
    ハイパスでこもり・低音ノイズを切り、afftdn で定常ノイズを抑え、
    最後に軽くリミッタをかける。失敗したら元のファイルをそのまま返す。"""
    out = os.path.join(workdir, "cleaned.wav")
    r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", wav,
             "-af", "highpass=f=70,afftdn=nf=-25,alimiter=limit=0.95",
             "-ac", "2", "-ar", "44100", out])
    if r.returncode != 0 or not os.path.exists(out) \
            or os.path.getsize(out) < 10000:
        return wav
    status("録音をきれいにしました（ノイズとこもりを軽くしました）")
    return out


def do_zunda_vc(wav, workdir, outdir, stem_name, fmt, shifts=1,
                fingerprint="", vc_source="song", key_shift=0,
                vc_ref="", preview_sec=0, vc_trim=1, vc_steps=25,
                vc_name="", vc_keyauto=0, vc_clean=0):
    """ずんだもん化 (声質変換方式): Seed-VC v1 で声色だけを変換する。
    vc_source="song": 元の曲を分離してボーカルだけ変換し伴奏と合成。
    vc_source="own": 自分の歌声の録音をそのまま変換 (分離なし)。
    vc_ref: 参照ボイスのパス (空なら内蔵ずんだもん)。
    vc_name: 出力ファイル名に入れる声の名前 (空なら「ずんだもん」)。
    vc_keyauto: 1 なら変換元と参照ボイスの F0 中央値から半音シフトを
    自動で決める (手動キーの代わりに使う。測れなければ 0)。
    vc_clean: 1 なら own 方式の入力を変換前に軽くクリーニングする。
    preview_sec>0: 冒頭だけ変換する試聴用 (作業フォルダを分けてキャッシュ汚染防止)。"""
    import voiceconv
    name = safe_stem(vc_name) if vc_name and vc_name.strip() \
        else "ずんだもん"
    suffix = "_プレビュー" if preview_sec > 0 else ""
    out = os.path.join(outdir, f"{stem_name}_{name}{suffix}.{fmt}")
    solo = os.path.join(outdir, f"{stem_name}_{name}ボーカル{suffix}.{fmt}")
    if preview_sec > 0:
        pv = os.path.join(workdir, "vc_preview")
        os.makedirs(pv, exist_ok=True)
        # Demucs の出力フォルダ名は入力ファイル名 (input) に依存するので揃える
        seg = os.path.join(pv, "input.wav")
        r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", wav,
                 "-t", str(preview_sec), "-ac", "2", "-ar", "44100", seg])
        if r.returncode != 0 or not os.path.exists(seg):
            raise RuntimeError("試聴用の冒頭を取り出せませんでした")
        wav = seg
        workdir = pv
        fingerprint = ""
    target_ref = None
    if vc_ref:
        target_ref = voiceconv.prepare_ref(vc_ref, workdir)
    if vc_source == "own":
        status(f"自分の歌声を{name}の声に変換します…")
        progress(10)
        if vc_trim:
            wav = trim_silence_edges(wav, workdir)
        if vc_clean:
            wav = clean_recording(wav, workdir)
        shift = _auto_shift(wav, target_ref) if vc_keyauto else key_shift
        converted = voiceconv.convert_vocal(
            wav, workdir, semi_tone_shift=shift, p_start=15, p_end=85,
            target_ref=target_ref, diffusion_steps=vc_steps)
        accomp = None
    else:
        status("まず声と音楽を分けます…")
        progress(10)
        vocals, accomp = separate_stems(wav, workdir, shifts, fingerprint)
        if not os.path.exists(vocals) or not os.path.exists(accomp):
            raise RuntimeError("分離結果が見つかりませんでした")
        progress(35)
        shift = _auto_shift(vocals, target_ref) if vc_keyauto \
            else key_shift
        converted = voiceconv.convert_vocal(
            vocals, workdir, semi_tone_shift=shift, p_start=40, p_end=85,
            target_ref=target_ref, diffusion_steps=vc_steps)
    progress(88)
    # 冒頭ノイズ除去用に、変換前の歌声 (own=入力そのもの / song=分離ボーカル)
    src_for_gate = wav if vc_source == "own" else vocals
    voiceconv.finish(converted, accomp, out, solo, workdir,
                     source_wav=src_for_gate)
    progress(100)
    done(out)
    if preview_sec <= 0:
        done(solo)


def do_vc_compare(wav, workdir, outdir, stem_name, fmt, args):
    """声の聴き比べ: 冒頭30秒を複数の声で順番に変換し、声ごとに
    <stem>_<声の名前>_聴き比べ.<fmt> を作って DONE を返す。
    条件は --compare-json のファイルで受け取る:
      {"items": [{"name": 声の名前, "ref": 参照パス ("" は内蔵ずんだもん),
                  "steps": 25}, ...],
       "source": "song"|"own", "trim": 1, "clean": 1, "keyauto": 1,
       "shifts": 1}
    song 方式の分離は比較専用フォルダ (vc_compare) で1回だけ行い、
    全声で使い回す (本編用の分離キャッシュには触らない)。"""
    import voiceconv
    try:
        cfg = json.load(open(args.compare_json, encoding="utf-8"))
    except Exception:
        raise RuntimeError("聴き比べの設定が読み込めませんでした")
    items = [it for it in cfg.get("items", [])
             if isinstance(it, dict) and it.get("name")]
    if not items:
        raise RuntimeError("聴き比べる声が選ばれていません")
    source = cfg.get("source", "song")
    cmpdir = os.path.join(workdir, "vc_compare")
    os.makedirs(cmpdir, exist_ok=True)
    seg = os.path.join(cmpdir, "input.wav")
    r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", wav,
             "-t", "30", "-ac", "2", "-ar", "44100", seg])
    if r.returncode != 0 or not os.path.exists(seg):
        raise RuntimeError("聴き比べ用の冒頭を取り出せませんでした")
    accomp = None
    src_vocal = seg
    if source == "own":
        if cfg.get("trim", 1):
            src_vocal = trim_silence_edges(seg, cmpdir)
        if cfg.get("clean", 0):
            src_vocal = clean_recording(src_vocal, cmpdir)
    else:
        status("聴き比べ用に声と音楽を分けています…")
        progress(5)
        vocals, accomp = separate_stems(
            seg, cmpdir, int(cfg.get("shifts", 1) or 1), "")
        if not os.path.exists(vocals) or not os.path.exists(accomp):
            raise RuntimeError("分離結果が見つかりませんでした")
        src_vocal = vocals
    keyauto = int(cfg.get("keyauto", 0) or 0)
    src_hz = measure_f0_median(src_vocal) if keyauto else None
    if keyauto:
        if src_hz:
            status(f"元の歌声の高さ: 約{src_hz:.0f}Hz")
        else:
            status("キーの自動調整はできませんでした（そのまま変換します）")
    n = len(items)
    for i, it in enumerate(items):
        disp_name = str(it["name"])
        name = safe_stem(disp_name)
        try:
            steps = max(5, min(50, int(it.get("steps", 25) or 25)))
        except Exception:
            steps = 25
        status(f"聴き比べ（{i + 1}/{n}）: {disp_name} の声で変換しています…")
        target_ref = None
        ref_path = str(it.get("ref", "") or "")
        if ref_path:
            target_ref = voiceconv.prepare_ref(ref_path, cmpdir)
        shift = 0
        if keyauto and src_hz:
            ref_file = target_ref or os.path.join(BASE, "vc_ref.wav")
            ref_hz = measure_f0_median(ref_file)
            if ref_hz:
                shift = _shift_from_f0(src_hz, ref_hz)
                status(f"キー調整 {_shift_disp(shift)}"
                       f"（{disp_name} の声に合わせました）")
        p0 = 8 + int(88 * i / n)
        p1 = 8 + int(88 * (i + 1) / n)
        converted = voiceconv.convert_vocal(
            src_vocal, cmpdir, semi_tone_shift=shift,
            p_start=p0, p_end=p1, target_ref=target_ref,
            diffusion_steps=steps)
        out = os.path.join(outdir, f"{stem_name}_{name}_聴き比べ.{fmt}")
        solo_tmp = os.path.join(cmpdir, f"compare_solo_{i}.wav")
        voiceconv.finish(converted, accomp, out, solo_tmp, cmpdir,
                         source_wav=src_vocal)
        done(out)
    progress(100)


def do_separate(wav, workdir, outdir, stem_name, fmt, shifts=1,
                fingerprint=""):
    status("声と音楽を分けています…（数分かかることがあります）")
    progress(20)
    vocals, accomp = separate_stems(wav, workdir, shifts, fingerprint)
    progress(85)
    results = []
    for src, label in ((vocals, "ボーカル"), (accomp, "伴奏")):
        if not os.path.exists(src):
            continue
        dst = os.path.join(outdir, f"{stem_name}_{label}.{fmt}")
        encode_audio(src, dst)
        results.append(dst)
    if not results:
        raise RuntimeError("分離結果が見つかりませんでした")
    progress(100)
    for p in results:
        done(p)


# 採譜の細かさ: (onset_threshold, frame_threshold, minimum_note_length_ms)
SENSITIVITY = {
    "few": (0.6, 0.4, 200.0),      # 少なめ: はっきりした音だけ
    "normal": (0.5, 0.3, 127.7),   # ふつう (Basic Pitch 既定)
    "many": (0.35, 0.2, 80.0),     # 多め: 小さい音も拾う
}


def transcribe(wav, sensitivity="normal"):
    """Basic Pitch で採譜して PrettyMIDI を返す。"""
    status("音を読み取って楽譜データにしています…")
    progress(25)
    from basic_pitch.inference import predict
    from basic_pitch import ICASSP_2022_MODEL_PATH
    onset, frame, min_len = SENSITIVITY.get(sensitivity,
                                            SENSITIVITY["normal"])
    _out, midi_data, _notes = predict(
        wav, ICASSP_2022_MODEL_PATH,
        onset_threshold=onset, frame_threshold=frame,
        minimum_note_length=min_len)
    progress(60)
    return midi_data


def adjust_midi(pm, tempo_pct, key_shift):
    """テンポ (%) とキー (半音) を MIDI に適用する。"""
    if key_shift:
        for inst in pm.instruments:
            if inst.is_drum:
                continue
            for n in inst.notes:
                n.pitch = max(0, min(127, n.pitch + key_shift))
    if tempo_pct != 100:
        factor = 100.0 / float(tempo_pct)
        for inst in pm.instruments:
            for n in inst.notes:
                n.start *= factor
                n.end *= factor
            for cc in getattr(inst, "control_changes", []):
                cc.time *= factor
        for ts in pm.time_signature_changes:
            ts.time *= factor
    return pm


# GM プログラム番号: 名称 -> program
TONES = {
    "grand_piano": 0,     # グランドピアノ
    "bright_piano": 1,    # ブライトピアノ
    "e_piano": 4,         # エレキピアノ
    "harpsichord": 6,     # チェンバロ
    "music_box": 10,      # オルゴール
    "nylon_guitar": 24,   # ナイロンギター
    "steel_guitar": 25,   # スチールギター
    "jazz_guitar": 26,    # ジャズギター
    "clean_guitar": 27,   # クリーンエレキ
    "muted_guitar": 28,   # ミュートギター
}


def render_with_tone(pm, tone_key, workdir, out_wav):
    """MIDI の全ノートを指定楽器 (GM program) で鳴らし WAV 化する。"""
    import pretty_midi
    program = TONES.get(tone_key, 0)
    new_pm = pretty_midi.PrettyMIDI(initial_tempo=120)
    inst = pretty_midi.Instrument(program=program)
    for src_inst in pm.instruments:
        for n in src_inst.notes:
            inst.notes.append(pretty_midi.Note(
                velocity=n.velocity, pitch=n.pitch,
                start=n.start, end=n.end))
    inst.notes.sort(key=lambda n: n.start)
    new_pm.instruments.append(inst)
    mid_path = os.path.join(workdir, "render.mid")
    new_pm.write(mid_path)

    fs = fluidsynth_exe()
    sf = soundfont_path()
    if not fs or not sf:
        raise RuntimeError("音源 (FluidSynth / SoundFont) が見つかりません")
    status("楽器の音で再生しています…")
    progress(80)
    r = run([fs, "-ni", "-g", "1.0", "-r", "44100", sf, mid_path,
             "-F", out_wav])
    if r.returncode != 0 or not os.path.exists(out_wav):
        raise RuntimeError("音源化に失敗しました: " + (r.stderr or "")[-300:])
    return out_wav


def do_convert(wav, workdir, outdir, stem_name, args, want_score):
    pm = transcribe(wav, args.sensitivity)
    # 設定変更時の再レンダリング用に、未調整の採譜結果をキャッシュ
    cache_mid = os.path.join(workdir, "cache.mid")
    try:
        pm.write(cache_mid)
        print(f"CACHED {cache_mid}", flush=True)
    except Exception:
        pass
    pm = adjust_midi(pm, args.tempo, args.key)
    suffix = {"piano": "_ピアノ", "guitar": "_ギター"}.get(args.mode, "")
    mid_out = os.path.join(outdir, f"{stem_name}{suffix}.mid")
    pm.write(mid_out)

    if want_score:
        status("楽譜ファイルを作っています…")
        progress(85)
        xml_out = os.path.join(outdir, f"{stem_name}.musicxml")
        try:
            from music21 import converter
            score = converter.parse(mid_out)
            score.write("musicxml", fp=xml_out)
        except Exception as e:
            raise RuntimeError("楽譜化に失敗しました: " + str(e)[:200])
        progress(100)
        done(mid_out)
        done(xml_out)
        return

    out_wav = os.path.join(workdir, "render.wav")
    render_with_tone(pm, args.tone, workdir, out_wav)
    dst = os.path.join(outdir, f"{stem_name}{suffix}.{args.format}")
    encode_audio(out_wav, dst)
    progress(100)
    done(dst)
    done(mid_out)  # MIDI もおまけで残す


def do_shift(args):
    """ベース試聴 WAV にテンポ/キーを音声変換で即時適用する (リアルタイム編集用)。"""
    if not args.base or not os.path.exists(args.base):
        raise RuntimeError("ベース音声がありません")
    status("設定を反映しています…")
    sr = 44100
    ratio = 2 ** (args.key / 12.0)
    filters = []
    if args.key != 0:
        filters.append(f"asetrate={int(sr * ratio)},aresample={sr}")
    f = (args.tempo / 100.0) / ratio
    while f > 2.0:
        filters.append("atempo=2.0")
        f /= 2.0
    while f < 0.5:
        filters.append("atempo=0.5")
        f /= 0.5
    if abs(f - 1.0) > 0.001:
        filters.append(f"atempo={f:.4f}")
    if not filters:
        shutil.copyfile(args.base, args.out)
    else:
        r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", args.base,
                 "-af", ",".join(filters), args.out])
        if r.returncode != 0:
            raise RuntimeError("設定の反映に失敗しました: " +
                               (r.stderr or "")[-200:])
    done(args.out)


def safe_stem(name):
    """Windows が末尾の空白/ドットを切り捨てる問題と使用不可文字を回避する。"""
    s = (name or "audio").strip().rstrip(". ")
    for ch in '\\/:*?"<>|':
        s = s.replace(ch, "_")
    return s or "audio"


def work_stem(name):
    """作業フォルダ専用の stem: safe_stem に加え、cp932 で表せない文字
    (絵文字・一部の記号) を '_' に置換する。外部ツールや子プロセスに
    作業パスを渡しても文字コードで落ちないようにするための保険。
    表示名・出力ファイル名には使わない (そちらは safe_stem で
    元の文字を保持する)。"""
    s = safe_stem(name)
    out = []
    for ch in s:
        try:
            ch.encode("cp932")
            out.append(ch)
        except UnicodeEncodeError:
            out.append("_")
    s = "".join(out).strip().rstrip(". ")
    return s or "audio"


def do_preview(args):
    """冒頭だけ採譜してプレビュー WAV を作る (設定変更の試聴用)。"""
    stem_name = work_stem(os.path.splitext(os.path.basename(args.input))[0])
    workdir = os.path.join(BASE, "work", stem_name)
    os.makedirs(workdir, exist_ok=True)
    wav = extract_audio(args.input, workdir)
    # 冒頭 PREVIEW_SEC 秒だけに切り取る
    trim = os.path.join(workdir, "preview_input.wav")
    ff = ffmpeg_exe()
    r = run([ff, "-y", "-v", "error", "-i", wav, "-t", "25", trim])
    if r.returncode != 0 or not os.path.exists(trim):
        trim = wav
    pm = transcribe(trim, args.sensitivity)
    src_mid = os.path.join(workdir, "preview_src.mid")
    pm.write(src_mid)
    print(f"CACHED {src_mid}", flush=True)
    pm = adjust_midi(pm, args.tempo, args.key)
    out_wav = os.path.join(workdir, "preview.wav")
    render_with_tone(pm, args.tone, workdir, out_wav)
    progress(100)
    done(out_wav)


def do_render(args):
    """キャッシュ済み MIDI を今の設定でレンダリングし直す。"""
    import pretty_midi
    if not args.midi or not os.path.exists(args.midi):
        raise RuntimeError("元の楽譜データがありません。先にプレビューしてください")
    pm = pretty_midi.PrettyMIDI(args.midi)
    if args.maxsec > 0:
        for inst in pm.instruments:
            inst.notes = [n for n in inst.notes if n.start < args.maxsec]
    pm = adjust_midi(pm, args.tempo, args.key)
    workdir = os.path.dirname(os.path.abspath(args.midi))
    render_with_tone(pm, args.tone, workdir, args.out)
    progress(100)
    done(args.out)


def do_mix(args):
    """ボーカルと伴奏を指定音量でミックスする。"""
    status("バランスを調整しています…")
    if not (args.vocal and os.path.exists(args.vocal)):
        raise RuntimeError("ボーカルファイルがありません")
    if not (args.accomp and os.path.exists(args.accomp)):
        raise RuntimeError("伴奏ファイルがありません")
    vv = max(0.0, min(1.5, args.vvol / 100.0))
    av = max(0.0, min(1.5, args.avol / 100.0))
    ff = ffmpeg_exe()
    cmd = [ff, "-y", "-v", "error", "-i", args.vocal, "-i", args.accomp,
           "-filter_complex",
           f"[0:a]volume={vv}[v];[1:a]volume={av}[a];"
           "[v][a]amix=inputs=2:duration=first:normalize=0[out]",
           "-map", "[out]", "-ac", "2", "-ar", "44100"]
    if args.maxsec > 0:
        cmd += ["-t", str(args.maxsec)]
    if args.out.lower().endswith(".mp3"):
        cmd += ["-codec:a", "libmp3lame", "-q:a", "2"]
    elif args.out.lower().endswith(".flac"):
        cmd += ["-codec:a", "flac"]
    cmd.append(args.out)
    r = run(cmd)
    if r.returncode != 0 or not os.path.exists(args.out):
        raise RuntimeError("ミックスに失敗しました: " + (r.stderr or "")[-300:])
    progress(100)
    done(args.out)


def do_probe(args):
    """入力ファイルの長さ・音声コーデックを INFO <json> で返す
    (GUI のファイル情報表示用)。変換はしないので軽い。"""
    import json
    if not args.input or not os.path.exists(args.input):
        raise RuntimeError("ファイルがありません")
    r = run([ffmpeg_exe(), "-i", args.input])
    text = (r.stderr or "") + (r.stdout or "")
    dur = 0.0
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    if m:
        dur = (int(m.group(1)) * 3600 + int(m.group(2)) * 60
               + float(m.group(3)))
    codec = ""
    m2 = re.search(r"Audio: ([A-Za-z0-9_]+)", text)
    if m2:
        codec = m2.group(1)
    print("INFO " + json.dumps({"duration": dur, "codec": codec}),
          flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input")
    ap.add_argument("--mode", required=True,
                    choices=["piano", "guitar", "score", "separate",
                             "preview", "render", "mix", "zunda", "shift",
                             "sep_preview", "probe", "vc_compare"])
    ap.add_argument("--tone", default="grand_piano")
    ap.add_argument("--tempo", type=int, default=100)
    ap.add_argument("--key", type=int, default=0)
    ap.add_argument("--format", default="mp3")
    ap.add_argument("--outdir")
    ap.add_argument("--sensitivity", default="normal",
                    choices=["few", "normal", "many"])
    ap.add_argument("--shifts", type=int, default=1)
    ap.add_argument("--midi")
    ap.add_argument("--out")
    ap.add_argument("--maxsec", type=int, default=0)
    ap.add_argument("--vocal")
    ap.add_argument("--accomp")
    ap.add_argument("--lyrics-file")
    ap.add_argument("--vc-source", default="song",
                    choices=["song", "own"])
    ap.add_argument("--vc-ref", default="")
    ap.add_argument("--vc-name", default="")
    ap.add_argument("--vc-trim", type=int, default=1)
    ap.add_argument("--vc-steps", type=int, default=25)
    ap.add_argument("--vc-keyauto", type=int, default=0)
    ap.add_argument("--vc-clean", type=int, default=0)
    ap.add_argument("--compare-json", default="")
    ap.add_argument("--whisper", default="normal",
                    choices=["normal", "high"])
    ap.add_argument("--preview-sec", type=int, default=0)
    ap.add_argument("--zunda-engine", default="vc",
                    choices=["vc", "score"])
    ap.add_argument("--vvol", type=int, default=100)
    ap.add_argument("--avol", type=int, default=100)
    ap.add_argument("--base")
    args = ap.parse_args()

    try:
        if args.mode == "probe":
            do_probe(args)
            return
        if args.mode == "render":
            do_render(args)
            status("完了しました")
            return
        if args.mode == "shift":
            do_shift(args)
            status("完了しました")
            return
        if args.mode == "mix":
            do_mix(args)
            status("完了しました")
            return
        if args.mode == "preview":
            do_preview(args)
            status("完了しました")
            return
        if args.mode == "sep_preview":
            do_sep_preview(args)
            status("完了しました")
            return
        if not args.input or not args.outdir:
            raise RuntimeError("入力ファイルと出力先が必要です")
        os.makedirs(args.outdir, exist_ok=True)
        stem_name = safe_stem(
            os.path.splitext(os.path.basename(args.input))[0])
        workdir = os.path.join(BASE, "work", work_stem(stem_name))
        os.makedirs(workdir, exist_ok=True)
        wav = extract_audio(args.input, workdir)
        fingerprint = _fingerprint(args.input)
        if args.mode == "separate":
            do_separate(wav, workdir, args.outdir, stem_name, args.format,
                        args.shifts, fingerprint)
        elif args.mode == "zunda":
            if args.zunda_engine == "score":
                do_zunda(wav, workdir, args.outdir, stem_name, args.format,
                         args.shifts, style_key=args.tone,
                         fingerprint=fingerprint,
                         lyrics_file=args.lyrics_file or "",
                         whisper=args.whisper)
            else:
                do_zunda_vc(wav, workdir, args.outdir, stem_name,
                            args.format, args.shifts,
                            fingerprint=fingerprint,
                            vc_source=args.vc_source,
                            key_shift=args.key,
                            vc_ref=args.vc_ref or "",
                            preview_sec=args.preview_sec,
                            vc_trim=args.vc_trim,
                            vc_steps=max(5, min(50, args.vc_steps)),
                            vc_name=args.vc_name or "",
                            vc_keyauto=args.vc_keyauto,
                            vc_clean=args.vc_clean)
        elif args.mode == "vc_compare":
            do_vc_compare(wav, workdir, args.outdir, stem_name,
                          args.format, args)
        elif args.mode == "score":
            do_convert(wav, workdir, args.outdir, stem_name, args,
                       want_score=True)
        else:
            do_convert(wav, workdir, args.outdir, stem_name, args,
                       want_score=False)
        status("完了しました")
    except Exception as e:
        print(f"ERROR {e}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
