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
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import shutil
import time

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


_FFMPEG_CACHE = None


def ffmpeg_exe():
    """ffmpeg の実体を探す。venv 内の imageio-ffmpeg → vc_bin の予備 →
    PATH の順に、実在するものだけを使う。どれも無ければ、何が足りないか
    分かる形で落とす (v1.6.1: 友達PCで imageio-ffmpeg の実体だけが
    消えている事例があり、素の [WinError 2] では原因が分からなかった)。"""
    global _FFMPEG_CACHE
    if _FFMPEG_CACHE:
        return _FFMPEG_CACHE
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
            _FFMPEG_CACHE = c
            return c
    raise RuntimeError(
        "音声変換ツール（ffmpeg）が見つかりませんでした。"
        "「追加セットアップ」で「失敗した工程だけやり直す」を実行してください"
        "（ウイルス対策ソフトに消されている場合は、そちらの保護の履歴からの"
        "復元も必要です）")


def child_env(extra=None):
    """子プロセス用 env を作る。

    Demucs や Seed-VC など Python 製の子プロセスは、標準出力の
    エンコーディングが cp932 のままだと、パスに含まれる絵文字
    (♡ など cp932 で表せない文字) を print しただけで
    UnicodeEncodeError で落ちる。子にも UTF-8 を強制して防ぐ。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    # v1.6.1: vc_bin に ffmpeg があれば PATH の先頭に足す。Applio など
    # PATH から ffmpeg を探す子プロセスにも届くようにするため。
    vc_bin = os.path.join(BASE, "vc_bin")
    if os.path.exists(os.path.join(vc_bin, "ffmpeg.exe")):
        env["PATH"] = vc_bin + os.pathsep + env.get("PATH", "")
    if extra:
        env.update(extra)
    return env


def run(cmd, **kw):
    kw.setdefault("env", child_env())
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def unique_out_paths(paths):
    """出力先が既にあれば上書きせず、末尾に _2, _3… を付けた名前を返す。
    複数ファイル (合成+ボーカル等) は同じ番号で揃える。"""
    paths = list(paths)
    def with_n(path, n):
        if n == 1:
            return path
        root, ext = os.path.splitext(path)
        return f"{root}_{n}{ext}"
    n = 1
    while any(os.path.exists(with_n(x, n)) for x in paths):
        n += 1
    return [with_n(x, n) for x in paths]


BAD_INPUT_MSG = (
    "素材ファイルを開けませんでした。ファイルが壊れているか、"
    "ダウンロードが途中で止まっているか、対応していない形式の"
    "可能性があります。別のファイルで試すか、WAV/MP3に"
    "変換し直してください")


def _check_input_file(path):
    """開けない・極端に小さい素材を、分かりやすい文面で止める。"""
    try:
        if os.path.getsize(path) < 1024:
            raise RuntimeError(BAD_INPUT_MSG)
    except RuntimeError:
        raise
    except Exception:
        pass


def extract_audio(src, workdir):
    """入力ファイル (音楽/動画) から WAV を取り出す。"""
    status("音声を取り出しています…")
    progress(5)
    out = os.path.join(workdir, "input.wav")
    ff = ffmpeg_exe()
    _check_input_file(src)
    r = run([ff, "-y", "-v", "error", "-i", src, "-vn",
             "-ac", "2", "-ar", "44100", out])
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError(BAD_INPUT_MSG)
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



SEP_ENGINE = "roformer"
SEP_VENV_PY = os.path.join(BASE, "sep_venv", "Scripts", "python.exe")
SEP_ROFORMER_PY = os.path.join(BASE, "sep_roformer.py")
# v2.7.0: 高品質分離のモデルは選択式 (既定は従来の ep_317)
SEP_ROFORMER_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
CLEAN_ENGINE_PY = os.path.join(BASE, "clean_engine.py")


def separate_roformer(wav, workdir, fingerprint=""):
    """BS-Roformer (高品質分離) で (vocals.wav, no_vocals.wav) を返す。
    専用 venv (otohen\\sep_venv) の Python で sep_roformer.py を実行する。
    キャッシュは workdir\\roformer に置き、Demucs とは混ざらない。"""
    cache = os.path.join(workdir, "roformer")
    vocals = os.path.join(cache, "vocals.wav")
    accomp = os.path.join(cache, "no_vocals.wav")
    marker = os.path.join(cache, "source.txt")
    want_mark = fingerprint + ":rof:" + SEP_ROFORMER_MODEL
    if fingerprint and os.path.exists(vocals) and os.path.exists(accomp) \
            and os.path.exists(marker):
        try:
            if open(marker, encoding="utf-8").read().strip() == want_mark:
                status("分離済みの音声を使います")
                return vocals, accomp
        except Exception:
            pass
    if not os.path.exists(SEP_VENV_PY):
        raise RuntimeError(
            "高品質分離の部品が入っていません。設定の「追加セットアップ」で"
            "「高品質分離（Roformer）」を入れてください")
    status("高品質で声と音楽を分けています…（数分かかります）")
    os.makedirs(cache, exist_ok=True)
    r = run([SEP_VENV_PY, SEP_ROFORMER_PY,
             "--input", wav, "--outdir", cache,
             "--model", SEP_ROFORMER_MODEL])
    if r.returncode != 0 or not os.path.exists(vocals) \
            or not os.path.exists(accomp):
        raise RuntimeError("高品質分離に失敗しました: "
                           + (r.stderr or r.stdout or "")[-400:])
    if fingerprint:
        try:
            with open(marker, "w", encoding="utf-8") as f:
                f.write(want_mark)
        except Exception:
            pass
    return vocals, accomp


def _run_clean_engine(cli_args, outdir):
    """clean_engine.py を sep_venv で実行し、cleaned.wav のパスを返す。
    部品が無い・失敗した場合は None (呼び出し側で判断する)。"""
    if not os.path.exists(SEP_VENV_PY) \
            or not os.path.exists(CLEAN_ENGINE_PY):
        return None
    r = run([SEP_VENV_PY, CLEAN_ENGINE_PY] + cli_args)
    out = os.path.join(outdir, "cleaned.wav")
    if r.returncode == 0 and os.path.exists(out):
        return out
    return None


def _wav_rms_db(path):
    try:
        import numpy as np
        import soundfile as sf
        data, _sr = sf.read(path, always_2d=True)
        rms = float(np.sqrt(np.mean(np.square(data))))
        return 20 * math.log10(rms + 1e-12)
    except Exception:
        return None


def preclean_vocals(vocals, workdir, fingerprint=""):
    """項目7: 分離したボーカルにデリバーブ (弱め) + 軽いデノイズを
    掛けてから RVC に渡す。結果は workdir\\preclean にキャッシュする
    (marker に fingerprint + ":preclean2")。部品が無い・失敗した場合は
    変換自体は止めず、元のボーカルをそのまま返す。"""
    cdir = os.path.join(workdir, "preclean")
    cleaned = os.path.join(cdir, "cleaned.wav")
    marker = os.path.join(cdir, "source.txt")
    want = fingerprint + ":preclean2"
    if fingerprint and os.path.exists(cleaned) \
            and os.path.exists(marker):
        try:
            if open(marker, encoding="utf-8").read().strip() == want:
                status("下ごしらえ済みのボーカルを使います")
                return cleaned
        except Exception:
            pass
    status("ボーカルを整えています…（残響とノイズを軽く取ります）")
    got = _run_clean_engine(
        ["--input", vocals, "--outdir", cdir,
         "--dereverb", "--denoise", "--light"], cdir)
    if not got:
        status("ボーカルを整える部品が使えないため、そのまま変換します")
        return vocals
    # 誤ったステムを掴むと cleaned がほぼ無音になり、RVC が
    # ノイズだらけの声を作る。極端に小さい場合は元に戻す。
    src_db = _wav_rms_db(vocals)
    got_db = _wav_rms_db(got)
    if src_db is not None and got_db is not None \
            and got_db < src_db - 25:
        status("ボーカルを整えた結果が小さすぎるため、そのまま変換します")
        return vocals
    if fingerprint:
        try:
            with open(marker, "w", encoding="utf-8") as f:
                f.write(want)
        except Exception:
            pass
    return got


def clean_separated_vocal(vocals, workdir, fingerprint="",
                          echo=0, backing=0):
    """分離オプション試作 (2026-12-14): 分離済みボーカルへ
    合いの手消し (カラオケモデル2段目) とエコー消し
    (デリバーブ 弱=less_aggressive / 強=anvuew) を掛ける。
    結果は workdir\vocalclean_<echo>_<backing> にキャッシュ。
    部品不足・失敗・極端に小さい結果では元のボーカルを返す。"""
    cdir = os.path.join(workdir, f"vocalclean_{echo}_{backing}")
    cleaned = os.path.join(cdir, "cleaned.wav")
    marker = os.path.join(cdir, "source.txt")
    want = f"{fingerprint}:vocalclean:{echo}:{backing}"
    if fingerprint and os.path.exists(cleaned) \
            and os.path.exists(marker):
        try:
            if open(marker, encoding="utf-8").read().strip() == want:
                status("整え済みのボーカルを使います")
                return cleaned
        except Exception:
            pass
    cli = ["--input", vocals, "--outdir", cdir,
           "--order", "backing,dereverb"]
    if backing:
        cli.append("--backing")
    if echo:
        cli.append("--dereverb")
        if int(echo) == 1:
            cli.append("--light")
    status("ボーカルを整えています…（少し時間がかかります）")
    got = _run_clean_engine(cli, cdir)
    if not got:
        status("整える部品が使えないため、元のボーカルのまま出します")
        return vocals
    src_db = _wav_rms_db(vocals)
    got_db = _wav_rms_db(got)
    if src_db is not None and got_db is not None \
            and got_db < src_db - 25:
        status("整えた結果が小さすぎるため、元のボーカルのまま出します")
        return vocals
    if fingerprint:
        try:
            with open(marker, "w", encoding="utf-8") as f:
                f.write(want)
        except Exception:
            pass
    return got


def do_clean_material(wav, workdir, outdir, stem_name):
    """項目1: 学習素材の自動クリーニング (デリバーブ+デノイズ、
    モノラル化)。結果を outdir\\<stem>_clean.wav に出して DONE で返す。
    元素材は変更しない。"""
    status("素材をきれいにしています…（残響とノイズを取ります）")
    progress(20)
    cdir = os.path.join(workdir, "clean")
    got = _run_clean_engine(
        ["--input", wav, "--outdir", cdir,
         "--mono", "--dereverb", "--denoise"], cdir)
    if not got:
        raise RuntimeError(
            "クリーニングに失敗しました（部品が入っていないか、"
            "処理でエラーが出ました）")
    src_db = _wav_rms_db(wav)
    got_db = _wav_rms_db(got)
    if src_db is not None and got_db is not None \
            and got_db < src_db - 25:
        raise RuntimeError(
            "クリーニング結果が小さすぎるため中止しました"
            "（元素材で学習してください）")
    out = unique_out_paths(
        [os.path.join(outdir, f"{stem_name}_clean.wav")])[0]
    shutil.copy2(got, out)
    progress(100)
    done(out)


def separate_stems(wav, workdir, shifts=1, fingerprint=""):
    """Demucs で分離し (vocals.wav, no_vocals.wav) のパスを返す。
    同じ入力が同等以上の精度で分離済みなら、その音声を再利用する。"""
    demucs_out = os.path.join(workdir, "demucs")
    track_dir = os.path.join(demucs_out, "htdemucs", "input")
    vocals = os.path.join(track_dir, "vocals.wav")
    accomp = os.path.join(track_dir, "no_vocals.wav")
    marker = os.path.join(demucs_out, "source.txt")
    want = max(1, int(shifts))
    if SEP_ENGINE == "roformer":
        return separate_roformer(wav, workdir, fingerprint)
    if fingerprint and os.path.exists(vocals) and os.path.exists(accomp):
        for _mk in (marker, os.path.join(demucs_out, "source4.txt")):
            if not os.path.exists(_mk):
                continue
            try:
                parts = open(_mk, encoding="utf-8").read().strip().split(":")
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


def separate_stems_multi(wav, workdir, shifts=1, fingerprint=""):
    """Demucs で4ステム (vocals/drums/bass/other) に分離し、各パスと
    伴奏 (ドラム+ベース+その他) のパスを dict で返す。"""
    demucs_out = os.path.join(workdir, "demucs")
    track_dir = os.path.join(demucs_out, "htdemucs", "input")
    names = ("vocals", "drums", "bass", "other")
    paths = {n: os.path.join(track_dir, f"{n}.wav") for n in names}
    accomp = os.path.join(track_dir, "no_vocals.wav")
    marker = os.path.join(demucs_out, "source4.txt")
    want = max(1, int(shifts))

    def _cached():
        if not fingerprint:
            return False
        if not all(os.path.exists(p) for p in paths.values()):
            return False
        if not os.path.exists(accomp) or not os.path.exists(marker):
            return False
        try:
            parts = open(marker, encoding="utf-8").read().strip().split(":")
            return len(parts) == 3 \
                and parts[0] + ":" + parts[1] == fingerprint \
                and int(parts[2]) >= want
        except Exception:
            return False

    if _cached():
        status("分離済みの音声を使います")
    else:
        cmd = [sys.executable, "-m", "demucs", "-n", "htdemucs",
               "--shifts", str(want), "-o", demucs_out, wav]
        r = run(cmd)
        if r.returncode != 0:
            raise RuntimeError(
                "分離に失敗しました: " + (r.stderr or "")[-400:])
        for n, p in paths.items():
            if not os.path.exists(p):
                raise RuntimeError(f"分離結果 ({n}) が見つかりませんでした")
        # 伴奏 = ドラム+ベース+その他 (ミキサーや歌わせる側でも使う)
        ff = ffmpeg_exe()
        r = run([ff, "-y", "-v", "error",
                 "-i", paths["drums"], "-i", paths["bass"],
                 "-i", paths["other"],
                 "-filter_complex",
                 "amix=inputs=3:duration=first:normalize=0",
                 "-ac", "2", "-ar", "44100", accomp])
        if r.returncode != 0 or not os.path.exists(accomp):
            raise RuntimeError("伴奏の合成に失敗しました")
        if fingerprint:
            try:
                with open(marker, "w", encoding="utf-8") as f:
                    f.write(f"{fingerprint}:{want}")
            except Exception:
                pass
    result = dict(paths)
    result["accomp"] = accomp
    return result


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
    out, solo = unique_out_paths([
        os.path.join(outdir, f"{stem_name}_ずんだもん.{fmt}"),
        os.path.join(outdir, f"{stem_name}_ずんだもんボーカル.{fmt}")])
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
    out, solo = unique_out_paths([
        os.path.join(outdir, f"{stem_name}_{name}{suffix}.{fmt}"),
        os.path.join(outdir, f"{stem_name}_{name}ボーカル{suffix}.{fmt}")])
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


# ---------- 学習モデル (RVC) 方式 ----------
# 学習済みモデルは otohen\rvc_models\<名前>\ に置く:
#   <モデル>.pth / <モデル>.index / model.json
# model.json の例: {"display": "SHAKA_clean", "target_f0": 115.5}
#   target_f0: その声の F0 中央値 (Hz)。キー自動調整の目標になる。
#   embedder : 任意。学習時と違う embedder のモデルだけ指定する
#              (SHAKA_clean は既定の contentvec なので指定なし)。
# 推論は共通 venv の Python で rvc_infer.py を起動し、Applio に任せる。
# 承認済みレシピ (手作業変換で合格した条件):
#   RMVPE / index-rate 0.75 / protect 0.5、音程は F0 実測で自動合わせ
#   (±12 クランプ)、曲は ボーカル 1.05 / 伴奏 0.85 + リミッタで合成。
RVC_MODELS_DIR = os.path.join(BASE, "rvc_models")
RVC_INFER = os.path.join(BASE, "rvc_infer.py")


def _rvc_venv_python():
    # v1.6.0: RVC も共通 venv (BASE\venv) で動かす
    cand = os.path.join(BASE, "venv", "Scripts", "python.exe")
    return cand if os.path.exists(cand) else None


def list_rvc_models():
    """rvc_models 内の学習モデル一覧を返す。
    [{"name", "dir", "pth", "index", "target_f0", "embedder", "gender"}]
    gender は model.json の "gender" ("female"/"male")。無いモデルは ""。
    フォルダが無い・モデルが無い環境では空リスト (落とさない)。"""
    out = []
    if not os.path.isdir(RVC_MODELS_DIR):
        return out
    for name in sorted(os.listdir(RVC_MODELS_DIR)):
        d = os.path.join(RVC_MODELS_DIR, name)
        if not os.path.isdir(d):
            continue
        try:
            files = os.listdir(d)
        except Exception:
            continue
        pths = sorted(f for f in files if f.lower().endswith(".pth"))
        if not pths:
            continue
        idxs = sorted(f for f in files if f.lower().endswith(".index"))
        meta = {}
        mp = os.path.join(d, "model.json")
        if os.path.exists(mp):
            try:
                meta = json.load(open(mp, encoding="utf-8-sig"))
            except Exception:
                meta = {}
        tf0 = meta.get("target_f0")
        try:
            tf0 = float(tf0) if tf0 else None
        except Exception:
            tf0 = None
        out.append({"name": name, "dir": d,
                    "pth": os.path.join(d, pths[0]),
                    "index": os.path.join(d, idxs[0]) if idxs else "",
                    "target_f0": tf0,
                    "embedder": str(meta.get("embedder") or ""),
                    "gender": str(meta.get("gender") or "")})
    return out


def _rvc_shift(source_wav, target_f0, fallback_key):
    """RVC 用のキー自動調整: 変換元の F0 中央値とモデルの目標 F0 から
    半音シフトを決める (_shift_from_f0 が ±12 にクランプする)。
    目標が無い・測れない場合は fallback_key (手動キー) で続行する。"""
    if not target_f0:
        return fallback_key
    src_hz = measure_f0_median(source_wav)
    if not src_hz:
        status("キーの自動調整はできませんでした（そのまま変換します）")
        return fallback_key
    status(f"声の高さを測りました（元の歌声 約{src_hz:.0f}Hz"
           f"／目標の声 約{target_f0:.0f}Hz）")
    shift = _shift_from_f0(src_hz, target_f0)
    status(f"キー調整 {_shift_disp(shift)}（声に合わせました）")
    return shift


def _rvc_key_plan(source_wav, target_f0, fallback_key):
    """RVC 歌唱経路専用のキー自動調整 (キー変更対応)。

    必要シフト |S| <= 12 の間は従来通り (ボーカルだけを S シフトし、
    伴奏は無加工)。|S| > 12 の場合はボーカルを S 全量シフトし、
    伴奏を残差だけ移調してボーカルと伴奏のキーを一致させる
    (例: S=-17 なら声 -17 / 伴奏 -5)。RVC の pitch 指定は ±12 を
    超えても効くことを実測で確認済み (2026-11-26、hibari で
    pitch=-17 を指定すると変換後 F0 中央値が 209.8 → 133.5 Hz と
    目標 144.7 Hz 付近まで下がった)。

    戻り値: (infer_pitch, accomp_shift)
      accomp_shift: 伴奏の移調量 (半音、-6..+6)。0 でない場合、
      呼び出し側は伴奏をその分だけ移調してから合成すること。
    目標が無い・測れない場合は従来動作 (fallback_key, 0) を返す。
    TTS 読み上げはこの関数を使わず _rvc_shift のまま (対象外)。"""
    if not target_f0:
        return fallback_key, 0
    src_hz = measure_f0_median(source_wav)
    if not src_hz:
        status("キーの自動調整はできませんでした（そのまま変換します）")
        return fallback_key, 0
    status(f"声の高さを測りました（元の歌声 約{src_hz:.0f}Hz"
           f"／目標の声 約{target_f0:.0f}Hz）")
    total = int(round(12.0 * math.log2(target_f0 / src_hz)))
    if abs(total) <= 12:
        status(f"キー調整 {_shift_disp(total)}（声に合わせました）")
        return total, 0
    # 伴奏の移調量: 声のシフトからオクターブ単位を除いた残差 (-6..+6)
    octaves = int(round(total / 12.0))
    accomp_shift = total - 12 * octaves
    status(f"キー変更しました：声 {_shift_disp(total)}"
           f" / 伴奏 {_shift_disp(accomp_shift)}"
           "（声の音域に合わせて曲全体のキーを変えました）")
    return total, accomp_shift


def _transpose_accomp(accomp_wav, workdir, semis):
    """伴奏をテンポを変えずに移調する (ffmpeg rubberband)。
    移調後の長さが元の長さとほぼ同じことを確認する。
    失敗したら例外を投げる (呼び出し側で従来動作にフォールバック)。"""
    out = os.path.join(workdir, "accomp_keyshift.wav")
    factor = 2.0 ** (semis / 12.0)
    r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", accomp_wav,
             "-af", f"rubberband=pitch={factor:.6f}",
             "-ac", "2", "-ar", "44100", out])
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("伴奏の移調に失敗しました: " +
                           (r.stderr or "")[-300:])
    d0 = _wav_duration(accomp_wav)
    d1 = _wav_duration(out)
    if d0 > 0 and d1 > 0 and abs(d1 - d0) > 0.2:
        raise RuntimeError("伴奏の移調で長さが変わってしまいました")
    return out


def run_rvc_infer(source_wav, workdir, model, pitch, p_start=40, p_end=85):
    """共通 venv の Python で rvc_infer.py を起動し、Applio で推論する。
    変換後 WAV のパスを返す。"""
    py = _rvc_venv_python()
    if not py:
        raise RuntimeError("学習モデル変換の準備ができていません"
                           "（RVC の実行環境が見つかりません）")
    if not os.path.exists(RVC_INFER):
        raise RuntimeError("学習モデル変換の部品が見つかりません")
    if not os.path.exists(source_wav):
        raise RuntimeError("変換する歌声が見つかりません")
    out_wav = os.path.join(workdir, "rvc_converted.wav")
    if os.path.exists(out_wav):
        try:
            os.remove(out_wav)
        except Exception:
            pass
    cmd = [py, RVC_INFER,
           "--input", source_wav, "--output", out_wav,
           "--pth", model["pth"], "--index", model["index"],
           "--pitch", str(int(pitch)),
           "--index-rate", "0.75", "--protect", "0.5",
           "--f0-method", "rmvpe"]
    if model.get("embedder"):
        cmd += ["--embedder", model["embedder"]]
    status("学習モデルで声を変換しています…（少し時間がかかります）")
    progress(p_start)
    dur = _wav_duration(source_wav)
    est = max(45.0, dur * 0.5 + 35.0) if dur > 0 else 150.0
    started = time.time()
    log_path = os.path.join(workdir, "rvc_run_log.txt")
    with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
        proc = subprocess.Popen(
            cmd, stdout=lf, stderr=subprocess.STDOUT,
            env=child_env(),
            creationflags=subprocess.CREATE_NO_WINDOW)
        while proc.poll() is None:
            time.sleep(3)
            frac = min(0.95, (time.time() - started) / est)
            progress(p_start + (p_end - p_start) * frac)
    if proc.returncode != 0 or not os.path.exists(out_wav):
        tail = ""
        try:
            tail = open(log_path, encoding="utf-8",
                        errors="replace").read()[-400:]
        except Exception:
            pass
        raise RuntimeError("学習モデルでの変換に失敗しました: " + tail)
    progress(p_end)
    return out_wav


# ---------- RVC ボーカルの自動音量合わせ ----------
# 学習素材の音量が小さいモデル (hibari 等) では、変換後のボーカルが
# そのまま小さく出て伴奏に埋もれてしまう (hibari 実測 -28 LUFS)。
# ミックス前にボーカルのラウドネスを測り、目標 (-15 LUFS: 健全な
# モデルの実測水準) から大きく外れている時だけレベルを整える。
# 目標付近のモデル (SHAKA_clean 実測 -15.3 LUFS 等) は無加工で通し、
# 手作業で合格した音を変えない。測定・加工に失敗した場合は元の
# ファイルのまま続行し、変換処理自体は止めない。
# ゲインの適用は「測定値から計算した固定ゲイン + alimiter (ピーク
# 制限)」のみ。loudnorm は測定専用とし、音声本体には適用しない
# (ダイナミック処理で音が潰れる・ポンピングするため。手作業修正で
# loudnorm を使った際に「音が潰れてる」との指摘があった)。

RVC_VOCAL_TARGET_LUFS = -15.0
RVC_VOCAL_TOLERANCE_DB = 1.0
RVC_VOCAL_TRUE_PEAK_DB = -1.0


def _measure_loudness(path):
    """ffmpeg loudnorm で (integrated LUFS, true peak dB) を測る。
    測れなければ None を返す。"""
    ff = ffmpeg_exe()
    r = run([ff, "-v", "info", "-i", path,
             "-af", "loudnorm=print_format=json",
             "-f", "null", os.devnull])
    blocks = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr or "")
    if not blocks:
        return None
    try:
        d = json.loads(blocks[-1])
        return float(d["input_i"]), float(d["input_tp"])
    except Exception:
        return None


def level_rvc_vocal(converted_wav, workdir):
    """RVC 変換後ボーカルの音量を目標ラウドネスに自動で合わせる。
    目標の許容範囲内なら元のファイルをそのまま返す。
    適用するのは測定値から計算した固定ゲインのみで、ピークの
    天井は alimiter (limit = -1.0 dB 相当) で守る。固定ゲインなので
    音の dynamics は変わらない (ピークが天井を超える瞬間だけ
    リミッタが働く)。"""
    try:
        meas = _measure_loudness(converted_wav)
        if meas is None:
            return converted_wav
        in_i, in_tp = meas
        gain = RVC_VOCAL_TARGET_LUFS - in_i
        if abs(gain) < RVC_VOCAL_TOLERANCE_DB:
            return converted_wav
        # 異常な測定値で暴走しないようゲインに上限を設ける
        gain = max(-24.0, min(24.0, gain))
        out_wav = os.path.join(workdir, "rvc_vocal_leveled.wav")
        ff = ffmpeg_exe()
        limit = 10 ** (RVC_VOCAL_TRUE_PEAK_DB / 20.0)
        # level=false: alimiter の自動メイクアップゲインを切り、
        # 純粋なピーク制限だけにする (効くのは計算した固定ゲインのみ)
        filt = f"volume={gain:.2f}dB,alimiter=limit={limit:.4f}:level=false"
        r = run([ff, "-y", "-v", "error", "-i", converted_wav,
                 "-af", filt, "-ac", "2", "-ar", "44100", out_wav])
        if r.returncode != 0 or not os.path.exists(out_wav):
            return converted_wav
        after = _measure_loudness(out_wav)
        if after:
            status(f"声の音量を自動で整えました"
                   f"（{in_i:.1f} → {after[0]:.1f} LUFS）")
        return out_wav
    except Exception:
        return converted_wav


def gate_rvc_vocal(converted_wav, reference_wav, workdir):
    """変換後ボーカルの無歌唱区間に残る定常ノイズを抑える。

    RVC は元のボーカルが無音でも、変換後に小さな「ざー」という
    ノイズを出すことがある。Roformer デノイズでも声の一部として
    残る場合があるため、変換前のボーカルが鳴っている区間だけを
    通すゲートを掛ける。判定区間は前後 0.35 秒広げ、開閉も
    なめらかにして、息や語尾を切らないようにする。
    判定できない場合は元の変換後ボーカルをそのまま返す。"""
    if not reference_wav or not os.path.exists(reference_wav):
        return converted_wav
    try:
        import numpy as np
        import soundfile as sf

        ref, ref_sr = sf.read(reference_wav, dtype="float32",
                              always_2d=True)
        voc, sr = sf.read(converted_wav, dtype="float32",
                          always_2d=True)
        if not len(ref) or not len(voc) or ref_sr <= 0 or sr <= 0:
            return converted_wav
        if abs(len(ref) / ref_sr - len(voc) / sr) > 2.0:
            return converted_wav

        frame_sec = 0.005
        ref_frame = max(1, int(ref_sr * frame_sec))
        frames = len(ref) // ref_frame
        if frames < 20:
            return converted_wav
        ref_frames = ref[:frames * ref_frame].reshape(
            frames, ref_frame, ref.shape[1])
        rms = np.sqrt(np.mean(ref_frames.astype(np.float64) ** 2,
                              axis=(1, 2)))
        del ref, ref_frames
        active = (20.0 * np.log10(np.maximum(rms, 1e-9)) > -52.0)
        if not active.any() or active.mean() > 0.98:
            return converted_wav

        radius = int(0.35 / frame_sec)
        kernel = np.ones(radius * 2 + 1, dtype=np.float32)
        target = (np.convolve(active.astype(np.float32), kernel,
                              mode="same") > 0).astype(np.float64)
        gain_frames = np.empty(frames, dtype=np.float64)
        current = target[0]
        attack = 1.0 - math.exp(-frame_sec / 0.03)
        release = 1.0 - math.exp(-frame_sec / 0.18)
        for i, wanted in enumerate(target):
            alpha = attack if wanted > current else release
            current += alpha * (wanted - current)
            gain_frames[i] = current

        centers = (np.arange(frames, dtype=np.float64) + 0.5) * frame_sec
        sample_times = np.arange(len(voc), dtype=np.float64) / sr
        gain = np.interp(sample_times, centers, gain_frames,
                         left=gain_frames[0],
                         right=gain_frames[-1]).astype(np.float32)
        voc *= gain[:, None]
        out_wav = os.path.join(workdir, "rvc_vocal_gated.wav")
        sf.write(out_wav, voc, sr, subtype="PCM_16")
        if not os.path.exists(out_wav) or os.path.getsize(out_wav) < 10000:
            return converted_wav
        status("歌っていない区間の変換ノイズを抑えました")
        return out_wav
    except Exception:
        return converted_wav


def finish_rvc(converted_wav, accomp_wav, out_mix, out_solo, workdir,
               reference_wav=None):
    """RVC 方式の仕上げ: ミックス前にボーカルの音量を自動で整え
    (level_rvc_vocal)、承認済みレシピのまま、ボーカル 1.05 /
    伴奏 0.85 で合成しリミッタをかける。"""
    ff = ffmpeg_exe()
    converted_wav = level_rvc_vocal(converted_wav, workdir)
    converted_wav = gate_rvc_vocal(converted_wav, reference_wav, workdir)
    encode_audio(converted_wav, out_solo)
    if accomp_wav and os.path.exists(accomp_wav):
        status("伴奏と合成しています…")
        tmp = os.path.join(workdir, "rvc_mix.wav")
        r = run([ff, "-y", "-v", "error", "-i", converted_wav,
                 "-i", accomp_wav,
                 "-filter_complex",
                 "[0:a]volume=1.05[v];[1:a]volume=0.85[a];"
                 "[v][a]amix=inputs=2:duration=first:normalize=0,"
                 "alimiter=limit=0.95[out]",
                 "-map", "[out]", "-ac", "2", "-ar", "44100", tmp])
        if r.returncode != 0 or not os.path.exists(tmp):
            raise RuntimeError("合成に失敗しました: " +
                               (r.stderr or "")[-300:])
        encode_audio(tmp, out_mix)
    else:
        encode_audio(converted_wav, out_mix)
    return out_mix, out_solo


def do_zunda_rvc(wav, workdir, outdir, stem_name, fmt, shifts=1,
                 fingerprint="", vc_source="song", key_shift=0,
                 preview_sec=0, vc_trim=1, vc_clean=0, vc_keyauto=0,
                 rvc_model="", vc_preclean=0, accomp_key_mode="auto"):
    """歌わせる (学習モデル RVC 方式): Roformer 分離 → RVC 推論 → 合成。
    vc_source="song": 元の曲を分離してボーカルだけ変換し伴奏と合成。
    vc_source="own": 自分の歌声の録音をそのまま変換 (分離なし)。
    vc_keyauto: 1 ならモデルの目標 F0 に音程を自動で合わせる。
    accomp_key_mode: "auto" は必要に応じて伴奏も移調し、"keep" は
    伴奏を原キーのままにする (声だけモデルの高さへ合わせる)。
    preview_sec>0: 冒頭だけ変換する試聴用 (作業フォルダを分ける)。"""
    models = list_rvc_models()
    if not models:
        raise RuntimeError("学習モデルが見つかりません"
                           "（rvc_models フォルダにモデルが入っていません）")
    model = next((m for m in models if m["name"] == rvc_model),
                 models[0])
    disp = model["name"]
    name = safe_stem(disp)
    suffix = "_プレビュー" if preview_sec > 0 else ""
    out, solo = unique_out_paths([
        os.path.join(outdir, f"{stem_name}_{name}{suffix}.{fmt}"),
        os.path.join(outdir, f"{stem_name}_{name}ボーカル{suffix}.{fmt}")])
    if preview_sec > 0:
        pv = os.path.join(workdir, "rvc_preview")
        os.makedirs(pv, exist_ok=True)
        seg = os.path.join(pv, "input.wav")
        r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", wav,
                 "-t", str(preview_sec), "-ac", "2", "-ar", "44100", seg])
        if r.returncode != 0 or not os.path.exists(seg):
            raise RuntimeError("試聴用の冒頭を取り出せませんでした")
        wav = seg
        workdir = pv
        fingerprint = ""
    if vc_source == "own":
        status(f"自分の歌声を{disp}の声に変換します…")
        progress(10)
        if vc_trim:
            wav = trim_silence_edges(wav, workdir)
        if vc_clean:
            wav = clean_recording(wav, workdir)
        if vc_keyauto:
            try:
                shift, _acc = _rvc_key_plan(wav, model["target_f0"],
                                            key_shift)
            except Exception:
                shift = _rvc_shift(wav, model["target_f0"], key_shift)
        else:
            shift = key_shift
        reference_wav = wav
        converted = run_rvc_infer(wav, workdir, model, shift,
                                  p_start=15, p_end=85)
        accomp = None
    else:
        status("まず声と音楽を分けます…")
        progress(10)
        vocals, accomp = separate_stems(wav, workdir, shifts, fingerprint)
        if not os.path.exists(vocals) or not os.path.exists(accomp):
            raise RuntimeError("分離結果が見つかりませんでした")
        reference_wav = vocals
        if vc_preclean:
            vocals = preclean_vocals(vocals, workdir, fingerprint)
        progress(35)
        shift, acc_shift = key_shift, 0
        if vc_keyauto:
            try:
                shift, acc_shift = _rvc_key_plan(
                    vocals, model["target_f0"], key_shift)
            except Exception:
                shift, acc_shift = _rvc_shift(
                    vocals, model["target_f0"], key_shift), 0
            if accomp_key_mode == "keep":
                # 伴奏は原キー維持。声はモデルの高さへ合わせるため、
                # 残差分だけ声と伴奏のキーがずれる場合がある。
                acc_shift = 0
            if acc_shift:
                # 伴奏の移調を先に試し、失敗したら従来動作
                # (±12 クランプ＋伴奏無加工) にフォールバックする
                try:
                    accomp = _transpose_accomp(accomp, workdir,
                                                acc_shift)
                except Exception:
                    status("伴奏の移調ができなかったので、"
                           "通常のキー調整で変換します")
                    shift = max(-12, min(12, shift))
                    acc_shift = 0
        converted = run_rvc_infer(vocals, workdir, model, shift,
                                  p_start=40, p_end=85)
    progress(88)
    finish_rvc(converted, accomp, out, solo, workdir,
               reference_wav=reference_wav)
    progress(100)
    done(out)
    if preview_sec <= 0:
        done(solo)


# ---------------- テキスト読み上げ (学習モデル RVC) ----------------

def _split_tts_text(text, limit=100):
    """読み上げ用に文章を文節へ分ける。句読点と改行で切り、
    長い文は「、」の位置で割る (VOICEVOX が安定する長さにする)。"""
    sents = []
    buf = ""
    for ch in text:
        if ch == "\n":
            if buf.strip():
                sents.append(buf)
            buf = ""
            continue
        buf += ch
        if ch in "。！？!?":
            sents.append(buf)
            buf = ""
    if buf.strip():
        sents.append(buf)
    out = []
    for s in sents:
        s = s.strip()
        while len(s) > limit:
            cut = s.rfind("、", 0, limit)
            if cut < 10:
                out.append(s[:limit])
                s = s[limit:]
            else:
                out.append(s[:cut + 1])
                s = s[cut + 1:]
            s = s.lstrip()
        if s:
            out.append(s)
    return [s for s in out if s.strip()]


def _vv_synth_to_file(text, out_wav, speaker=13):
    """VOICEVOX の読み上げ合成 (audio_query → synthesis) で WAV を作る。
    ベース音声は呼び出し側がモデルの性別に合わせて選ぶ
    (女性モデル→四国めたん speaker=2 / 男性モデル・性別なし→
    青山龍星 speaker=13)。2026-11-22 の滑舌切り分け比較で Suzu が
    「男性ベースが一番いい」と判定したのが青山龍星の根拠
    (音程は F0 実測で目標へ自動合わせするので、低い男性声を
    ベースにした方が変換の負担が小さい)。"""
    import urllib.parse
    import zunda
    q = zunda._http("POST", "/audio_query?text="
                    + urllib.parse.quote(text) + f"&speaker={speaker}")
    if not isinstance(q, dict):
        raise RuntimeError("VOICEVOX の読み上げ準備に失敗しました")
    data = zunda._http("POST", f"/synthesis?speaker={speaker}", data=q)
    if not isinstance(data, (bytes, bytearray)) or len(data) < 100:
        raise RuntimeError("VOICEVOX の読み上げ合成に失敗しました")
    with open(out_wav, "wb") as f:
        f.write(bytes(data))


def _join_tts_wavs(seg_wavs, out_wav, workdir):
    """文節ごとの WAV を 0.35 秒の間を空けてつなぎ、44.1kHz
    ステレオにそろえる (RVC 推論の入力形式を歌声変換と揃える)。"""
    import wave
    frames = []
    params = None
    for p in seg_wavs:
        with wave.open(p, "rb") as w:
            prm = (w.getnchannels(), w.getsampwidth(), w.getframerate())
            if params is None:
                params = prm
            elif prm != params:
                raise RuntimeError("読み上げ音声の形式がそろいませんでした")
            frames.append(w.readframes(w.getnframes()))
    nch, sw, rate = params
    silence = b"\x00" * (int(rate * 0.35) * nch * sw)
    raw = os.path.join(workdir, "tts_joined_raw.wav")
    with wave.open(raw, "wb") as w:
        w.setnchannels(nch)
        w.setsampwidth(sw)
        w.setframerate(rate)
        for i, fr in enumerate(frames):
            if i:
                w.writeframes(silence)
            w.writeframes(fr)
    r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", raw,
             "-ac", "2", "-ar", "44100", out_wav])
    if r.returncode != 0 or not os.path.exists(out_wav):
        raise RuntimeError("読み上げ音声の連結に失敗しました: "
                           + (r.stderr or "")[-300:])


def do_tts_rvc(args):
    """テキスト読み上げ (学習モデル RVC 方式):
    文章 → VOICEVOX 合成 → 音程をモデルの目標 F0 に自動で合わせ →
    RVC 変換 → output に保存する。"""
    models = list_rvc_models()
    if not models:
        raise RuntimeError("学習モデルが見つかりません"
                           "（rvc_models フォルダにモデルが入っていません）")
    model = next((m for m in models if m["name"] == args.rvc_model),
                 models[0])
    if not args.tts_text_file or not os.path.exists(args.tts_text_file):
        raise RuntimeError("読み上げる文章が見つかりません")
    text = open(args.tts_text_file, encoding="utf-8").read().strip()
    if not text:
        raise RuntimeError("読み上げる文章が空です")
    workdir = os.path.join(BASE, "work", "tts_rvc")
    os.makedirs(workdir, exist_ok=True)
    import zunda
    status("読み上げの声を作っています…")
    progress(5)
    zunda.ensure_engine()
    chunks = _split_tts_text(text)
    if not chunks:
        raise RuntimeError("読み上げる文章が空です")
    # 読み上げの土台の声はモデルの性別 (model.json の gender) に
    # 合わせる: 女性モデル→四国めたん (2)、男性モデル→青山龍星 (13)。
    # gender が無いモデル (SHAKA_clean など) は v1.3.0 までの挙動
    # (青山龍星) をそのまま維持する。
    speaker = 2 if model.get("gender") == "female" else 13
    seg_wavs = []
    for i, ch in enumerate(chunks):
        seg = os.path.join(workdir, f"tts_seg{i}.wav")
        _vv_synth_to_file(ch, seg, speaker=speaker)
        seg_wavs.append(seg)
        progress(5 + int(25 * (i + 1) / len(chunks)))
    voice = os.path.join(workdir, "tts_voice.wav")
    _join_tts_wavs(seg_wavs, voice, workdir)
    progress(32)
    shift = _rvc_shift(voice, model["target_f0"], 0)
    converted = run_rvc_infer(voice, workdir, model, shift,
                              p_start=40, p_end=90)
    progress(95)
    head = safe_stem(re.sub(r"\s+", " ", text)[:12].strip())
    base_name = f"{safe_stem(model['name'])}_読み上げ_{head}"
    out = os.path.join(args.outdir, f"{base_name}.{args.format}")
    n = 2
    while os.path.exists(out):
        out = os.path.join(args.outdir,
                           f"{base_name}_{n}.{args.format}")
        n += 1
    encode_audio(converted, out)
    progress(100)
    done(out)


# ---------------- モデルの学習 (RVC) ----------------
# アプリから Applio をヘッドレスで回す学習パイプライン。手順と条件は
# 2026-11-21 の手動学習 (SHAKA_clean) で検証済みのものと同じ:
#   素材クリーニング (無音圧縮 + レベル整え) → core.py preprocess →
#   extract (rmvpe / contentvec) → train (40k / HiFi-GAN / batch 6)
#   → 最終 .pth と .index を rvc_models\<名前> に配置する。
# 埋め込みは contentvec 固定 (jp 実験の japanese-hubert は使わない)。
RVC_APPLIO_DIR = os.path.join(os.path.dirname(BASE), "rvc", "Applio")
RVC_DATASET_DIR = os.path.join(os.path.dirname(BASE), "rvc", "dataset_app")
# モデル名は日本語・記号・空白も使える (GUI _train_cmd と同じ検証)。
# ただし Applio の logs / dataset / work など内部処理のパスには
# 英数字の内部IDを使う (日本語パスで Applio 側が壊れるのを避ける)。
# 保存先 rvc_models\<表示名> と model.json の display は表示名のまま。
# app.py の train_internal_id と必ず同じ規則にすること。
TRAIN_NAME_ASCII_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")


def valid_train_name(name):
    """GUI (_train_cmd) と同じモデル名検証。"""
    if not name or len(name) > 40:
        return False
    if re.search(r'[/:*?"<>|]', name) or "\\" in name:
        return False
    if name[-1] in ". ":
        return False
    head = name.split(".")[0].upper()
    if head in ("CON", "PRN", "AUX", "NUL"):
        return False
    if re.match(r"^(COM|LPT)[1-9]$", head):
        return False
    return True


def train_internal_id(name):
    """内部処理用ID。英数字名はそのまま (既存モデル互換)、
    それ以外は表示名のハッシュから安定した英数字IDを作る。"""
    if TRAIN_NAME_ASCII_RE.match(name):
        return name
    return "m_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


def _clean_dataset_audio(src_wav, dst_wav):
    """学習素材のクリーニング: 無音区間を圧縮し、レベルをそろえる。
    SHAKA_clean で効果が確認できた方法の踏襲 (VAD しきい値は
    ピーク-42dB を -60〜-38 にクランプ、0.4秒以下の間はつなぐ、
    前後 0.12 秒のパディング、0.6 秒未満の断片は捨てる)。
    声の部分が 10 秒未満しか取れなければ None を返す。"""
    import numpy as np
    import soundfile as sf
    y, sr = sf.read(src_wav, dtype="float32", always_2d=False)
    if y.ndim > 1:
        y = y.mean(axis=1)
    if len(y) < sr:
        return None
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    if peak <= 1e-6:
        return None
    frame = max(1, int(sr * 0.02))  # 20ms フレーム
    n = len(y) // frame
    if n < 10:
        return None
    frames = y[:n * frame].reshape(n, frame)
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    db = 20.0 * np.log10(rms + 1e-9)
    peak_db = 20.0 * math.log10(peak + 1e-9)
    thr = max(-60.0, min(-38.0, peak_db - 42.0))
    voiced = db > thr
    segs = []
    start = None
    for i, v in enumerate(voiced):
        if v and start is None:
            start = i
        elif not v and start is not None:
            segs.append([start, i])
            start = None
    if start is not None:
        segs.append([start, n])
    if not segs:
        return None
    gap_frames = int(0.4 * sr / frame)
    pad_frames = int(0.12 * sr / frame)
    min_frames = int(0.6 * sr / frame)
    merged = [segs[0]]
    for s in segs[1:]:
        if s[0] - merged[-1][1] <= gap_frames:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    kept = []
    for s, e in merged:
        if e - s < min_frames:
            continue
        kept.append((max(0, (s - pad_frames) * frame),
                     min(len(y), (e + pad_frames) * frame)))
    if not kept:
        return None
    total = sum(e - s for s, e in kept) / sr
    if total < 10.0:
        return None
    out = np.concatenate([y[s:e] for s, e in kept])
    pk = float(np.max(np.abs(out))) if len(out) else 0.0
    if pk > 1e-6:
        out = out * (10 ** (-1.0 / 20.0) / pk)  # ピークを -1dB にそろえる
    sf.write(dst_wav, out.astype(np.float32), sr, subtype="PCM_16")
    return total


# Applio の core.py は段階が失敗しても終了コード 0 で終わり、失敗を
# 標準出力の文字列で返すだけのことがある。終了コードだけでは検知できない
# ため、各段階の出力にこれらの文字列があれば失敗として扱う。
_APPLIO_FAIL_MARKERS = (
    "Preprocessing failed for model",
    "Feature extraction failed for model",
    "Training failed for model",
    "Index generation failed for model",
    "ERROR: Feature extraction failed",
)


def _run_applio_stage(py, argv, log_path, status_text,
                      p_start, p_end, epoch_total=None):
    """Applio の core.py サブコマンドを1つ実行する (cwd=Applio)。
    epoch_total があれば学習ログの epoch=N を拾って進捗を出す。
    失敗したらログ末尾つきで RuntimeError。
    ログは追記式: 段階ごとの失敗が後の段階に上書きされて消えないように。
    Applio は失敗しても終了コード 0 のことがあるため、出力文字列でも判定する。"""
    status(status_text)
    progress(p_start)
    with open(log_path, "a", encoding="utf-8", errors="replace") as lf:
        lf.write("\n===== STAGE: " + " ".join(str(a) for a in argv[1:3])
                 + " =====\n")
        lf.flush()
        base = os.path.getsize(log_path)
        proc = subprocess.Popen(
            [py] + argv, cwd=RVC_APPLIO_DIR, stdout=lf,
            stderr=subprocess.STDOUT, env=child_env(),
            creationflags=subprocess.CREATE_NO_WINDOW)
        seen = base
        while proc.poll() is None:
            time.sleep(3)
            if epoch_total:
                try:
                    with open(log_path, encoding="utf-8",
                              errors="replace") as f:
                        f.seek(seen)
                        chunk = f.read()
                        seen = f.tell()
                    hits = re.findall(r"epoch=(\d+)", chunk)
                    if hits:
                        ep = int(hits[-1])
                        frac = min(1.0, ep / float(epoch_total))
                        progress(p_start + (p_end - p_start) * frac)
                except Exception:
                    pass
    chunk_text = ""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            f.seek(base)
            chunk_text = f.read()
    except Exception:
        pass
    if proc.returncode != 0:
        raise RuntimeError("学習に失敗しました: " + chunk_text[-400:])
    if any(m in chunk_text for m in _APPLIO_FAIL_MARKERS):
        raise RuntimeError("学習に失敗しました: " + chunk_text[-400:])
    progress(p_end)


def do_train_rvc(args):
    """モデルの学習: 素材 → クリーニング → Applio 前処理/抽出/学習 →
    rvc_models へ配置 (model.json に target_f0 と gender を記録)。
    学習条件は SHAKA_clean で検証済みのレシピ固定
    (40k / HiFi-GAN / batch 6 / rmvpe / contentvec)。"""
    name = (args.train_name or "").strip()
    if not valid_train_name(name):
        raise RuntimeError(
            "モデルの名前は40文字までにしてください。"
            "ファイル名に使えない文字 ( \\ / : * ? \" < > | ) "
            "は使えません")
    # 内部処理 (Applio logs / dataset / work) は英数字ID、
    # 保存先フォルダと表示は name (日本語可) のまま。
    iid = train_internal_id(name)
    gender = args.train_gender \
        if args.train_gender in ("female", "male") else "female"
    try:
        epochs = int(args.train_epochs)
    except Exception:
        epochs = 150
    epochs = max(10, min(300, epochs))
    py = _rvc_venv_python()
    core = os.path.join(RVC_APPLIO_DIR, "core.py")
    if not py or not os.path.exists(core):
        raise RuntimeError(
            "学習の実行環境が見つかりません（この PC では学習できません）")
    if not args.input or not os.path.exists(args.input):
        raise RuntimeError("学習素材のファイルが見つかりません")
    logs_dir = os.path.join(RVC_APPLIO_DIR, "logs", iid)
    out_model_dir = os.path.join(RVC_MODELS_DIR, name)
    dataset_dir = os.path.join(RVC_DATASET_DIR, iid)
    exists = os.path.isdir(logs_dir) or os.path.isdir(out_model_dir)
    if exists and not args.train_overwrite:
        raise RuntimeError(
            f"「{name}」という名前のモデルがもうあります。"
            "別の名前を付けてください")
    workdir = os.path.join(BASE, "work", "train_" + iid)
    os.makedirs(workdir, exist_ok=True)
    if exists:
        status("同じ名前の古いモデルを消してから学習します…")
        for d in (logs_dir, out_model_dir):
            if os.path.isdir(d):
                shutil.rmtree(d, ignore_errors=True)
    # 1) 素材のクリーニング
    status("素材を整えています…")
    progress(2)
    raw_wav = os.path.join(workdir, "train_src.wav")
    _check_input_file(args.input)
    r = run([ffmpeg_exe(), "-y", "-v", "error", "-i", args.input,
             "-vn", "-ac", "1", "-ar", "40000", raw_wav])
    if r.returncode != 0 or not os.path.exists(raw_wav):
        raise RuntimeError(BAD_INPUT_MSG)
    if os.path.isdir(dataset_dir):
        shutil.rmtree(dataset_dir, ignore_errors=True)
    os.makedirs(dataset_dir, exist_ok=True)
    cleaned = os.path.join(dataset_dir, f"{iid}_src.wav")
    kept_sec = _clean_dataset_audio(raw_wav, cleaned)
    if kept_sec is None:
        raise RuntimeError(
            "素材から声の部分をうまく取り出せませんでした"
            "（無音が多い・短すぎる可能性があります）")
    src_sec = _wav_duration(raw_wav)
    status(f"素材を整えました（{src_sec / 60:.0f}分 → "
           f"声の部分 {kept_sec / 60:.1f}分）")
    progress(5)
    log_path = os.path.join(workdir, "train_log.txt")
    # ログは実行ごとに作り直す (段階内は _run_applio_stage が追記していく)
    try:
        open(log_path, "w", encoding="utf-8").close()
    except Exception:
        pass
    # 2) 前処理 (Applio が素材を学習用に切り分ける)
    _run_applio_stage(
        py, ["core.py", "preprocess", "--model-name", iid,
             "--dataset-path", dataset_dir, "--sample-rate", "40000",
             "--cpu-cores", "4"],
        log_path, "素材を学習用に切り分けています…", 5, 10)
    sliced_dir = os.path.join(logs_dir, "sliced_audios")
    n_sliced = 0
    if os.path.isdir(sliced_dir):
        n_sliced = len([f for f in os.listdir(sliced_dir)
                        if f.lower().endswith(".wav")])
    if n_sliced == 0:
        raise RuntimeError(
            "学習に失敗しました: 素材の切り分け結果がありませんでした")
    # 3) 特徴抽出 (F0 と埋め込み)
    _run_applio_stage(
        py, ["core.py", "extract", "--model-name", iid,
             "--f0-method", "rmvpe", "--gpu", "0",
             "--sample-rate", "40000",
             "--embedder-model", "contentvec"],
        log_path, "声の特徴を抽出しています…", 10, 20)
    if not (os.path.exists(os.path.join(logs_dir, "config.json"))
            and os.path.exists(os.path.join(logs_dir, "filelist.txt"))):
        tail = ""
        try:
            tail = open(log_path, encoding="utf-8",
                        errors="replace").read()[-400:]
        except Exception:
            pass
        raise RuntimeError(
            "学習に失敗しました: 特徴抽出が完了しませんでした"
            "（config.json / filelist.txt が作られませんでした）: " + tail)
    # 4) 学習本体
    _run_applio_stage(
        py, ["core.py", "train", "--model-name", iid,
             "--save-every-epoch", "10", "--total-epoch", str(epochs),
             "--sample-rate", "40000", "--batch-size", "6",
             "--gpu", "0", "--save-every-weights"],
        log_path, "学習中…（時間がかかります）", 20, 95,
        epoch_total=epochs)
    # 5) できたモデルを rvc_models に配置する
    status("できたモデルを置いています…")
    progress(96)
    files = os.listdir(logs_dir) if os.path.isdir(logs_dir) else []
    pths = []
    for f in files:
        m = re.match(re.escape(iid) + r"_(\d+)e_(\d+)s\.pth$", f)
        if m:
            pths.append((int(m.group(1)), os.path.join(logs_dir, f)))
    idxs = sorted(f for f in files if f.lower().endswith(".index"))
    if not pths or not idxs:
        tail = ""
        try:
            tail = open(log_path, encoding="utf-8",
                        errors="replace").read()[-400:]
        except Exception:
            pass
        raise RuntimeError(
            "学習結果のファイルが見つかりませんでした: " + tail)
    pths.sort()
    src_pth = pths[-1][1]
    src_idx = os.path.join(logs_dir, idxs[0])
    f0 = measure_f0_median(cleaned)
    os.makedirs(out_model_dir, exist_ok=True)
    dst_pth = os.path.join(out_model_dir, os.path.basename(src_pth))
    dst_idx = os.path.join(out_model_dir, os.path.basename(src_idx))
    shutil.copyfile(src_pth, dst_pth)
    shutil.copyfile(src_idx, dst_idx)
    meta = {"display": name, "gender": gender}
    if f0:
        meta["target_f0"] = round(float(f0), 1)
    with open(os.path.join(out_model_dir, "model.json"), "w",
              encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    # 学習チェックポイント (G_*/D_*) は1つ数百MBあるので片付ける
    try:
        for f in os.listdir(logs_dir):
            if re.match(r"^[GD]_\d+\.pth$", f):
                os.remove(os.path.join(logs_dir, f))
    except Exception:
        pass
    progress(100)
    status(f"モデル「{name}」ができました")
    done(dst_pth)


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
        out = unique_out_paths([os.path.join(
            outdir, f"{stem_name}_{name}_聴き比べ.{fmt}")])[0]
        solo_tmp = os.path.join(cmpdir, f"compare_solo_{i}.wav")
        voiceconv.finish(converted, accomp, out, solo_tmp, cmpdir,
                         source_wav=src_vocal)
        done(out)
    progress(100)


def do_separate(wav, workdir, outdir, stem_name, fmt, shifts=1,
                fingerprint="", stems=2, sep_echo=0, sep_backing=0):
    status("声と音楽を分けています…（数分かかることがあります）")
    progress(20)
    results = []
    if int(stems) == 4 and SEP_ENGINE != "roformer":
        multi = separate_stems_multi(wav, workdir, shifts, fingerprint)
        pairs = ((multi["vocals"], "ボーカル"),
                 (multi["drums"], "ドラム"),
                 (multi["bass"], "ベース"),
                 (multi["other"], "その他"))
    else:
        vocals, accomp = separate_stems(wav, workdir, shifts, fingerprint)
        pairs = ((vocals, "ボーカル"), (accomp, "伴奏"))
        if int(sep_echo) or int(sep_backing):
            progress(70)
            cleaned = clean_separated_vocal(
                vocals, workdir, fingerprint,
                echo=int(sep_echo), backing=int(sep_backing))
            if cleaned != vocals:
                _tag = ("エコー・合いの手なし"
                        if int(sep_echo) and int(sep_backing)
                        else "エコーなし" if int(sep_echo)
                        else "合いの手なし")
                pairs = ((vocals, "ボーカル"),
                         (cleaned, f"ボーカル_{_tag}"),
                         (accomp, "伴奏"))
    progress(85)
    pairs = [(src, label) for src, label in pairs
             if os.path.exists(src)]
    dsts = unique_out_paths([
        os.path.join(outdir, f"{stem_name}_{label}.{fmt}")
        for _src, label in pairs])
    for (src, _label), dst in zip(pairs, dsts):
        encode_audio(src, dst)
        results.append(dst)
    if not results:
        raise RuntimeError("分離結果が見つかりませんでした")
    progress(100)
    for p in results:
        done(p)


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
                             "sep_preview", "probe", "vc_compare",
                             "tts_rvc", "train_rvc", "clean_material"])
    ap.add_argument("--tone", default="grand_piano")
    ap.add_argument("--tempo", type=int, default=100)
    ap.add_argument("--key", type=int, default=0)
    ap.add_argument("--format", default="mp3")
    ap.add_argument("--outdir")
    ap.add_argument("--sensitivity", default="normal",
                    choices=["few", "normal", "many"])
    ap.add_argument("--shifts", type=int, default=1)
    ap.add_argument("--stems", type=int, default=2)
    ap.add_argument("--sep-engine", default="demucs",
                    choices=["demucs", "roformer"])
    ap.add_argument("--sep-roformer-model",
                    default="model_bs_roformer_ep_317_sdr_12.9755.ckpt")
    ap.add_argument("--vc-preclean", type=int, default=0)
    ap.add_argument("--accomp-key-mode", default="auto",
                    choices=["keep", "auto"])
    ap.add_argument("--sep-echo", type=int, default=0,
                    choices=[0, 1, 2])
    ap.add_argument("--sep-backing", type=int, default=0,
                    choices=[0, 1])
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
                    choices=["vc", "score", "rvc"])
    ap.add_argument("--rvc-model", default="")
    ap.add_argument("--tts-text-file", default="")
    ap.add_argument("--train-name", default="")
    ap.add_argument("--train-gender", default="female",
                    choices=["female", "male"])
    ap.add_argument("--train-epochs", type=int, default=150)
    ap.add_argument("--train-overwrite", type=int, default=0)
    ap.add_argument("--vvol", type=int, default=100)
    ap.add_argument("--avol", type=int, default=100)
    ap.add_argument("--base")
    args = ap.parse_args()
    global SEP_ENGINE, SEP_ROFORMER_MODEL
    # 分離は高精度・高品質 (BS-Roformer ep_317) に固定する。
    # 旧UIや旧プリセット由来の引数が来ても標準分離へ戻さない。
    args.shifts = 4
    args.stems = 2
    args.key = 0
    SEP_ENGINE = "roformer"
    SEP_ROFORMER_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"

    try:
        # v1.3.0 で廃止したモード (ピアノ化・ギター化・楽譜化と、その
        # リアルタイム編集用の preview / render / shift) は、古い呼び
        # 出しがあっても穏当にエラーで終わるようにする
        if args.mode in ("piano", "guitar", "score",
                         "preview", "render", "shift"):
            raise RuntimeError("その機能は今のバージョンではなくなりました")
        if args.mode == "probe":
            do_probe(args)
            return
        if args.mode == "mix":
            do_mix(args)
            status("完了しました")
            return
        if args.mode == "sep_preview":
            do_sep_preview(args)
            status("完了しました")
            return
        if args.mode == "tts_rvc":
            if not args.outdir:
                raise RuntimeError("出力先が必要です")
            os.makedirs(args.outdir, exist_ok=True)
            do_tts_rvc(args)
            status("完了しました")
            return
        if args.mode == "train_rvc":
            if not args.outdir:
                raise RuntimeError("出力先が必要です")
            os.makedirs(args.outdir, exist_ok=True)
            do_train_rvc(args)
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
        if args.mode == "clean_material":
            do_clean_material(wav, workdir, args.outdir, stem_name)
        elif args.mode == "separate":
            do_separate(wav, workdir, args.outdir, stem_name, args.format,
                        args.shifts, fingerprint, stems=args.stems,
                        sep_echo=args.sep_echo,
                        sep_backing=args.sep_backing)
        elif args.mode == "zunda":
            if args.zunda_engine == "score":
                do_zunda(wav, workdir, args.outdir, stem_name, args.format,
                         args.shifts, style_key=args.tone,
                         fingerprint=fingerprint,
                         lyrics_file=args.lyrics_file or "",
                         whisper=args.whisper)
            elif args.zunda_engine == "rvc":
                do_zunda_rvc(wav, workdir, args.outdir, stem_name,
                             args.format, args.shifts,
                             fingerprint=fingerprint,
                             vc_source=args.vc_source,
                             key_shift=args.key,
                             preview_sec=args.preview_sec,
                             vc_trim=args.vc_trim,
                             vc_clean=args.vc_clean,
                             vc_keyauto=args.vc_keyauto,
                             rvc_model=args.rvc_model or "",
                             vc_preclean=args.vc_preclean,
                             accomp_key_mode=args.accomp_key_mode)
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
        else:
            raise RuntimeError("その機能は今のバージョンではなくなりました")
        status("完了しました")
    except Exception as e:
        print(f"ERROR {e}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
