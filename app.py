# -*- coding: utf-8 -*-
"""VOXFORGE - GUI アプリ

大きな文字・高コントラスト・少ないステップを優先した画面。
変換処理は engine.py を venv の Python でサブプロセス実行する。
"""
import array
import datetime
import glob
import hashlib
import json
import math
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import winsound

try:
    import diag as _diag_mod
except Exception:
    _diag_mod = None
try:
    import modelpack as _modelpack_mod
except Exception:
    _modelpack_mod = None

import customtkinter as ctk
from tkinter import filedialog, messagebox
import tkinter as tk

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    _DND = True
except Exception:
    _DND = False

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))

VENV_PY = os.path.join(BASE, "venv", "Scripts", "python.exe")
ENGINE = os.path.join(BASE, "engine.py")
RT_ENGINE = os.path.join(BASE, "rt_engine.py")
REC_ENGINE = os.path.join(BASE, "rec_engine.py")
OUTDIR = os.path.join(BASE, "output")
SETTINGS_PATH = os.path.join(BASE, "otohen_settings.json")

# --- バージョンと更新チェック (GitHub Releases) ---
APP_VERSION = "2.9.0"
UPDATE_CHECK_URL = ("https://api.github.com/repos/aron4ron/"
                    "VOXFORGE/releases/latest")


def _version_tuple(s):
    """'v1.2.3' -> (1, 2, 3)。数値にできない部分は 0 として扱う。"""
    out = []
    for part in str(s).strip().lstrip("vV").split("."):
        try:
            out.append(int(part))
        except ValueError:
            out.append(0)
    return tuple(out)


def _fetch_latest_version():
    """GitHub の最新リリースの tag_name を返す。失敗時は None。

    オフライン・404 (リポジトリ/リリース未作成)・想定外の応答でも
    例外を外に出さない (更新チェックが起動を妨げないための約束)。
    """
    try:
        req = urllib.request.Request(
            UPDATE_CHECK_URL,
            headers={"User-Agent": f"VOXFORGE/{APP_VERSION}",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").strip()
        return tag or None
    except Exception:
        return None


def _fetch_latest_release():
    """最新リリースの情報を dict で返す。失敗時は None。

    keys: version ('1.2.3' 形式)、asset_url / asset_size /
    asset_digest ('sha256:...' 形式、無い場合は '')、html_url。
    インストーラーのアセット (VOXFORGE_install.exe) が無い
    リリースでは asset_url は '' になる。
    例外を外に出さない (更新チェックが起動を妨げないための約束)。
    """
    try:
        req = urllib.request.Request(
            UPDATE_CHECK_URL,
            headers={"User-Agent": f"VOXFORGE/{APP_VERSION}",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").strip()
        if not tag:
            return None
        info = {"version": tag.lstrip("vV"),
                "asset_url": "", "asset_size": 0, "asset_digest": "",
                "html_url": str(data.get("html_url") or "")}
        for a in data.get("assets") or []:
            if str(a.get("name") or "") == "VOXFORGE_install.exe":
                info["asset_url"] = str(
                    a.get("browser_download_url") or "")
                try:
                    info["asset_size"] = int(a.get("size") or 0)
                except Exception:
                    info["asset_size"] = 0
                info["asset_digest"] = str(a.get("digest") or "")
                break
        return info
    except Exception:
        return None


def _update_available():
    """APP_VERSION より新しいリリースがあればそのバージョン文字列
    ('1.2.3' 形式)、なければ None を返す。"""
    info = _fetch_latest_release()
    if not info:
        return None
    try:
        if _version_tuple(info["version"]) > _version_tuple(APP_VERSION):
            return info["version"]
    except Exception:
        pass
    return None


def _ellipsis_mid(s, limit):
    """表示専用: 長い名前を中央で省略する (実パスには使わない)。"""
    if len(s) <= limit:
        return s
    head = (limit - 1) // 2
    tail = (limit - 1) - head
    return s[:head] + "…" + (s[len(s) - tail:] if tail else "")


def _wrap_error(msg, width=64):
    """エラーダイアログ用: 長い1行 (パスや英語ログ) を折り返す。
    tkinter の messagebox は空白のない長い文字列を折り返せず、
    文が途中で切れて読めなかった (v1.6.3 での友達の報告) ため、
    表示前に強制的に改行を入れる。"""
    import textwrap
    out = []
    for line in str(msg).splitlines() or [""]:
        if len(line) <= width:
            out.append(line)
        else:
            out.extend(textwrap.wrap(
                line, width=width, break_long_words=True,
                break_on_hyphens=False) or [""])
    return "\n".join(out)

def _apply_dwm_round(win):
    """Windows 11: DWM にウィンドウ外枠の角丸 (DWMWCP_ROUND) を明示指定する。
    失敗しても起動に影響させない。"""
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        if not hwnd:
            hwnd = win.winfo_id()
        value = ctypes.c_int(2)  # DWMWCP_ROUND
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 33, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


# VOXFORGE theme (2026-11-27): gray base, white text, minimal blue accent.
# Status colors: green = installed/OK, red = not installed/error,
# orange = partial/failed.
BG = "#2E2E2E"
PANEL = "#3A3A3A"
PANEL2 = "#333333"
BORDER = "#565656"
TEXT = "#F5F5F5"
SUB = "#C9C9C9"
ACCENT = "#4A7FB5"
BLUE = "#4A7FB5"
GREEN = "#5FD68A"
GREEN_TEXT = "#06270F"
BTN_BG = "#454545"
BTN_BORDER = "#5F5F5F"
ENTRY_BG = "#242424"
HOVER_BLUE = "#6395C9"
STATUS_RED = "#FF6B6B"
STATUS_ORANGE = "#FFB86B"

# 2026-12-01: MODメニュー版へ完全移行 (Suzu 決定)。テーマは MOD 固定で、
# 通常テーマには戻さない。SEL_BG は選択中カードの塗り。
THEME = "mod"
SEL_BG = "#2F4A66"
if THEME == "mod":
    BG = "#0A0D12"
    PANEL = "#131922"
    PANEL2 = "#10151D"
    BORDER = "#24404F"
    TEXT = "#EAF6FF"
    SUB = "#9DB4C6"
    ACCENT = "#00BFE6"
    BLUE = "#00BFE6"
    GREEN = "#43E97B"
    BTN_BG = "#1B2530"
    BTN_BORDER = "#2E4A5A"
    ENTRY_BG = "#07090C"
    HOVER_BLUE = "#4FE0FF"
    STATUS_RED = "#FF5252"
    SEL_BG = "#0D3A47"

# カット編集の波形マーカー (2026-12-13 Suzu 依頼):
# 追加済み区間は紫の枠、再生位置は赤ラインで示す。
CUT_SEG_PURPLE = "#B388FF"   # 追加済み区間の枠
CUT_SEG_FILL = "#7C3AED"     # 枠内の薄い紫 (stipple で薄く)
CUT_SEG_LABEL = "#E9D5FF"    # 区間番号
CUT_PLAY_RED = "#FF3B30"     # 再生位置の赤ライン

# v2.6.0: 見た目カスタマイズ (設定で変更可)。ACCENT_TEXT は水色など
# 明るいボタン色に対する黒系の文字色。既定値は MOD テーマの色。
ACCENT_TEXT = "#04222B"
UI_BG_DEFAULT = BG
UI_ACCENT_DEFAULT = ACCENT
UI_BG_PRESETS = [
    ("黒紺", "#0A0D12"), ("グレー", "#17181A"), ("紺", "#0D1530"),
    ("紫", "#170F26"), ("緑", "#0C1A10"), ("茶", "#1D130C"),
]
UI_ACCENT_PRESETS = [
    ("水色", "#00BFE6"), ("青", "#4A7FB5"), ("緑", "#43E97B"),
    ("黄", "#FFD94A"), ("オレンジ", "#FFB86B"), ("ピンク", "#FF7BAC"),
    ("紫", "#B18CFF"),
]


def _lum_text(hexcolor):
    """背景色に対して読みやすい文字色 (明るければ黒系、暗ければ白)。"""
    try:
        h = hexcolor.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return "#04222B" if (0.299 * r + 0.587 * g + 0.114 * b) > 130 \
            else "#FFFFFF"
    except Exception:
        return "#04222B"


def _mix(hexcolor, target, ratio):
    """2色を ratio で混ぜた色を返す。"""
    try:
        h = hexcolor.lstrip("#")
        t = target.lstrip("#")
        out = ""
        for i in (0, 2, 4):
            c = int(h[i:i + 2], 16)
            tc = int(t[i:i + 2], 16)
            out += f"{round(c + (tc - c) * ratio):02X}"
        return "#" + out
    except Exception:
        return hexcolor

# 2026-11-22 (v1.3.0): ピアノ化・ギター化・楽譜化モードは Suzu の
# 指示で廃止した。
# 2026-11-22 (v1.4.0): Suzu の指示で「モデル学習」モードを追加。
# アプリから RVC モデルを学習できる (性別を選ぶと読み上げの
# 土台の声が合う方になる)。
MODES = [
    ("separate", "声と音楽を分ける", "歌声と伴奏に切り離す"),
    ("zunda", "声を変換", "好きな声に変換する"),
    ("train", "声のモデルを学習する", "録音から声のモデルを作る"),
    ("realtime", "リアルタイム変換", "マイクの声をその場で変換"),
    ("record", "録音", "入力した音声をそのまま保存"),
    ("cut", "カット編集（ベータ）", "使いたい部分だけ繋げる"),
    ("pitch", "メロディ抽出（テスト）", "主旋律を音符にして演奏"),
]
# ウィンドウの高さ。文字 1.0倍固定で
# 実測した必要高さ: 分離 723 / 歌わせる RVC 863 / 歌わせる Seed-VC 914
# (test_v13_gui.py の NEED 計測)。最大の Seed-VC に余裕を持たせた値。
WIN_H = 1000
AUDIO_EXTS = [("音楽・動画ファイル",
               "*.mp3 *.wav *.m4a *.flac *.ogg *.mp4 *.mov *.mkv *.webm"),
              ("すべてのファイル", "*.*")]
# 分離は高精度・高品質 (BS-Roformer ep_317) に固定する。
# 旧設定やプリセットに標準分離・別モデルが残っていても使わない。
SEP_SHIFTS_FIXED = "4"
SEP_ENGINE_FIXED = "roformer"
ROFORMER_MODEL_DEFAULT = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"
# フォルダをドロップしたときに取り込む拡張子 (非再帰)
AUDIO_FILE_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac",
                   ".mp4", ".mov", ".mkv", ".webm"}
# 内蔵ボイス (VOICEVOX キャラの声を Seed-VC 用に整えた参照音声) の置き場所
BUILTIN_REFS_DIR = os.path.join(BASE, "builtin_refs")
# 内蔵ボイスの表示順 (ファイル名の stem と一致させる)
BUILTIN_REF_ORDER = ["四国めたん", "春日部つむぎ", "雨晴はう", "波音リツ",
                     "冥鳴ひまり", "九州そら", "青山龍星"]


# --- カット編集 (2026-12-13 Suzu 依頼) の純粋ロジック ---
# GUI から切り離して単体テストできる形にしておく。
# 無音判定は engine.py の素材クリーニングで実証済みの値を使う:
# 20ms フレーム / しきい値 = clamp(ピークdB-42, -60, -38) /
# 0.4秒以下の間はつなぐ / 前後 0.12秒パディング / 0.6秒未満は捨てる。
_CUT_SENS_OFFSET = {"weak": 48.0, "normal": 42.0, "strong": 36.0}


def _cut_fmt_time(sec):
    # 秒 -> "1:23.4" (1時間以上は "1:02:03.4")
    try:
        sec = max(0.0, float(sec))
    except Exception:
        sec = 0.0
    tenths = int(round(sec * 10))
    h, rem = divmod(tenths, 36000)
    m, rem = divmod(rem, 600)
    s, t = divmod(rem, 10)
    if h:
        return f"{h}:{m:02d}:{s:02d}.{t}"
    return f"{m}:{s:02d}.{t}"


# --- 音程ずらし編集 (2026-12-14 Suzu 依頼) の純粋ロジック ---
def _pitch_spans(segments, duration):
    """区間リスト [{start,end,shift}] を、全体を覆う
    [(start,end,shift), ...] に解決する。重なった部分は
    後から追加した区間が優先。shift=0 は元のまま。"""
    dur = max(0.0, float(duration))
    if dur <= 0:
        return []
    cuts = {0.0, dur}
    segs = []
    for seg in segments or []:
        s = max(0.0, min(dur, float(seg["start"])))
        e = max(0.0, min(dur, float(seg["end"])))
        if e - s < 0.01:
            continue
        segs.append((s, e, float(seg["shift"])))
        cuts.add(s)
        cuts.add(e)
    points = sorted(cuts)
    spans = []
    for a, b in zip(points, points[1:]):
        if b - a < 0.005:
            continue
        mid = (a + b) / 2
        shift = 0.0
        for s, e, sh in segs:
            if s <= mid < e:
                shift = sh
        if spans and abs(spans[-1][2] - shift) < 1e-9:
            spans[-1] = (spans[-1][0], b, shift)
        else:
            spans.append((a, b, shift))
    return spans


def _pitch_filter_script(spans):
    """ffmpeg filter_complex スクリプト文字列を作る。
    区間ごとに atrim → rubberband 移調 → 境目フェード → concat。"""
    spans = [(float(a), float(b), float(sh))
             for a, b, sh in spans if b - a > 0.005]
    if not spans:
        raise ValueError("区間がありません")
    n = len(spans)
    parts = []
    if n == 1:
        parts.append("[0:a]asplit=1[s0]")
    else:
        parts.append("[0:a]asplit=%d%s" % (
            n, "".join(f"[s{i}]" for i in range(n))))
    fade = 0.03
    for i, (a, b, sh) in enumerate(spans):
        chain = [f"[s{i}]atrim=start={a:.3f}:end={b:.3f}",
                 "asetpts=PTS-STARTPTS",
                 "aresample=44100"]
        if abs(sh) > 0.01:
            factor = 2.0 ** (sh / 12.0)
            chain.append(f"rubberband=pitch={factor:.6f}")
        length = b - a
        if i > 0 and length > fade * 2:
            chain.append(f"afade=t=in:st=0:d={fade}")
        if i < n - 1 and length > fade * 2:
            chain.append(
                f"afade=t=out:st={length - fade:.3f}:d={fade}")
        parts.append(",".join(chain) + f"[a{i}]")
    parts.append(
        "".join(f"[a{i}]" for i in range(n))
        + f"concat=n={n}:v=0:a=1[out]")
    return ";\n".join(parts)


def _cut_fmt_total(sec):
    # 秒 -> "3分25秒" / "1時間2分3秒" / "25秒"
    try:
        total = int(round(max(0.0, float(sec))))
    except Exception:
        total = 0
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}時間{m}分{s}秒"
    if m:
        return f"{m}分{s}秒"
    return f"{s}秒"


def _cut_parse_time(text):
    # "83.5" / "1:23.5" / "1:02:03" を秒に。読めなければ None。
    if text is None:
        return None
    t = str(text).strip().replace("：", ":").replace("秒", "")
    if not t:
        return None
    parts = t.split(":")
    if len(parts) > 3:
        return None
    try:
        vals = [float(p) for p in parts]
    except Exception:
        return None
    if any(v < 0 for v in vals):
        return None
    if len(vals) >= 2 and vals[-1] >= 60:
        return None
    if len(vals) == 3 and vals[1] >= 60:
        return None
    sec = 0.0
    for v in vals:
        sec = sec * 60.0 + v
    return sec


def _cut_detect_voiced_db(frame_db, peak_db, sens="normal",
                          frame_sec=0.02):
    # フレームごとの RMS dB (フルスケール基準) から声のある区間を返す。
    # sens: weak=弱め (多めに残す) / normal=標準 / strong=強め (多めに切る)
    offset = _CUT_SENS_OFFSET.get(str(sens), 42.0)
    thr = max(-60.0, min(-38.0, float(peak_db) - offset))
    segs = []
    start = None
    for i, db in enumerate(frame_db):
        if db > thr and start is None:
            start = i
        elif db <= thr and start is not None:
            segs.append([start, i])
            start = None
    if start is not None:
        segs.append([start, len(frame_db)])
    if not segs:
        return []
    gap_f = int(round(0.4 / frame_sec))
    pad_f = int(round(0.12 / frame_sec))
    min_f = int(round(0.6 / frame_sec))
    merged = [segs[0]]
    for s in segs[1:]:
        if s[0] - merged[-1][1] <= gap_f:
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    out = []
    n = len(frame_db)
    for s, e in merged:
        if e - s < min_f:
            continue
        out.append((round(max(0, s - pad_f) * frame_sec, 3),
                    round(min(n, e + pad_f) * frame_sec, 3)))
    return out


def _cut_frame_db(samples, sr):
    # int16 サンプル列 (または -1..1 の float 列) から
    # (フレームRMS dBリスト, ピークdB) を作る。20ms フレーム。
    frame = max(1, int(sr * 0.02))
    n = len(samples) // frame
    if n <= 0:
        return [], -120.0
    peak = 0.0
    for v in samples:
        av = abs(float(v))
        if av > peak:
            peak = av
    scale = 32768.0 if peak > 1.5 else 1.0
    if peak <= 1e-9:
        return [-120.0] * n, -120.0
    peak_db = 20.0 * math.log10(peak / scale + 1e-12)
    dbs = []
    for i in range(n):
        seg = samples[i * frame:(i + 1) * frame]
        acc = 0.0
        for v in seg:
            fv = float(v) / scale
            acc += fv * fv
        rms = math.sqrt(acc / max(1, len(seg)) + 1e-12)
        dbs.append(20.0 * math.log10(rms + 1e-9))
    return dbs, peak_db


def _cut_detect_voiced(samples, sr, sens="normal"):
    # サンプル列から声のある区間 [(開始秒, 終了秒), ...] を返す。
    if not samples or not sr:
        return []
    dbs, peak_db = _cut_frame_db(samples, sr)
    if not dbs or peak_db <= -119.0:
        return []
    return _cut_detect_voiced_db(dbs, peak_db, sens)


def _cut_export_cmd(ffmpeg, segments, gap, fmt, out_path,
                    mono=False, fade=0.008, filter_script=None):
    # segments: [{"path":..., "start":秒, "end":秒}, ...] を繋ぐ
    # ffmpeg コマンド (リスト) を組み立てる。gap は区間間の無音秒。
    inputs = []
    index_of = {}
    for seg in segments:
        # 分離トラックの区間は audio_path (ボーカル/伴奏wav) を使う
        p = seg.get("audio_path") or seg["path"]
        if p not in index_of:
            index_of[p] = len(inputs)
            inputs.append(p)
    parts = []
    labels = []
    for i, seg in enumerate(segments):
        if i > 0 and gap and float(gap) > 0:
            gl = f"gap{i}"
            parts.append(
                f"anullsrc=r=44100:cl={'mono' if mono else 'stereo'},"
                f"atrim=0:{float(gap):.3f},"
                f"asetpts=PTS-STARTPTS[{gl}]")
            labels.append(f"[{gl}]")
        lab = f"seg{i}"
        dur = max(0.0, float(seg["end"]) - float(seg["start"]))
        extra = ""
        gain = seg.get("gain_db")
        if gain:
            extra += f",volume={float(gain):.2f}dB"
        # 繋ぎ目のプチッという音を防ぐマイクロフェード (8ms)
        if fade and dur > fade * 3:
            extra += (f",afade=t=in:st=0:d={fade:.3f}"
                      f",afade=t=out:st={dur - fade:.3f}:d={fade:.3f}")
        layout = "mono" if mono else "stereo"
        parts.append(
            f"[{index_of[seg.get('audio_path') or seg['path']]}:a]"
            f"atrim=start={float(seg['start']):.3f}:"
            f"end={float(seg['end']):.3f},"
            f"asetpts=PTS-STARTPTS,aresample=44100,"
            f"aformat=sample_fmts=fltp:channel_layouts={layout}"
            f"{extra}[{lab}]")
        labels.append(f"[{lab}]")
    parts.append("".join(labels) +
                 f"concat=n={len(labels)}:v=0:a=1[out]")
    cmd = [ffmpeg, "-y", "-v", "error"]
    for p in inputs:
        cmd += ["-i", p]
    if filter_script:
        with open(filter_script, "w", encoding="utf-8") as f:
            f.write(";".join(parts))
        cmd += ["-/filter_complex", filter_script]
    else:
        cmd += ["-filter_complex", ";".join(parts)]
    cmd += ["-map", "[out]"]
    if fmt == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", "320k"]
    elif fmt == "flac":
        cmd += ["-c:a", "flac"]
    else:
        cmd += ["-c:a", "pcm_s16le"]
    cmd.append(out_path)
    return cmd


def _cut_parse_video_info(text):
    # ffmpeg -i の stderr から動画ストリーム情報を拾う。
    # 動画が無ければ None。mp3 のジャケット画像 (attached pic) は除く。
    if not text:
        return None
    dur = None
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", text)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 \
            + float(m.group(3))
    for line in str(text).splitlines():
        if "Video:" not in line or "attached pic" in line:
            continue
        m = re.search(r"\b(\d{2,5})x(\d{2,5})\b", line)
        if not m:
            continue
        fps = None
        mf = re.search(r"([\d.]+)\s*fps", line)
        if not mf:
            mf = re.search(r"([\d.]+)\s*tbr", line)
        if mf:
            try:
                fps = float(mf.group(1))
            except Exception:
                fps = None
        return {"width": int(m.group(1)), "height": int(m.group(2)),
                "fps": fps, "duration": dur}
    return None


def _cut_video_target(segments):
    # 書き出しの解像度/fps は最初の動画区間に合わせる (偶数化)。
    for seg in segments:
        v = seg.get("video")
        if v and v.get("width") and v.get("height"):
            w = max(2, int(v["width"]) // 2 * 2)
            h = max(2, int(v["height"]) // 2 * 2)
            fps = v.get("fps") or 30.0
            fps = max(1.0, min(30.0, float(fps)))
            return w, h, fps
    return 1280, 720, 30.0


def _cut_video_export_cmd(ffmpeg, segments, gap, out_path,
                          mono=False, fade=0.008,
                          vcodec="libx264", filter_script=None):
    # 動画+音声で区間を繋ぐ MP4 書き出しコマンド。
    # segments の各要素に "video" (情報 or None) が付いている前提。
    # 映像の無い区間と繋ぎ無音は黒画面になる。
    inputs = []
    index_of = {}
    for seg in segments:
        # 映像は元ファイル、音声は分離トラック (audio_path) から取る。
        # ボーカル区間でも元の動画が付く (リンク維持)。
        for p in (seg["path"], seg.get("audio_path") or seg["path"]):
            if p not in index_of:
                index_of[p] = len(inputs)
                inputs.append(p)
    tw, th, tfps = _cut_video_target(segments)
    layout = "mono" if mono else "stereo"
    parts = []
    labels = []
    for i, seg in enumerate(segments):
        if i > 0 and gap and float(gap) > 0:
            g = float(gap)
            parts.append(
                f"color=c=black:s={tw}x{th}:r={tfps:.3f}:d={g:.3f},"
                f"setpts=PTS-STARTPTS,format=yuv420p[vgap{i}]")
            parts.append(
                f"anullsrc=r=44100:cl={layout},atrim=0:{g:.3f},"
                f"asetpts=PTS-STARTPTS[agap{i}]")
            labels.append(f"[vgap{i}][agap{i}]")
        dur = max(0.0, float(seg["end"]) - float(seg["start"]))
        if seg.get("video"):
            parts.append(
                f"[{index_of[seg['path']]}:v]"
                f"trim=start={float(seg['start']):.3f}:"
                f"end={float(seg['end']):.3f},"
                f"setpts=PTS-STARTPTS,fps={tfps:.3f},"
                f"scale={tw}:{th}:"
                f"force_original_aspect_ratio=decrease,"
                f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2,"
                f"setsar=1,format=yuv420p[vseg{i}]")
        else:
            parts.append(
                f"color=c=black:s={tw}x{th}:r={tfps:.3f}:"
                f"d={dur:.3f},setpts=PTS-STARTPTS,"
                f"format=yuv420p[vseg{i}]")
        extra = ""
        gain = seg.get("gain_db")
        if gain:
            extra += f",volume={float(gain):.2f}dB"
        if fade and dur > fade * 3:
            extra += (f",afade=t=in:st=0:d={fade:.3f}"
                      f",afade=t=out:st={dur - fade:.3f}:d={fade:.3f}")
        parts.append(
            f"[{index_of[seg.get('audio_path') or seg['path']]}:a]"
            f"atrim=start={float(seg['start']):.3f}:"
            f"end={float(seg['end']):.3f},"
            f"asetpts=PTS-STARTPTS,aresample=44100,"
            f"aformat=sample_fmts=fltp:channel_layouts={layout}"
            f"{extra}[aseg{i}]")
        labels.append(f"[vseg{i}][aseg{i}]")
    parts.append("".join(labels) +
                 f"concat=n={len(labels)}:v=1:a=1[vout][aout]")
    cmd = [ffmpeg, "-y", "-v", "error"]
    for p in inputs:
        cmd += ["-i", p]
    if filter_script:
        with open(filter_script, "w", encoding="utf-8") as f:
            f.write(";".join(parts))
        cmd += ["-/filter_complex", filter_script]
    else:
        cmd += ["-filter_complex", ";".join(parts)]
    cmd += ["-map", "[vout]", "-map", "[aout]"]
    if vcodec == "libx264":
        cmd += ["-c:v", "libx264", "-crf", "20", "-preset", "fast"]
    else:
        cmd += ["-c:v", vcodec, "-q:v", "3"]
    cmd += ["-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", out_path]
    return cmd


def _cut_frame_size(vw, vh, box_w=320, box_h=320):
    # プレビュー枠に収まる偶数サイズ (縦横比維持)
    if not vw or not vh:
        return box_w, box_h * 9 // 16
    scale = min(box_w / float(vw), box_h / float(vh))
    w = max(2, int(vw * scale) // 2 * 2)
    h = max(2, int(vh * scale) // 2 * 2)
    return w, h


def _cut_frame_cmd(ffmpeg, path, sec, w, h, fps=None):
    # プレビュー用フレーム取得コマンド (raw RGB24 を stdout へ)。
    # fps=None: sec の1枚だけ / fps指定: sec からその fps で流す。
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black")
    cmd = [ffmpeg, "-v", "error", "-ss", f"{max(0.0, sec):.3f}",
           "-i", path, "-an"]
    if fps:
        cmd += ["-vf", f"fps={fps}," + vf]
    else:
        cmd += ["-frames:v", "1", "-vf", vf]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    return cmd


def _cut_unique_out_path(outdir, fmt, stamp=None):
    # カット編集_日時.ext (既にあれば _2, _3 ... を付けて上書きしない)
    stamp = stamp or time.strftime("%Y%m%d_%H%M%S")
    base = os.path.join(outdir, f"カット編集_{stamp}.{fmt}")
    if not os.path.exists(base):
        return base
    for i in range(2, 1000):
        cand = os.path.join(outdir, f"カット編集_{stamp}_{i}.{fmt}")
        if not os.path.exists(cand):
            return cand
    return base


def _cut_clamp_view(v0, span, dur):
    # 表示範囲 [v0, v0+span] をファイル内に収める
    span = max(0.5, min(float(span), float(dur))) if dur > 0 else span
    nv0 = max(0.0, min(float(v0), max(0.0, dur - span)))
    return nv0, nv0 + span


def _cut_map_x(sec, dur, width):
    # 全体マップ上の x 座標 (秒 -> px)
    if dur <= 0 or width <= 0:
        return 0.0
    return max(0.0, min(1.0, float(sec) / float(dur))) * width


def _cut_map_sec(x, dur, width):
    # 全体マップ上の秒 (px -> 秒)
    if dur <= 0 or width <= 0:
        return 0.0
    return max(0.0, min(1.0, float(x) / float(width))) * dur


def _cut_shift_spans(spans, offset):
    # 試聴シーク用: 再生区間リストを offset 秒進めた形にずらす。
    # offset より前に終わる区間は落とし、跨ぐ区間は頭を切る。
    out = []
    for sp in spans:
        length = None
        if sp.get("end") is not None:
            length = max(0.0, sp["end"] - sp["start"])
        if length is not None and sp["offset"] + length <= offset:
            continue
        if sp["offset"] >= offset:
            out.append(dict(sp, offset=sp["offset"] - offset))
        else:
            delta = offset - sp["offset"]
            out.append({"offset": 0.0, "path": sp["path"],
                        "start": sp["start"] + delta,
                        "end": sp.get("end")})
    return out


# 分離トラック (2026-12-13 Suzu 依頼: カット編集内で声と伴奏に
# 分けて、動画とリンクしたまま切り替える)
_CUT_TRACK_LABELS = {"orig": "元音声", "vocal": "ボーカル",
                     "accomp": "伴奏"}


def _cut_track_label(track):
    return _CUT_TRACK_LABELS.get(str(track or "orig"), "元音声")


def _cut_seg_track(seg):
    t = str((seg or {}).get("track") or "orig")
    return t if t in _CUT_TRACK_LABELS else "orig"


def _cut_segment_label(idx, seg):
    # 区間リスト1行分。分離トラックの区間は [ボーカル] 等を付ける。
    track = _cut_seg_track(seg)
    mark = f"[{_cut_track_label(track)}] " if track != "orig" else ""
    return (f"{idx}. {mark}"
            f"{_ellipsis_mid(os.path.basename(seg['path']), 52)}"
            f"　{_cut_fmt_time(seg['start'])}–"
            f"{_cut_fmt_time(seg['end'])}"
            f"（{seg['end'] - seg['start']:.1f}秒）")


def _cut_sep_cache_key(path, size, mtime):
    # 分離キャッシュのキー: 絶対パス+サイズ+更新時刻のハッシュ。
    # 同名ファイルや中身が変わったファイルと混ざらないようにする。
    raw = f"{os.path.abspath(str(path))}|{int(size)}|{int(mtime)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def scan_builtin_refs():
    """builtin_refs フォルダ内の内蔵ボイス一覧 [{"name","path"}] を返す。"""
    items = []
    if os.path.isdir(BUILTIN_REFS_DIR):
        for f in os.listdir(BUILTIN_REFS_DIR):
            if f.lower().endswith(".wav"):
                items.append({"name": os.path.splitext(f)[0],
                              "path": os.path.join(BUILTIN_REFS_DIR, f)})

    def key(it):
        if it["name"] in BUILTIN_REF_ORDER:
            return (0, BUILTIN_REF_ORDER.index(it["name"]), "")
        return (1, 0, it["name"])
    items.sort(key=key)
    return items


# 学習モデル (RVC) の置き場所と実行環境
# v1.6.0 から実行環境は全エンジン共通の venv (BASE\venv) に統合された
RVC_MODELS_DIR = os.path.join(BASE, "rvc_models")
RVC_VENV_PY = os.path.join(BASE, "venv", "Scripts", "python.exe")


def train_internal_id(name):
    """学習の内部処理用ID。engine.py の train_internal_id と同じ規則。
    英数字名はそのまま、それ以外 (日本語・記号等) はハッシュID。
    Applio logs フォルダの上書き確認に使う。"""
    if re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$", name):
        return name
    return "m_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


def scan_rvc_models():
    """rvc_models フォルダ内の学習モデル一覧 [{"name","display"}] を返す。
    .pth のあるサブフォルダだけをモデルとみなす。フォルダが無い・
    空の環境 (配布先など) では空リストを返し、画面は案内表示になる。"""
    items = []
    if os.path.isdir(RVC_MODELS_DIR):
        for name in sorted(os.listdir(RVC_MODELS_DIR)):
            d = os.path.join(RVC_MODELS_DIR, name)
            if not os.path.isdir(d):
                continue
            try:
                files = os.listdir(d)
            except Exception:
                continue
            if not any(f.lower().endswith(".pth") for f in files):
                continue
            disp = name
            mp = os.path.join(d, "model.json")
            if os.path.exists(mp):
                try:
                    meta = json.load(open(mp, encoding="utf-8-sig"))
                    if meta.get("display"):
                        disp = str(meta["display"])
                except Exception:
                    pass
            items.append({"name": name, "display": disp})
    return items


def voicevox_available():
    """読み上げ用の VOICEVOX エンジンがこの PC にあるかどうか。"""
    return os.path.isdir(os.path.join(BASE, "voicevox_engine_gpu")) \
        or os.path.isdir(os.path.join(BASE, "voicevox_engine"))


# --- 追加セットアップ (配布版インストーラーのエンジン構築と連携) ---
# 導入先ルートは exe のあるフォルダ (otohen) の 1 つ上。インストーラーは
# {root}\setup\setup_engines.ps1 で工程を進め、完了マーカーを
# {root}\setup\state\<工程>.done に、ダウンロード進捗を
# {root}\setup\progress.txt に残す。アプリはここから未導入の機能を
# あとから入れられるようにする (インストーラー再実行の代わり)。
SETUP_ROOT = os.path.dirname(BASE)
SETUP_DIR = os.path.join(SETUP_ROOT, "setup")
SETUP_SCRIPT = os.path.join(SETUP_DIR, "setup_engines.ps1")
SETUP_STATE_DIR = os.path.join(SETUP_DIR, "state")
SETUP_PROGRESS_PATH = os.path.join(SETUP_DIR, "progress.txt")
SETUP_LOG_PATH = os.path.join(SETUP_DIR, "install.log")

SETUP_STEP_LABELS = {
    "python": "Python 3.12 の準備",
    "venv": "変換エンジン（分離など）の構築",
    "vc_venv": "Seed-VC の変換部品の構築",
    "vc_bin": "ffmpeg の準備",
    "voicevox": "VOICEVOX エンジンのダウンロードと展開",
    "applio": "RVC（Applio）のダウンロード",
    "rvc_venv": "RVC の変換部品の構築",
    "rvc_models_dl": "RVC ベースモデルのダウンロード",
    "vbcable": "仮想オーディオケーブル（VB-CABLE）の導入",
    "roformer": "高品質分離（Roformer）の構築",
}

# 表示用の容量はインストーラーの表記 (9.9 GB / +0.8 GB / +5.5 GB) に合わせる
# v1.6.0 で venv を全エンジン共通に統合したため、追加分の容量は小さくなった
SETUP_GROUPS = [
    {"key": "engine", "title": "基本エンジン（必須）",
     "size": "約 9.6 GB",
     "desc": "Python・共通エンジン・ffmpegなど、変換全体の土台です",
     "steps": ["python", "venv", "vc_bin"]},
    {"key": "rvc", "title": "学習モデルで歌わせる（RVC）",
     "size": "約 5.5 GB",
     "desc": "自分で学習させた声のモデルで歌わせたり、声のモデルを作ったりする機能です",
     "steps": ["applio", "rvc_venv", "rvc_models_dl"]},
    {"key": "vbcable", "title": "仮想オーディオケーブル（VB-CABLE）",
     "size": "約 2 MB",
     "desc": "変換した声を Discord などの通話アプリに送れるようになります"
             "（リアルタイム変換をボイスチェンジャーとして使う場合に必要です）",
     "steps": ["vbcable"]},
    {"key": "roformer", "title": "高品質分離（Roformer）",
     "size": "約 5 GB",
     "desc": "音声分離と歌わせる前の分離を、BS-Roformer ep_317 で"
             "行えるようになります（きれいに分けられますが、"
             "1曲に数分かかります）",
     "steps": ["roformer"]},
]


# --- 更新内容 (更新後のポップアップと設定ビューで表示) ---
CHANGELOG = [
    ("2.9.0", [
        "「メロディ抽出（テスト）」を追加しました。曲の主旋律を音符にして、ピアノやオルゴールで演奏できます。音符の追加・削除や一音だけずらす編集もできます",
        "「カット編集」はベータ版として公開します。クリックした位置から再生できる赤バーと、区間リストの順番再生・リピートを追加しました",
        "音声分離に「エコー消し」「合いの手消し」の試作オプションを追加しました",
        "動画ファイルを入力したとき、変換後の音声を元の映像に付け直した動画も出力できるようになりました（音声のみ／動画のみ／両方を選べます）",
        "「歌わせる」を「声を変換」に改名しました",
        "学習モデルの名前に日本語を使えるようになりました",
    ]),
    ("2.8.0", [
        "「カット編集」を追加しました。左メニューから横長の編集ウィンドウが開き、波形を見ながら使いたい部分だけを選んで繋げられます",
        "無音の自動カット、複数ファイルの取り込み、区間の並べ替え・元に戻す、繋げた結果の試聴に対応しました",
        "動画ファイルは映像プレビューを見ながら編集でき、MP4でも書き出せます",
        "編集の中で声と伴奏に分けて、元音声／ボーカル／伴奏を切り替えながら区間を選べます（分離はファイルの長さくらい時間がかかります）",
        "書き出したファイルをそのまま学習素材に送れるようにしました",
    ]),
    ("2.7.4", [
        "素材ファイルが壊れていたり対応していない形式だったときに、英語のエラーではなく理由と対処法を表示するようにしました",
    ]),
    ("2.7.3", [
        "ファイル選択やメッセージのアイコンを新しいものにしました",
        "メッセージや確認の表示を、ツールのデザインに合わせて中央に小さく表示するようにしました",
        "最小化していないときも、タスクバーにアイコンが出るようにしました",
    ]),
    ("2.7.2", [
        "「変換前にボーカルを整える」で、整えた後の声がほぼ無音になって変換後の声がおかしくなる問題を直しました",
        "エラーレポートの自動送信を、初期設定でオンにしました（設定でオフにできます）",
    ]),
    ("2.7.1", [
        "通知や設定などのポップアップが、ツールの中心に出るようにしました",
        "同じ曲で生成しても、前のファイルに上書きされず番号付きで保存するようにしました",
        "リアルタイム変換と録音で、音声デバイスのチャンネル数が合わない場合に別のチャンネル数で開き直すようにしました",
    ]),
    ("2.7.0", [
        "環境チェックを追加しました（音声機器・ライブラリ・GPU の状態を診断して、レポートにも自動で添付します）",
        "声のモデルを zip ファイルで書き出し・読み込みできるようにしました（モデルパック）",
        "レポート送信で、送る内容が空のときは送らないようにしました",
        "分離を高精度・高品質（BS-Roformer ep_317）に固定し、設定項目を整理しました",
        "歌わせるとき、伴奏の原キーを維持するか自動調整するかを選べるようにしました",
        "歌っていない区間に残る変換ノイズを抑えるようにしました",
    ]),
    ("2.6.6", [
        "更新内容ウィンドウのスクロールバーが動かなかった問題を直しました",
        "別ウィンドウの色と透明度が、メインメニューと同期するようにしました",
        "歌わせるとリアルタイム変換の「参照」ボタンで、モデルファイルを選んで開けるようにしました",
    ]),
    ("2.6.5", [
        "スクロールバーやボタンが操作しにくかった問題と、画面を切り替えるとウィンドウの位置が戻ってしまう問題を直しました",
    ]),
    ("2.6.4", [
        "ボタンの色のカラーピッカーを、丸い色の輪（色相環）タイプに変えました",
    ]),
    ("2.6.3", [
        "カラーピッカーをドラッグするとウィンドウが一緒に動いてしまう問題を直しました",
    ]),
    ("2.6.2", [
        "設定「見た目」のボタンの色を、カラーピッカーで選べるようにしました",
        "背景カラーの設定をなくしました",
    ]),
    ("2.6.1", [
        "設定「見た目」の背景カラーとボタンの色を、RGBスライダーで自由に選べるようにしました",
    ]),
    ("2.6.0", [
        "変換中にツールを閉じようとすると、確認のウィンドウを出すようにしました",
        "設定に「見た目」を追加しました（ツールの透明度・背景カラー・ボタンの色を変更できます）",
        "水色のボタンの文字を黒に統一しました",
        "「学習モデル」の横のボタンを「参照」に変えました",
    ]),
    ("2.5.0", [
        "音声分離に「高品質（Roformer）」モードを追加しました（分離エンジンの切替。部品は設定の「追加セットアップ」から入れられます）",
        "高品質は伴奏の漏れが少なくきれいに分けられますが、1曲に数分かかります",
    ]),
    ("2.4.0", [
        "音声分離で「4つに分ける」が選べるようになりました（歌声・ドラム・ベース・その他）",
        "リアルタイム変換に「リバーブ」と「雑音除去」を追加しました",
        "「キューに追加」で、分離・歌わせる・学習を予約して順番に実行できるようになりました",
    ]),
    ("2.3.2", [
        "設定の画面をスクロールできるようにしました（ホットキー設定が見えなくなっていたため）",
        "更新内容のウィンドウをドラッグしたときのちらつきを直しました",
    ]),
    ("2.3.1", [
        "設定の「更新内容」をボタンから開く形にしました",
        "「モデルファイルを開く」はモデル置き場のフォルダを開くようにしました",
        "更新内容のウィンドウを余白からも動かせるようにしました",
    ]),
    ("2.3.0", [
        "エラーが出たときに、その場でレポートを送るボタンを表示するようにしました",
        "レポート・要望の入力欄を広くしました（5行くらい）",
        "入力ダイアログも半透明にして、ドラッグで動かせるようにしました",
        "「最前面に表示」のときも、ダイアログが裏に隠れないようにしました",
        "更新通知などのダイアログも、MODメニュー風の見た目にしました",
        "「モデルファイルを開く」ボタンを追加しました",
        "モデル名に日本語や記号も使えるようにしました",
        "更新したあと、更新内容を別ウィンドウで表示するようにしました",
        "設定でも更新内容を見られるようにしました",
    ]),
    ("2.2.0", [
        "エラーレポート・改善要望の送信機能を追加（設定から手動送信、またはエラー時の自動送信を選べます）",
        "リアルタイム変換・録音・分離などのエラーがレポート対象になりました",
    ]),
    ("2.1.1", [
        "インストーラーに「仮想オーディオケーブル（VB-CABLE）」の追加オプションを用意（変換した声を Discord などに送れるようになります）",
        "リアルタイム変換の画面に、VB-CABLE が入っていない場合の案内を表示するようにしました",
    ]),
    ("2.1.0", [
        "「録音」モードを追加（入力元はマイク／アプリ、形式は WAV・MP3・FLAC）",
        "リアルタイム変換内の入力録音は録音モードへ移行",
    ]),
    ("2.0.0", [
        "UIをMODメニュー風に全面刷新、アイコンを白いVFモノグラムに変更",
        "リアルタイム変換にアプリ音声キャプチャ・変換中の入出力切替・入力音量を追加",
        "Seed-VC、テキスト読み上げ、冒頭30秒変換を廃止",
    ]),
]


# --- エラーレポート (配布先からの自動/手動レポート送信) ---
# 受付は作者の Google Apps Script (Web アプリ)。送るのは版数・
# Windows・GPU・エラーの文面・セットアップログの末尾だけで、
# 音声ファイルや設定ファイルは送らない。ユーザー名とホーム
# フォルダのパスは伏せ字にする。
REPORT_URL = "https://script.google.com/macros/s/AKfycbyrW5l-XS_IwRoZx2VPQl4QO3kQh9qb7uivfHQk5vTWlEFA9Jmr2pe7QDewNPWP8_qktA/exec"
REPORT_KEY = "vf-ba4090be41b50c4b73a6"


def _mask_personal(text):
    try:
        home = os.path.expanduser("~")
        if home and home != "~":
            text = text.replace(home, "<home>")
        user = os.environ.get("USERNAME", "")
        if user:
            text = text.replace(user, "<user>")
    except Exception:
        pass
    return text


def _report_gpu():
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=6)
        lines = (out.stdout or "").strip().splitlines()
        if lines:
            return lines[0].strip()
    except Exception:
        pass
    return ""


_DIAG_STATE = {"at": 0.0, "text": "", "warnings": [], "data": None}


def _diag_refresh():
    """環境診断を実行してキャッシュを更新する (スレッドから呼ぶ)。
    失敗したら None。アプリ本体は巻き込まない。"""
    if _diag_mod is None:
        return None
    try:
        d = _diag_mod.run_all(BASE)
        _DIAG_STATE.update(at=time.time(),
                           text=_diag_mod.format_text(d),
                           warnings=d.get("warnings") or [],
                           data=d)
        return d
    except Exception:
        return None


def _diag_for_report():
    """レポート添付用の診断文。新鮮なキャッシュがあればそれを返し、
    古ければ裏で更新を始める (送信自体はブロックしない)。"""
    try:
        if _DIAG_STATE["text"] and \
                time.time() - _DIAG_STATE["at"] < 600:
            return _DIAG_STATE["text"]
        threading.Thread(target=_diag_refresh, daemon=True).start()
        return _DIAG_STATE["text"]
    except Exception:
        return ""


def build_report(mode, error, note="", rtype="error"):
    log_tail = ""
    try:
        if os.path.isfile(SETUP_LOG_PATH):
            with open(SETUP_LOG_PATH, encoding="utf-8",
                      errors="replace") as f:
                log_tail = "".join(f.readlines()[-40:])
    except Exception:
        pass
    try:
        _dt = _diag_for_report()
        if _dt:
            log_tail = (log_tail + "\n" + _dt) if log_tail else _dt
    except Exception:
        pass
    try:
        wv = sys.getwindowsversion()
        os_str = f"Windows build {wv.build}"
    except Exception:
        os_str = ""
    return {
        "key": REPORT_KEY,
        "type": rtype,
        "version": APP_VERSION,
        "os": os_str,
        "gpu": _report_gpu(),
        "mode": mode or "",
        "error": _mask_personal(str(error or ""))[:2000],
        "log": _mask_personal(log_tail)[-6000:],
        "note": _mask_personal(str(note or ""))[:1000],
    }


def send_report(payload):
    if not REPORT_URL:
        return False
    try:
        req = urllib.request.Request(
            REPORT_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status == 200
    except Exception:
        return False


def setup_available():
    """インストーラーのセットアップ一式がこの環境にあるかどうか。
    setup フォルダが無い環境 (自前で組んだ環境など) では False になり、
    追加セットアップは「不要」の案内だけを出す。"""
    return os.path.isfile(SETUP_SCRIPT)


def _setup_step_done(step):
    """工程が終わっているかを、完了マーカーと実物の両方で判定する。"""
    if os.path.exists(os.path.join(SETUP_STATE_DIR, step + ".done")):
        return True
    root = SETUP_ROOT
    if step == "python":
        if os.path.exists(os.path.join(root, "python312", "python.exe")):
            return True
        # 既存の Python 3.12 を流用した場合はパスが保存されている
        try:
            with open(os.path.join(SETUP_STATE_DIR, "python_path.txt"),
                      encoding="utf-8", errors="ignore") as f:
                lines = f.read().strip().splitlines()
            return bool(lines) and os.path.exists(lines[0].strip())
        except Exception:
            return False
    if step == "venv":
        return os.path.exists(VENV_PY)
    if step == "vc_venv":
        # v1.6.0: Seed-VC は共通 venv の中に入る。実行ファイルの有無で判定
        return os.path.exists(os.path.join(
            BASE, "venv", "Scripts", "seed-vc-infer-v1.exe"))
    if step == "vc_bin":
        return os.path.exists(os.path.join(BASE, "vc_bin", "ffmpeg.exe"))
    if step == "voicevox":
        try:
            return bool(glob.glob(os.path.join(
                BASE, "voicevox_engine_gpu", "**", "run.exe"),
                recursive=True))
        except Exception:
            return voicevox_available()
    if step == "applio":
        return os.path.exists(os.path.join(root, "rvc", "Applio",
                                           "core.py"))
    if step == "rvc_venv":
        # v1.6.0: RVC の部品も共通 venv の中に入る。venv 本体だけでは
        # 判定できないので、RVC セット固有のパッケージ (faiss) を見る
        return os.path.exists(RVC_VENV_PY) and os.path.isdir(
            os.path.join(BASE, "venv", "Lib", "site-packages", "faiss"))
    if step == "rvc_models_dl":
        return os.path.exists(os.path.join(
            root, "rvc", "Applio", "rvc", "models", "predictors",
            "rmvpe.pt"))
    if step == "vbcable":
        # 仮想ケーブルのデバイス (CABLE Input / Output) が
        # OS に見えているかで判定する
        try:
            out = subprocess.run(
                [VENV_PY, "-c",
                 "import sounddevice as sd;"
                 "print(any('CABLE' in d['name']"
                 " for d in sd.query_devices()))"],
                capture_output=True, text=True, timeout=15)
            return "True" in (out.stdout or "")
        except Exception:
            return False
    if step == "roformer":
        return os.path.exists(os.path.join(
            BASE, "sep_venv", "Scripts", "python.exe")) and os.path.exists(
            os.path.join(BASE, "sep_models", ROFORMER_MODEL_DEFAULT))
    return False


def _setup_group_done(group):
    return all(_setup_step_done(s) for s in group["steps"])


def rvc_env_installed():
    """RVC の実行環境が入っているか。ヘッダーのステータス表示は
    この判定に統一する (追加セットアップの RVC グループ検出と
    完全に同じ基準: setup\\state の .done マーカーか、実物の
    Applio core.py / 共通 venv の RVC 部品 / rmvpe.pt のどちらか)。
    配置は {root}\\rvc 前提で、配布レイアウト ({app}\\rvc) でも
    自前レイアウト (C:\\Users\\aron\\rvc) でも同じ相対位置になる。
    以前ヘッダーは「学習モデルが1つ以上あること」まで要求して
    いたため、環境だけ入れてモデル未配置の環境では追加
    セットアップ側 (導入済み) と食い違って未導入表示になった。"""
    for g in SETUP_GROUPS:
        if g["key"] == "rvc":
            return _setup_group_done(g)
    return False


def _setup_group_state(group):
    """グループの導入状態を "done" / "partial" / "none" で返す。
    追加セットアップのカード表示と同じ判定 (工程ごとの
    _setup_step_done の結果だけで決める)。ヘッダーの状態ドットも
    これを使い、表示する場所によって判定が食い違わないように
    する。python 工程は、venv が構築済みなら実質完了として扱う
    (venv の存在自体が Python があった証拠になるためで、
    セットアップ一式の無い自前環境でも状態が正しく出る)。"""
    done = {s: _setup_step_done(s) for s in group["steps"]}
    if "python" in done and not done["python"] and done.get("venv"):
        done["python"] = True
    flags = list(done.values())
    if all(flags):
        return "done"
    if any(flags):
        return "partial"
    return "none"


def _setup_last_failed_steps():
    """install.log から、まだ成功で上書きされていない失敗工程を集める。
    セットアップは工程ごとに STEP OK / STEP FAILED をログに残すので、
    各工程について最後に現れた結果が失敗なら、その工程を返す。"""
    failed = {}
    try:
        with open(SETUP_LOG_PATH, encoding="utf-8",
                  errors="ignore") as f:
            lines = f.read().splitlines()
    except Exception:
        return failed
    for line in lines:
        m = re.search(r"STEP (OK|FAILED): (\S+)", line)
        if not m:
            continue
        if m.group(1) == "FAILED":
            failed[m.group(2)] = True
        else:
            failed.pop(m.group(2), None)
    return failed


def _fmt_kb(kb):
    """progress.txt の KB 値を表示用に整える (インストーラーと同じ表記)。"""
    if kb >= 1048576:
        return f"{kb / 1048576:.2f} GB"
    if kb >= 1024:
        return f"{kb / 1024:.1f} MB"
    return f"{kb:.0f} KB"


def load_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(s):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


if _DND:
    class _Base(ctk.CTk, TkinterDnD.DnDWrapper):
        pass
else:
    class _Base(ctk.CTk):
        pass



# ---------- splash screen ----------
# The logo is drawn by draw_splash_logo() alone so the artwork can be
# swapped later without touching the animation/timing code.
SPLASH_BG = "#101012"
SPLASH_W, SPLASH_H = 660, 380


def _mix(hexcol, target, f):
    """Blend hexcol toward target (0..1)."""
    a = [int(hexcol[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(target[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{int(x + (y - x) * f):02x}" for x, y in zip(a, b))


def draw_splash_logo(cv, phase):
    """Placeholder logo: dark background, a soft halo, and a metallic
    wordmark that fades in. `phase` is 0..1 over the splash duration.
    No tagline, no waveform (logo direction is still being decided)."""
    cv.delete("all")
    cx, cy = SPLASH_W // 2, SPLASH_H // 2 - 16
    # soft halo behind the wordmark
    halo = min(1.0, phase * 1.6)
    for i in range(7, 0, -1):
        r = 46 + i * 30
        col = _mix(SPLASH_BG, "#54431F", halo * 0.22 * (8 - i) / 7)
        cv.create_oval(cx - r * 1.9, cy - r, cx + r * 1.9, cy + r,
                       outline="", fill=col)
    # metallic wordmark: dark base offset + light face, fading in
    fade = min(1.0, phase * 2.2)
    face = _mix(SPLASH_BG, "#F3DA9E", fade)
    mid = _mix(SPLASH_BG, "#A8823F", fade)
    dark = _mix(SPLASH_BG, "#0C0C0C", fade)
    font = ("Segoe UI", 46, "bold")
    cv.create_text(cx + 2, cy + 3, text="VOXFORGE", font=font, fill=dark)
    cv.create_text(cx, cy + 1, text="VOXFORGE", font=font, fill=mid)
    cv.create_text(cx, cy, text="VOXFORGE", font=font, fill=face)
    # shine sweep across the letters
    if 0.25 < phase < 0.95:
        sx = cx - 240 + (phase - 0.25) / 0.7 * 480
        cv.create_polygon(sx, cy - 44, sx + 26, cy - 44, sx + 6, cy + 44,
                          sx - 20, cy + 44, fill="#FFFFFF", outline="",
                          stipple="gray25")
    cv.create_text(cx, SPLASH_H - 64, text="起動中… エンジンを準備しています",
                   font=("Segoe UI", 11), fill=_mix(SPLASH_BG, "#B9BEC4", fade))
    cv.create_text(cx, SPLASH_H - 40, text=f"VOXFORGE v{APP_VERSION}",
                   font=("Segoe UI", 10), fill=_mix(SPLASH_BG, "#8A9096", fade))
    # thin progress line
    tx0, tx1, ty = 90, SPLASH_W - 90, SPLASH_H - 18
    cv.create_rectangle(tx0, ty, tx1, ty + 3, outline="", fill="#333333")
    cv.create_rectangle(tx0, ty, tx0 + (tx1 - tx0) * phase, ty + 3,
                        outline="", fill="#D8B674")


class App(_Base):
    def __init__(self):
        super().__init__()
        if _DND:
            try:
                self.TkdndVersion = TkinterDnD._require(self)
            except Exception:
                pass
        self.settings = load_settings()
        # 文字サイズは通常 (1.0倍) 固定 (v1.3.0 で切替ボタンを廃止)。
        # 設定ファイルに large=true が残っていても通常表示にする。
        self.large = False
        self.settings["large"] = False
        self.mode = self.settings.get("mode", "zunda")
        if self.mode not in [m[0] for m in MODES] \
                or self.mode in ("cut", "pitch"):
            # 廃止したモード (ピアノ化など) が保存されていたら
            # 歌わせるモードに落とす (落とさないためのガード)。
            # カット編集は別ウィンドウなのでモードとしては持たない。
            self.mode = "zunda"
        self.fmt = self.settings.get("format", "mp3")
        # キーの高さ・分離精度・分離エンジン・品質モデルは固定。
        # 古い設定値が残っていても、ここで正規化する。
        self.key_shift = 0
        self.settings["key"] = 0
        self.sep_shifts = SEP_SHIFTS_FIXED
        self.settings["sep_shifts"] = self.sep_shifts
        self.sep_stems = "2"
        self.settings["sep_stems"] = self.sep_stems
        self.sep_engine = SEP_ENGINE_FIXED
        self.settings["sep_engine"] = self.sep_engine
        self.sep_roformer_model = ROFORMER_MODEL_DEFAULT
        self.settings["sep_roformer_model"] = self.sep_roformer_model
        self.accomp_key_mode = str(
            self.settings.get("accomp_key_mode", "auto"))
        if self.accomp_key_mode not in ("keep", "auto"):
            self.accomp_key_mode = "auto"
        self.settings["accomp_key_mode"] = self.accomp_key_mode
        # 分離オプション試作 (2026-12-14): エコー消し 0/弱1/強2、
        # 合いの手消し 0/1。音声分離のボーカルにだけ効く。
        self.sep_echo = int(self.settings.get("sep_echo", 0) or 0)
        if self.sep_echo not in (0, 1, 2):
            self.sep_echo = 0
        self.settings["sep_echo"] = self.sep_echo
        self.sep_backing = 1 if self.settings.get("sep_backing") else 0
        self.settings["sep_backing"] = self.sep_backing
        self.vc_source = self.settings.get("vc_source", "song")
        if self.vc_source not in ("song", "own"):
            self.vc_source = "song"
        self.vc_refs = []
        for ent in self.settings.get("vc_refs", []) or []:
            if isinstance(ent, dict) and ent.get("path"):
                self.vc_refs.append(
                    {"name": str(ent.get("name") or "追加した声"),
                     "path": str(ent["path"])})
        self.builtin_refs = scan_builtin_refs()
        self.vc_ref_sel = self.settings.get("vc_ref_sel", "")
        _valid_refs = [r["path"] for r in self.vc_refs] + \
            [r["path"] for r in self.builtin_refs]
        if self.vc_ref_sel not in _valid_refs:
            self.vc_ref_sel = ""
        self.vc_trim = bool(self.settings.get("vc_trim", True))
        self.vc_steps = int(self.settings.get("vc_steps", 25))
        if self.vc_steps not in (15, 25, 35):
            self.vc_steps = 25
        self.whisper = self.settings.get("whisper", "normal")
        if self.whisper not in ("normal", "high"):
            self.whisper = "normal"
        self.vc_keyauto = bool(self.settings.get("vc_keyauto", True))
        self.vc_clean = bool(self.settings.get("vc_clean", True))
        self.vc_preclean = bool(self.settings.get("vc_preclean", False))
        # 2026-12-01: Seed-VC は廃止 (Suzu 指示)。歌わせるは RVC 専用。
        self.sing_engine = "rvc"
        self.rvc_models = scan_rvc_models()
        self.rvc_model = self.settings.get("rvc_model", "")
        if self.rvc_model not in [m["name"] for m in self.rvc_models]:
            self.rvc_model = self.rvc_models[0]["name"] \
                if self.rvc_models else ""
        self.train_gender = self.settings.get("train_gender", "female")
        if self.train_gender not in ("female", "male"):
            self.train_gender = "female"
        try:
            self.train_epochs = int(self.settings.get("train_epochs", 150))
        except Exception:
            self.train_epochs = 150
        if self.train_epochs not in (100, 150):
            self.train_epochs = 150
        self.train_name = ""
        self.chime = bool(self.settings.get("chime", True))
        # --- リアルタイム変換 (v1.6.4) ---
        self.rt_model = self.settings.get("rt_model", "")
        if self.rt_model not in [m["name"] for m in self.rvc_models]:
            self.rt_model = self.rvc_model or (
                self.rvc_models[0]["name"] if self.rvc_models else "")
        self.rt_in_dev = str(self.settings.get("rt_in_dev", ""))
        self.rt_out_dev = str(self.settings.get("rt_out_dev", ""))
        self.rt_mon_dev = str(self.settings.get("rt_mon_dev", ""))
        try:
            self.rt_pitch = int(self.settings.get("rt_pitch", 0))
        except Exception:
            self.rt_pitch = 0
        try:
            self.rt_index_rate = float(self.settings.get("rt_index_rate",
                                                         0.75))
        except Exception:
            self.rt_index_rate = 0.75
        try:
            self.rt_protect = float(self.settings.get("rt_protect", 0.5))
        except Exception:
            self.rt_protect = 0.5
        try:
            self.rt_gate = float(self.settings.get("rt_gate", -50))
        except Exception:
            self.rt_gate = -50.0
        try:
            self.rt_reverb = float(self.settings.get("rt_reverb", 0.0))
        except Exception:
            self.rt_reverb = 0.0
        try:
            self.rt_nr_strength = float(
                self.settings.get("rt_nr_strength", 0.0))
        except Exception:
            self.rt_nr_strength = 0.0
        try:
            self.rt_block = float(self.settings.get("rt_block", 0.25))
        except Exception:
            self.rt_block = 0.25
        if self.rt_block not in (0.15, 0.25, 0.4):
            self.rt_block = 0.25
        self.process_device = str(
            self.settings.get("process_device",
                              self.settings.get("rt_device", "cuda")))
        if self.process_device not in ("cuda", "cpu"):
            self.process_device = "cuda"
        self.rt_device_actual = ""   # エンジンが報告した実際の処理デバイス
        self.rt_bypass = False       # 素の声パススルー中か (v1.6.6)
        self.hotkey_bypass = str(self.settings.get("hotkey_bypass", ""))
        self.hotkey_rt = str(self.settings.get("hotkey_rt", ""))
        self.hotkey_menu = str(self.settings.get("hotkey_menu", ""))
        self.rt_source = str(self.settings.get("rt_source", "mic"))
        if self.rt_source not in ("mic", "app"):
            self.rt_source = "mic"
        self.rt_app_exe = str(self.settings.get("rt_app_exe", ""))
        self.rt_app_map = {}
        self.rt_rec_on = False
        self.rt_rec_path = ""
        # 録音モード (v27)
        self.rec_source = str(self.settings.get("rec_source", "mic"))
        self.rec_in_dev = str(self.settings.get("rec_in_dev", ""))
        self.rec_app_exe = str(self.settings.get("rec_app_exe", ""))
        self.rec_format = str(self.settings.get("rec_format", "wav"))
        if self.rec_format not in ("wav", "mp3", "flac"):
            self.rec_format = "wav"
        self.rec_proc = None
        self.rec_queue = queue.Queue()
        self.rec_app_map = {}
        self.rec_out_path = ""
        # カット編集 (2026-12-13 Suzu 依頼)
        self.cut_format = str(self.settings.get("cut_format", "mp3"))
        if self.cut_format not in ("wav", "mp3", "flac", "mp4"):
            self.cut_format = "mp3"
        try:
            self.cut_gap = float(self.settings.get("cut_gap", 0.3))
        except Exception:
            self.cut_gap = 0.3
        if self.cut_gap not in (0.0, 0.3, 0.6):
            self.cut_gap = 0.3
        self.cut_silence_sens = str(
            self.settings.get("cut_silence_sens", "normal"))
        if self.cut_silence_sens not in ("weak", "normal", "strong"):
            self.cut_silence_sens = "normal"
        self.cut_files = []        # 読み込んだファイルのパス一覧
        self.cut_cur = -1          # 表示中ファイルの index
        self.cut_segments = []     # [{path, start, end, track}, ...]
        # 声/伴奏分離トラック (2026-12-13 Suzu 依頼)
        self.cut_track = {}        # path -> orig/vocal/accomp
        self.cut_sep = {}          # path -> {vocal, accomp, dir}
        self.cut_sep_proc = None   # 分離中の engine プロセス
        self.cut_sep_path = None   # 分離中の元ファイル
        self.cut_sep_started = 0.0
        self.cut_sep_cancelled = False
        self.cut_sel = [0.0, 0.0]  # 波形上の選択範囲 (秒)
        self.cut_cursor = 0.0      # クリック位置 (秒)
        self.cut_cache = {}        # path -> 解析結果 (波形/VAD用)
        self.cut_last_export = ""  # 直近の書き出しファイル
        self.cut_exporting = False
        self._cut_token = 0        # 解析スレッドの世代管理
        self._cut_drag_x = None    # 波形ドラッグ開始位置
        self.cut_normalize = bool(
            self.settings.get("cut_normalize", False))
        self.cut_mono = bool(self.settings.get("cut_mono", False))
        self.cut_win = None        # カット編集ウィンドウ
        # 区間リスト試聴の方式 (2026-12-14 Suzu 依頼)
        self.cut_play_mode = str(
            self.settings.get("cut_play_mode", "seq"))
        if self.cut_play_mode not in ("seq", "joined", "repeat"):
            self.cut_play_mode = "seq"
        self.cut_seq = None        # 順番再生の状態
        self._cut_playing_idx = None  # 再生中の区間 index
        # 音程ずらし編集 (2026-12-14 Suzu 依頼)
        self.pitch_win = None
        self.pitch_path = None
        self.pitch_ent = None
        self.pitch_sel = [0.0, 0.0]
        self.pitch_cursor = 0.0
        self.pitch_segments = []   # [{start, end, shift}, ...]
        self.pitch_shift = 2.0
        self.pitch_format = str(
            self.settings.get("pitch_format", "wav"))
        if self.pitch_format not in ("wav", "mp3", "flac"):
            self.pitch_format = "wav"
        self.pitch_play = None
        self.pitch_edit_mode = "segment"
        self.video_out_mode = str(
            self.settings.get("video_out_mode", "both"))
        if self.video_out_mode not in ("audio", "video",
                                       "both"):
            self.video_out_mode = "both"
        self.pitch_engine = str(
            self.settings.get("pitch_engine", "piano"))
        if self.pitch_engine not in ("piano", "basic"):
            self.pitch_engine = "piano"
        self.pitch_style = str(
            self.settings.get("pitch_style", "song"))
        if self.pitch_style not in ("song", "plain"):
            self.pitch_style = "song"
        self.pitch_timbre = str(
            self.settings.get("pitch_timbre", "piano"))
        if self.pitch_timbre not in ("piano", "musicbox"):
            self.pitch_timbre = "piano"
        self.pitch_notes = []      # [{start,end,midi,offset}]
        self.pitch_note_sel = -1
        self.pitch_roll_view = [0.0, 0.0]
        self._pitch_roll_drag = None
        self.pitch_undo = []
        self.pitch_play_t = None
        self.pitch_rt_proc = None
        self.pitch_rnd = str(
            self.settings.get("pitch_rnd", "normal"))
        if self.pitch_rnd not in ("weak", "normal", "strong"):
            self.pitch_rnd = "normal"
        self._pitch_after = None
        self._pitch_drag_x = None
        self.cut_undo = []         # 区間リストの履歴 (最大30)
        self.cut_view = [0.0, 0.0]  # 波形の表示範囲 (0,0=全体)
        self.cut_play = None       # 再生中情報 {spans,total,t0,seek}
        self._cut_play_after = None  # 赤ライン更新タイマー id
        self._cut_seek_drag = None  # 赤バーのドラッグシーク中情報
        self._cut_map_drag = None   # 全体マップのドラッグ中情報
        self._cut_map_rect = None   # 全体マップの表示枠 (x0,x1,w,h)
        self._cut_play_token = 0
        # 動画プレビュー (2026-12-13 Suzu 依頼)
        self.cut_video_info = {}   # path -> (mtime, 情報 or None)
        self._cut_vid_probing = set()
        self._cut_vid_proc = None
        self._cut_vid_queue = queue.Queue(maxsize=3)
        self._cut_vid_token = 0
        self._cut_vid_state = None  # {path,start,fps,span_key,...}
        self.cut_vid_img = None
        self._cut_vid_frame_sec = None
        self._cut_vid_frame_path = None
        self._cut_vid_static_after = None
        self._cut_vid_static_key = None
        self._cut_vid_prev_w = None
        self._cut_vid_codec = None
        self._cut_render_note = ""   # 非同期再生開始の世代管理
        self.rt_end_msg = "" 
        try:
            self.rt_gain_db = float(
                self.settings.get("rt_gain_db", 0))
        except Exception:
            self.rt_gain_db = 0.0
        self.rt_gain_db = max(-20.0, min(20.0, self.rt_gain_db))
        self.rt_active_in = ""
        self.rt_active_out = ""
        self.rt_active_source = self.rt_source
        self.rt_pending_in = None
        self.rt_pending_out = None
        self.always_on_top = bool(
            self.settings.get("always_on_top", False))
        self.report_auto = bool(
            self.settings.get("report_auto", True))
        # 見た目カスタマイズ (v2.6.0): 透明度・背景色・ボタン色
        try:
            self.ui_alpha = float(self.settings.get("ui_alpha", 0.88))
        except Exception:
            self.ui_alpha = 0.88
        self.ui_alpha = max(0.5, min(1.0, self.ui_alpha))
        self.ui_bg = str(self.settings.get("ui_bg", "") or "")
        self.ui_accent = str(self.settings.get("ui_accent", "") or "")
        self._ui_apply_globals()
        self._last_error = None
        self.rt_presets = []
        for _ent in self.settings.get("rt_presets", []) or []:
            if isinstance(_ent, dict) and _ent.get("name") \
                    and _ent.get("model"):
                self.rt_presets.append({
                    "name": str(_ent["name"]),
                    "model": str(_ent["model"]),
                    "pitch": int(_ent.get("pitch", 0)),
                    "index_rate": float(_ent.get("index_rate", 0.75)),
                    "protect": float(_ent.get("protect", 0.5)),
                    "hotkey": str(_ent.get("hotkey", "")),
                })
        self.rt_preset_sel = (self.rt_presets[0]["name"]
                              if self.rt_presets else "")
        self.hotkey_queue = queue.Queue()
        self._hk_actions = {}        # hotkey id -> (種別, 名前)
        self._hk_tid = None          # ホットキー登録スレッドの ID
        self._hk_thread_obj = None
        self.material_info = None    # 学習素材チェックの結果 (v1.6.6)
        self.material_warnings = []  # 学習素材チェックの警告文
        self._material_path = ""     # チェック済みの素材パス
        self.rt_proc = None          # rt_engine のプロセス
        self.rt_active_model = ""    # エンジン側で実際に読み込み済みのモデル
        self.rt_pending_model = None  # 切り替えを依頼中のモデル名
        self.rt_active_mon = ""      # エンジン側の現在のモニター出力先
        self.rt_pending_mon = None   # 切り替えを依頼中のモニター出力先
        self.rt_queue = queue.Queue()
        self.rt_devices = []         # --list-devices の結果
        self.rt_dev_loaded = False
        self.rt_stopping_at = None   # 停止指示を出した時刻 (強制終了用)
        self.presets = []
        for ent in self.settings.get("presets", []) or []:
            if isinstance(ent, dict) and ent.get("name") \
                    and isinstance(ent.get("data"), dict):
                self.presets.append({"name": str(ent["name"]),
                                     "data": dict(ent["data"])})
        self.preset_sel = ""
        self.job_error = False
        self.job_started = None
        self._now_playing = None       # アプリ内再生中のファイル
        self._probe_token = 0          # ファイル情報プローブの世代管理
        self.last_failed = None        # エラー時のリトライ対象 ("main"/"vcprev")
        self.batch_index = 0           # 一括変換の現在位置 (総合進捗用)
        self.input_path = None
        self.input_paths = []
        self.batch_queue = []
        self.batch_total = 0
        self.job_queue = []          # 予約ジョブ [{cmd, label, mode}]
        self._pending_clean_train = False  # 素材クリーニング後に学習する予約
        self._queue_current = None   # 実行中のキュージョブ
        self.proc = None
        self.job_kind = None
        self.setup_running = False  # 追加セットアップ実行中フラグ
        self._setup_dlg = None      # 追加セットアップのダイアログ
        self._setup_run = None      # 実行中のセットアップの状態 dict
        self._setup_ui = {}         # ダイアログ内のグループ別ウィジェット
        self.mix_pending = False
        self._mix_job = None
        self.mix_vocal = None
        self.mix_accomp = None
        self.msg_queue = queue.Queue()
        self._update_notified = False  # 更新通知は起動ごとに1回だけ
        self._update_info = None  # 最新リリースの情報 (更新ダイアログ用)
        self.fonts = []  # (widget, base_size, weight)

        self.title(f"VOXFORGE v{APP_VERSION}")
        try:
            _ico = os.path.join(BASE, "otohen.ico")
            if os.path.exists(_ico):
                self.iconbitmap(_ico)
        except Exception:
            pass
        # 2026-11-22 (v1.3.0): 文字は通常 (1.0倍) 固定になり、モードも
        # 2つに減ったので、1.0倍・全モードでの実測に合わせて再設定。
        win_h = WIN_H
        if THEME == "mod":
            self.minsize(560, 620)
            _h0 = 740  # 全モード RT と同じサイズ (600x740)
            try:
                sw = self.winfo_screenwidth()
                sh = self.winfo_screenheight()
                wx = max(0, (sw - 600) // 2)
                wy = max(0, (sh - _h0) // 2 - 40)
                self.geometry(f"600x{_h0}+{wx}+{wy}")
            except Exception:
                self.geometry(f"600x{_h0}")
        else:
            self.minsize(1240, win_h)
            try:
                sw = self.winfo_screenwidth()
                sh = self.winfo_screenheight()
                wx = max(0, (sw - 1360) // 2)
                wy = max(0, (sh - win_h) // 2 - 40)
                self.geometry(f"1360x{win_h}+{wx}+{wy}")
            except Exception:
                self.geometry(f"1360x{win_h}")
        self.configure(fg_color=BG)
        ctk.set_appearance_mode("dark")
        # MOD theme: make the whole window genuinely translucent so
        # whatever is behind (desktop / Discord / a game) shows
        # through the panels, like a real mod-menu overlay.
        if THEME == "mod":
            try:
                self.attributes("-alpha", self.ui_alpha)
            except Exception:
                pass
            try:
                self.overrideredirect(True)
            except Exception:
                pass
        # Show the splash first; the main window appears when it ends.
        self.withdraw()

        self._build()
        self._mod_compactify()
        self._mod_portrait()
        if THEME == "mod":
            self._blank_drag = False
            self.bind("<Button-1>", self._mod_drag_maybe,
                      add="+")
            self.bind("<B1-Motion>", self._mod_drag_motion,
                      add="+")
            self.bind("<ButtonRelease-1>", self._mod_drag_end,
                      add="+")
        self._apply_mode()
        self._apply_text_size()
        self._rebuild_ref_menu()
        self._rebuild_rvc_menu()
        self._set_sing_engine(self.sing_engine)
        self._rebuild_preset_chips()
        self._set_vc_trim(self.vc_trim)
        self._set_vc_steps(self.vc_steps)
        self._set_whisper(self.whisper)
        self._set_vc_keyauto(self.vc_keyauto)
        self._set_vc_clean(self.vc_clean)
        self._set_vc_preclean(self.vc_preclean)
        self._set_train_gender(self.train_gender)
        self._set_train_epochs(self.train_epochs)
        self._set_chime(self.chime)
        self._show_recent_outputs()
        self._setup_dnd()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_queue)
        self.after(350, self._rt_poll)
        self.after(200, self._hotkey_poll)
        self.after(4000, self._model_watch_poll)
        self.after(600, self._hotkeys_register)
        # 更新チェックは裏で静かに行う (失敗しても通常起動)
        threading.Thread(target=self._update_check_worker,
                         daemon=True).start()
        # 環境診断のキャッシュも裏で温める (レポート添付用)
        threading.Thread(target=_diag_refresh, daemon=True).start()
        self.after(9000, self._paint_diag_warn)
        self._show_splash()
        self.after(2600, self._maybe_show_changelog)
        # 外枠の角丸を DWM に明示指定 (ウィンドウ表示後に hwnd が確定する)
        if THEME != "mod":
            self.after(150, lambda: _apply_dwm_round(self))
            self.after(900, lambda: _apply_dwm_round(self))


    # ---------- splash ----------
    def _show_splash(self):
        """Borderless splash, about 1.9 s. Click or any key skips.
        Prefers the pre-rendered gold frames in splash_frames/ (the
        champagne-gold logo decided 2026-11-27); falls back to the
        canvas renderer in draw_splash_logo() when they are missing."""
        try:
            sp = ctk.CTkToplevel(self)
        except Exception:
            self.deiconify()
            return
        self._splash = sp
        self._splash_t0 = time.time()
        try:
            sp.overrideredirect(True)
        except Exception:
            pass
        sp.configure(fg_color=SPLASH_BG)
        try:
            sw, sh = sp.winfo_screenwidth(), sp.winfo_screenheight()
            sp.geometry(f"{SPLASH_W}x{SPLASH_H}"
                        f"+{(sw - SPLASH_W) // 2}+{(sh - SPLASH_H) // 2}")
        except Exception:
            sp.geometry(f"{SPLASH_W}x{SPLASH_H}")
        self._splash_frames = []
        self._splash_label = None
        self._splash_cv = None
        try:
            fdir = os.path.join(BASE, "splash_frames")
            for i in range(22):
                p = os.path.join(fdir, f"frame_{i:02d}.png")
                if os.path.exists(p):
                    self._splash_frames.append(tk.PhotoImage(file=p))
        except Exception:
            self._splash_frames = []
        if self._splash_frames:
            lb = tk.Label(sp, image=self._splash_frames[0], bd=0,
                          highlightthickness=0, bg=SPLASH_BG)
            lb.pack()
            self._splash_label = lb
        else:
            cv = tk.Canvas(sp, width=SPLASH_W, height=SPLASH_H,
                           bg=SPLASH_BG, highlightthickness=0, bd=0)
            cv.pack()
            self._splash_cv = cv
        sp.bind("<Button-1>", lambda e: self._end_splash())
        sp.bind("<Key>", lambda e: self._end_splash())
        try:
            sp.focus_force()
        except Exception:
            pass
        self._splash_tick()

    def _splash_tick(self):
        sp = getattr(self, "_splash", None)
        if sp is None:
            return
        try:
            if not sp.winfo_exists():
                self._splash = None
                return
        except Exception:
            self._splash = None
            return
        el = time.time() - self._splash_t0
        phase = min(1.0, el / 1.9)
        try:
            if self._splash_frames and self._splash_label is not None:
                idx = min(len(self._splash_frames) - 1,
                          int(phase * len(self._splash_frames)))
                self._splash_label.configure(
                    image=self._splash_frames[idx])
            elif self._splash_cv is not None:
                draw_splash_logo(self._splash_cv, phase)
        except Exception:
            pass
        if phase >= 1.0:
            self._end_splash()
        else:
            self.after(30, self._splash_tick)

    def _end_splash(self):
        sp = getattr(self, "_splash", None)
        self._splash = None
        if sp is not None:
            try:
                sp.destroy()
            except Exception:
                pass
        try:
            self.deiconify()
            self.lift()
            self.after(50, self._ensure_taskbar_icon)
        except Exception:
            pass

    # ---------- UI 構築 ----------
    def _font(self, widget, size, weight="normal"):
        self.fonts.append((widget, size, weight))
        return widget

    def _label(self, parent, text, size=15, weight="normal", color=TEXT, **kw):
        lb = ctk.CTkLabel(parent, text=text, text_color=color,
                          font=ctk.CTkFont(size=size, weight=weight), **kw)
        self.fonts.append((lb, size, weight))
        return lb

    def _build(self):
        _MOD = (THEME == "mod")
        _RAD = 4 if _MOD else 18        # header buttons
        _RAD_CARD = 4 if _MOD else 16   # cards / bottom bar
        _HDR_H = 30 if _MOD else 38     # header button height
        if _MOD:
            self._build_mod_header()
        else:
            # ----- header: wordmark (left), env status + actions (right) -----
            head = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0)
            head.pack(fill="x")
            hleft = ctk.CTkFrame(head, fg_color=PANEL)
            hleft.pack(side="left", padx=18, pady=10)
            # Header logo: pre-rendered champagne-gold wordmark (transparent
            # PNG, same artwork direction as the splash). Falls back to a
            # plain text wordmark when the file is missing.
            self._logo_img = None
            try:
                _lp = os.path.join(BASE, "logo_header.png")
                if os.path.exists(_lp):
                    from PIL import Image as _PILImage
                    _im = _PILImage.open(_lp)
                    self._logo_img = ctk.CTkImage(
                        light_image=_im, dark_image=_im, size=(150, 30) if _MOD else (216, 44))
                    ctk.CTkLabel(hleft, image=self._logo_img, text="").pack(
                        side="left")
                else:
                    raise FileNotFoundError(_lp)
            except Exception:
                self._label(hleft, "VOXFORGE", 24, "bold").pack(side="left")
            self._label(hleft, f"v{APP_VERSION}", 11, "normal", SUB).pack(
                side="left", padx=(10, 0), pady=(18, 0))
            self.setup_btn = ctk.CTkButton(
                head, text="\u2699 設定", width=150, height=_HDR_H,
                corner_radius=_RAD, fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=2, command=self._open_settings)
            self.setup_btn.pack(side="right", padx=(0, 10), pady=10)
            self.fonts.append((self.setup_btn, 13, "bold"))
            self.play_latest_btn = ctk.CTkButton(
                head, text="\u25b6 最新の出力を再生", width=200, height=_HDR_H,
                corner_radius=_RAD, fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=2, command=self._play_latest)
            self.play_latest_btn.pack(side="right", padx=(0, 6), pady=10)
            self.fonts.append((self.play_latest_btn, 14, "bold"))
            self.multi_btn = ctk.CTkButton(
                head, text="\uFF0B もう1つ起動", width=150, height=_HDR_H,
                corner_radius=_RAD, fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=2, command=self._launch_another)
            self.multi_btn.pack(side="right", padx=(0, 6), pady=10)
            self.fonts.append((self.multi_btn, 14, "bold"))
            # グループごとの導入状態ドット。追加セットアップの
            # グループ分けと一致させ (分離 / キャラ歌唱 / RVC)、
            # 判定は _setup_group_state に統一する。色はカードと
            # 同じ仕様: 導入済み=緑 / 一部完了・失敗=オレンジ /
            # 未導入=赤。短いラベル+ドットだけの省スペース表示。
            self.env_status_labels = {}
            _st_color = {"done": GREEN, "partial": STATUS_ORANGE,
                         "none": STATUS_RED}
            _st_short = {"engine": "分離", "seedvc": "キャラ歌唱",
                         "rvc": "RVC", "roformer": "高品質"}
            for g in reversed(SETUP_GROUPS):
                key = g["key"]
                try:
                    st = _setup_group_state(g)
                except Exception:
                    st = "none"
                lbl = self._label(head, "\u25cf " + _st_short.get(key, key),
                                  12, "bold", _st_color[st])
                lbl.pack(side="right", padx=(0, 8))
                self.env_status_labels[key] = lbl

        if _MOD:
            self._build_mod_footer()
        else:
            # ----- bottom action bar: status / progress / start -----
            abar = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0)
            abar.pack(side="bottom", fill="x")
            self.start_btn = ctk.CTkButton(
                abar, text="変換スタート", width=230, height=42 if _MOD else 56,
                fg_color=ACCENT, hover_color=HOVER_BLUE, corner_radius=_RAD_CARD,
                text_color=ACCENT_TEXT,
                font=ctk.CTkFont(size=20, weight="bold"), command=self._start)
            self.start_btn.pack(side="right", padx=(8, 16), pady=12)
            self.fonts.append((self.start_btn, 20, "bold"))
            self.cancel_btn = ctk.CTkButton(
                abar, text="変換をやめる", width=140, height=42 if _MOD else 56, corner_radius=_RAD_CARD,
                fg_color="#4A3333", border_color="#C04545", border_width=2,
                state="disabled", command=self._cancel_job)
            self.cancel_btn.pack(side="right", pady=12)
            self.fonts.append((self.cancel_btn, 14, "bold"))
            aprog = ctk.CTkFrame(abar, fg_color=PANEL)
            aprog.pack(side="left", fill="x", expand=True, padx=(16, 4), pady=8)
            srow = ctk.CTkFrame(aprog, fg_color=PANEL)
            srow.pack(fill="x")
            self.status_label = self._label(srow, "待機中", 15, "bold")
            self.status_label.pack(side="left")
            self.retry_btn = ctk.CTkButton(
                srow, text="もう一度試す", width=118, height=30, corner_radius=15,
                fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
                command=self._retry)
            self.retry_btn.pack(side="right", padx=(6, 0))
            self.retry_btn.pack_forget()
            self.fonts.append((self.retry_btn, 13, "bold"))
            self.time_label = self._label(srow, "", 12, "normal", SUB)
            self.time_label.pack(side="right")
            prow2 = ctk.CTkFrame(aprog, fg_color=PANEL)
            prow2.pack(fill="x", pady=(4, 0))
            self.progress = ctk.CTkProgressBar(
                prow2, height=8 if _MOD else 14, corner_radius=4 if _MOD else 7, progress_color=ACCENT,
                fg_color=ENTRY_BG)
            self.progress.set(0)
            self.progress.pack(side="left", fill="x", expand=True)
            self.progress_pct = self._label(prow2, "0%", 12, "bold", SUB)
            self.progress_pct.pack(side="left", padx=(8, 0))
            self.result_label = self._label(aprog, "", 12, "normal", SUB,
                                            wraplength=560)
            self.result_label.pack(anchor="w", pady=(3, 0))

        if _MOD:
            body = ctk.CTkFrame(self, fg_color=PANEL2,
                                border_color=BORDER, border_width=1,
                                corner_radius=0)
            body.pack(fill="both", expand=True)
            side = ctk.CTkFrame(body, fg_color=PANEL, width=148)
            side.pack(side="left", fill="y")
            side.pack_propagate(False)
            self._label(side, "CATEGORIES", 10, "bold", SUB).pack(
                anchor="w", padx=12, pady=(10, 4))
            self.mode_buttons = {}
            for idx, (key, name, desc) in enumerate(MODES, start=1):
                b = ctk.CTkButton(
                    side, text={"separate": "音声分離",
                                "zunda": "声を変換",
                                "train": "声モデル学習",
                                "realtime": "リアルタイム変換",
                                "cut": "カット編集（ベータ）",
                                "pitch": "メロディ抽出（テスト）"}.get(
                                    key, name),
                    height=30, corner_radius=0,
                    fg_color=PANEL, text_color=TEXT, anchor="w",
                    font=ctk.CTkFont(size=13, weight="bold"),
                    command=lambda k=key: self._set_mode(k))
                b.pack(fill="x")
                ctk.CTkFrame(side, fg_color=BORDER, height=1).pack(
                    fill="x")
                self.mode_buttons[key] = b
                self.fonts.append((b, 13, "bold"))
            _set_row = ctk.CTkButton(
                side, text="設定", height=30, corner_radius=0,
                fg_color=PANEL, text_color=TEXT, anchor="w",
                font=ctk.CTkFont(size=13, weight="bold"),
                command=self._open_settings)
            _set_row.pack(fill="x", pady=(10, 0))
            self.fonts.append((_set_row, 13, "bold"))
            self.settings_row_btn = _set_row
            # Suzu: 「最新の出力を再生」は廃止 (2026-12-01)
            self.multi_btn = ctk.CTkButton(
                side, text="＋ もう1つ起動", height=24,
                corner_radius=0, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=1,
                command=self._launch_another)
            self.multi_btn.pack(fill="x", padx=8, pady=(4, 0))
            self.fonts.append((self.multi_btn, 10, "bold"))
            self._label(side, "最近できたファイル", 11, "bold").pack(
                anchor="w", padx=12, pady=(14, 2))
            self.recent_label = self._label(
                side, "まだありません", 11, "normal", SUB,
                wraplength=128)
            self.recent_label.pack(anchor="w", padx=12, pady=(0, 4))
            self.open_btn = ctk.CTkButton(
                side, text="出力フォルダを開く", height=24,
                corner_radius=0, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=1,
                command=self._open_outdir)
            self.open_btn.pack(fill="x", padx=12, pady=(0, 8))
            self.fonts.append((self.open_btn, 11, "bold"))
            self.open_model_btn = ctk.CTkButton(
                side, text="モデルファイルを開く", height=24,
                corner_radius=0, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=1,
                command=self._open_rvc_model_folder)
            self.open_model_btn.pack(fill="x", padx=12, pady=(0, 8))
            self.fonts.append((self.open_model_btn, 11, "bold"))
            self.preset_card = ctk.CTkFrame(side, fg_color=PANEL,
                                            corner_radius=0)
            self.preset_card.pack(fill="x", pady=(6, 0))
            # Suzu: サイドバーの設定プリセットは不要 (2026-12-01)
            self.preset_card.pack_forget()
        else:
            # ----- body: sidebar + center -----
            body = ctk.CTkFrame(self, fg_color=BG)
            body.pack(fill="both", expand=True, padx=10, pady=8)

            side = ctk.CTkFrame(body, fg_color=BG, width=240 if _MOD else 300)
            side.pack(side="left", fill="y", padx=(0, 6))
            side.pack_propagate(False)
            self._label(side, "モードを選ぶ", 16, "bold").pack(
                anchor="w", pady=(0, 4))
            self.mode_buttons = {}
            for idx, (key, name, desc) in enumerate(MODES, start=1):
                if _MOD:
                    b = ctk.CTkButton(
                        side, text=f"{idx}  {name}", height=32,
                        corner_radius=4, fg_color=PANEL, border_color=BORDER,
                        border_width=1, text_color=TEXT, anchor="w",
                        font=ctk.CTkFont(size=13, weight="bold"),
                        command=lambda k=key: self._set_mode(k))
                else:
                    b = ctk.CTkButton(
                        side, text=f"{idx}  {name}\n      {desc}", height=58,
                        corner_radius=14, fg_color=PANEL, border_color=BORDER,
                        border_width=2, text_color=TEXT, anchor="w",
                        font=ctk.CTkFont(size=14, weight="bold"),
                        command=lambda k=key: self._set_mode(k))
                b.pack(fill="x", pady=3)
                self.mode_buttons[key] = b
                self.fonts.append((b, 13 if _MOD else 14, "bold"))
            rcard = ctk.CTkFrame(side, fg_color=PANEL2, border_color=BORDER,
                                 border_width=2, corner_radius=_RAD_CARD)
            rcard.pack(fill="x", pady=(12, 0))
            self._label(rcard, "最近できたファイル", 14, "bold").pack(
                anchor="w", padx=12, pady=(10, 2))
            self.recent_label = self._label(
                rcard, "まだありません", 12, "normal", SUB, wraplength=262)
            self.recent_label.pack(anchor="w", padx=12, pady=(0, 4))
            self.open_btn = ctk.CTkButton(
                rcard, text="出力フォルダを開く", height=36, corner_radius=14,
                fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
                command=self._open_outdir)
            self.open_btn.pack(fill="x", padx=12, pady=(0, 10))
            self.fonts.append((self.open_btn, 13, "bold"))
            self.preset_card = ctk.CTkFrame(side, fg_color=PANEL2,
                                            border_color=BORDER, border_width=2,
                                            corner_radius=_RAD_CARD)
            self.preset_card.pack(fill="x", pady=(12, 0))

        center = ctk.CTkFrame(body, fg_color=BG)
        center.pack(side="left", fill="both", expand=True)

        # STEP 1: pick a file
        self.step1_label = self._label(center, "1  ファイルを選ぶ", 16,
                                       "bold")
        self.step1_label.pack(anchor="w", pady=(0, 4))
        drop = ctk.CTkFrame(center, fg_color=PANEL2, border_color=ACCENT,
                            border_width=(0 if THEME == "mod" else 2),
                            corner_radius=16)
        drop.pack(fill="x", pady=(0, 4))
        self.drop_frame = drop
        dtext = ctk.CTkFrame(drop, fg_color=PANEL2)
        dtext.pack(side="left", padx=16, pady=8)
        self._label(dtext, "音楽・動画ファイルを選んでね", 16, "bold").pack(anchor="w")
        self._label(dtext, "ここにドラッグ＆ドロップでもOK（MP3 / WAV / MP4 など）",
                    12, "normal", SUB).pack(anchor="w")
        pick = ctk.CTkButton(drop, text="ファイルを選ぶ", height=46, width=200,
                             fg_color=BLUE, text_color=ACCENT_TEXT,
                             hover_color=HOVER_BLUE, corner_radius=16,
                             font=ctk.CTkFont(size=16, weight="bold"),
                             command=self._pick_file)
        pick.pack(side="right", padx=16, pady=10)
        self.fonts.append((pick, 16, "bold"))
        self.file_label = self._label(center, "まだファイルが選ばれていません",
                                      13, "bold", SUB, anchor="w")
        self.file_label.pack(fill="x", pady=(0, 6))

        # STEP 2: settings (custom panel + mode panels side by side)
        self.step2_label = self._label(center, "2  変換の設定", 16, "bold")
        self.step2_label.pack(anchor="w", pady=(2, 4))
        cols = ctk.CTkFrame(center, fg_color=BG)
        cols.pack(fill="both", expand=True)
        col_b = ctk.CTkFrame(cols, fg_color=BG, width=450)
        col_b.pack(side="left", fill="y", padx=(0, 5))
        col_b.pack_propagate(False)
        self.center_col_b = col_b
        col_c = ctk.CTkFrame(cols, fg_color=BG)
        col_c.pack(side="left", fill="both", expand=True, padx=(5, 0))
        self.right_col = col_c

        # --- 中: カスタム設定 ---
        if THEME == "mod":
            self._build_custom_mod(col_b)
        else:
            panel = ctk.CTkFrame(col_b, fg_color=PANEL2, border_color=BORDER,
                                 border_width=2, corner_radius=24)
            panel.pack(fill="x")
            self.custom_panel = panel
            self._label(panel, "カスタム設定", 17, "bold", ACCENT).pack(anchor="w", padx=14, pady=(10, 2))

            def _row():
                f = ctk.CTkFrame(panel, fg_color=PANEL2)
                f.pack(fill="x", padx=14, pady=3)
                return f

            frow = _row()
            self._label(frow, "保存形式", 15, "bold").pack(anchor="w", pady=(0, 3))
            fbtns = ctk.CTkFrame(frow, fg_color=PANEL2)
            fbtns.pack(fill="x")
            self.fmt_buttons = {}
            for fv, fl in (("mp3", "MP3"), ("wav", "WAV"), ("flac", "FLAC")):
                b = ctk.CTkButton(fbtns, text=fl, width=80, height=36, corner_radius=18,
                                  fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
                                  command=lambda v=fv: self._set_fmt(v))
                b.pack(side="left", padx=3)
                self.fmt_buttons[fv] = b
                self.fonts.append((b, 14, "bold"))
            self.fmt_note = self._label(frow, "", 12, "normal", SUB)
            self.fmt_note.pack(anchor="w", pady=(3, 0))

            arow = _row()
            self._label(arow, "伴奏の原キー", 15, "bold").pack(
                anchor="w", pady=(0, 3))
            abtns = ctk.CTkFrame(arow, fg_color=PANEL2)
            abtns.pack(fill="x")
            self.accomp_key_buttons = {}
            for av, al in (("keep", "維持"), ("auto", "オート")):
                b = ctk.CTkButton(
                    abtns, text=al, width=86, height=36, corner_radius=18,
                    fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
                    command=lambda v=av: self._set_accomp_key_mode(v))
                b.pack(side="left", padx=3)
                self.accomp_key_buttons[av] = b
                self.fonts.append((b, 14, "bold"))
            self._label(
                arow,
                "歌わせる時、維持は伴奏を移調しません。"
                "オートは声に合わせて伴奏も調整します",
                12, "normal", SUB).pack(anchor="w", pady=(3, 2))

            # 「終わったら音で知らせる」は v1.6.4 で右上の「⚙ 設定」の
            # 中へ引っ越した (Suzu の指示)。チップは設定ダイアログ側で作る。

        prow = ctk.CTkFrame(self.preset_card, fg_color=PANEL2)
        prow.pack(fill="x", padx=10, pady=(10, 10))
        pline = ctk.CTkFrame(prow, fg_color=PANEL2)
        pline.pack(fill="x")
        self._label(pline, "設定プリセット", 14, "bold").pack(side="left")
        self.preset_del_btn = ctk.CTkButton(
            pline, text="削除", width=56, height=30, corner_radius=14,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            state="disabled", command=self._delete_preset)
        self.preset_del_btn.pack(side="right")
        self.fonts.append((self.preset_del_btn, 12, "bold"))
        self.preset_save_btn = ctk.CTkButton(
            pline, text="＋保存", width=68, height=30, corner_radius=14,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            command=self._save_preset)
        self.preset_save_btn.pack(side="right", padx=(0, 4))
        self.fonts.append((self.preset_save_btn, 12, "bold"))
        self._label(prow, "今の設定を名前つきで覚えられます（最大4つ）",
                    11, "normal", SUB, wraplength=262).pack(
            anchor="w", pady=(3, 0))
        self.preset_chips = ctk.CTkFrame(prow, fg_color=PANEL2)
        self.preset_chips.pack(fill="x", pady=(3, 0))
        self.preset_buttons = {}
        self.preset_hint = None

        if THEME != "mod":
            # ずんだもん化の変換元 (声質変換)
            self.vc_row = ctk.CTkFrame(panel, fg_color=PANEL2)
            self._label(self.vc_row, "① どっちを変換する？", 15, "bold").pack(
                anchor="w", padx=14, pady=(3, 3))
            vcbtns = ctk.CTkFrame(self.vc_row, fg_color=PANEL2)
            vcbtns.pack(fill="x", padx=14)
            self.vc_buttons = {}
            for vv, vl in (("song", "元の曲"), ("own", "自分の歌声")):
                b = ctk.CTkButton(vcbtns, text=vl, width=170, height=36, corner_radius=18,
                                  fg_color=BTN_BG, border_color=BTN_BORDER,
                                  border_width=2,
                                  command=lambda v=vv: self._set_vc_source(v))
                b.pack(side="left", padx=3)
                self.vc_buttons[vv] = b
                self.fonts.append((b, 14, "bold"))
            self.vc_source_note = self._label(
                self.vc_row, "曲の中の歌声だけ、選んだ声に変えます",
                12, "normal", SUB)
            self.vc_source_note.pack(anchor="w", padx=14, pady=(3, 4))

        # --- 右: 歌詞 (ずんだもん化用) ---
        self.lyrics_panel = ctk.CTkFrame(col_c, fg_color=PANEL2,
                                         border_color=BORDER, border_width=2,
                                         corner_radius=24)
        self._label(self.lyrics_panel, "歌詞（ずんだもん用）", 15, "bold").pack(
            anchor="w", padx=14, pady=(10, 2))
        lrow = ctk.CTkFrame(self.lyrics_panel, fg_color=PANEL2)
        lrow.pack(fill="x", padx=14, pady=2)
        self.lyrics_load_btn = ctk.CTkButton(
            lrow, text="聞き取った歌詞を読み込む", width=200, height=34, corner_radius=17,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            command=self._load_recognized_lyrics)
        self.lyrics_load_btn.pack(side="left", padx=(0, 4))
        self.fonts.append((self.lyrics_load_btn, 12, "bold"))
        self.lyrics_clear_btn = ctk.CTkButton(
            lrow, text="クリア", width=76, height=34, corner_radius=17,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            command=self._clear_lyrics)
        self.lyrics_clear_btn.pack(side="left", padx=4)
        self.fonts.append((self.lyrics_clear_btn, 12, "bold"))
        self.lyrics_box = ctk.CTkTextbox(self.lyrics_panel, height=92,
                                         corner_radius=16,
                                         fg_color=ENTRY_BG,
                                         border_color=BTN_BORDER,
                                         border_width=2)
        self.lyrics_box.pack(fill="x", padx=14, pady=(2, 4))
        self.fonts.append((self.lyrics_box, 13, "normal"))
        self._label(self.lyrics_panel,
                    "歌詞を貼ると、その通りに歌います。空っぽなら自動で聞き取ります。1行＝1フレーズで改行すると合いやすいよ",
                    12, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=14, pady=(0, 10))
        if self.settings.get("lyrics"):
            self.lyrics_box.insert("1.0", self.settings["lyrics"])

        # --- 右: 声質変換の説明 (ずんだもん化用) ---
        self.vc_note_panel = ctk.CTkFrame(col_c, fg_color=PANEL2,
                                          border_color=BORDER, border_width=2,
                                          corner_radius=24)
        self.vc_title_label = self._label(
            self.vc_note_panel, "ずんだもんの声に変換", 15, "bold")
        self.vc_title_label.pack(anchor="w", padx=14, pady=(10, 2))
        self.vc_desc_label = self._label(
            self.vc_note_panel,
            "元の歌い方そのままに、声だけを選んだ声に変えます。歌詞は元のまま変わりません。歌詞を変えたいときは「自分の歌声」で、変えたい歌詞で歌った録音を使ってね。変換には曲の長さくらい（5分の曲で約8分）かかります。",
            12, "normal", SUB, wraplength=400)
        self.vc_desc_label.pack(anchor="w", padx=14, pady=(0, 6))
        # 変換エンジンの切替 (Seed-VC の参照ボイス方式 / RVC の学習モデル方式)
        self.engine_row = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        self.engine_row.pack(fill="x", padx=14, pady=(0, 2))
        self._label(self.engine_row, "変換エンジン", 13, "bold").pack(
            anchor="w", pady=(0, 3))
        ebtns = ctk.CTkFrame(self.engine_row, fg_color=PANEL2)
        ebtns.pack(fill="x")
        self.engine_buttons = {}
        for ev, el in (("seedvc", "Seed-VC（参照ボイス）"),
                       ("rvc", "学習モデル（RVC）")):
            b = ctk.CTkButton(ebtns, text=el, width=168, height=34,
                              corner_radius=17,
                              fg_color=BTN_BG, border_color=BTN_BORDER,
                              border_width=2,
                              command=lambda v=ev: self._set_sing_engine(v))
            b.pack(side="left", padx=3)
            self.engine_buttons[ev] = b
            self.fonts.append((b, 13, "bold"))
        # 学習モデルの選択 (RVC のときだけ出す)
        self.rvc_row2 = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        self.rvc_row2.pack(fill="x", padx=14, pady=(0, 4))
        self._label(self.rvc_row2, "学習モデル", 13, "bold").pack(
            side="left", padx=(0, 8))
        self.rvc_menu = ctk.CTkOptionMenu(
            self.rvc_row2, values=["（モデルがありません）"], width=232,
            height=38, corner_radius=18, fg_color=BTN_BG,
            button_color=BORDER, button_hover_color=BTN_BORDER,
            text_color=TEXT, dropdown_fg_color=BTN_BG,
            dropdown_text_color=TEXT, dropdown_hover_color=BORDER,
            font=ctk.CTkFont(size=14, weight="bold"),
            dropdown_font=ctk.CTkFont(size=14),
            command=self._on_rvc_menu)
        self.rvc_menu.pack(side="left")
        self.fonts.append((self.rvc_menu, 14, "bold"))
        self.rvc_open_btn = ctk.CTkButton(
            self.rvc_row2, text="参照", width=104, height=38,
            corner_radius=19, fg_color=BTN_BG, hover_color=BORDER,
            border_color=BTN_BORDER, border_width=2,
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._pick_rvc_model("sing"))
        self.rvc_open_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.rvc_open_btn, 12, "bold"))
        self.rvc_note = self._label(
            self.vc_note_panel, "", 11, "normal", SUB, wraplength=400)
        self.rvc_note.pack(anchor="w", padx=14, pady=(0, 4))
        packrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        packrow.pack(fill="x", padx=14, pady=(0, 4))
        self.pack_export_btn = ctk.CTkButton(
            packrow, text="パックで書き出し", width=170, height=30,
            corner_radius=15, fg_color=BTN_BG, hover_color=BORDER,
            border_color=BTN_BORDER, border_width=2,
            command=self._export_model_pack)
        self.pack_export_btn.pack(side="left")
        self.fonts.append((self.pack_export_btn, 11, "bold"))
        self.pack_import_btn = ctk.CTkButton(
            packrow, text="パックを読み込み", width=170, height=30,
            corner_radius=15, fg_color=BTN_BG, hover_color=BORDER,
            border_color=BTN_BORDER, border_width=2,
            command=self._import_model_pack)
        self.pack_import_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.pack_import_btn, 11, "bold"))
        self.ref_title_label = self._label(self.vc_note_panel, "変換する声",
                                           13, "bold")
        self.ref_title_label.pack(anchor="w", padx=14, pady=(2, 2))
        refrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        refrow.pack(fill="x", padx=14)
        self.ref_row_frame = refrow
        self.ref_menu = ctk.CTkOptionMenu(
            refrow, values=["ずんだもん"], width=232, height=38,
            corner_radius=18, fg_color=BTN_BG, button_color=BORDER,
            button_hover_color=BTN_BORDER, text_color=TEXT,
            dropdown_fg_color=BTN_BG, dropdown_text_color=TEXT,
            dropdown_hover_color=BORDER,
            font=ctk.CTkFont(size=14, weight="bold"),
            dropdown_font=ctk.CTkFont(size=14),
            command=self._on_ref_menu)
        self.ref_menu.pack(side="left")
        self.fonts.append((self.ref_menu, 14, "bold"))
        self.ref_play_btn = ctk.CTkButton(
            refrow, text="▶ 声を試聴", width=132, height=38, corner_radius=18,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._play_vc_ref)
        self.ref_play_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.ref_play_btn, 14, "bold"))
        addrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        addrow.pack(fill="x", padx=14, pady=(4, 2))
        self.ref_add_row = addrow
        self.ref_add_btn = ctk.CTkButton(
            addrow, text="＋ 声を追加する", width=210, height=36, corner_radius=18,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            command=self._add_vc_ref)
        self.ref_add_btn.pack(side="left")
        self.fonts.append((self.ref_add_btn, 13, "bold"))
        self.ref_del_btn = ctk.CTkButton(
            addrow, text="選んでいる声を削除", width=170, height=36, corner_radius=18,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            state="disabled",
            command=self._delete_vc_ref)
        self.ref_del_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.ref_del_btn, 13, "bold"))
        self.ref_note_label = self._label(
            self.vc_note_panel,
            "スマホで録った自分の声（会話でも歌でも）も追加できます",
            11, "normal", SUB, wraplength=400)
        self.ref_note_label.pack(anchor="w", padx=14, pady=(0, 4))
        trow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        trow.pack(fill="x", padx=14, pady=1)
        self.trim_row = trow
        self._label(trow, "自分の歌声の前後の無音を切る", 13, "bold").pack(
            side="left", padx=(0, 8))
        self.trim_buttons = {}
        for tv, tl in ((True, "切る"), (False, "切らない")):
            b = ctk.CTkButton(trow, text=tl, width=76, height=34, corner_radius=17,
                              fg_color=BTN_BG, border_color=BTN_BORDER,
                              border_width=2,
                              command=lambda v=tv: self._set_vc_trim(v))
            b.pack(side="left", padx=3)
            self.trim_buttons[tv] = b
            self.fonts.append((b, 13, "bold"))
        strow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        strow.pack(fill="x", padx=14, pady=2)
        self.steps_row = strow
        self._label(strow, "速さ・きれいさ", 13, "bold").pack(
            side="left", padx=(0, 8))
        self.steps_buttons = {}
        for sv, sl in ((15, "速い"), (25, "標準"), (35, "きれい")):
            b = ctk.CTkButton(strow, text=sl, width=76, height=34, corner_radius=17,
                              fg_color=BTN_BG, border_color=BTN_BORDER,
                              border_width=2,
                              command=lambda v=sv: self._set_vc_steps(v))
            b.pack(side="left", padx=3)
            self.steps_buttons[sv] = b
            self.fonts.append((b, 13, "bold"))
        self.steps_note = self._label(
            self.vc_note_panel,
            "速い＝変換ステップ少なめで短時間／きれい＝じっくり高音質",
            11, "normal", SUB, wraplength=400)
        self.steps_note.pack(anchor="w", padx=14, pady=(0, 4))
        karow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        karow.pack(fill="x", padx=10, pady=1)
        self.keyauto_row = karow
        self._label(karow, "キーを声に自動で合わせる", 13, "bold").pack(
            side="left", padx=(0, 6))
        self.keyauto_buttons = {}
        for kv, kl in ((True, "合わせる"), (False, "合わせない")):
            b = ctk.CTkButton(karow, text=kl, width=88, height=34,
                              corner_radius=17,
                              fg_color=BTN_BG, border_color=BTN_BORDER,
                              border_width=2,
                              command=lambda v=kv: self._set_vc_keyauto(v))
            b.pack(side="left", padx=3)
            self.keyauto_buttons[kv] = b
            self.fonts.append((b, 13, "bold"))
        pcrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        pcrow.pack(fill="x", padx=10, pady=1)
        self._label(pcrow, "変換前にボーカルを整える", 13, "bold").pack(
            side="left", padx=(0, 6))
        self.preclean_buttons = {}
        for pv2, pl2 in ((True, "する"), (False, "しない")):
            b = ctk.CTkButton(pcrow, text=pl2, width=88, height=34,
                              corner_radius=17,
                              fg_color=BTN_BG, border_color=BTN_BORDER,
                              border_width=2,
                              command=lambda v=pv2:
                              self._set_vc_preclean(v))
            b.pack(side="left", padx=3)
            self.preclean_buttons[pv2] = b
            self.fonts.append((b, 13, "bold"))
        self._label(self.vc_note_panel,
                    "分離した歌声の残響とノイズを軽く取ってから変換します"
                    "（少し時間がかかります）",
                    11, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=14, pady=(0, 4))
        clrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        clrow.pack(fill="x", padx=10, pady=1)
        self._label(clrow, "録音をきれいにしてから変換", 13, "bold").pack(
            side="left", padx=(0, 6))
        self.clean_buttons = {}
        for cv2, cl2 in ((True, "する"), (False, "しない")):
            b = ctk.CTkButton(clrow, text=cl2, width=88, height=34,
                              corner_radius=17,
                              fg_color=BTN_BG, border_color=BTN_BORDER,
                              border_width=2,
                              command=lambda v=cv2: self._set_vc_clean(v))
            b.pack(side="left", padx=3)
            self.clean_buttons[cv2] = b
            self.fonts.append((b, 13, "bold"))
        self._label(self.vc_note_panel,
                    "「きれいに」は自分の歌声のときだけ（ノイズとこもりを軽くします）",
                    11, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=14, pady=(0, 4))
        wrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        wrow.pack(fill="x", padx=14, pady=2)
        self.whisper_row = wrow
        self._label(wrow, "歌詞の聞き取り", 13, "bold").pack(
            side="left", padx=(0, 8))
        self.whisper_buttons = {}
        for wv, wl, ww in (("normal", "通常", 76),
                           ("high", "高精度（少し遅い）", 168)):
            b = ctk.CTkButton(wrow, text=wl, width=ww, height=34,
                              corner_radius=17,
                              fg_color=BTN_BG, border_color=BTN_BORDER,
                              border_width=2,
                              command=lambda v=wv: self._set_whisper(v))
            b.pack(side="left", padx=3)
            self.whisper_buttons[wv] = b
            self.fonts.append((b, 13, "bold"))
        self.whisper_note = self._label(
            self.vc_note_panel,
            "歌い直し方式で歌詞を聞き取る精度です（声質変換には影響しません）",
            11, "normal", SUB, wraplength=400)
        self.whisper_note.pack(anchor="w", padx=14, pady=(0, 4))
        vcbtn_row = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        vcbtn_row.pack(anchor="w", padx=14, pady=(6, 12))
        self.vc_btn_row = vcbtn_row
        self.vc_preview_btn = ctk.CTkButton(
            vcbtn_row, text="▶ 冒頭30秒だけ試す", width=210,
            height=42, fg_color=BLUE, text_color=ACCENT_TEXT,
            hover_color=HOVER_BLUE, corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._vc_preview)
        self.vc_preview_btn.pack(side="left")
        self.fonts.append((self.vc_preview_btn, 15, "bold"))
        self.compare_btn = ctk.CTkButton(
            vcbtn_row, text="声を聴き比べ", width=170,
            height=42, fg_color=BTN_BG, text_color=TEXT,
            border_color=BTN_BORDER, border_width=2,
            hover_color=BORDER, corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._open_compare)
        self.compare_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.compare_btn, 15, "bold"))
        # height=1: 空の CTkFrame は既定で高さ200を要求してしまい、
        # パネル全体を押し下げて下の項目を潰すため (実測で判明)。
        # 結果の行が入れば propagation で必要な分だけ広がる。
        self.compare_results = ctk.CTkFrame(self.vc_note_panel,
                                            fg_color=PANEL2, height=1)
        self.compare_results.pack(fill="x", padx=14, pady=(0, 10))
        self.compare_rows = []

        # --- テキスト読み上げ (学習モデル RVC のときだけ出す) ---
        self.tts_panel = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        self.tts_panel.pack(fill="x", padx=14, pady=(2, 8))
        self._label(self.tts_panel, "テキスト読み上げ", 15, "bold").pack(
            anchor="w", pady=(0, 2))
        self.tts_box = ctk.CTkTextbox(self.tts_panel, height=40,
                                      corner_radius=16,
                                      fg_color=ENTRY_BG,
                                      border_color=BTN_BORDER,
                                      border_width=2)
        self.tts_box.pack(fill="x", pady=(0, 6))
        self.fonts.append((self.tts_box, 13, "normal"))
        if self.settings.get("tts_text"):
            self.tts_box.insert("1.0", self.settings["tts_text"])
        tts_btn_row = ctk.CTkFrame(self.tts_panel, fg_color=PANEL2)
        tts_btn_row.pack(anchor="w")
        self.tts_btn = ctk.CTkButton(
            tts_btn_row, text="▶ 読み上げる", width=210,
            height=42, fg_color=BLUE, text_color=ACCENT_TEXT,
            hover_color=HOVER_BLUE, corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._start_tts)
        self.tts_btn.pack(side="left")
        self.fonts.append((self.tts_btn, 15, "bold"))
        self.tts_note = self._label(
            self.tts_panel, "書いた文章を、学習した声で読み上げます",
            11, "normal", SUB, wraplength=400)
        self.tts_note.pack(anchor="w", pady=(4, 0))

        # --- 右: リアルタイム編集 ---
        prev = ctk.CTkFrame(col_c, fg_color=PANEL2, border_color=BORDER,
                            border_width=2, corner_radius=24)
        # 2026-11-27: 「リアルタイム編集」は Suzu の指示で GUI から削除。
        # パネルは生成するが二度と表示しない (エンジン側は到達不能で残置)。
        # v1.6.4: rt_panel の名前は新しいリアルタイム変換パネルが使う。
        self.sep_preview_panel = prev
        self._label(prev, "リアルタイム編集", 17, "bold").pack(
            anchor="w", padx=14, pady=(12, 2))
        self.rt_desc = self._label(
            prev, "試聴をはじめると、冒頭30秒で声と音楽を分けて試せます。下のミキサーでバランスを調整して、決まったら「この設定で出力」で全体を分離します（バランスも反映されます）",
            12, "normal", SUB, wraplength=400)
        self.rt_desc.pack(anchor="w", padx=14)
        prow = ctk.CTkFrame(prev, fg_color=PANEL2)
        prow.pack(fill="x", padx=14, pady=(8, 12))
        self.preview_btn = ctk.CTkButton(
            prow, text="▶ 試聴", width=110, height=44, fg_color=BLUE,
            text_color=ACCENT_TEXT, hover_color=HOVER_BLUE, corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"), command=self._preview)
        self.preview_btn.pack(side="left", padx=(0, 4))
        self.stop_btn = ctk.CTkButton(
            prow, text="⏹ 停止", width=88, height=44, corner_radius=20, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=2, command=self._stop_sound)
        self.stop_btn.pack(side="left", padx=(0, 4))
        self.finalize_btn = ctk.CTkButton(
            prow, text="この設定で出力", width=140, height=44, corner_radius=20, fg_color=GREEN,
            text_color="#10301D",
            font=ctk.CTkFont(size=15, weight="bold"), command=self._start)
        self.finalize_btn.pack(side="left")
        self.fonts += [(self.preview_btn, 15, "bold"), (self.stop_btn, 15, "bold"),
                       (self.finalize_btn, 15, "bold")]

        # --- 右: 分離ミキサー (分離が終わると出てくる) ---
        self.mixer = ctk.CTkFrame(col_c, fg_color=PANEL2, border_color=BORDER,
                                  border_width=2, corner_radius=24)
        self._label(self.mixer, "声と伴奏のバランス", 17, "bold").pack(
            anchor="w", padx=14, pady=(12, 2))
        self._label(self.mixer, "スライダーを動かすと、すぐにそのバランスで鳴り直します（ループ再生）",
                    12, "normal", SUB, wraplength=400).pack(anchor="w", padx=14)
        vrow = ctk.CTkFrame(self.mixer, fg_color=PANEL2)
        vrow.pack(fill="x", padx=14, pady=(8, 2))
        self._label(vrow, "声", 15, "bold").pack(side="left", padx=(0, 10))
        self.vocal_val = self._label(vrow, "100%", 15, "bold", ACCENT)
        self.vocal_val.pack(side="right")
        self.vocal_slider = ctk.CTkSlider(
            vrow, from_=0, to=100, number_of_steps=100,
            corner_radius=8, progress_color=ACCENT, button_color=ACCENT,
            button_hover_color=HOVER_BLUE,
            command=lambda v: (self.vocal_val.configure(
                text=f"{int(float(v))}%"), self._schedule_mix()))
        self.vocal_slider.set(100)
        self.vocal_slider.pack(side="left", fill="x", expand=True)
        arow = ctk.CTkFrame(self.mixer, fg_color=PANEL2)
        arow.pack(fill="x", padx=14, pady=2)
        self._label(arow, "伴奏", 15, "bold").pack(side="left", padx=(0, 10))
        self.accomp_val = self._label(arow, "100%", 15, "bold", ACCENT)
        self.accomp_val.pack(side="right")
        self.accomp_slider = ctk.CTkSlider(
            arow, from_=0, to=100, number_of_steps=100,
            corner_radius=8, progress_color=ACCENT, button_color=ACCENT,
            button_hover_color=HOVER_BLUE,
            command=lambda v: (self.accomp_val.configure(
                text=f"{int(float(v))}%"), self._schedule_mix()))
        self.accomp_slider.set(100)
        self.accomp_slider.pack(side="left", fill="x", expand=True)
        mrow = ctk.CTkFrame(self.mixer, fg_color=PANEL2)
        mrow.pack(fill="x", padx=14, pady=(8, 12))
        self.mix_play_btn = ctk.CTkButton(
            mrow, text="▶ ミックスを聴く", width=160, height=44, fg_color=BLUE,
            text_color=ACCENT_TEXT, hover_color=HOVER_BLUE, corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"), command=self._mix_preview)
        self.mix_play_btn.pack(side="left", padx=(0, 6))
        self.mix_save_btn = ctk.CTkButton(
            mrow, text="このバランスで保存", width=180, height=44, corner_radius=20,
            fg_color=GREEN, text_color=GREEN_TEXT,
            font=ctk.CTkFont(size=15, weight="bold"), command=self._mix_save)
        self.mix_save_btn.pack(side="left")
        self.fonts += [(self.mix_play_btn, 15, "bold"),
                       (self.mix_save_btn, 15, "bold")]
        # 最初は隠す (分離完了で表示)

        # --- 右: モデル学習 (学習モードのときだけ出す) ---
        if THEME == "mod":
            self._build_train_mod(col_c)
        else:
            self.train_panel = ctk.CTkFrame(col_c, fg_color=PANEL2,
                                            border_color=BORDER,
                                            border_width=2, corner_radius=24)
            self._label(self.train_panel, "声のモデルを学習する", 17,
                        "bold").pack(anchor="w", padx=14, pady=(12, 2))
            self._label(
                self.train_panel,
                "上で選んだファイル（歌声でも会話でもOK）を素材にして、その声の学習モデルを作ります。学習には時間がかかります（10分の素材で30分くらい）。できたモデルは「声を変えて歌わせる」で選べるようになります。",
                12, "normal", SUB, wraplength=400).pack(
                anchor="w", padx=14, pady=(0, 6))
            nrow = ctk.CTkFrame(self.train_panel, fg_color=PANEL2)
            nrow.pack(fill="x", padx=14, pady=2)
            self._label(nrow, "モデルの名前（日本語OK）", 13, "bold").pack(
                anchor="w", pady=(0, 3))
            self.train_name_entry = ctk.CTkEntry(
                nrow, height=38, corner_radius=16, fg_color=ENTRY_BG,
                border_color=BTN_BORDER, border_width=2,
                placeholder_text="例: テスト声 / myvoice1")
            self.train_name_entry.pack(fill="x")
            self.fonts.append((self.train_name_entry, 14, "normal"))
            grow = ctk.CTkFrame(self.train_panel, fg_color=PANEL2)
            grow.pack(fill="x", padx=14, pady=2)
            self._label(grow, "素材の声はどっち？", 13, "bold").pack(
                anchor="w", pady=(0, 3))
            gbtns = ctk.CTkFrame(grow, fg_color=PANEL2)
            gbtns.pack(fill="x")
            self.train_gender_buttons = {}
            for gv, gl in (("female", "女性"), ("male", "男性")):
                b = ctk.CTkButton(gbtns, text=gl, width=110, height=36,
                                  corner_radius=18,
                                  fg_color=BTN_BG, border_color=BTN_BORDER,
                                  border_width=2,
                                  command=lambda v=gv: self._set_train_gender(v))
                b.pack(side="left", padx=3)
                self.train_gender_buttons[gv] = b
                self.fonts.append((b, 14, "bold"))
            lrow = ctk.CTkFrame(self.train_panel, fg_color=PANEL2)
            lrow.pack(fill="x", padx=14, pady=2)
            self._label(lrow, "学習の長さ", 13, "bold").pack(
                anchor="w", pady=(0, 3))
            lbtns = ctk.CTkFrame(lrow, fg_color=PANEL2)
            lbtns.pack(fill="x")
            self.train_epochs_buttons = {}
            for ev, el in ((100, "速い"), (150, "標準")):
                b = ctk.CTkButton(lbtns, text=el, width=110, height=36,
                                  corner_radius=18,
                                  fg_color=BTN_BG, border_color=BTN_BORDER,
                                  border_width=2,
                                  command=lambda v=ev: self._set_train_epochs(v))
                b.pack(side="left", padx=3)
                self.train_epochs_buttons[ev] = b
                self.fonts.append((b, 14, "bold"))
            self.train_note = self._label(
                self.train_panel, "", 11, "normal", SUB, wraplength=400)
            self.train_note.pack(anchor="w", padx=14, pady=(6, 0))
            self.train_check_label = self._label(
                self.train_panel, "", 11, "normal", SUB, wraplength=400)
            self.train_check_label.pack(anchor="w", padx=14, pady=(2, 12))

        # --- 右: リアルタイム変換 (v1.6.4、リアルタイム変換モード時) ---
        if THEME == "mod":
            self._build_rt_mod(col_c)
            self._build_record_mod(col_c)
            self._build_settings_panel(col_c)
        else:
            self.rt_panel = ctk.CTkFrame(col_c, fg_color=PANEL2,
                                         border_color=BORDER,
                                         border_width=2, corner_radius=24)
            self._label(self.rt_panel, "リアルタイム変換", 17,
                        "bold").pack(anchor="w", padx=14, pady=(12, 2))
            self._label(
                self.rt_panel,
                "マイクの声を、選んだモデルにその場で変換して出力デバイスへ流します。Discordで使うときは、出力に「CABLE Input」を選んで、Discord側のマイクを「CABLE Output」にしてね。",
                12, "normal", SUB, wraplength=880).pack(
                anchor="w", padx=14, pady=(0, 6))

            # v1.6.5 UI見直し: パネル内を2列にして縦の長さを半分にする
            # (左=デバイス系、右=スライダー系、下段=状態と開始ボタン)
            rt_cols = ctk.CTkFrame(self.rt_panel, fg_color=PANEL2)
            # padx を空けないと内側の列が外枠のボーダー (縦ライン) に
            # かぶって消してしまう (2026-11-30 Suzu 指摘)
            rt_cols.pack(fill="x", padx=6)
            rt_left = ctk.CTkFrame(rt_cols, fg_color=PANEL2, width=480)
            rt_left.pack(side="left", fill="y")
            rt_left.pack_propagate(False)
            rt_right = ctk.CTkFrame(rt_cols, fg_color=PANEL2)
            rt_right.pack(side="left", fill="both", expand=True)

            def _rt_row(title, parent=None):
                f = ctk.CTkFrame(parent or self.rt_panel, fg_color=PANEL2)
                f.pack(fill="x", padx=14, pady=2)
                self._label(f, title, 13, "bold").pack(anchor="w",
                                                       pady=(0, 3))
                return f

            mrow = _rt_row("声のモデル", rt_left)
            mline = ctk.CTkFrame(mrow, fg_color=PANEL2)
            mline.pack(fill="x")
            _rt_displays = [m["display"] for m in self.rvc_models]
            self.rt_model_menu = ctk.CTkOptionMenu(
                mline, values=_rt_displays or ["（モデルがありません）"],
                width=300, height=36,
                corner_radius=16, fg_color=ENTRY_BG, button_color=BTN_BG,
                command=self._rt_set_model)
            self.rt_model_menu.pack(side="left")
            _cur = next((m["display"] for m in self.rvc_models
                         if m["name"] == self.rt_model), None)
            if _cur:
                self.rt_model_menu.set(_cur)
            self.fonts.append((self.rt_model_menu, 13, "normal"))
            self.rt_folder_btn = ctk.CTkButton(
                mline, text="参照", width=110, height=36,
                corner_radius=16, fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=2,
                command=lambda: self._pick_rvc_model("rt"))
            self.rt_folder_btn.pack(side="left", padx=(8, 0))
            self.fonts.append((self.rt_folder_btn, 12, "bold"))

            drow = _rt_row("マイク（入力デバイス）", rt_left)
            self.rt_in_menu = ctk.CTkOptionMenu(
                drow, values=["（読み込み中…）"], width=380, height=36,
                corner_radius=16, fg_color=ENTRY_BG, button_color=BTN_BG,
                command=lambda v: self._rt_set_dev("in", v))
            self.rt_in_menu.pack(fill="x")
            self.fonts.append((self.rt_in_menu, 12, "normal"))
            orow = _rt_row("出力デバイス", rt_left)
            self.rt_out_menu = ctk.CTkOptionMenu(
                orow, values=["（読み込み中…）"], width=380, height=36,
                corner_radius=16, fg_color=ENTRY_BG, button_color=BTN_BG,
                command=lambda v: self._rt_set_dev("out", v))
            self.rt_out_menu.pack(fill="x")
            self.fonts.append((self.rt_out_menu, 12, "normal"))
            monrow = _rt_row("モニター（自分の耳で聞く出力・任意）", rt_left)
            mrow2 = ctk.CTkFrame(monrow, fg_color=PANEL2)
            mrow2.pack(fill="x")
            self.rt_mon_menu = ctk.CTkOptionMenu(
                mrow2, values=["なし"], width=270, height=36,
                corner_radius=16, fg_color=ENTRY_BG, button_color=BTN_BG,
                command=lambda v: self._rt_set_dev("mon", v))
            self.rt_mon_menu.pack(side="left")
            self.fonts.append((self.rt_mon_menu, 12, "normal"))
            self.rt_dev_btn = ctk.CTkButton(
                mrow2, text="デバイス更新", width=110, height=36,
                corner_radius=16, fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=2, command=self._rt_refresh_devices)
            self.rt_dev_btn.pack(side="left", padx=(8, 0))
            self.fonts.append((self.rt_dev_btn, 12, "bold"))

            lrow = _rt_row("入力レベル", rt_left)
            lline = ctk.CTkFrame(lrow, fg_color=PANEL2)
            lline.pack(fill="x")
            self.rt_level_bar = ctk.CTkProgressBar(
                lline, width=280, height=10, corner_radius=5,
                progress_color=ACCENT, fg_color=ENTRY_BG)
            self.rt_level_bar.set(0)
            self.rt_level_bar.pack(side="left")
            self.rt_level_label = self._label(lline, "--- dB", 12, "bold")
            self.rt_level_label.pack(side="left", padx=(10, 0))

            def _rt_slider(title, from_, to, steps, val, cmd, fmt):
                f = _rt_row(title, rt_right)
                line = ctk.CTkFrame(f, fg_color=PANEL2)
                line.pack(fill="x")
                s = ctk.CTkSlider(line, from_=from_, to=to,
                                  number_of_steps=steps, width=280,
                                  progress_color=ACCENT, button_color=ACCENT,
                                  command=cmd)
                s.set(val)
                s.pack(side="left")
                lab = self._label(line, fmt(val), 13, "bold")
                lab.pack(side="left", padx=(10, 0))
                return s, lab

            self.rt_pitch_slider, self.rt_pitch_label = _rt_slider(
                "ピッチ（声の高さ）", -12, 12, 24, self.rt_pitch,
                self._rt_set_pitch, lambda v: f"{int(round(v)):+d}")
            self.rt_index_slider, self.rt_index_label = _rt_slider(
                "Index率（モデルの声の濃さ）", 0, 1, 20, self.rt_index_rate,
                self._rt_set_index_rate, lambda v: f"{float(v):.2f}")
            self.rt_protect_slider, self.rt_protect_label = _rt_slider(
                "Protect（子音の保護・小さいほど変換が強い）", 0, 0.5, 50,
                self.rt_protect, self._rt_set_protect,
                lambda v: f"{float(v):.2f}")
            self.rt_gate_slider, self.rt_gate_label = _rt_slider(
                "ノイズゲート（小さい音を変換しない）", -60, -20, 40,
                self.rt_gate, self._rt_set_gate,
                lambda v: f"{int(round(v))} dB")

            brow = _rt_row("ブロック長（小さいほど遅延が小さい）", rt_right)
            bbtns = ctk.CTkFrame(brow, fg_color=PANEL2)
            bbtns.pack(fill="x")
            self.rt_block_buttons = {}
            for bv, bl in ((0.15, "速い"), (0.25, "標準"), (0.4, "安定")):
                b = ctk.CTkButton(bbtns, text=bl, width=110, height=36,
                                  corner_radius=18, fg_color=BTN_BG,
                                  border_color=BTN_BORDER, border_width=2,
                                  command=lambda v=bv: self._rt_set_block(v))
                b.pack(side="left", padx=3)
                self.rt_block_buttons[bv] = b
                self.fonts.append((b, 14, "bold"))
            self._rt_set_block(self.rt_block)

            drow2 = _rt_row("処理デバイス（変更は次回の変換開始から）", rt_right)
            dbtns = ctk.CTkFrame(drow2, fg_color=PANEL2)
            dbtns.pack(fill="x")
            self.rt_device_buttons = {}
            for dv, dl in (("cuda", "GPU（速い）"), ("cpu", "CPU")):
                b = ctk.CTkButton(dbtns, text=dl, width=110, height=36,
                                  corner_radius=18, fg_color=BTN_BG,
                                  border_color=BTN_BORDER, border_width=2,
                                  command=lambda v=dv: self._rt_set_device(v))
                b.pack(side="left", padx=3)
                self.rt_device_buttons[dv] = b
                self.fonts.append((b, 14, "bold"))
            self._rt_set_device(self.process_device)
            self._rt_apply_profile()

            byrow = _rt_row("声の出し方（変換中でも切替できます）", rt_right)
            self.rt_bypass_btn = ctk.CTkButton(
                byrow, text="素の声に切替（変換しない）", width=300,
                height=36, corner_radius=16, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=2,
                command=self._rt_toggle_bypass, state="disabled")
            self.rt_bypass_btn.pack(anchor="w")
            self.fonts.append((self.rt_bypass_btn, 12, "bold"))

            prow = ctk.CTkFrame(self.rt_panel, fg_color=PANEL2)
            prow.pack(fill="x", padx=14, pady=(6, 0))
            self._label(prow, "ボイスプリセット", 13, "bold").pack(
                side="left")
            self.rt_preset_btns = ctk.CTkFrame(prow, fg_color=PANEL2)
            self.rt_preset_btns.pack(side="left", padx=(10, 0))
            self.rt_preset_save_btn = ctk.CTkButton(
                prow, text="＋ 今の設定を保存", width=150, height=32,
                corner_radius=16, fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=2, command=self._rt_preset_save)
            self.rt_preset_save_btn.pack(side="right")
            self.fonts.append((self.rt_preset_save_btn, 12, "bold"))
            self.rt_preset_manage_btn = ctk.CTkButton(
                prow, text="管理", width=70, height=32,
                corner_radius=16, fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=2, command=self._rt_presets_manage)
            self.rt_preset_manage_btn.pack(side="right", padx=(0, 8))
            self.fonts.append((self.rt_preset_manage_btn, 12, "bold"))
            self._rt_preset_refresh_btns()

            self.rt_status_label = self._label(
                self.rt_panel, "待機中", 13, "bold", SUB, wraplength=880)
            self.rt_status_label.pack(anchor="w", padx=14, pady=(8, 2))
            self.rt_note = self._label(
                self.rt_panel, "", 11, "normal", SUB, wraplength=880)
            self.rt_note.pack(anchor="w", padx=14, pady=(0, 12))

    def _mod_compactify(self):
        """既存パネル群を一括でフラット＆高密度化する (MOD移行)。
        RTパネルは専用ビルダーで作り込み済みなので対象外。"""
        def walk(w):
            for child in w.winfo_children():
                if getattr(self, "rt_panel", None) is child:
                    continue
                try:
                    if isinstance(child, ctk.CTkButton):
                        child.configure(corner_radius=0,
                                        border_width=1)
                        if child.cget("height") > 26:
                            child.configure(height=26)
                    elif isinstance(child, ctk.CTkOptionMenu):
                        child.configure(corner_radius=0)
                        if child.cget("height") > 26:
                            child.configure(height=26)
                    elif isinstance(child, (ctk.CTkEntry,
                                            ctk.CTkTextbox,
                                            ctk.CTkCheckBox,
                                            ctk.CTkRadioButton)):
                        child.configure(corner_radius=0)
                    elif isinstance(child, ctk.CTkSlider):
                        child.configure(height=10)
                    elif isinstance(child, ctk.CTkProgressBar):
                        child.configure(corner_radius=0)
                    elif isinstance(child, ctk.CTkFrame):
                        child.configure(corner_radius=0)
                except Exception:
                    pass
                try:
                    info = child.pack_info()
                    if info:
                        kw = {}
                        for k in ("pady", "padx"):
                            v = info.get(k)
                            if isinstance(v, tuple):
                                kw[k] = (min(v[0], 3), min(v[1], 3))
                            elif isinstance(v, int) and v > 3:
                                kw[k] = 3
                        if kw:
                            child.pack_configure(**kw)
                except Exception:
                    pass
                walk(child)
        for root in (self.center_col_b, self.right_col,
                     self.drop_frame):
            try:
                walk(root)
            except Exception:
                pass

    def _mod_portrait(self):
        """ファイル系モードも縦長に: 左列 (カスタム設定) を上積みに
        できるよう伝播を有効化し、ラベルの折り返し幅を合わせる。"""
        try:
            self.center_col_b.pack_propagate(True)
            self.center_col_b.configure(width=10)
        except Exception:
            pass

        def wrap_fix(w):
            for child in w.winfo_children():
                try:
                    if isinstance(child, ctk.CTkLabel):
                        wl = child.cget("wraplength")
                        if wl and int(wl) > 430:
                            child.configure(wraplength=430)
                except Exception:
                    pass
                wrap_fix(child)
        for root in (self.center_col_b, self.right_col):
            try:
                wrap_fix(root)
            except Exception:
                pass

    # ---------- MOD 枠なし窓の操作 ----------
    _DRAG_BLOCK = ()

    def _mod_drag_maybe(self, e):
        """空白部分のクリックならウィンドウ移動を開始する。
        ボタン/スライダー等の操作部品の上では開始しない。"""
        try:
            import customtkinter as _ctk
            blocked = (_ctk.CTkButton, _ctk.CTkSlider,
                       _ctk.CTkEntry, _ctk.CTkOptionMenu,
                       _ctk.CTkCheckBox, _ctk.CTkRadioButton,
                       _ctk.CTkSwitch, _ctk.CTkTextbox,
                       _ctk.CTkSegmentedButton, _ctk.CTkScrollbar)
            w = e.widget
            depth = 0
            while w is not None and depth < 8:
                if getattr(w, "_no_drag", False):
                    return
                if isinstance(w, blocked):
                    return
                if w is getattr(self, "drop_frame", None):
                    return
                w = getattr(w, "master", None)
                depth += 1
            self._blank_drag = True
            self._mod_drag_start(e)
        except Exception:
            pass

    def _mod_drag_motion(self, e):
        if getattr(self, "_blank_drag", False):
            self._mod_drag_move(e)

    def _mod_drag_end(self, e):
        self._blank_drag = False

    def _mod_drag_start(self, e):
        try:
            self._drag_dx = e.x_root - self.winfo_x()
            self._drag_dy = e.y_root - self.winfo_y()
        except Exception:
            self._drag_dx = self._drag_dy = 0

    def _mod_drag_move(self, e):
        try:
            x = e.x_root - self._drag_dx
            y = e.y_root - self._drag_dy
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            x = max(0, min(sw - self.winfo_width(), x))
            y = max(0, min(sh - 60, y))
            self.geometry(f"+{x}+{y}")
        except Exception:
            pass

    def _ensure_taskbar_icon(self):
        """枠なし窓でもタスクバーにアイコンを出す (WS_EX_APPWINDOW)。"""
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            if not hwnd:
                hwnd = self.winfo_id()
            GWL_EXSTYLE = -20
            WS_EX_APPWINDOW = 0x00040000
            WS_EX_TOOLWINDOW = 0x00000080
            get = ctypes.windll.user32.GetWindowLongPtrW
            set_ = ctypes.windll.user32.SetWindowLongPtrW
            style = get(hwnd, GWL_EXSTYLE)
            style = (style | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
            set_(hwnd, GWL_EXSTYLE, style)
            ctypes.windll.user32.SetWindowPos(
                hwnd, 0, 0, 0, 0, 0, 0x0027)  # NOMOVE|NOSIZE|NOZORDER|FRAMECHANGED
        except Exception:
            pass

    def _toggle_menu_visible(self):
        """ホットキーでウィンドウの表示/非表示を切り替える。"""
        try:
            if self.winfo_viewable():
                self.withdraw()
            else:
                self.deiconify()
                self.lift()
                self.focus_force()
        except Exception:
            pass

    def _mod_minimize(self):
        try:
            self.overrideredirect(False)
            self.iconify()
            self.after(300, lambda: self.bind(
                "<Map>", self._mod_on_restore))
        except Exception:
            pass

    def _mod_on_restore(self, event=None):
        try:
            self.unbind("<Map>")
            self.overrideredirect(True)
            self.after(50, self._ensure_taskbar_icon)
        except Exception:
            pass

    def _build_mod_header(self):
        """MODテーマ用タイトル帯 (モックアップv2準拠)。"""
        strip = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0,
                             height=34)
        strip.pack(fill="x")
        strip.pack_propagate(False)
        _title_lbl = self._label(strip, "VOXFORGE", 16, "bold")
        _title_lbl.pack(side="left", padx=(12, 0), pady=6)
        self._label(strip, f"v{APP_VERSION}", 10, "normal",
                    SUB).pack(side="left", padx=(8, 0), pady=(16, 0))
        _x_btn = ctk.CTkButton(
            strip, text="✕", width=30, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._on_close)
        _x_btn.pack(side="right", padx=(0, 8), pady=6)
        self.fonts.append((_x_btn, 11, "bold"))
        _min_btn = ctk.CTkButton(
            strip, text="－", width=30, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._mod_minimize)
        _min_btn.pack(side="right", padx=(0, 4), pady=6)
        self.fonts.append((_min_btn, 11, "bold"))
        self.env_status_labels = {}
        _st_color = {"done": GREEN, "partial": STATUS_ORANGE,
                     "none": STATUS_RED}
        _st_short = {"engine": "分離", "seedvc": "キャラ歌唱",
                     "rvc": "RVC", "roformer": "高品質"}
        for g in reversed(SETUP_GROUPS):
            key = g["key"]
            try:
                st = _setup_group_state(g)
            except Exception:
                st = "none"
            lbl = self._label(strip, "● " + _st_short.get(key, key),
                              11, "bold", _st_color[st])
            lbl.pack(side="right", padx=(0, 6), pady=8)
            self.env_status_labels[key] = lbl
        for _w in (strip, _title_lbl):
            _w.bind("<Button-1>", self._mod_drag_start)
            _w.bind("<B1-Motion>", self._mod_drag_move)

    def _build_mod_footer(self):
        """MODテーマ用フッター (開始ボタン + ログ帯)。"""
        foot = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0)
        foot.pack(side="bottom", fill="x")
        srow = ctk.CTkFrame(foot, fg_color=PANEL)
        srow.pack(fill="x", padx=10, pady=(4, 0))
        self.start_btn = ctk.CTkButton(
            srow, text="変換スタート", height=28, corner_radius=0,
            fg_color=ACCENT, hover_color=HOVER_BLUE,
            text_color=ACCENT_TEXT,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._start)
        self.start_btn.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.start_btn, 15, "bold"))
        self.cancel_btn = ctk.CTkButton(
            srow, text="変換をやめる", width=100, height=28,
            corner_radius=0, fg_color="#4A3333",
            border_color="#C04545", border_width=1,
            state="disabled", command=self._cancel_job)
        self.cancel_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.cancel_btn, 12, "bold"))
        self.queue_btn = ctk.CTkButton(
            srow, text="キューに追加", width=104, height=28,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._enqueue_current)
        self.queue_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.queue_btn, 12, "bold"))
        lrow = ctk.CTkFrame(foot, fg_color=PANEL)
        lrow.pack(fill="x", padx=10, pady=(3, 0))
        self.status_label = self._label(lrow, "待機中", 12, "bold",
                                        ACCENT)
        self.status_label.pack(side="left")
        self.queue_label = self._label(lrow, "", 11, "normal", ACCENT)
        self.queue_label.pack(side="left", padx=(10, 0))
        self.queue_label.bind(
            "<Button-1>", lambda e: self._show_queue_dialog())
        self.retry_btn = ctk.CTkButton(
            lrow, text="もう一度試す", width=104, height=24,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._retry)
        self.retry_btn.pack(side="right", padx=(6, 0))
        self.retry_btn.pack_forget()
        self.fonts.append((self.retry_btn, 11, "bold"))
        self.job_report_btn = ctk.CTkButton(
            lrow, text="レポートを送る", width=104, height=24,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._send_last_error_report)
        self.job_report_btn.pack(side="right", padx=(6, 0))
        self.job_report_btn.pack_forget()
        self.fonts.append((self.job_report_btn, 11, "bold"))
        self.time_label = self._label(lrow, "", 11, "normal", SUB)
        self.time_label.pack(side="right")
        self.progress_pct = self._label(lrow, "0%", 11, "bold",
                                        SUB)
        self.progress_pct.pack(side="right", padx=(8, 0))
        self.progress = ctk.CTkProgressBar(
            foot, height=6, corner_radius=0, progress_color=ACCENT,
            fg_color=ENTRY_BG)
        self.progress.set(0)
        self.progress.pack(fill="x", padx=10, pady=(2, 0))
        prow = ctk.CTkFrame(foot, fg_color=PANEL)
        self.result_row = prow
        self.result_label = self._label(prow, "", 11, "normal", SUB,
                                        wraplength=540)
        self.result_label.pack(side="left")
        # prow (結果の行) は、結果テキストが入った時だけ
        # DONE ハンドラ側のフックで pack される

    def _mod_list_helpers(self, P):
        """MODリスト行パネル用の小さな部品セット。"""
        def hair():
            ctk.CTkFrame(P, fg_color=BORDER, height=1).pack(
                fill="x", padx=8, pady=2)

        def row(label):
            f = ctk.CTkFrame(P, fg_color=PANEL)
            f.pack(fill="x", padx=10, pady=2)
            self._label(f, label, 12, "bold").pack(side="left")
            r = ctk.CTkFrame(f, fg_color=PANEL)
            r.pack(side="right")
            return r

        def chips(parent, items, cmd, w=64):
            btns = {}
            for v, t in items:
                b = ctk.CTkButton(
                    parent, text=t, width=w, height=22,
                    corner_radius=0, fg_color=BTN_BG,
                    hover_color="#2A3644", text_color=TEXT,
                    border_color=BTN_BORDER, border_width=1,
                    command=lambda vv=v: cmd(vv))
                b.pack(side="left", padx=2)
                btns[v] = b
                self.fonts.append((b, 11, "bold"))
            return btns

        return hair, row, chips

    def _build_custom_mod(self, col_b):
        """MOD用カスタム設定: RTと同じリスト行形式。"""
        P = ctk.CTkFrame(col_b, fg_color=PANEL, corner_radius=0,
                         border_color=BORDER, border_width=1)
        P.pack(fill="x")
        self.custom_panel = P
        hair, row, chips = self._mod_list_helpers(P)
        self._label(P, "カスタム設定", 13, "bold",
                    ACCENT).pack(anchor="w", padx=10, pady=(6, 2))
        hair()
        r = row("保存形式")
        self.fmt_buttons = chips(
            r, (("mp3", "MP3"), ("wav", "WAV"),
                ("flac", "FLAC")), self._set_fmt, w=58)
        self.fmt_note = self._label(P, "", 10, "normal", SUB,
                                    wraplength=420)
        self.fmt_note.pack(anchor="w", padx=10, pady=(0, 2))
        # 動画入力の出力選択 (入力が動画の時だけ表示)
        self.video_out_box = ctk.CTkFrame(P, fg_color=PANEL)
        _vb = self.video_out_box
        ctk.CTkFrame(_vb, fg_color=BORDER, height=1).pack(
            fill="x", padx=8, pady=2)
        _vf = ctk.CTkFrame(_vb, fg_color=PANEL)
        _vf.pack(fill="x", padx=10, pady=2)
        self._label(_vf, "動画入力の出力", 12, "bold").pack(
            side="left")
        _vr = ctk.CTkFrame(_vf, fg_color=PANEL)
        _vr.pack(side="right")
        self.video_out_buttons = chips(
            _vr, (("audio", "音声のみ"), ("video", "動画のみ"),
                  ("both", "両方")),
            self._set_video_out_mode, w=64)
        self._set_video_out_mode(self.video_out_mode)
        _vb.pack(fill="x", padx=2)
        self._update_video_out_visibility()
        hair()
        r = row("伴奏の原キー")
        self.accomp_key_buttons = chips(
            r, (("keep", "維持"), ("auto", "オート")),
            self._set_accomp_key_mode, w=76)
        self._label(
            P,
            "歌わせる時、維持は伴奏を移調しません。"
            "オートは声に合わせて伴奏も調整します",
            10, "normal", SUB, wraplength=420).pack(
                anchor="w", padx=10, pady=(0, 4))
        # 分離オプション試作 (2026-12-14): 音声分離モードでだけ表示
        self.sep_clean_box = ctk.CTkFrame(P, fg_color=PANEL)
        _box = self.sep_clean_box
        ctk.CTkFrame(_box, fg_color=BORDER, height=1).pack(
            fill="x", padx=8, pady=2)
        for _lab, _items, _cmd, _attr in (
                ("エコー消し（試作）",
                 ((0, "なし"), (1, "弱め"), (2, "強め")),
                 self._set_sep_echo, "sep_echo_buttons"),
                ("合いの手消し（試作）",
                 ((0, "なし"), (1, "あり")),
                 self._set_sep_backing, "sep_backing_buttons")):
            _f = ctk.CTkFrame(_box, fg_color=PANEL)
            _f.pack(fill="x", padx=10, pady=2)
            self._label(_f, _lab, 12, "bold").pack(side="left")
            _r = ctk.CTkFrame(_f, fg_color=PANEL)
            _r.pack(side="right")
            setattr(self, _attr, chips(_r, _items, _cmd, w=58))
        self._label(
            _box,
            "音声分離のボーカルに効きます。整えたボーカルも"
            "別ファイルで出るので聴き比べできます"
            "（その分、処理時間は増えます）",
            10, "normal", SUB, wraplength=420).pack(
                anchor="w", padx=10, pady=(0, 4))
        # 変換元の選択 (現行コードでは常に非表示だが、参照に備えて
        # 属性だけは通常版と同じに作っておく)
        self.vc_row = ctk.CTkFrame(P, fg_color=PANEL)
        vr = ctk.CTkFrame(self.vc_row, fg_color=PANEL)
        vr.pack(fill="x", padx=10, pady=2)
        self._label(vr, "どっちを変換する？", 12, "bold").pack(
            side="left")
        vrr = ctk.CTkFrame(vr, fg_color=PANEL)
        vrr.pack(side="right")
        self.vc_buttons = chips(
            vrr, (("song", "元の曲"), ("own", "自分の歌声")),
            self._set_vc_source, w=84)
        self.vc_source_note = self._label(
            self.vc_row, "曲の中の歌声だけ、選んだ声に変えます",
            10, "normal", SUB)
        self.vc_source_note.pack(anchor="w", padx=10, pady=(0, 2))

    def _build_train_mod(self, col_c):
        """MOD用学習パネル: RTと同じリスト行形式。"""
        P = ctk.CTkFrame(col_c, fg_color=PANEL, corner_radius=0,
                         border_color=BORDER, border_width=1)
        self.train_panel = P
        hair, row, chips = self._mod_list_helpers(P)
        self._label(P, "声のモデルを学習する", 13, "bold").pack(
            anchor="w", padx=10, pady=(6, 2))
        self._label(
            P,
            "上で選んだファイル（歌声でも会話でもOK）を素材に"
            "して、その声の学習モデルを作ります。学習には時間が"
            "かかります（10分の素材で30分くらい）。できたモデル"
            "は「歌わせる」で選べるようになります。",
            11, "normal", SUB, wraplength=420).pack(
            anchor="w", padx=10, pady=(0, 4))
        hair()
        r = row("モデルの名前（日本語OK）")
        self.train_name_entry = ctk.CTkEntry(
            r, height=24, width=180, corner_radius=0,
            fg_color=ENTRY_BG, border_color=BTN_BORDER,
            border_width=1, placeholder_text="例: テスト声 / myvoice1")
        self.train_name_entry.pack(side="right")
        self.fonts.append((self.train_name_entry, 12, "normal"))
        hair()
        r = row("素材の声はどっち？")
        self.train_gender_buttons = chips(
            r, (("female", "女性"), ("male", "男性")),
            self._set_train_gender, w=64)
        hair()
        r = row("学習の長さ")
        self.train_epochs_buttons = chips(
            r, ((100, "速い"), (150, "標準")),
            self._set_train_epochs, w=64)
        hair()
        self.train_note = self._label(P, "", 11, "normal", SUB,
                                      wraplength=420)
        self.train_note.pack(anchor="w", padx=10, pady=(2, 0))
        self.train_check_label = self._label(
            P, "", 11, "normal", SUB, wraplength=420)
        self.train_check_label.pack(anchor="w", padx=10,
                                    pady=(2, 6))
        hair()
        crow = ctk.CTkFrame(P, fg_color=PANEL)
        crow.pack(fill="x", padx=10, pady=(2, 2))
        self.train_clean_btn = ctk.CTkButton(
            crow, text="素材をきれいにしてから学習", width=250,
            height=30, corner_radius=0, fg_color=BTN_BG,
            hover_color="#2A3644", text_color=TEXT,
            border_color=BTN_BORDER, border_width=1,
            command=self._clean_then_train)
        self.train_clean_btn.pack(side="left")
        self.fonts.append((self.train_clean_btn, 12, "bold"))
        self._label(P, "残響とノイズを取った素材で学習します"
                    "（元素材はそのまま残ります）",
                    10, "normal", SUB, wraplength=420).pack(
            anchor="w", padx=10, pady=(0, 6))

    def _set_topmost(self, on):
        """最前面表示の切替 (設定ビュー)。"""
        self.always_on_top = bool(on)
        self.settings["always_on_top"] = self.always_on_top
        try:
            # カット編集が開いている間はメインを最前面に
            # 固定しない (編集ウィンドウが裏に隠れるため)。
            # 閉じたときに _dlg_above_menu 側で戻る。
            _cw = getattr(self, "cut_win", None)
            if _cw is not None and _cw.winfo_exists():
                self.attributes("-topmost", False)
                _cw.attributes("-topmost", self.always_on_top)
            else:
                self.attributes("-topmost", self.always_on_top)
        except Exception:
            pass
        self._paint_topmost_chips()
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def _paint_topmost_chips(self):
        for v, b in getattr(self, "topmost_buttons", {}).items():
            on = (v == getattr(self, "always_on_top", False))
            try:
                b.configure(
                    fg_color=(ACCENT if on else BTN_BG),
                    text_color=("#04222B" if on else TEXT))
            except Exception:
                pass

    # ---------- 見た目 (v2.6.0) ----------
    def _ui_apply_globals(self):
        """見た目の設定をモジュール色定数へ反映する。
        すでに作られた部品は _ui_repaint で塗り替える。"""
        g = globals()
        if getattr(self, "ui_accent", ""):
            g["ACCENT"] = self.ui_accent
            g["BLUE"] = self.ui_accent
            g["HOVER_BLUE"] = _mix(self.ui_accent, "#FFFFFF", 0.35)
            g["SEL_BG"] = _mix(self.ui_accent, "#000000", 0.62)
            g["ACCENT_TEXT"] = _lum_text(self.ui_accent)
        self._ui_cur = {"bg": g["BG"], "accent": g["ACCENT"],
                        "sel": g["SEL_BG"], "hover": g["HOVER_BLUE"]}

    def _color_picker(self, parent, hexcolor, apply_fn):
        """カラーピッカー (色相環): 丸い色の輪 (角度=色相・中心からの
        距離=彩度) ＋右の明るさバー＋16進・RGB の数字入力。
        変更はデバウンスで apply_fn(hex) へ。"""
        import colorsys
        import math
        import tkinter as tk
        from PIL import Image, ImageTk
        try:
            _h = hexcolor.lstrip("#")
            _rgb = [int(_h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        except Exception:
            _rgb = [0.0, 0.75, 0.9]
        st = {"hsv": list(colorsys.rgb_to_hsv(*_rgb)),
              "job": None, "rjob": None, "busy": False}
        D, R, BW = 216, 98, 30
        C = D // 2
        wrap = ctk.CTkFrame(parent, fg_color=PANEL2)
        wrap.pack(anchor="w", padx=10, pady=(0, 2))
        top = ctk.CTkFrame(wrap, fg_color=PANEL2)
        top.pack(anchor="w")
        wheel = tk.Canvas(top, width=D, height=D, highlightthickness=0,
                          bg=PANEL2, cursor="crosshair")
        wheel.pack(side="left")
        bar = tk.Canvas(top, width=BW, height=D, highlightthickness=1,
                        highlightbackground=BTN_BORDER, bg="#000000",
                        cursor="crosshair")
        bar.pack(side="left", padx=(8, 0))
        prev = ctk.CTkFrame(top, width=40, height=D,
                            corner_radius=0, fg_color=hexcolor,
                            border_color=BTN_BORDER, border_width=1)
        prev.pack(side="left", padx=(8, 0))
        prev.pack_propagate(False)
        erow = ctk.CTkFrame(wrap, fg_color=PANEL2)
        erow.pack(anchor="w", pady=(6, 0))
        hexent = ctk.CTkEntry(erow, width=92, fg_color=ENTRY_BG,
                              border_color=BTN_BORDER, text_color=TEXT)
        self.fonts.append((hexent, 11, "normal"))
        hexent.pack(side="left")
        rents = {}
        for k, lab in (("r", "R"), ("g", "G"), ("b", "B")):
            self._label(erow, lab, 11, "bold", SUB).pack(
                side="left", padx=(8, 2))
            _e = ctk.CTkEntry(erow, width=46, fg_color=ENTRY_BG,
                              border_color=BTN_BORDER, text_color=TEXT)
            self.fonts.append((_e, 11, "normal"))
            _e.pack(side="left")
            rents[k] = _e

        _bg_rgb = tuple(int(PANEL2.lstrip("#")[i:i + 2], 16)
                        for i in (0, 2, 4))

        def _wheel_image():
            img = Image.new("RGB", (D, D), _bg_rgb)
            px = img.load()
            for y in range(D):
                dy = y - C
                for x in range(D):
                    dx = x - C
                    d = math.hypot(dx, dy)
                    if d <= R:
                        hh = (math.degrees(math.atan2(dy, dx))
                              % 360.0) / 360.0
                        r, g, b = colorsys.hsv_to_rgb(
                            hh, min(1.0, d / R), 1.0)
                        px[x, y] = (int(r * 255), int(g * 255),
                                    int(b * 255))
            return ImageTk.PhotoImage(img)

        def _bar_image():
            h, s, _v = st["hsv"]
            img = Image.new("RGB", (BW, D))
            px = img.load()
            for y in range(D):
                r, g, b = colorsys.hsv_to_rgb(
                    h, s, 1.0 - y / (D - 1))
                for x in range(BW):
                    px[x, y] = (int(r * 255), int(g * 255),
                                int(b * 255))
            return ImageTk.PhotoImage(img)

        st["wimg"] = _wheel_image()
        st["bimg"] = _bar_image()
        wheel.create_image(0, 0, anchor="nw", image=st["wimg"])
        barimg_id = bar.create_image(0, 0, anchor="nw",
                                     image=st["bimg"])
        wmark_o = wheel.create_oval(0, 0, 18, 18, outline="#FFFFFF",
                                    width=2)
        wmark = wheel.create_oval(2, 2, 16, 16, outline="#111111",
                                  width=2, fill=hexcolor)
        bmark = bar.create_oval(0, 0, 14, 14, outline="#FFFFFF",
                                width=2, fill=hexcolor)

        def _hex():
            r, g, b = colorsys.hsv_to_rgb(*st["hsv"])
            return "#%02X%02X%02X" % (int(round(r * 255)),
                                      int(round(g * 255)),
                                      int(round(b * 255)))

        def _markers():
            _h, _s, _v = st["hsv"]
            _ang = math.radians(_h * 360.0)
            _x = C + math.cos(_ang) * _s * R
            _y = C + math.sin(_ang) * _s * R
            wheel.coords(wmark_o, _x - 9, _y - 9, _x + 9, _y + 9)
            wheel.coords(wmark, _x - 7, _y - 7, _x + 7, _y + 7)
            _by = (1.0 - _v) * (D - 1)
            bar.coords(bmark, BW / 2 - 7, _by - 7,
                       BW / 2 + 7, _by + 7)

        def _sync_entries():
            hx = _hex()
            st["busy"] = True
            try:
                hexent.delete(0, "end")
                hexent.insert(0, hx)
                for k, val in (("r", int(hx[1:3], 16)),
                               ("g", int(hx[3:5], 16)),
                               ("b", int(hx[5:7], 16))):
                    rents[k].delete(0, "end")
                    rents[k].insert(0, str(val))
                prev.configure(fg_color=hx)
                try:
                    wheel.itemconfig(wmark, fill=hx)
                    bar.itemconfig(bmark, fill=hx)
                except Exception:
                    pass
            finally:
                st["busy"] = False

        def _fire():
            st["job"] = None
            apply_fn(_hex())

        def _schedule():
            if st["job"] is not None:
                try:
                    wrap.after_cancel(st["job"])
                except Exception:
                    pass
            st["job"] = wrap.after(400, _fire)

        def _regen_bar():
            st["rjob"] = None
            st["bimg"] = _bar_image()
            bar.itemconfig(barimg_id, image=st["bimg"])

        def _changed(regen=False):
            _markers()
            _sync_entries()
            _schedule()
            if regen:
                if st["rjob"] is not None:
                    try:
                        wrap.after_cancel(st["rjob"])
                    except Exception:
                        pass
                st["rjob"] = wrap.after(120, _regen_bar)

        def _wheel_press(e):
            dx, dy = e.x - C, e.y - C
            d = math.hypot(dx, dy)
            st["hsv"][0] = (math.degrees(math.atan2(dy, dx))
                            % 360.0) / 360.0
            st["hsv"][1] = min(1.0, d / R)
            _changed(regen=True)
            return "break"

        def _bar_press(e):
            st["hsv"][2] = min(1.0, max(0.0, 1.0 - e.y / (D - 1)))
            _changed()
            return "break"

        wheel._no_drag = True
        bar._no_drag = True
        wheel.bind("<Button-1>", _wheel_press)
        wheel.bind("<B1-Motion>", _wheel_press)
        bar.bind("<Button-1>", _bar_press)
        bar.bind("<B1-Motion>", _bar_press)

        def _commit_hex(*_a):
            if st["busy"]:
                return
            t = hexent.get().strip()
            try:
                if t.startswith("#"):
                    t = t[1:]
                if len(t) != 6:
                    raise ValueError
                _rgb2 = [int(t[i:i + 2], 16) / 255.0
                         for i in (0, 2, 4)]
                st["hsv"] = list(colorsys.rgb_to_hsv(*_rgb2))
                _changed(regen=True)
            except Exception:
                _sync_entries()

        def _commit_rgb(*_a):
            if st["busy"]:
                return
            try:
                _vals = []
                for k in ("r", "g", "b"):
                    _vals.append(min(255, max(
                        0, int(float(rents[k].get())))) / 255.0)
                st["hsv"] = list(colorsys.rgb_to_hsv(*_vals))
                _changed(regen=True)
            except Exception:
                _sync_entries()

        hexent.bind("<Return>", _commit_hex)
        hexent.bind("<FocusOut>", _commit_hex)
        for _e2 in rents.values():
            _e2.bind("<Return>", _commit_rgb)
            _e2.bind("<FocusOut>", _commit_rgb)

        def _set_hex(hx):
            _h2 = hx.lstrip("#")
            _rgb3 = [int(_h2[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
            st["hsv"] = list(colorsys.rgb_to_hsv(*_rgb3))
            _changed(regen=True)

        self._picker = {"set_hex": _set_hex, "hex": _hex}
        _markers()
        _sync_entries()

    def _apply_ui_accent_rgb(self, hexcolor):
        self._set_ui_accent(hexcolor)

    def _set_ui_alpha(self, v):
        """透明度スライダー (60〜100%)。その場で反映する。"""
        try:
            pct = float(v)
        except Exception:
            return
        self.ui_alpha = max(0.5, min(1.0, pct / 100.0))
        self.settings["ui_alpha"] = self.ui_alpha
        try:
            save_settings(self.settings)
        except Exception:
            pass
        try:
            self.attributes("-alpha", self.ui_alpha)
        except Exception:
            pass
        for _d in list(getattr(self, "_dialogs", []) or []):
            try:
                _d.attributes("-alpha", self.ui_alpha)
            except Exception:
                pass
        try:
            self.ui_alpha_label.configure(
                text=f"{int(round(self.ui_alpha * 100))}%")
        except Exception:
            pass

    def _set_ui_bg(self, hexcolor):
        self.ui_bg = hexcolor
        self.settings["ui_bg"] = hexcolor
        try:
            save_settings(self.settings)
        except Exception:
            pass
        self._ui_repaint()

    def _set_ui_accent(self, hexcolor):
        self.ui_accent = hexcolor
        self.settings["ui_accent"] = hexcolor
        try:
            save_settings(self.settings)
        except Exception:
            pass
        self._ui_repaint()

    def _ui_repaint(self):
        """色の変更を、開いている画面の部品へ反映する。"""
        old = dict(getattr(self, "_ui_cur", {}) or {})
        self._ui_apply_globals()
        new = self._ui_cur
        mapping = {}
        for k in ("bg", "accent", "sel", "hover"):
            if old.get(k) and old[k] != new[k]:
                mapping[old[k].upper()] = new[k]
        try:
            self.configure(fg_color=new["bg"])
        except Exception:
            pass
        skip = set()
        for d in (getattr(self, "ui_bg_chips", {}),
                  getattr(self, "ui_accent_chips", {})):
            for b in d.values():
                skip.add(str(b))

        def walk(w):
            if str(w) in skip:
                return
            for attr in ("fg_color", "hover_color", "progress_color",
                         "button_color", "button_hover_color",
                         "border_color",
                         "scrollbar_button_hover_color"):
                try:
                    cur = w.cget(attr)
                except Exception:
                    continue
                if isinstance(cur, str) and cur.upper() in mapping:
                    try:
                        w.configure(**{attr: mapping[cur.upper()]})
                    except Exception:
                        pass
            try:
                import customtkinter as _c2
                if isinstance(w, _c2.CTkButton):
                    fg = w.cget("fg_color")
                    if isinstance(fg, str) and \
                            fg.upper() == new["accent"].upper():
                        w.configure(text_color=ACCENT_TEXT)
            except Exception:
                pass
            try:
                kids = w.winfo_children()
            except Exception:
                kids = []
            for k in kids:
                walk(k)

        walk(self)
        for _d in list(getattr(self, "_dialogs", []) or []):
            try:
                walk(_d)
            except Exception:
                pass
        self._paint_ui_chips()

    def _paint_ui_chips(self):
        cur_bg = (getattr(self, "ui_bg", "") or UI_BG_DEFAULT).upper()
        cur_ac = (getattr(self, "ui_accent", "") or
                  UI_ACCENT_DEFAULT).upper()
        for hexv, b in getattr(self, "ui_bg_chips", {}).items():
            on = hexv.upper() == cur_bg
            try:
                b.configure(
                    border_color=(ACCENT if on else BTN_BORDER),
                    border_width=(2 if on else 1))
            except Exception:
                pass
        for hexv, b in getattr(self, "ui_accent_chips", {}).items():
            on = hexv.upper() == cur_ac
            try:
                b.configure(
                    border_color=(ACCENT if on else BTN_BORDER),
                    border_width=(2 if on else 1))
            except Exception:
                pass

    def _set_report_auto(self, on):
        """エラーレポート自動送信の切替 (設定ビュー)。"""
        self.report_auto = bool(on)
        self.settings["report_auto"] = self.report_auto
        self._paint_report_auto_chips()
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def _paint_report_auto_chips(self):
        for v, b in getattr(self, "report_auto_buttons", {}).items():
            on = (v == getattr(self, "report_auto", False))
            try:
                b.configure(
                    fg_color=(ACCENT if on else BTN_BG),
                    text_color=("#04222B" if on else TEXT))
            except Exception:
                pass

    def _note_error(self, mode, text):
        """エンジンのエラーを記録し、自動送信が ON なら送る。"""
        try:
            self._last_error = (mode, str(text))
            for _b in (getattr(self, "job_report_btn", None),
                       getattr(self, "rec_report_btn", None)):
                if _b is not None:
                    try:
                        _b.configure(text="レポートを送る",
                                     state="normal")
                    except Exception:
                        pass
            if getattr(self, "report_auto", False):
                payload = build_report(mode, text)
                threading.Thread(target=send_report,
                                 args=(payload,),
                                 daemon=True).start()
        except Exception:
            pass

    def _send_report_manual(self):
        """設定ビューの「今すぐレポートを送る」。"""
        mode, err = self._last_error or (getattr(self, "mode", ""), "")
        note = self._mod_input_dialog(
            "困っていることを書いてください"
            "（エラーがあるときは空でも送れます）",
            "レポート送信", multiline=True)
        if note is None:
            return
        if not str(err or "").strip() and not str(note or "").strip():
            self._mod_msg_dialog(
                "レポート送信",
                "送る内容がありません。エラーが起きたあとに送るか、"
                "困っていることを書いてから送ってください。")
            return
        payload = build_report(mode, err, note)

        def work():
            ok = send_report(payload)
            def done():
                if ok:
                    self._mod_msg_dialog(
                        "レポート送信",
                        "レポートを送りました。ありがとう！")
                else:
                    self._mod_msg_dialog(
                        "レポート送信",
                        "レポートを送れませんでした。"
                        "ネット接続を確認してください。")
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _send_request_manual(self):
        """設定ビューの「改善要望を送る」。"""
        text = self._mod_input_dialog(
            "欲しい機能や改善してほしいことを書いてください",
            "改善要望", multiline=True)
        if text is None or not text.strip():
            return
        payload = build_report(getattr(self, "mode", ""), "",
                               text.strip(), rtype="request")

        def work():
            ok = send_report(payload)
            def done():
                if ok:
                    self._mod_msg_dialog(
                        "改善要望", "要望を送りました。ありがとう！")
                else:
                    self._mod_msg_dialog(
                        "改善要望",
                        "要望を送れませんでした。"
                        "ネット接続を確認してください。")
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _paint_diag_warn(self):
        """設定ビューの環境チェック欄に、警告の有無を表示する。"""
        try:
            lab = getattr(self, "diag_warn_label", None)
            if lab is None:
                return
            n = len(_DIAG_STATE.get("warnings") or [])
            lab.configure(
                text=("⚠ 問題が %d 件見つかりました" % n) if n else "")
        except Exception:
            pass

    def _run_diag_check(self):
        """環境チェック: 診断を裏で実行し、結果をダイアログで出す。
        完了はメインスレッドのポーリングで受ける (スレッドから
        after() を呼ばない)。"""
        try:
            self.diag_btn.configure(text="診断中…", state="disabled")
        except Exception:
            pass
        slot = {"d": None, "done": False}

        def work():
            slot["d"] = _diag_refresh()
            slot["done"] = True
        threading.Thread(target=work, daemon=True).start()

        def poll():
            if not slot["done"]:
                self.after(250, poll)
                return
            try:
                self.diag_btn.configure(
                    text="環境チェックをする", state="normal")
            except Exception:
                pass
            self._paint_diag_warn()
            d = slot["d"]
            if d is None or _diag_mod is None:
                self._mod_msg_dialog(
                    "環境チェック",
                    "診断を実行できませんでした。")
                return
            self._show_diag_dialog(d)
        self.after(250, poll)

    def _show_diag_dialog(self, d):
        """診断結果ダイアログ (版数一覧も format_text に含まれる)。"""
        dlg = ctk.CTkToplevel(self)
        dlg.title("VOXFORGE")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._mod_dialog_shell(dlg, "環境チェック")
        self._label(dlg, "環境チェック", 17, "bold").pack(
            anchor="w", padx=18, pady=(14, 6))
        warns = d.get("warnings") or []
        if warns:
            head_text = "問題が %d 件見つかりました。" % len(warns)
        else:
            head_text = "目立った問題は見つかりませんでした。"
        self._label(dlg, head_text, 12, "normal", TEXT,
                    wraplength=440).pack(anchor="w", padx=18, pady=(0, 6))
        box = ctk.CTkTextbox(dlg, height=280, corner_radius=0,
                             fg_color=PANEL2, border_color=BORDER,
                             border_width=1, wrap="word")
        box.pack(fill="both", expand=True, padx=18, pady=(0, 6))
        self.fonts.append((box, 11, "normal"))
        try:
            box.insert("1.0", _diag_mod.format_text(d))
        except Exception:
            pass
        box.configure(state="disabled")
        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(fill="x", padx=18, pady=(2, 14))
        cb = ctk.CTkButton(brow, text="閉じる", fg_color=ACCENT,
                           text_color=ACCENT_TEXT,
                           width=110, command=dlg.destroy)
        cb.pack(side="left")
        self.fonts.append((cb, 12, "bold"))
        dlg.geometry("490x470")
        try:
            dlg.unbind("<ButtonPress-1>")
            dlg.unbind("<B1-Motion>")
        except Exception:
            pass
        _drag2 = {"x": 0, "y": 0, "on": False}

        def _ds2(e):
            try:
                import customtkinter as _ctk
                _blocked = (
                    _ctk.CTkButton, _ctk.CTkSlider,
                    _ctk.CTkEntry, _ctk.CTkOptionMenu,
                    _ctk.CTkCheckBox, _ctk.CTkRadioButton,
                    _ctk.CTkSwitch, _ctk.CTkSegmentedButton,
                    _ctk.CTkScrollbar)
                _w = e.widget
                _dep = 0
                while _w is not None and _dep < 8:
                    if getattr(_w, "_no_drag", False):
                        return
                    if isinstance(_w, _blocked):
                        return
                    _w = getattr(_w, "master", None)
                    _dep += 1
            except Exception:
                return
            _drag2["x"] = e.x_root - dlg.winfo_x()
            _drag2["y"] = e.y_root - dlg.winfo_y()
            _drag2["on"] = True

        def _dm2(e):
            if not _drag2.get("on"):
                return
            dlg.geometry(
                f"+{e.x_root - _drag2['x']}"
                f"+{e.y_root - _drag2['y']}")
        dlg.bind("<ButtonPress-1>", _ds2)
        dlg.bind("<B1-Motion>", _dm2)
        dlg.bind("<ButtonRelease-1>",
                 lambda e: _drag2.update(on=False), add="+")

        def _bind_drag(w):
            for _ch in w.winfo_children():
                if not isinstance(_ch, ctk.CTkButton):
                    try:
                        _ch.bind("<ButtonPress-1>", _ds2)
                        _ch.bind("<B1-Motion>", _dm2)
                    except Exception:
                        pass
                    _bind_drag(_ch)
        _bind_drag(dlg)
        dlg.lift()
        dlg.focus_force()

    def _msg_dialog_size(self, text):
        """短い文では枠を小さく、長い文では広げる。"""
        text = str(text or "")
        lines = 0
        for part in text.split("\n"):
            lines += max(1, (len(part) + 33) // 34)
        width = 300 if len(text) <= 24 else (
            360 if len(text) <= 60 else 440)
        height = max(118, min(420, 92 + lines * 19))
        return f"{width}x{height}"

    def _mod_confirm_dialog(self, title, text,
                            yes_text="OK", no_text="やめる"):
        """MOD 風の確認ダイアログ。はい=True を返す (モーダル)。"""
        dlg = ctk.CTkToplevel(self)
        dlg.title("VOXFORGE")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._mod_dialog_shell(dlg, title)
        _size = self._msg_dialog_size(text)
        self._label(
            dlg, text, 12, "normal", TEXT, justify="center",
            wraplength=int(_size.split("x")[0]) - 36).pack(
            fill="x", padx=18, pady=(12, 6))
        result = {"ok": False}
        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(anchor="center", padx=18, pady=(2, 14))

        def _yes():
            result["ok"] = True
            try:
                dlg.destroy()
            except Exception:
                pass
        yb = ctk.CTkButton(brow, text=yes_text, fg_color=ACCENT,
                           text_color=ACCENT_TEXT, width=110,
                           corner_radius=0, command=_yes)
        yb.pack(side="left")
        self.fonts.append((yb, 12, "bold"))
        nb = ctk.CTkButton(brow, text=no_text, fg_color=PANEL,
                           width=110, corner_radius=0,
                           border_color=BTN_BORDER, border_width=1,
                           command=dlg.destroy)
        nb.pack(side="left", padx=(10, 0))
        self.fonts.append((nb, 12, "bold"))
        dlg.geometry(_size)
        dlg.lift()
        dlg.focus_force()
        try:
            dlg.grab_set()
        except Exception:
            pass
        self.wait_window(dlg)
        return result["ok"]

    def _export_model_pack(self):
        """選択中のモデルを zip パックで書き出す。"""
        if _modelpack_mod is None:
            self._mod_msg_dialog(
                "モデルパック", "パック機能が読み込めませんでした。")
            return
        name = getattr(self, "rvc_model", "")
        if not name:
            self._mod_msg_dialog(
                "モデルパック", "書き出すモデルが選ばれていません。")
            return
        if not self._mod_confirm_dialog(
                "モデルパックの書き出し",
                _modelpack_mod.PERMISSION_NOTICE
                + "\n\n「" + name + "」を zip で書き出します。",
                yes_text="書き出す"):
            return
        try:
            path = filedialog.asksaveasfilename(
                parent=self, title="モデルの書き出し先",
                initialdir=BASE, initialfile=name + ".zip",
                defaultextension=".zip",
                filetypes=[("モデルパック (*.zip)", "*.zip")])
        except Exception:
            return
        if not path:
            return

        def work():
            try:
                r = _modelpack_mod.export_model(
                    RVC_MODELS_DIR, name, path,
                    app_version=APP_VERSION)
                msg = ("書き出しました。\n"
                       + os.path.basename(path)
                       + "\n（%.1f MB）" % (r["size"] / 1048576.0))
            except Exception as e:
                msg = "書き出せませんでした。\n" + str(e)

            def done():
                self._mod_msg_dialog("モデルパック", msg)
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _import_model_pack(self):
        """zip パックからモデルを読み込む。"""
        if _modelpack_mod is None:
            self._mod_msg_dialog(
                "モデルパック", "パック機能が読み込めませんでした。")
            return
        try:
            path = filedialog.askopenfilename(
                parent=self, title="モデルパックを選ぶ",
                initialdir=BASE,
                filetypes=[("モデルパック (*.zip)", "*.zip"),
                           ("すべてのファイル", "*.*")])
        except Exception:
            return
        if not path:
            return
        try:
            info = _modelpack_mod.inspect_pack(path)
        except Exception as e:
            self._mod_msg_dialog(
                "モデルパック",
                "読み込めませんでした。\n" + str(e))
            return
        name = info["model_name"]
        overwrite = False
        if os.path.isdir(os.path.join(RVC_MODELS_DIR, name)):
            if not self._mod_confirm_dialog(
                    "モデルパックの読み込み",
                    "「" + name + "」というモデルがもうあります。\n"
                    "今あるモデルを消して、パックの内容に"
                    "入れ替えますか？",
                    yes_text="入れ替える"):
                return
            overwrite = True

        def work():
            ok = False
            try:
                _modelpack_mod.import_model(
                    RVC_MODELS_DIR, path, overwrite=overwrite)
                msg = "「" + name + "」を読み込みました。"
                ok = True
            except Exception as e:
                msg = "読み込めませんでした。\n" + str(e)

            def done():
                if ok:
                    try:
                        self._refresh_model_menus()
                    except Exception:
                        pass
                self._mod_msg_dialog("モデルパック", msg)
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _send_last_error_report(self):
        """エラー表示中の「レポートを送る」ボタン (ジョブ/録音)。"""
        mode, err = self._last_error or \
            (getattr(self, "mode", ""), "")
        payload = build_report(mode, err)

        def work():
            ok = send_report(payload)

            def done():
                for b in (getattr(self, "job_report_btn", None),
                          getattr(self, "rec_report_btn", None)):
                    if b is not None:
                        try:
                            b.configure(
                                text=("送信しました" if ok
                                      else "送信できませんでした"),
                                state="disabled")
                        except Exception:
                            pass
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _show_error_dialog(self, text):
        """RT 用エラーダイアログ。「レポートを送る」付き。"""
        dlg = ctk.CTkToplevel(self)
        dlg.title("VOXFORGE")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._mod_dialog_shell(dlg, "エラー")
        self._label(dlg, "エラー", 17, "bold").pack(
            anchor="w", padx=18, pady=(14, 2))
        self._label(dlg, text, 12, "normal", TEXT,
                    wraplength=440).pack(
            anchor="w", padx=18, pady=(2, 6))
        status = self._label(dlg, "", 12, "normal", SUB,
                             wraplength=440)
        status.pack(anchor="w", padx=18, pady=(0, 4))
        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(fill="x", padx=18, pady=(2, 14))
        mode, err = self._last_error or ("realtime", text)

        def _send():
            payload = build_report(mode, err)

            def work():
                ok = send_report(payload)

                def done():
                    try:
                        status.configure(
                            text=("レポートを送りました。ありがとう！"
                                  if ok else
                                  "レポートを送れませんでした。"
                                  "ネット接続を確認してください。"))
                        rep_btn.configure(state="disabled")
                    except Exception:
                        pass
                try:
                    self.after(0, done)
                except Exception:
                    pass
            threading.Thread(target=work, daemon=True).start()

        rep_btn = ctk.CTkButton(brow, text="レポートを送る",
                                fg_color=ACCENT, text_color=ACCENT_TEXT,
                                width=130,
                                corner_radius=0,
                                command=_send)
        rep_btn.pack(side="left")
        ctk.CTkButton(brow, text="閉じる", fg_color=PANEL,
                      corner_radius=0, border_color=BTN_BORDER,
                      border_width=1,
                      width=90, command=dlg.destroy).pack(
            side="left", padx=(10, 0))
        dlg.geometry("490x250")
        dlg.lift()
        dlg.focus_force()

    def _changelog_entries(self, since=None):
        out = []
        for ver, lines in CHANGELOG:
            if since is None or \
                    _version_tuple(ver) > _version_tuple(since):
                out.append((ver, lines))
        return out

    def _maybe_show_changelog(self):
        """更新後の初回起動で、更新内容を別ウィンドウ表示する。"""
        try:
            seen = self.settings.get("last_seen_version", "")
            if seen == APP_VERSION:
                return
            entries = self._changelog_entries(seen or None)
            if not seen:
                entries = entries[:1]
            self.settings["last_seen_version"] = APP_VERSION
            try:
                save_settings(self.settings)
            except Exception:
                pass
            if entries:
                self._show_changelog_dialog(entries,
                                            updated=bool(seen))
        except Exception:
            pass

    def _show_changelog_dialog(self, entries, updated=False):
        dlg = ctk.CTkToplevel(self)
        dlg.title("VOXFORGE")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        title = (f"v{APP_VERSION} に更新されました"
                 if updated else "更新内容")
        self._mod_dialog_shell(dlg, title)
        self._label(dlg, title, 17, "bold").pack(
            anchor="w", padx=18, pady=(14, 6))
        box = ctk.CTkTextbox(dlg, height=300, corner_radius=0,
                             fg_color=PANEL2, border_color=BORDER,
                             border_width=1, wrap="word")
        box.pack(fill="both", expand=True, padx=18, pady=(0, 6))
        self.fonts.append((box, 12, "normal"))
        parts = []
        for ver, lines in entries:
            parts.append(f"v{ver}")
            for ln in lines:
                parts.append("・" + ln)
            parts.append("")
        box.insert("1.0", "\n".join(parts).strip())
        box.configure(state="disabled")
        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(fill="x", padx=18, pady=(2, 14))
        cb = ctk.CTkButton(brow, text="閉じる", fg_color=ACCENT,
                           text_color=ACCENT_TEXT,
                           width=110, command=dlg.destroy)
        cb.pack(side="left")
        self.fonts.append((cb, 12, "bold"))
        dlg.geometry("490x430")
        # 余白ドラッグ (単一実装): シェル側の dlg 級 binding は外し、
        # テキスト欄の中身も含む全子孫に同じハンドラを付ける。
        # (2系統あるとオフセットが競合して上下にちらつく)
        try:
            dlg.unbind("<ButtonPress-1>")
            dlg.unbind("<B1-Motion>")
        except Exception:
            pass
        _drag2 = {"x": 0, "y": 0, "on": False}

        def _ds2(e):
            try:
                import customtkinter as _ctk
                _blocked = (
                    _ctk.CTkButton, _ctk.CTkSlider,
                    _ctk.CTkEntry, _ctk.CTkOptionMenu,
                    _ctk.CTkCheckBox, _ctk.CTkRadioButton,
                    _ctk.CTkSwitch, _ctk.CTkSegmentedButton,
                    _ctk.CTkScrollbar)
                _w = e.widget
                _d = 0
                while _w is not None and _d < 8:
                    if getattr(_w, "_no_drag", False):
                        return
                    if isinstance(_w, _blocked):
                        return
                    _w = getattr(_w, "master", None)
                    _d += 1
            except Exception:
                return
            _drag2["x"] = e.x_root - dlg.winfo_x()
            _drag2["y"] = e.y_root - dlg.winfo_y()
            _drag2["on"] = True

        def _dm2(e):
            if not _drag2.get("on"):
                return
            dlg.geometry(
                f"+{e.x_root - _drag2['x']}"
                f"+{e.y_root - _drag2['y']}")
        dlg.bind("<ButtonPress-1>", _ds2)
        dlg.bind("<B1-Motion>", _dm2)
        dlg.bind("<ButtonRelease-1>",
                 lambda e: _drag2.update(on=False), add="+")

        def _bind_drag(w):
            for _ch in w.winfo_children():
                if not isinstance(_ch, ctk.CTkButton):
                    try:
                        _ch.bind("<ButtonPress-1>", _ds2)
                        _ch.bind("<B1-Motion>", _dm2)
                    except Exception:
                        pass
                    _bind_drag(_ch)
        _bind_drag(dlg)
        dlg.lift()
        dlg.focus_force()

    def _build_settings_panel(self, parent):
        """MOD: 設定ビュー (別ウィンドウではなくメニュー内に出す)。"""
        P = ctk.CTkScrollableFrame(
            parent, fg_color=PANEL2, border_color=BORDER,
            border_width=1, corner_radius=0,
            scrollbar_fg_color=PANEL2,
            scrollbar_button_color=BTN_BG,
            scrollbar_button_hover_color=ACCENT)
        self.settings_panel = P

        def hair():
            ctk.CTkFrame(P, fg_color=BORDER, height=1).pack(
                fill="x", padx=10, pady=(5, 5))

        def head(text):
            self._label(P, text, 12, "bold", ACCENT).pack(
                anchor="w", padx=10, pady=(7, 3))

        self._label(P, "設定", 13, "bold").pack(
            anchor="w", padx=10, pady=(8, 2))
        hair()
        head("通知")
        self._label(P, "終わったら音で知らせる", 11, "normal",
                    SUB).pack(anchor="w", padx=10, pady=(0, 3))
        crow = ctk.CTkFrame(P, fg_color=PANEL2)
        crow.pack(anchor="w", padx=10, pady=(0, 2))
        self.chime_buttons = {}
        for cv, cl in ((True, "鳴らす"), (False, "鳴らさない")):
            b = ctk.CTkButton(crow, text=cl, width=96, height=26,
                              corner_radius=0, fg_color=BTN_BG,
                              border_color=BTN_BORDER, border_width=1,
                              command=lambda v=cv: self._set_chime(v))
            b.pack(side="left", padx=(0, 4))
            self.chime_buttons[cv] = b
            self.fonts.append((b, 11, "bold"))
        hair()
        head("処理デバイス")
        self._label(
            P, "学習・変換・分離・リアルタイム変換の処理先。"
               "GPUが速いです。次に始める処理から適用されます。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(0, 3))
        drow = ctk.CTkFrame(P, fg_color=PANEL2)
        drow.pack(anchor="w", padx=10, pady=(0, 2))
        self.device_buttons = {}
        for dv, dl in (("cuda", "GPU（速い）"), ("cpu", "CPU")):
            b = ctk.CTkButton(drow, text=dl, width=96, height=26,
                              corner_radius=0, fg_color=BTN_BG,
                              border_color=BTN_BORDER, border_width=1,
                              command=lambda v=dv: self._rt_set_device(v))
            b.pack(side="left", padx=(0, 4))
            self.device_buttons[dv] = b
            self.fonts.append((b, 11, "bold"))
        hair()
        head("最前面に表示")
        self._label(
            P, "他のウィンドウより手前に表示し続けます。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(0, 3))
        trow = ctk.CTkFrame(P, fg_color=PANEL2)
        trow.pack(anchor="w", padx=10, pady=(0, 2))
        self.topmost_buttons = {}
        for tv, tl in ((True, "する"), (False, "しない")):
            b = ctk.CTkButton(
                trow, text=tl, width=96, height=26,
                corner_radius=0, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=1,
                command=lambda v=tv: self._set_topmost(v))
            b.pack(side="left", padx=(0, 4))
            self.topmost_buttons[tv] = b
            self.fonts.append((b, 11, "bold"))
        self._paint_topmost_chips()
        try:
            self.attributes("-topmost", self.always_on_top)
        except Exception:
            pass
        hair()
        head("見た目")
        self._label(P, "ツールの透明度", 11, "normal", SUB).pack(
            anchor="w", padx=10, pady=(0, 3))
        arow = ctk.CTkFrame(P, fg_color=PANEL2)
        arow.pack(anchor="w", padx=10, pady=(0, 2))
        self.ui_alpha_slider = ctk.CTkSlider(
            arow, from_=60, to=100, number_of_steps=40, width=220,
            progress_color=ACCENT, button_color=ACCENT,
            button_hover_color=HOVER_BLUE,
            command=self._set_ui_alpha)
        self.ui_alpha_slider.set(int(round(self.ui_alpha * 100)))
        self.ui_alpha_slider.pack(side="left")
        self.ui_alpha_label = self._label(
            arow, f"{int(round(self.ui_alpha * 100))}%", 11, "bold",
            ACCENT)
        self.ui_alpha_label.pack(side="left", padx=(8, 0))
        self._label(P, "ボタンの色", 11, "normal", SUB).pack(
            anchor="w", padx=10, pady=(4, 3))
        self._color_picker(P, self.ui_accent or UI_ACCENT_DEFAULT,
                           self._apply_ui_accent_rgb)
        self._label(
            P, "色は開いている画面にも反映されます。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(2, 3))
        hair()
        head("エラーレポート・改善要望")
        self._label(
            P, "エラーが起きたとき、作者へレポートを送れます。"
               "改善要望も送れます。"
               "送るのは版数・Windows・GPU・エラーの文面・"
               "ログの一部だけで、音声ファイルや設定は送りません。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(0, 3))
        rrow = ctk.CTkFrame(P, fg_color=PANEL2)
        rrow.pack(anchor="w", padx=10, pady=(0, 2))
        self.report_auto_buttons = {}
        for rv, rl in ((True, "自動で送る"), (False, "送らない")):
            b = ctk.CTkButton(
                rrow, text=rl, width=96, height=26,
                corner_radius=0, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=1,
                command=lambda v=rv: self._set_report_auto(v))
            b.pack(side="left", padx=(0, 4))
            self.report_auto_buttons[rv] = b
            self.fonts.append((b, 11, "bold"))
        self._paint_report_auto_chips()
        brow = ctk.CTkFrame(P, fg_color=PANEL2)
        brow.pack(anchor="w", padx=10, pady=(0, 2))
        sb = ctk.CTkButton(
            brow, text="今すぐレポートを送る", width=180, height=26,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._send_report_manual)
        sb.pack(side="left")
        self.fonts.append((sb, 11, "bold"))
        rb = ctk.CTkButton(
            brow, text="改善要望を送る", width=150, height=26,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._send_request_manual)
        rb.pack(side="left", padx=(6, 0))
        self.fonts.append((rb, 11, "bold"))
        hair()
        head("環境チェック")
        self._label(
            P, "音声機器・ライブラリ・GPU の状態を診断します。"
               "診断結果は、レポートを送るときに自動で添付されます。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(0, 3))
        drow = ctk.CTkFrame(P, fg_color=PANEL2)
        drow.pack(anchor="w", padx=10, pady=(0, 2))
        self.diag_btn = ctk.CTkButton(
            drow, text="環境チェックをする", width=180, height=26,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._run_diag_check)
        self.diag_btn.pack(side="left")
        self.fonts.append((self.diag_btn, 11, "bold"))
        self.diag_warn_label = self._label(
            drow, "", 11, "bold", ACCENT)
        self.diag_warn_label.pack(side="left", padx=(8, 0))
        hair()
        head("更新内容")
        self._label(
            P, f"今のバージョンは v{APP_VERSION} です。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(0, 3))
        urow = ctk.CTkFrame(P, fg_color=PANEL2)
        urow.pack(anchor="w", padx=10, pady=(2, 2))
        ub = ctk.CTkButton(
            urow, text="更新内容を確認", width=200,
            height=26, corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=lambda: self._show_changelog_dialog(
                self._changelog_entries()))
        ub.pack(side="left")
        self.fonts.append((ub, 11, "bold"))
        hair()
        head("ホットキー")
        self._label(
            P, "他のアプリの画面のままでも効くキーです。「変更」を"
               "押して使いたいキーを押してください。ボイスプリ"
               "セットのキーはリアルタイム変換の"
               "「ショートカット設定」から設定できます。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(0, 3))
        self._hk_labels = {}
        for hk_key, hk_title in (
                ("menu", "メニューの表示 / 非表示"),
                ("bypass", "素の声（変換しない）に切替"),
                ("rt", "リアルタイム変換の開始 / 停止")):
            hrow = ctk.CTkFrame(P, fg_color=PANEL2)
            hrow.pack(fill="x", padx=10, pady=(0, 4))
            self._label(hrow, hk_title, 11, "normal").pack(
                side="left")
            hlab = self._label(hrow, "", 11, "bold", ACCENT)
            hlab.pack(side="left", padx=(8, 0))
            self._hk_labels[hk_key] = hlab
            hcb = ctk.CTkButton(
                hrow, text="変更", width=62, height=24,
                corner_radius=0, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=1,
                command=lambda k=hk_key: self._hotkey_capture_for(k))
            hcb.pack(side="right")
            self.fonts.append((hcb, 11, "bold"))
            hxb = ctk.CTkButton(
                hrow, text="なし", width=62, height=24,
                corner_radius=0, fg_color=BTN_BG,
                border_color=BTN_BORDER, border_width=1,
                command=lambda k=hk_key: self._set_hotkey(k, ""))
            hxb.pack(side="right", padx=(0, 4))
            self.fonts.append((hxb, 11, "bold"))
        hair()
        head("追加セットアップ")
        self._label(
            P, "あとから機能を追加したり、壊れた部品を直したり"
               "できます。",
            11, "normal", SUB, wraplength=430).pack(
            anchor="w", padx=10, pady=(0, 3))
        sbtn = ctk.CTkButton(
            P, text="追加セットアップを開く", width=200, height=28,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._open_setup)
        sbtn.pack(anchor="w", padx=10, pady=(0, 10))
        self.fonts.append((sbtn, 11, "bold"))
        self._set_chime(self.chime)
        self._paint_device_chips()
        self._refresh_hotkey_labels()

    def _build_rt_mod(self, parent):
        """MODテーマ専用のリアルタイム変換パネル。
        モックアップv2準拠: 角なし・罫線区切り・値は右端。
        通常パネルと同じ属性名・同じコントローラを使う。"""
        P = self.rt_panel = ctk.CTkScrollableFrame(
            parent, fg_color=PANEL2, border_color=BORDER,
            border_width=1, corner_radius=0,
            scrollbar_fg_color=PANEL2,
            scrollbar_button_color=BTN_BG,
            scrollbar_button_hover_color=ACCENT)
        hdr = ctk.CTkFrame(P, fg_color=PANEL2)
        hdr.pack(fill="x", padx=10, pady=(5, 2))
        self._label(hdr, "リアルタイム変換", 13, "bold").pack(
            side="left")
        self.rt_status_label = self._label(hdr, "待機中", 11, "bold",
                                           ACCENT)
        self.rt_status_label.pack(side="right")

        def hair():
            ctk.CTkFrame(P, fg_color=BORDER, height=1).pack(
                fill="x", padx=6)

        def row(title):
            f = ctk.CTkFrame(P, fg_color=PANEL2)
            f.pack(fill="x", padx=10, pady=1)
            self._label(f, title, 11, "normal", TEXT, width=118,
                        anchor="w").pack(side="left")
            return f

        hair()
        f = row("モデル選択")
        _displays = [m["display"] for m in self.rvc_models]
        self.rt_model_menu = ctk.CTkOptionMenu(
            f, values=_displays or ["（モデルがありません）"],
            height=24, corner_radius=0, fg_color=ENTRY_BG,
            button_color=BTN_BG, command=self._rt_set_model)
        self.rt_model_menu.pack(side="left", fill="x", expand=True)
        _cur = next((m["display"] for m in self.rvc_models
                     if m["name"] == self.rt_model), None)
        if _cur:
            self.rt_model_menu.set(_cur)
        self.fonts.append((self.rt_model_menu, 12, "normal"))
        self.rt_folder_btn = ctk.CTkButton(
            f, text="参照", width=96, height=24,
            corner_radius=0, fg_color=BTN_BG,
            hover_color="#2A3644",
            border_color=BTN_BORDER, border_width=1,
            command=lambda: self._pick_rvc_model("rt"))
        self.rt_folder_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.rt_folder_btn, 11, "bold"))

        hair()
        f = row("入力元")
        self.rt_src_buttons = {}
        for _v, _t in (("mic", "マイク"), ("app", "アプリ")):
            _b = ctk.CTkButton(
                f, text=_t, width=76, height=22, corner_radius=0,
                fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=1,
                command=lambda vv=_v: self._rt_set_source(vv))
            _b.pack(side="left", padx=2)
            self.rt_src_buttons[_v] = _b
            self.fonts.append((_b, 12, "bold"))
        hair()
        f = row("マイク（入力）")
        self.rt_mic_row = f
        self.rt_in_menu = ctk.CTkOptionMenu(
            f, values=["（読み込み中…）"], height=24, corner_radius=0,
            fg_color=ENTRY_BG, button_color=BTN_BG,
            command=lambda v: self._rt_set_dev("in", v))
        self.rt_in_menu.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.rt_in_menu, 11, "normal"))
        f = row("アプリ（音声）")
        self.rt_app_row = f
        self.rt_app_menu = ctk.CTkOptionMenu(
            f, values=["（アプリがありません）"], height=24,
            corner_radius=0, fg_color=ENTRY_BG, button_color=BTN_BG,
            command=self._rt_set_app)
        self.rt_app_menu.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.rt_app_menu, 11, "normal"))
        self.rt_app_btn = ctk.CTkButton(
            f, text="更新", width=52, height=24, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._rt_refresh_apps)
        self.rt_app_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.rt_app_btn, 11, "bold"))
        self._rt_set_source(self.rt_source)
        hair()
        f = row("出力デバイス")
        self.rt_out_row = f
        self.rt_out_menu = ctk.CTkOptionMenu(
            f, values=["（読み込み中…）"], height=24, corner_radius=0,
            fg_color=ENTRY_BG, button_color=BTN_BG,
            command=lambda v: self._rt_set_dev("out", v))
        self.rt_out_menu.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.rt_out_menu, 11, "normal"))
        self.rt_cable_hint = self._label(
            P, "", 10, "normal", STATUS_RED, anchor="w",
            justify="left", wraplength=440)
        self.rt_cable_hint.pack(fill="x", padx=(128, 10), pady=(0, 2))
        hair()
        f = row("モニター出力")
        self.rt_mon_menu = ctk.CTkOptionMenu(
            f, values=["なし"], height=24, corner_radius=0,
            fg_color=ENTRY_BG, button_color=BTN_BG,
            command=lambda v: self._rt_set_dev("mon", v))
        self.rt_mon_menu.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.rt_mon_menu, 11, "normal"))
        self.rt_dev_btn = ctk.CTkButton(
            f, text="デバイス更新", width=96, height=24,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._rt_refresh_devices)
        self.rt_dev_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.rt_dev_btn, 11, "bold"))

        hair()
        f = row("入力レベル")
        self.rt_level_bar = ctk.CTkProgressBar(
            f, height=6, corner_radius=0, progress_color=ACCENT,
            fg_color=ENTRY_BG)
        self.rt_level_bar.set(0)
        self.rt_level_bar.pack(side="left", fill="x", expand=True)
        self.rt_level_label = self._label(f, "--- dB", 12, "bold",
                                          ACCENT, width=56, anchor="e")
        self.rt_level_label.pack(side="left", padx=(8, 0))

        def slider_row(title, from_, to, steps, val, cmd, fmt):
            hair()
            f = row(title)
            s = ctk.CTkSlider(f, from_=from_, to=to,
                              number_of_steps=steps,
                              progress_color=ACCENT,
                              button_color=ACCENT, height=10,
                              command=cmd)
            s.set(val)
            s.pack(side="left", fill="x", expand=True)
            lab = self._label(f, fmt(val), 12, "bold", ACCENT,
                              width=64, anchor="e")
            lab.pack(side="left", padx=(8, 0))
            return s, lab

        self.rt_pitch_slider, self.rt_pitch_label = slider_row(
            "ピッチ", -12, 12, 24, self.rt_pitch, self._rt_set_pitch,
            lambda v: f"{int(round(v)):+d}")
        self.rt_index_slider, self.rt_index_label = slider_row(
            "Index率", 0, 1, 20, self.rt_index_rate,
            self._rt_set_index_rate, lambda v: f"{float(v):.2f}")
        self.rt_protect_slider, self.rt_protect_label = slider_row(
            "Protect", 0, 0.5, 50, self.rt_protect,
            self._rt_set_protect, lambda v: f"{float(v):.2f}")
        self.rt_gate_slider, self.rt_gate_label = slider_row(
            "ノイズゲート", -60, -20, 40, self.rt_gate,
            self._rt_set_gate, lambda v: f"{int(round(v))} dB")
        self.rt_gain_slider, self.rt_gain_label = slider_row(
            "入力音量", -20, 20, 40, self.rt_gain_db,
            self._rt_set_gain_db,
            lambda v: f"{int(round(v)):+d} dB")
        self.rt_reverb_slider, self.rt_reverb_label = slider_row(
            "リバーブ", 0, 0.5, 50, self.rt_reverb,
            self._rt_set_reverb,
            lambda v: f"{int(round(float(v) * 100))}%")
        self.rt_nr_slider, self.rt_nr_label = slider_row(
            "雑音除去", 0, 1, 20, self.rt_nr_strength,
            self._rt_set_nr,
            lambda v: "OFF" if float(v) < 0.03
            else f"{int(round(float(v) * 100))}%")

        def chip_row(title, items, setter):
            hair()
            f = row(title)
            btns = {}
            for v, t in items:
                b = ctk.CTkButton(
                    f, text=t, width=76, height=22, corner_radius=0,
                    fg_color=BTN_BG, border_color=BTN_BORDER,
                    border_width=1, command=lambda vv=v: setter(vv))
                b.pack(side="left", padx=2)
                btns[v] = b
                self.fonts.append((b, 12, "bold"))
            return btns

        self.rt_block_buttons = chip_row(
            "ブロック長",
            ((0.15, "速い"), (0.25, "標準"), (0.4, "安定")),
            self._rt_set_block)
        self._rt_set_block(self.rt_block)
        self.rt_device_buttons = chip_row(
            "処理デバイス", (("cuda", "GPU（速い）"), ("cpu", "CPU")),
            self._rt_set_device)
        self._rt_set_device(self.process_device)
        self._rt_apply_profile()

        hair()
        f = row("素の声（変換しない）")
        self.rt_bypass_btn = ctk.CTkButton(
            f, text="● OFF", width=132, height=22, corner_radius=0,
            fg_color=PANEL2, text_color=STATUS_RED,
            command=self._rt_toggle_bypass, state="disabled")
        self.rt_bypass_btn.pack(side="right")
        self.fonts.append((self.rt_bypass_btn, 12, "bold"))

        hair()
        f = row("ボイスプリセット")
        self.rt_preset_btns = ctk.CTkFrame(f, fg_color=PANEL2)
        self.rt_preset_btns.pack(side="left", fill="x", expand=True)
        f2 = row("")
        self.rt_preset_add_btn = ctk.CTkButton(
            f2, text="追加", width=52, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._rt_preset_save)
        self.rt_preset_add_btn.pack(side="left")
        self.fonts.append((self.rt_preset_add_btn, 11, "bold"))
        self.rt_preset_save_btn = ctk.CTkButton(
            f2, text="保存", width=52, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._rt_preset_save_btn)
        self.rt_preset_save_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.rt_preset_save_btn, 11, "bold"))
        self.rt_preset_del_btn = ctk.CTkButton(
            f2, text="削除", width=52, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._rt_preset_delete_btn)
        self.rt_preset_del_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.rt_preset_del_btn, 11, "bold"))
        self.rt_preset_key_btn = ctk.CTkButton(
            f2, text="ショートカット設定", width=118, height=22,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._rt_preset_hotkey_btn)
        self.rt_preset_key_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.rt_preset_key_btn, 11, "bold"))
        self._rt_preset_refresh_btns()

        hair()
        self.rt_note = self._label(P, "", 11, "normal", SUB,
                                   wraplength=420)
        self.rt_note.pack(anchor="w", padx=10, pady=(4, 8))


    # ---------- リアルタイム変換 (v1.6.4) ----------
    def _sub_env(self):
        """エンジン系サブプロセス用の環境変数 (_run_engine と同じ)。"""
        env = dict(os.environ)
        pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = os.path.join(BASE, "vc_shim") + \
            (os.pathsep + pp if pp else "")
        # 処理デバイス設定: CPU の時は CUDA を見えなくして、Demucs /
        # Seed-VC / RVC / 学習 (Applio) の全エンジンに CPU へ落とさせる。
        # 空文字だと torch が device_count=0 なのに is_available()=True を
        # 返す不整合で Applio が落ちるため、"-1" を使う (実測で確認済み)。
        if getattr(self, "process_device", "cuda") == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = "-1"
        else:
            env["CUDA_VISIBLE_DEVICES"] = "0"
        return env

    @staticmethod
    def _rt_dev_display(d):
        return f"{d['name']} [{d['hostapi']}]"

    def _rt_refresh_devices(self):
        if getattr(self, "_rt_dev_loading", False):
            return
        self._rt_dev_loading = True
        try:
            self.rt_in_menu.configure(values=["（読み込み中…）"])
            self.rt_out_menu.configure(values=["（読み込み中…）"])
        except Exception:
            pass

        def work():
            try:
                r = subprocess.run(
                    [RVC_VENV_PY, RT_ENGINE, "--list-devices"],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace",
                    env=self._sub_env(),
                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
                for line in (r.stdout or "").splitlines():
                    if line.startswith("RT_DEVICES "):
                        self.rt_queue.put(
                            ("devices", json.loads(line[len("RT_DEVICES "):])))
                        return
                    if line.startswith("RT_ERROR "):
                        self.rt_queue.put(
                            ("devices_error", line[len("RT_ERROR "):]))
                        return
                self.rt_queue.put(
                    ("devices_error", "デバイス一覧を取得できませんでした"))
            except Exception as e:
                self.rt_queue.put(
                    ("devices_error", f"デバイス一覧の取得に失敗しました: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def _rt_apply_devices(self, data):
        self._rt_dev_loading = False
        self.rt_devices = data.get("devices", [])
        self.rt_dev_loaded = True
        self.rt_dev_map = {}
        ins, outs = [], []
        for d in self.rt_devices:
            disp = self._rt_dev_display(d)
            self.rt_dev_map[disp] = d["index"]
            if d["max_in"] > 0:
                ins.append(disp)
            if d["max_out"] > 0:
                outs.append(disp)
        if not ins:
            ins = ["（入力デバイスがありません）"]
        if not outs:
            outs = ["（出力デバイスがありません）"]
        self.rt_in_menu.configure(values=ins)
        self.rt_out_menu.configure(values=outs)
        try:
            self.rt_cable_hint.configure(
                text="" if any("CABLE" in o for o in outs) else
                "※ 通話アプリ (Discord等) で使うには仮想ケーブル "
                "(VB-CABLE) が必要です。"
                "「設定」の追加セットアップから入れられます")
        except Exception:
            pass
        self.rt_mon_menu.configure(values=["なし"] + outs)
        try:
            self.rec_in_menu.configure(values=ins)
            _rsel = self.rec_in_dev if self.rec_in_dev in ins \
                else self.rt_in_dev if self.rt_in_dev in ins \
                else ins[0]
            self.rec_in_menu.set(_rsel)
            self.rec_in_dev = _rsel
        except Exception:
            pass

        def pick(saved, choices, prefer=None, default_idx=None):
            if saved in choices:
                return saved
            if prefer:
                cand = [c for c in choices if prefer in c]
                if cand:
                    wasapi = [c for c in cand if "WASAPI" in c]
                    return (wasapi or cand)[0]
            if default_idx is not None:
                for c in choices:
                    if self.rt_dev_map.get(c) == default_idx:
                        return c
            wasapi = [c for c in choices if "WASAPI" in c]
            return (wasapi or choices)[0]

        self.rt_in_menu.set(pick(self.rt_in_dev, ins,
                                 default_idx=data.get("default_in")))
        self._rt_set_dev("in", self.rt_in_menu.get())
        self.rt_out_menu.set(pick(self.rt_out_dev, outs,
                                  prefer="CABLE Input",
                                  default_idx=data.get("default_out")))
        self._rt_set_dev("out", self.rt_out_menu.get())
        mon = self.rt_mon_dev if self.rt_mon_dev in outs else "なし"
        self.rt_mon_menu.set(mon)
        self._rt_set_dev("mon", mon)

    def _rt_set_model(self, display):
        for m in self.rvc_models:
            if m["display"] == display:
                self.rt_model = m["name"]
                self.settings["rt_model"] = self.rt_model
                save_settings(self.settings)
                break
        # 変換中ならエンジンへ切り替えを依頼する (デバイスは変えられない)
        if self.rt_proc and self.rt_model != self.rt_active_model:
            pth, index = self._rt_model_files(self.rt_model)
            if not pth:
                self.rt_status_label.configure(
                    text="モデルのファイルが見つかりません")
                self._rt_revert_model_menu()
                return
            self.rt_pending_model = self.rt_model
            self._rt_send(f"model={pth}|{index or ''}")
            self.rt_status_label.configure(
                text=f"モデル「{self.rt_model}」に切り替え中…"
                     "（数秒かかります）")
        # モデル別の設定メモリ: このモデル用に覚えた値があれば戻す
        self._rt_apply_profile()

    def _rt_revert_model_menu(self):
        """切り替え失敗時などにメニュー表示を読み込み済みモデルへ戻す。"""
        if not self.rt_active_model:
            return
        self.rt_model = self.rt_active_model
        self.settings["rt_model"] = self.rt_model
        save_settings(self.settings)
        disp = next((m["display"] for m in self.rvc_models
                     if m["name"] == self.rt_active_model), None)
        if disp:
            try:
                self.rt_model_menu.set(disp)
            except Exception:
                pass

    def _rt_set_dev(self, kind, display):
        key = {"in": "rt_in_dev", "out": "rt_out_dev",
               "mon": "rt_mon_dev"}[kind]
        val = "" if display == "なし" else display
        setattr(self, key, val)
        self.settings[key] = val
        save_settings(self.settings)
        # モニター/入力/出力は変換中でも切り替えられる
        if kind == "mon" and self.rt_proc:
            idx = self.rt_dev_map.get(val) if val else None
            self.rt_pending_mon = val
            self._rt_send(f"monitor={idx if idx is not None else -1}")
            self.rt_status_label.configure(text="モニターを切り替え中…")
        elif kind == "out" and self.rt_proc:
            idx = self.rt_dev_map.get(val) if val else None
            if idx is not None:
                self.rt_pending_out = val
                self._rt_send(f"output={idx}")
                self.rt_status_label.configure(
                    text="出力を切り替え中…")
        elif kind == "in" and self.rt_proc \
                and self.rt_active_source == "mic":
            idx = self.rt_dev_map.get(val) if val else None
            if idx is not None:
                self.rt_pending_in = val
                self._rt_send(f"input={idx}")
                self.rt_status_label.configure(
                    text="入力を切り替え中…")

    def _rt_revert_mon_menu(self):
        """モニター切り替え失敗時に表示を現在の出力先へ戻す。"""
        self.rt_mon_dev = self.rt_active_mon
        self.settings["rt_mon_dev"] = self.rt_mon_dev
        save_settings(self.settings)
        try:
            self.rt_mon_menu.set(self.rt_active_mon or "なし")
        except Exception:
            pass

    def _rt_revert_dev_menu(self, kind):
        """入力/出力の切替失敗時に表示を現在のデバイスへ戻す。"""
        if kind == "in":
            self.rt_in_dev = self.rt_active_in
            self.settings["rt_in_dev"] = self.rt_in_dev
            save_settings(self.settings)
            try:
                self.rt_in_menu.set(self.rt_active_in)
            except Exception:
                pass
        elif kind == "out":
            self.rt_out_dev = self.rt_active_out
            self.settings["rt_out_dev"] = self.rt_out_dev
            save_settings(self.settings)
            try:
                self.rt_out_menu.set(self.rt_active_out)
            except Exception:
                pass

    def _rt_open_model_folder(self):
        target = os.path.join(RVC_MODELS_DIR, self.rt_model) \
            if self.rt_model else RVC_MODELS_DIR
        if not os.path.isdir(target):
            target = RVC_MODELS_DIR
        os.makedirs(target, exist_ok=True)
        os.startfile(target)

    def _rt_send(self, s):
        proc = self.rt_proc
        if proc and proc.stdin:
            try:
                proc.stdin.write(s + "\n")
                proc.stdin.flush()
            except Exception:
                pass

    def _rt_set_pitch(self, v):
        self.rt_pitch = int(round(float(v)))
        try:
            self.rt_pitch_label.configure(text=f"{self.rt_pitch:+d}")
        except Exception:
            pass
        self.settings["rt_pitch"] = self.rt_pitch
        save_settings(self.settings)
        self._rt_send(f"pitch={self.rt_pitch}")
        self._rt_save_profile()

    def _rt_set_index_rate(self, v):
        self.rt_index_rate = round(float(v), 2)
        try:
            self.rt_index_label.configure(
                text=f"{self.rt_index_rate:.2f}")
        except Exception:
            pass
        self.settings["rt_index_rate"] = self.rt_index_rate
        save_settings(self.settings)
        self._rt_send(f"index_rate={self.rt_index_rate}")
        self._rt_save_profile()

    def _rt_set_protect(self, v):
        self.rt_protect = round(float(v), 2)
        try:
            self.rt_protect_label.configure(
                text=f"{self.rt_protect:.2f}")
        except Exception:
            pass
        self.settings["rt_protect"] = self.rt_protect
        save_settings(self.settings)
        self._rt_send(f"protect={self.rt_protect}")
        self._rt_save_profile()

    def _rt_save_profile(self):
        """モデル別の設定メモリ: 今のピッチ/Index/Protect を、選択中の
        モデルのプロファイルとして覚える。"""
        if not getattr(self, "rt_model", ""):
            return
        profs = self.settings.get("rt_profiles") or {}
        profs[self.rt_model] = {
            "pitch": self.rt_pitch,
            "index_rate": self.rt_index_rate,
            "protect": self.rt_protect,
        }
        self.settings["rt_profiles"] = profs
        save_settings(self.settings)

    def _rt_apply_profile(self):
        """選択中モデルのプロファイルがあればスライダーへ反映する。"""
        prof = (self.settings.get("rt_profiles") or {}).get(
            getattr(self, "rt_model", ""))
        if not prof:
            return
        pitch = int(prof.get("pitch", self.rt_pitch))
        index = float(prof.get("index_rate", self.rt_index_rate))
        protect = float(prof.get("protect", self.rt_protect))
        for slider, val in ((self.rt_pitch_slider, pitch),
                            (self.rt_index_slider, index),
                            (self.rt_protect_slider, protect)):
            try:
                slider.set(val)
            except Exception:
                pass
        self._rt_set_pitch(pitch)
        self._rt_set_index_rate(index)
        self._rt_set_protect(protect)

    def _rt_set_reverb(self, v):
        self.rt_reverb = float(v)
        try:
            self.rt_reverb_label.configure(
                text=f"{int(round(self.rt_reverb * 100))}%")
        except Exception:
            pass
        self.settings["rt_reverb"] = self.rt_reverb
        save_settings(self.settings)
        self._rt_send(f"reverb={self.rt_reverb}")

    def _rt_set_nr(self, v):
        self.rt_nr_strength = float(v)
        try:
            self.rt_nr_label.configure(
                text="OFF" if self.rt_nr_strength < 0.03
                else f"{int(round(self.rt_nr_strength * 100))}%")
        except Exception:
            pass
        self.settings["rt_nr_strength"] = self.rt_nr_strength
        save_settings(self.settings)
        self._rt_send(
            f"nr={1 if self.rt_nr_strength >= 0.03 else 0}")
        self._rt_send(f"nr_strength={self.rt_nr_strength}")

    def _rt_set_gate(self, v):
        self.rt_gate = float(int(round(float(v))))
        try:
            self.rt_gate_label.configure(text=f"{int(self.rt_gate)} dB")
        except Exception:
            pass
        self.settings["rt_gate"] = self.rt_gate
        save_settings(self.settings)
        self._rt_send(f"gate={self.rt_gate}")

    def _rt_set_gain_db(self, v):
        self.rt_gain_db = float(int(round(float(v))))
        try:
            self.rt_gain_label.configure(
                text=f"{int(self.rt_gain_db):+d} dB")
        except Exception:
            pass
        self.settings["rt_gain_db"] = self.rt_gain_db
        save_settings(self.settings)
        self._rt_send(f"gain_db={self.rt_gain_db}")

    def _rt_set_block(self, v):
        self.rt_block = float(v)
        self.settings["rt_block"] = self.rt_block
        save_settings(self.settings)
        for bv, b in getattr(self, "rt_block_buttons", {}).items():
            self._chip(b, bv == self.rt_block)

    def _rt_set_device(self, v):
        """処理デバイス (GPU/CPU) は全モード共通の設定。RT パネルと
        ⚙設定ダイアログの両方のチップがこの1つの値を指す。"""
        self.process_device = v
        self.settings["process_device"] = self.process_device
        save_settings(self.settings)
        self._paint_device_chips()
        if self.rt_proc:
            self.rt_status_label.configure(
                text="処理デバイスの変更は次回の変換開始から適用されます")

    def _paint_device_chips(self):
        for attr in ("rt_device_buttons", "device_buttons"):
            for dv, b in getattr(self, attr, {}).items():
                try:
                    self._chip(b, dv == self.process_device)
                except Exception:
                    pass

    # ---------- 素の声パススルー (v1.6.6) ----------
    def _rt_toggle_bypass(self):
        """変換 ⇔ 素の声 の切替。出力先は同じままなので、Discord 側の
        マイク設定を変えずに済む。エンジンからの RT_BYPASS 応答で
        表示を確定する。"""
        if not self.rt_proc:
            return
        self._rt_send(f"bypass={0 if self.rt_bypass else 1}")

    def _rt_paint_bypass_btn(self):
        try:
            if THEME == "mod":
                _hk = (f"（{self.hotkey_bypass}）"
                       if self.hotkey_bypass else "")
                if self.rt_bypass:
                    self.rt_bypass_btn.configure(
                        text="● ON" + _hk, text_color=GREEN,
                        fg_color=PANEL2)
                else:
                    self.rt_bypass_btn.configure(
                        text="● OFF" + _hk, text_color=STATUS_RED,
                        fg_color=PANEL2)
                return
            if self.rt_bypass:
                self.rt_bypass_btn.configure(
                    text="変換に戻す", fg_color=ACCENT,
                    text_color=ACCENT_TEXT)
            else:
                self.rt_bypass_btn.configure(
                    text="素の声に切替（変換しない）", fg_color=BTN_BG)
        except Exception:
            pass

    # ---------- RT ボイスプリセット (v1.6.6) ----------
    def _rt_presets_save_settings(self):
        self.settings["rt_presets"] = self.rt_presets
        save_settings(self.settings)

    def _rt_preset_refresh_btns(self):
        frame = getattr(self, "rt_preset_btns", None)
        if frame is None:
            return
        for w in frame.winfo_children():
            w.destroy()
        if THEME == "mod":
            names = [p["name"] for p in self.rt_presets]
            if getattr(self, "rt_preset_sel", "") not in names:
                self.rt_preset_sel = names[0] if names else ""
            menu = ctk.CTkOptionMenu(
                frame,
                values=names if names else ["（プリセットなし）"],
                width=150, height=22, corner_radius=0,
                fg_color=BTN_BG, button_color=BORDER,
                button_hover_color=BTN_BORDER, text_color=TEXT,
                dropdown_fg_color=BTN_BG, dropdown_text_color=TEXT,
                dropdown_hover_color=BORDER,
                font=ctk.CTkFont(size=11, weight="bold"),
                dropdown_font=ctk.CTkFont(size=11),
                command=self._rt_on_preset_menu)
            menu.pack(side="left")
            if self.rt_preset_sel:
                menu.set(self.rt_preset_sel)
            self.rt_preset_menu = menu
            sel = next((p for p in self.rt_presets
                        if p["name"] == self.rt_preset_sel), None)
            hint = self._label(
                frame,
                f"キー: {sel['hotkey']}" if (
                    sel is not None and sel.get("hotkey")) else "",
                10, "bold", GREEN)
            hint.pack(side="left", padx=(6, 0))
            self.rt_preset_key_hint = hint
            return
        if not self.rt_presets:
            self._label(
                frame, "（まだありません。「＋ 今の設定を保存」から作れます）",
                11, "normal", SUB).pack(side="left")
            return
        for p in self.rt_presets[:8]:
            text = p["name"]
            if p.get("hotkey"):
                text += f"（{p['hotkey']}）"
            b = ctk.CTkButton(
                frame, text=text, width=120, height=32, corner_radius=16,
                fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
                command=lambda n=p["name"]: self._rt_apply_preset(n))
            b.pack(side="left", padx=3)
            self.fonts.append((b, 12, "bold"))

    def _mod_input_dialog(self, text, title, initial="",
                          multiline=False):
        """MOD風の入力ダイアログ (最前面ONでも裏に隠れない)。"""
        result = {"value": None}
        dlg = ctk.CTkToplevel(self)
        dlg.title(title)
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        if THEME == "mod":
            dlg.overrideredirect(True)
            try:
                dlg.attributes("-alpha",
                                 getattr(self, "ui_alpha", 0.88))
            except Exception:
                pass
            strip = ctk.CTkFrame(dlg, fg_color=PANEL,
                                 corner_radius=0, height=30)
            strip.pack(fill="x")
            strip.pack_propagate(False)
            tlab = self._label(strip, title, 12, "bold")
            tlab.pack(side="left", padx=(10, 0), pady=4)
            _drag = {"x": 0, "y": 0}

            def _ds(e):
                _drag["x"] = e.x_root - dlg.winfo_x()
                _drag["y"] = e.y_root - dlg.winfo_y()

            def _dm(e):
                dlg.geometry(
                    f"+{e.x_root - _drag['x']}"
                    f"+{e.y_root - _drag['y']}")
            for _w in (strip, tlab):
                _w.bind("<ButtonPress-1>", _ds)
                _w.bind("<B1-Motion>", _dm)

            def _ds_blank(e):
                try:
                    import customtkinter as _ctk
                    _blocked = (
                        _ctk.CTkButton, _ctk.CTkSlider,
                        _ctk.CTkEntry, _ctk.CTkOptionMenu,
                        _ctk.CTkCheckBox, _ctk.CTkRadioButton,
                        _ctk.CTkSwitch, _ctk.CTkTextbox,
                        _ctk.CTkSegmentedButton)
                    _w = e.widget
                    _d = 0
                    while _w is not None and _d < 8:
                        if isinstance(_w, _blocked):
                            return
                        _w = getattr(_w, "master", None)
                        _d += 1
                except Exception:
                    return
                _ds(e)
            dlg.bind("<ButtonPress-1>", _ds_blank)
            dlg.bind("<B1-Motion>", _dm)
        self._dlg_above_menu(dlg)
        self._label(dlg, text, 12, "normal", SUB).pack(
            anchor="w", padx=14, pady=(12, 4))
        if multiline:
            entry = ctk.CTkTextbox(
                dlg, height=118, corner_radius=0,
                fg_color=ENTRY_BG, border_color=BTN_BORDER,
                border_width=1, wrap="word")
            entry.pack(fill="x", padx=14, pady=(0, 8))
            self.fonts.append((entry, 12, "normal"))
            if initial:
                entry.insert("1.0", initial)
        else:
            entry = ctk.CTkEntry(
                dlg, height=30, corner_radius=0, fg_color=ENTRY_BG,
                border_color=BTN_BORDER, border_width=1)
            entry.pack(fill="x", padx=14, pady=(0, 8))
            if initial:
                entry.insert(0, initial)

        def ok():
            if multiline:
                result["value"] = entry.get("1.0", "end-1c")
            else:
                result["value"] = entry.get()
            dlg.destroy()

        def cancel():
            dlg.destroy()

        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(fill="x", padx=14, pady=(0, 12))
        okb = ctk.CTkButton(
            brow, text="OK", width=90, height=28, corner_radius=0,
            fg_color=ACCENT, text_color="#04222B", command=ok)
        okb.pack(side="right")
        self.fonts.append((okb, 12, "bold"))
        cnb = ctk.CTkButton(
            brow, text="キャンセル", width=90, height=28,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=cancel)
        cnb.pack(side="right", padx=(0, 6))
        self.fonts.append((cnb, 12, "bold"))
        if not multiline:
            entry.bind("<Return>", lambda e: ok())
        entry.bind("<Escape>", lambda e: cancel())
        dlg.geometry(f"340x{300 if multiline else 172}")
        self._schedule_center_on_main(dlg)
        try:
            dlg.grab_set()
        except Exception:
            pass
        entry.focus_force()
        self.wait_window(dlg)
        return result["value"]

    def _rt_preset_save(self):
        name = (self._mod_input_dialog(
            "プリセットの名前（例: ゲーム用、歌用）",
            "ボイスプリセットを保存") or "").strip()
        if not name:
            return
        if len(name) > 16:
            self._mod_msg_dialog("VOXFORGE", "名前は16文字までにしてね")
            return
        ent = {"name": name, "model": self.rt_model,
               "pitch": self.rt_pitch,
               "index_rate": self.rt_index_rate,
               "protect": self.rt_protect, "hotkey": ""}
        for i, p in enumerate(self.rt_presets):
            if p["name"] == name:
                ent["hotkey"] = p.get("hotkey", "")
                self.rt_presets[i] = ent
                break
        else:
            if len(self.rt_presets) >= 8:
                self._mod_msg_dialog(
                    "VOXFORGE", "プリセットは8個までです。"
                    "「削除」で古いのを消してね")
                return
            self.rt_presets.append(ent)
        self.rt_preset_sel = name
        self._rt_presets_save_settings()
        self._rt_preset_refresh_btns()
        self._hotkeys_register()

    def _rt_on_preset_menu(self, name):
        if any(p["name"] == name for p in self.rt_presets):
            self.rt_preset_sel = name
            self._rt_apply_preset(name)
            self.after(50, self._rt_preset_refresh_btns)

    def _rt_preset_save_btn(self):
        name = getattr(self, "rt_preset_sel", "")
        tgt = next((p for p in self.rt_presets
                    if p["name"] == name), None)
        if tgt is None:
            self._rt_preset_save()
            return
        tgt["model"] = self.rt_model
        tgt["pitch"] = self.rt_pitch
        tgt["index_rate"] = self.rt_index_rate
        tgt["protect"] = self.rt_protect
        self._rt_presets_save_settings()
        self._rt_preset_refresh_btns()
        try:
            self.rt_status_label.configure(
                text=f"プリセット「{name}」を上書き保存しました")
        except Exception:
            pass

    def _rt_preset_delete_btn(self):
        name = getattr(self, "rt_preset_sel", "")
        if not any(p["name"] == name for p in self.rt_presets):
            self._mod_msg_dialog("VOXFORGE",
                                "先にプリセットを選んでね")
            return
        if not self._mod_confirm_dialog(
                "VOXFORGE",
                f"プリセット「{name}」を削除しますか？"):
            return
        self.rt_presets = [p for p in self.rt_presets
                           if p["name"] != name]
        self.rt_preset_sel = ""
        self._rt_presets_save_settings()
        self._hotkeys_register()
        self._rt_preset_refresh_btns()

    def _rt_preset_hotkey_btn(self):
        name = getattr(self, "rt_preset_sel", "")
        tgt = next((p for p in self.rt_presets
                    if p["name"] == name), None)
        if tgt is None:
            self._mod_msg_dialog("VOXFORGE",
                                "先にプリセットを選んでね")
            return

        def _done(spec):
            tgt["hotkey"] = spec
            self._rt_presets_save_settings()
            self._hotkeys_register()
            self._rt_preset_refresh_btns()

        self._hotkey_capture(
            tgt.get("hotkey", ""), _done,
            prompt=getattr(self, "rt_preset_key_hint", None),
            prompt_text="キー: キーを押して下さい")

    def _rt_apply_preset(self, name):
        p = next((x for x in self.rt_presets if x["name"] == name), None)
        if p is None:
            return
        if p["model"] != self.rt_model:
            disp = next((m["display"] for m in self.rvc_models
                         if m["name"] == p["model"]), None)
            if disp:
                try:
                    self.rt_model_menu.set(disp)
                except Exception:
                    pass
                self._rt_set_model(disp)
        for slider, val in ((self.rt_pitch_slider, p["pitch"]),
                            (self.rt_index_slider, p["index_rate"]),
                            (self.rt_protect_slider, p["protect"])):
            try:
                slider.set(val)
            except Exception:
                pass
        self._rt_set_pitch(p["pitch"])
        self._rt_set_index_rate(p["index_rate"])
        self._rt_set_protect(p["protect"])
        try:
            self.rt_status_label.configure(
                text=f"プリセット「{name}」を適用しました")
        except Exception:
            pass

    def _rt_presets_manage(self):
        dlg = ctk.CTkToplevel(self)
        dlg.title("ボイスプリセットの管理")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._schedule_center_on_main(dlg)
        self._label(dlg, "ボイスプリセットの管理", 15, "bold").pack(
            anchor="w", padx=18, pady=(14, 4))
        self._label(
            dlg, "キー設定をすると、他のアプリの画面のままでも"
                 "そのボイスに切り替えられます。",
            12, "normal", SUB, wraplength=440).pack(
            anchor="w", padx=18, pady=(0, 6))
        body = ctk.CTkFrame(dlg, fg_color=BG)
        body.pack(anchor="w", padx=18, pady=(0, 6), fill="x")

        def _preset_key_set(name, spec):
            for p in self.rt_presets:
                if p["name"] == name:
                    p["hotkey"] = spec
            self._rt_presets_save_settings()
            self._hotkeys_register()
            self._rt_preset_refresh_btns()
            rebuild()

        def _preset_key(name):
            cur = next((p.get("hotkey", "") for p in self.rt_presets
                        if p["name"] == name), "")
            self._hotkey_capture(
                cur, lambda spec: _preset_key_set(name, spec))

        def _preset_del(name):
            self.rt_presets = [p for p in self.rt_presets
                               if p["name"] != name]
            self._rt_presets_save_settings()
            self._hotkeys_register()
            self._rt_preset_refresh_btns()
            rebuild()

        def rebuild():
            for w in body.winfo_children():
                w.destroy()
            if not self.rt_presets:
                self._label(body, "プリセットがまだありません。",
                            13, "normal", SUB).pack(
                    anchor="w", pady=(0, 6))
                return
            for p in list(self.rt_presets):
                row = ctk.CTkFrame(body, fg_color=BG)
                row.pack(anchor="w", pady=3, fill="x")
                self._label(
                    row, f"{p['name']}（{p['model']}）", 13,
                    "bold").pack(side="left")
                self._label(
                    row, "キー: " + (p.get("hotkey") or "なし"),
                    12, "normal", SUB).pack(side="left", padx=(10, 0))
                kb = ctk.CTkButton(
                    row, text="キー設定", width=84, height=32,
                    corner_radius=16, fg_color=BTN_BG,
                    border_color=BTN_BORDER, border_width=2,
                    command=lambda n=p["name"]: _preset_key(n))
                kb.pack(side="right")
                self.fonts.append((kb, 12, "bold"))
                xb = ctk.CTkButton(
                    row, text="キーなし", width=84, height=32,
                    corner_radius=16, fg_color=BTN_BG,
                    border_color=BTN_BORDER, border_width=2,
                    command=lambda n=p["name"]: _preset_key_set(n, ""))
                xb.pack(side="right", padx=(0, 6))
                self.fonts.append((xb, 12, "bold"))
                db = ctk.CTkButton(
                    row, text="削除", width=70, height=32,
                    corner_radius=16, fg_color=BTN_BG,
                    border_color=BTN_BORDER, border_width=2,
                    command=lambda n=p["name"]: _preset_del(n))
                db.pack(side="right", padx=(0, 6))
                self.fonts.append((db, 12, "bold"))

        rebuild()
        cb = ctk.CTkButton(
            dlg, text="閉じる", width=120, height=38, corner_radius=18,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            command=dlg.destroy)
        cb.pack(anchor="w", padx=18, pady=(8, 16))
        self.fonts.append((cb, 14, "bold"))

    # ---------- グローバルホットキー (v1.6.6) ----------
    @staticmethod
    def _hotkey_parse(spec):
        """'Ctrl+Shift+F9' のような文字列を (mods, vk) にする。"""
        if not spec:
            return None
        mods = 0
        key = None
        for part in str(spec).split("+"):
            p = part.strip()
            low = p.lower()
            if low == "ctrl":
                mods |= 0x0002
            elif low == "alt":
                mods |= 0x0001
            elif low == "shift":
                mods |= 0x0004
            elif low == "win":
                mods |= 0x0008
            elif p:
                key = p
        if not key:
            return None
        if len(key) == 1 and key.isalnum():
            return mods, ord(key.upper())
        low = key.lower()
        if low.startswith("f") and low[1:].isdigit():
            n = int(low[1:])
            if 1 <= n <= 24:
                return mods, 0x70 + n - 1
        if low == "space":
            return mods, 0x20
        named = {"ins": 0x2D, "insert": 0x2D, "del": 0x2E,
                 "delete": 0x2E, "home": 0x24, "end": 0x23,
                 "pgup": 0x21, "pageup": 0x21, "prior": 0x21,
                 "pgdn": 0x22, "pagedown": 0x22, "next": 0x22,
                 "up": 0x26, "down": 0x28, "left": 0x25,
                 "right": 0x27, "enter": 0x0D, "return": 0x0D,
                 "tab": 0x09, "backspace": 0x08}
        if low in named:
            return mods, named[low]
        return None

    def _hotkeys_register(self):
        """設定に合わせてグローバルホットキーを登録し直す (Windows)。"""
        try:
            import ctypes
            old = getattr(self, "_hk_thread_obj", None)
            if old is not None and getattr(self, "_hk_tid", None):
                try:
                    ctypes.windll.user32.PostThreadMessageW(
                        self._hk_tid, 0x0012, 0, 0)  # WM_QUIT
                except Exception:
                    pass
                old.join(timeout=0.6)
                self._hk_tid = None
                self._hk_thread_obj = None
        except Exception:
            pass
        mapping = {}
        actions = {}
        hid = 1
        for which, spec in (("bypass", self.hotkey_bypass),
                            ("rt", self.hotkey_rt),
                            ("menu", self.hotkey_menu)):
            parsed = self._hotkey_parse(spec)
            if parsed:
                mapping[hid] = parsed
                actions[hid] = (which, "")
                hid += 1
        for i, p in enumerate(self.rt_presets):
            parsed = self._hotkey_parse(p.get("hotkey", ""))
            if parsed:
                mapping[100 + i] = parsed
                actions[100 + i] = ("preset", p["name"])
        self._hk_actions = actions
        if not mapping:
            return
        t = threading.Thread(target=self._hk_pump, args=(mapping,),
                             daemon=True)
        self._hk_thread_obj = t
        t.start()

    def _hk_pump(self, mapping):
        import ctypes
        from ctypes import wintypes
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            self._hk_tid = kernel32.GetCurrentThreadId()
            for hid, (mods, vk) in mapping.items():
                user32.RegisterHotKey(None, hid, mods | 0x4000, vk)
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    self.hotkey_queue.put(int(msg.wParam))
            for hid in mapping:
                try:
                    user32.UnregisterHotKey(None, hid)
                except Exception:
                    pass
        except Exception:
            pass

    def _hotkey_poll(self):
        try:
            while True:
                hid = self.hotkey_queue.get_nowait()
                which, name = self._hk_actions.get(hid, ("", ""))
                if which == "bypass":
                    self._rt_toggle_bypass()
                elif which == "rt":
                    self._hotkey_toggle_rt()
                elif which == "menu":
                    self._toggle_menu_visible()
                elif which == "preset":
                    self._rt_apply_preset(name)
        except queue.Empty:
            pass
        self.after(200, self._hotkey_poll)

    def _hotkey_toggle_rt(self):
        if self.rt_proc:
            self._rt_stop()
            return
        if self.mode != "realtime":
            self._set_mode("realtime")
        self._rt_start()

    def _set_hotkey(self, which, spec):
        if which == "bypass":
            self.hotkey_bypass = spec
            self.settings["hotkey_bypass"] = spec
        elif which == "rt":
            self.hotkey_rt = spec
            self.settings["hotkey_rt"] = spec
        elif which == "menu":
            self.hotkey_menu = spec
            self.settings["hotkey_menu"] = spec
        save_settings(self.settings)
        self._hotkeys_register()
        self._refresh_hotkey_labels()

    def _refresh_hotkey_labels(self):
        labels = getattr(self, "_hk_labels", {})
        for which, spec in (("bypass", self.hotkey_bypass),
                            ("rt", self.hotkey_rt),
                            ("menu", self.hotkey_menu)):
            lab = labels.get(which)
            if lab is not None:
                try:
                    if spec:
                        lab.configure(text=spec,
                                      text_color=GREEN)
                    else:
                        lab.configure(text="未設定",
                                      text_color=STATUS_RED)
                except Exception:
                    pass
        self._rt_paint_bypass_btn()

    def _hotkey_capture_for(self, which):
        cur = {"bypass": self.hotkey_bypass,
               "rt": self.hotkey_rt,
               "menu": self.hotkey_menu}.get(which, "")
        self._hotkey_capture(
            cur, lambda spec: self._set_hotkey(which, spec),
            prompt=getattr(self, "_hk_labels", {}).get(which))

    def _hk_keysym_name(self, keysym):
        """Tk の keysym を割り当て文字列のキー名にする。"""
        low = keysym.lower()
        if len(keysym) == 1 and keysym.isalnum():
            return keysym.upper()
        if low.startswith("f") and low[1:].isdigit() \
                and 1 <= int(low[1:]) <= 12:
            return "F" + low[1:]
        table = {"space": "Space", "insert": "Ins",
                 "delete": "Del", "home": "Home", "end": "End",
                 "prior": "PgUp", "next": "PgDn", "up": "Up",
                 "down": "Down", "left": "Left", "right": "Right",
                 "return": "Enter", "kp_enter": "Enter",
                 "tab": "Tab", "backspace": "BackSpace"}
        return table.get(low)

    def _hk_capture_cancel(self):
        st = getattr(self, "_hk_capture_state", None)
        if st is not None:
            try:
                st["finish"](None)
            except Exception:
                self._hk_capture_state = None

    def _hotkey_capture(self, current, on_done, prompt=None,
                        prompt_text="キーを押して下さい"):
        """ポップアップなしのキー取得: 呼び出し側の表示を
        「キーを押して下さい」に変えて、次のキー入力を
        割り当てにする。Esc でやめる。"""
        self._hk_capture_cancel()
        prev = None
        if prompt is not None:
            try:
                prev = (prompt.cget("text"),
                        prompt.cget("text_color"))
                prompt.configure(text=prompt_text,
                                 text_color=ACCENT)
            except Exception:
                prev = None
        state = {"done": False, "held": set(), "fids": [],
                 "blink_id": None, "blink_on": True}

        def blink():
            if state["done"] or prompt is None:
                return
            try:
                state["blink_on"] = not state["blink_on"]
                prompt.configure(
                    text_color=(ACCENT if state["blink_on"]
                                else SUB))
            except Exception:
                pass
            state["blink_id"] = self.after(450, blink)

        def finish(spec):
            if state["done"]:
                return
            state["done"] = True
            self._hk_capture_state = None
            if state["blink_id"] is not None:
                try:
                    self.after_cancel(state["blink_id"])
                except Exception:
                    pass
                state["blink_id"] = None
            for seq, fid in state["fids"]:
                try:
                    self.unbind_all(seq, fid)
                except Exception:
                    pass
            if spec is None and prompt is not None and prev:
                try:
                    prompt.configure(text=prev[0],
                                     text_color=prev[1])
                except Exception:
                    pass
            if spec is not None:
                on_done(spec)

        def on_press(e):
            low = e.keysym.lower()
            if low in ("control_l", "control_r"):
                state["held"].add("ctrl")
                return
            if low in ("alt_l", "alt_r"):
                state["held"].add("alt")
                return
            if low in ("shift_l", "shift_r"):
                state["held"].add("shift")
                return
            if low == "escape":
                finish(None)
                return
            key = self._hk_keysym_name(e.keysym)
            if key is None:
                return
            parts = []
            if "ctrl" in state["held"]:
                parts.append("Ctrl")
            if "alt" in state["held"]:
                parts.append("Alt")
            if "shift" in state["held"]:
                parts.append("Shift")
            finish("+".join(parts + [key]))

        def on_release(e):
            low = e.keysym.lower()
            if low in ("control_l", "control_r"):
                state["held"].discard("ctrl")
            elif low in ("alt_l", "alt_r"):
                state["held"].discard("alt")
            elif low in ("shift_l", "shift_r"):
                state["held"].discard("shift")

        state["fids"] = [
            ("<KeyPress>", self.bind_all("<KeyPress>", on_press,
                                         add="+")),
            ("<KeyRelease>", self.bind_all("<KeyRelease>",
                                           on_release, add="+")),
        ]
        self._hk_capture_state = {"finish": finish}
        if prompt is not None:
            state["blink_id"] = self.after(450, blink)
        self.after(20000, lambda: finish(None))
        try:
            self.focus_force()
        except Exception:
            pass

    # ---------- 学習素材チェック (v1.6.6) ----------
    def _material_check_start(self, path, token):
        self.material_info = None
        self.material_warnings = []
        self._material_path = path
        try:
            self.train_check_label.configure(
                text="素材チェック中…", text_color=SUB)
        except Exception:
            pass
        threading.Thread(target=self._material_thread,
                         args=(path, token), daemon=True).start()

    def _material_thread(self, path, token):
        script = (
            "import sys, json\n"
            "import numpy as np\n"
            "import soundfile as sf\n"
            "path = sys.argv[1]\n"
            "info = sf.info(path)\n"
            "sr = info.samplerate\n"
            "frames = 0; peak = 0.0; sumsq = 0.0; sil = 0; clip = 0\n"
            "for block in sf.blocks(path, blocksize=65536):\n"
            "    a = np.abs(block)\n"
            "    m = a.max(axis=1) if a.ndim > 1 else a\n"
            "    frames += len(m)\n"
            "    if len(m):\n"
            "        peak = max(peak, float(m.max()))\n"
            "    sumsq += float(np.sum(m.astype(np.float64) ** 2))\n"
            "    sil += int(np.sum(m < 0.003))\n"
            "    clip += int(np.sum(m >= 0.999))\n"
            "dur = frames / sr if sr else 0.0\n"
            "rms = (sumsq / frames) ** 0.5 if frames else 0.0\n"
            "print('MATERIAL ' + json.dumps({"
            "'duration': dur, 'peak': peak, 'rms': rms, "
            "'silence': (sil / frames) if frames else 0.0, "
            "'clip': (clip / frames) if frames else 0.0}))\n"
        )
        try:
            if not os.path.exists(VENV_PY):
                return
            r = subprocess.run(
                [VENV_PY, "-c", script, path],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=300)
            for line in (r.stdout or "").splitlines():
                if line.startswith("MATERIAL "):
                    self.msg_queue.put(
                        f"__MATERIAL__ {token}|{line[9:]}")
                    return
        except Exception:
            pass

    def _material_apply(self, info):
        self.material_info = info
        warns = []
        dur = float(info.get("duration", 0) or 0)
        sil = float(info.get("silence", 0) or 0)
        clip = float(info.get("clip", 0) or 0)
        rms = float(info.get("rms", 0) or 0)
        if dur and dur < 180:
            warns.append(
                f"素材が短いです（{int(dur) // 60}分{int(dur) % 60}秒）。"
                "5分以上あると声が安定します")
        if sil > 0.5:
            warns.append(
                f"無音の部分が {int(sil * 100)}% と多めです。"
                "声だけの素材が理想です")
        if clip > 0.005:
            warns.append(
                f"音割れ（クリッピング）が {clip * 100:.1f}% あります。"
                "録音の音量を下げると綺麗になります")
        if rms and rms < 0.006:
            warns.append("全体の音量がかなり小さめです")
        self.material_warnings = warns
        try:
            if warns:
                self.train_check_label.configure(
                    text="素材チェック: ⚠ " + " / ".join(warns),
                    text_color=STATUS_ORANGE)
            else:
                self.train_check_label.configure(
                    text=f"素材チェック: 問題なし"
                         f"（長さ {int(dur) // 60}分{int(dur) % 60}秒"
                         f"・無音 {int(sil * 100)}%）",
                    text_color=GREEN)
        except Exception:
            pass

    def _rt_model_files(self, name=None):
        """指定モデル (省略時は選択中) の (pth, index) を返す。
        無ければ (None, None)。"""
        name = name if name is not None else self.rt_model
        d = os.path.join(RVC_MODELS_DIR, name or "")
        if not name or not os.path.isdir(d):
            return None, None
        files = os.listdir(d)
        pths = sorted(f for f in files if f.lower().endswith(".pth"))
        if not pths:
            return None, None
        idxs = sorted(f for f in files if f.lower().endswith(".index"))
        return (os.path.join(d, pths[0]),
                os.path.join(d, idxs[0]) if idxs else "")

    # ---------- 入力元 (マイク / アプリ) と録音 ----------
    def _rt_set_source(self, src):
        self.rt_source = src
        self.settings["rt_source"] = src
        save_settings(self.settings)
        for v, b in getattr(self, "rt_src_buttons", {}).items():
            try:
                b.configure(
                    fg_color=ACCENT if v == src else BTN_BG,
                    text_color="#04222B" if v == src else TEXT)
            except Exception:
                pass
        mic_row = getattr(self, "rt_mic_row", None)
        app_row = getattr(self, "rt_app_row", None)
        out_row = getattr(self, "rt_out_row", None)
        kw = {"fill": "x", "padx": 10, "pady": 2}
        if out_row is not None:
            kw["before"] = out_row
        try:
            if src == "app":
                if mic_row is not None:
                    mic_row.pack_forget()
                if app_row is not None:
                    app_row.pack(**kw)
                self._rt_refresh_apps()
            else:
                if app_row is not None:
                    app_row.pack_forget()
                if mic_row is not None:
                    mic_row.pack(**kw)
        except Exception:
            pass
        self._rt_source_live_switch(src)

    def _rt_source_live_switch(self, src):
        # 変換中の入力元切替 (失敗したら表示を元に戻す)
        if not self.rt_proc or src == self.rt_active_source:
            return
        if src == "app":
            pid = self._rt_resolve_app_pid()
            if pid is None:
                self.rt_source = self.rt_active_source
                self.settings["rt_source"] = self.rt_source
                save_settings(self.settings)
                self._rt_set_source(self.rt_active_source)
                self.rt_status_label.configure(
                    text="アプリが見つかりません（起動してから"
                         "切り替えてね）")
                return
            self._rt_send(f"app={pid}")
            self.rt_status_label.configure(
                text="アプリ音声に切り替え中…")
        else:
            idx = self.rt_dev_map.get(self.rt_in_dev)
            if idx is None:
                self.rt_source = self.rt_active_source
                self.settings["rt_source"] = self.rt_source
                save_settings(self.settings)
                self._rt_set_source(self.rt_active_source)
                return
            self.rt_pending_in = self.rt_in_dev
            self._rt_send(f"input={idx}")
            self.rt_status_label.configure(
                text="マイク入力に切り替え中…")

    def _rt_list_apps(self):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        found = {}
        own_pid = os.getpid()
        own_exe = os.path.basename(sys.executable).lower()

        def cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                n = user32.GetWindowTextLengthW(hwnd)
                if n == 0:
                    return True
                tbuf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, tbuf, n + 1)
                title = tbuf.value.strip()
                if not title or title == "Program Manager":
                    return True
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(
                    hwnd, ctypes.byref(pid))
                if pid.value == own_pid or pid.value in found:
                    return True
                h = kernel32.OpenProcess(0x1000, False, pid.value)
                if not h:
                    return True
                try:
                    pbuf = ctypes.create_unicode_buffer(512)
                    size = wintypes.DWORD(512)
                    if not kernel32.QueryFullProcessImageNameW(
                            h, 0, pbuf, ctypes.byref(size)):
                        return True
                    exe = pbuf.value.replace("\\", "/") \
                        .split("/")[-1]
                finally:
                    kernel32.CloseHandle(h)
                if exe.lower() == own_exe:
                    return True
                stem = exe[:-4] if exe.lower().endswith(".exe") \
                    else exe
                label = f"{stem}｜{title[:22]}"
                found[pid.value] = {"label": label, "exe": exe,
                                    "pid": pid.value}
            except Exception:
                pass
            return True

        proc_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(proc_type(cb), 0)
        return sorted(found.values(),
                      key=lambda a: a["exe"].lower())

    def _rt_refresh_apps(self):
        apps = self._rt_list_apps()
        self.rt_app_map = {a["label"]: a for a in apps}
        labels = [a["label"] for a in apps]
        try:
            self.rt_app_menu.configure(
                values=labels or ["（アプリがありません）"])
            sel = next((a["label"] for a in apps
                        if a["exe"].lower()
                        == self.rt_app_exe.lower()), None)
            if sel:
                self.rt_app_menu.set(sel)
            elif labels:
                self.rt_app_menu.set(labels[0])
                self.rt_app_exe = apps[0]["exe"]
        except Exception:
            pass

    def _rt_set_app(self, label):
        a = self.rt_app_map.get(label)
        if a:
            self.rt_app_exe = a["exe"]
            self.settings["rt_app_exe"] = a["exe"]
            save_settings(self.settings)
            if self.rt_proc and self.rt_active_source == "app":
                self._rt_send(f"app={a['pid']}")
                self.rt_status_label.configure(
                    text="アプリを切り替え中…")

    def _rt_resolve_app_pid(self):
        if not self.rt_app_exe:
            return None
        for a in self._rt_list_apps():
            if a["exe"].lower() == self.rt_app_exe.lower():
                return a["pid"]
        return None

    def _rt_rec_path(self):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if self.rt_source == "app" and self.rt_app_exe:
            stem = self.rt_app_exe[:-4] \
                if self.rt_app_exe.lower().endswith(".exe") \
                else self.rt_app_exe
            name = f"録音_{stem}_{stamp}.wav"
        else:
            name = f"録音_マイク_{stamp}.wav"
        return os.path.join(OUTDIR, name)

    def _rt_paint_rec_btn(self):
        try:
            if self.rt_rec_on:
                self.rt_rec_btn.configure(text="● ON",
                                          text_color=GREEN)
            else:
                self.rt_rec_btn.configure(text="● OFF",
                                          text_color=STATUS_RED)
        except Exception:
            pass

    def _rt_toggle_rec(self):
        self.rt_rec_on = not self.rt_rec_on
        self._rt_paint_rec_btn()
        if self.rt_proc:
            if self.rt_rec_on:
                self.rt_rec_path = self._rt_rec_path()
                self._rt_send(f"record={self.rt_rec_path}")
            else:
                self._rt_send("record=")
        elif self.rt_rec_on:
            try:
                self.rt_note.configure(
                    text="録音は変換開始と同時に始まります")
            except Exception:
                pass


    # ---------- 録音モード (v27: Suzu 依頼で独立モード化) ----------
    def _build_record_mod(self, parent):
        P = self.record_panel = ctk.CTkFrame(
            parent, fg_color=PANEL2, border_color=BORDER,
            border_width=1, corner_radius=0)
        hdr = ctk.CTkFrame(P, fg_color=PANEL2)
        hdr.pack(fill="x", padx=10, pady=(6, 2))
        self._label(hdr, "録音", 13, "bold").pack(side="left")
        self.rec_status_label = self._label(
            hdr, "待機中", 11, "bold", ACCENT)
        self.rec_status_label.pack(side="right")
        self.rec_report_btn = ctk.CTkButton(
            hdr, text="レポートを送る", width=104, height=24,
            corner_radius=0, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=1,
            command=self._send_last_error_report)
        self.rec_report_btn.pack(side="right", padx=(0, 6))
        self.rec_report_btn.pack_forget()
        self.fonts.append((self.rec_report_btn, 11, "bold"))

        def hair():
            ctk.CTkFrame(P, fg_color=BORDER, height=1).pack(
                fill="x", padx=6)

        def row(title):
            f = ctk.CTkFrame(P, fg_color=PANEL2)
            f.pack(fill="x", padx=10, pady=2)
            self._label(f, title, 11, "normal", TEXT, width=118,
                        anchor="w").pack(side="left")
            return f

        self._label(
            P, "マイクやアプリの音を、そのままファイルに保存します。"
               "声モデルの学習素材づくりにも使えます。",
            11, "normal", SUB, wraplength=420).pack(
            anchor="w", padx=10, pady=(0, 2))
        hair()
        f = row("入力元")
        self.rec_src_buttons = {}
        for _v, _t in (("mic", "マイク"), ("app", "アプリ")):
            _b = ctk.CTkButton(
                f, text=_t, width=76, height=22, corner_radius=0,
                fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=1,
                command=lambda vv=_v: self._rec_set_source(vv))
            _b.pack(side="left", padx=2)
            self.rec_src_buttons[_v] = _b
            self.fonts.append((_b, 12, "bold"))
        hair()
        f = row("マイク（入力）")
        self.rec_mic_row = f
        self.rec_in_menu = ctk.CTkOptionMenu(
            f, values=["（読み込み中…）"], height=24, corner_radius=0,
            fg_color=ENTRY_BG, button_color=BTN_BG,
            command=self._rec_set_dev)
        self.rec_in_menu.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.rec_in_menu, 11, "normal"))
        f = row("アプリ（音声）")
        self.rec_app_row = f
        self.rec_app_menu = ctk.CTkOptionMenu(
            f, values=["（アプリがありません）"], height=24,
            corner_radius=0, fg_color=ENTRY_BG, button_color=BTN_BG,
            command=self._rec_set_app)
        self.rec_app_menu.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.rec_app_menu, 11, "normal"))
        self.rec_app_btn = ctk.CTkButton(
            f, text="更新", width=52, height=24, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._rec_refresh_apps)
        self.rec_app_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.rec_app_btn, 11, "bold"))
        hair()
        f = row("ファイル形式")
        self.rec_fmt_row = f
        self.rec_fmt_buttons = {}
        for _v, _t in (("wav", "WAV"), ("mp3", "MP3"),
                       ("flac", "FLAC")):
            _b = ctk.CTkButton(
                f, text=_t, width=64, height=22, corner_radius=0,
                fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=1,
                command=lambda vv=_v: self._rec_set_format(vv))
            _b.pack(side="left", padx=2)
            self.rec_fmt_buttons[_v] = _b
            self.fonts.append((_b, 12, "bold"))
        hair()
        self._label(
            P, "保存先は出力フォルダ（ファイル名は「録音_日時」）",
            11, "normal", SUB, wraplength=420).pack(
            anchor="w", padx=10, pady=(2, 6))
        self._rec_set_source(self.rec_source)
        self._rec_set_format(self.rec_format)

    # ---------- カット編集 (2026-12-13 Suzu 依頼) ----------
    # 学習に使いたい部分だけ切り取って繋げる横長の別ウィンドウ。
    # メイン画面のモードは切り替えず、メニューから開く。

    # ---------- 音程ずらし編集 (2026-12-14 Suzu 依頼) ----------
    # 曲の一部だけ音程をずらして「ん？違う曲か〜」な曲を作る
    # 別ウィンドウ。波形で範囲を選び、半音単位 (0.5刻み) で
    # ずらす区間を積んでいく。重なった区間は後から追加した方が
    # 優先。書き出しは ffmpeg rubberband で区間ごとに移調し、
    # 境目は短いフェードでつなぐ。
    def _open_pitch_editor(self):
        win = getattr(self, "pitch_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    self._pitch_raise()
                    win.focus_force()
                    return
            except Exception:
                pass
            self.pitch_win = None
        if not self.pitch_path and self.input_path \
                and os.path.isfile(self.input_path):
            self.pitch_path = self.input_path
        dlg = ctk.CTkToplevel(self)
        self.pitch_win = dlg
        dlg.title("VOXFORGE メロディ抽出")
        dlg.configure(fg_color=BG)
        dlg.geometry("1000x640")
        dlg.minsize(760, 520)
        self._mod_dialog_shell(dlg, "メロディ抽出")
        close_btn = ctk.CTkButton(
            dlg, text="✕", width=30, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._pitch_close)
        close_btn.place(relx=1.0, x=-8, y=4, anchor="ne")
        self.fonts.append((close_btn, 11, "bold"))
        self._pitch_maximized = False
        self._pitch_prev_geom = None
        self.pitch_max_btn = ctk.CTkButton(
            dlg, text="⤢", width=30, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER,
            border_width=1, command=self._pitch_toggle_maximize)
        self.pitch_max_btn.place(relx=1.0, x=-44, y=4, anchor="ne")
        self.fonts.append((self.pitch_max_btn, 11, "bold"))
        dlg.protocol("WM_DELETE_WINDOW", self._pitch_close)
        self._build_pitch_editor(dlg)
        grip = self._label(dlg, "⤡", 14, "bold", SUB)
        grip.place(relx=1.0, rely=1.0, x=-4, y=-2, anchor="se")
        grip._no_drag = True
        _rs = {}

        def _rs_start(e):
            _rs["x"] = e.x_root
            _rs["y"] = e.y_root
            _rs["w"] = dlg.winfo_width()
            _rs["h"] = dlg.winfo_height()

        def _rs_move(e):
            if "w" not in _rs:
                return
            nw = max(760, _rs["w"] + e.x_root - _rs["x"])
            nh = max(520, _rs["h"] + e.y_root - _rs["y"])
            dlg.geometry(f"{nw}x{nh}")
        grip.bind("<ButtonPress-1>", _rs_start)
        grip.bind("<B1-Motion>", _rs_move)
        dlg.bind("<ButtonPress-1>",
                 lambda e: self._pitch_raise(), add="+")
        dlg.bind("<FocusIn>", lambda e: self._pitch_raise(),
                 add="+")
        dlg.bind("<space>", self._pitch_key_space)
        dlg.bind("<Delete>", self._pitch_key_delete)
        if _DND:
            for w in (dlg, self.pitch_wave, self.pitch_list):
                try:
                    w.drop_target_register(DND_FILES)
                    w.dnd_bind("<<Drop>>", self._pitch_on_drop)
                except Exception:
                    pass
        self._pitch_segments_refresh()
        if self.pitch_path:
            self._pitch_load(self.pitch_path)

    def _pitch_raise(self):
        win = getattr(self, "pitch_win", None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                return
            if getattr(self, "always_on_top", False):
                self.attributes("-topmost", False)
                win.attributes("-topmost", True)
            win.lift()
        except Exception:
            pass

    def _pitch_toggle_maximize(self):
        win = getattr(self, "pitch_win", None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                return
            if getattr(self, "_pitch_maximized", False):
                prev = self._pitch_prev_geom
                self._pitch_maximized = False
                self._pitch_prev_geom = None
                if prev:
                    win.geometry(prev)
                self.pitch_max_btn.configure(text="⤢")
            else:
                self._pitch_prev_geom = win.geometry()
                x, y = 0, 0
                w = win.winfo_screenwidth()
                h = win.winfo_screenheight()
                try:
                    import ctypes
                    from ctypes import wintypes
                    rect = wintypes.RECT()
                    if ctypes.windll.user32.SystemParametersInfoW(
                            0x0030, 0, ctypes.byref(rect), 0):
                        x, y = rect.left, rect.top
                        w = rect.right - rect.left
                        h = rect.bottom - rect.top
                except Exception:
                    pass
                win.geometry(f"{w}x{h}+{x}+{y}")
                self._pitch_maximized = True
                self.pitch_max_btn.configure(text="⧉")
            self._pitch_raise()
        except Exception:
            pass

    def _pitch_close(self):
        self._pitch_stop()
        win = getattr(self, "pitch_win", None)
        self.pitch_win = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _build_pitch_editor(self, dlg):
        body = ctk.CTkFrame(dlg, fg_color=BG)
        body.pack(fill="both", expand=True, padx=12, pady=(34, 12))
        top = ctk.CTkFrame(body, fg_color=BG)
        top.pack(fill="x")
        self._cut_btn(top, "ファイルを選ぶ", 130,
                      self._pitch_pick_file).pack(side="left")
        self.pitch_file_label = self._label(
            top, "ファイルを選んでね（ドロップでもOK）", 12,
            "bold")
        self.pitch_file_label.pack(side="left", padx=(10, 0))
        self.pitch_status = self._label(top, "", 11, "normal",
                                        SUB)
        self.pitch_status.pack(side="right")
        self.pitch_wave = tk.Canvas(
            body, height=230, bg=PANEL, highlightthickness=1,
            highlightbackground=BORDER)
        self.pitch_wave.pack(fill="x", pady=(10, 4))
        self.pitch_wave.bind("<Configure>",
                             lambda e: self._pitch_draw())
        self.pitch_wave.bind("<ButtonPress-1>",
                             self._pitch_wave_press)
        self.pitch_wave.bind("<B1-Motion>",
                             self._pitch_wave_drag)
        self.pitch_wave.bind("<ButtonRelease-1>",
                             self._pitch_wave_release)
        self.pitch_time_label = self._label(body, "", 11,
                                            "normal", SUB)
        self.pitch_time_label.pack(anchor="w")
        mrow = ctk.CTkFrame(body, fg_color=BG)
        self.pitch_mode_row = mrow
        mrow.pack(fill="x", pady=(8, 0))
        self._label(mrow, "編集の仕方", 11, "bold").pack(
            side="left")
        self.pitch_mode_buttons = {}
        for _v, _t in (("segment", "区間ずらし"),
                       ("note", "音符編集")):
            _b = self._cut_btn(
                mrow, _t, 110,
                lambda vv=_v: self._pitch_set_edit_mode(vv))
            _b.pack(side="left", padx=(8, 0))
            self.pitch_mode_buttons[_v] = _b
        self.pitch_seg_panel = ctk.CTkFrame(body, fg_color=BG)
        self.pitch_seg_panel.pack(fill="both", expand=True)
        # おまかせランダム (2026-12-14 Suzu 依頼)
        rnd = ctk.CTkFrame(self.pitch_seg_panel, fg_color=PANEL,
                           corner_radius=0,
                           border_color=BORDER, border_width=1)
        rnd.pack(fill="x", pady=(8, 0))
        rr = ctk.CTkFrame(rnd, fg_color=PANEL)
        rr.pack(fill="x", padx=10, pady=8)
        self._cut_btn(rr, "🎲 おまかせでランダムにずらす", 230,
                      self._pitch_randomize,
                      accent=True).pack(side="left")
        self._label(rr, "強さ", 11, "bold").pack(
            side="left", padx=(14, 2))
        self.pitch_rnd_buttons = {}
        for _v, _t in (("weak", "弱め"), ("normal", "標準"),
                       ("strong", "強め")):
            _b = self._cut_btn(
                rr, _t, 58,
                lambda vv=_v: self._pitch_set_rnd(vv))
            _b.pack(side="left", padx=2)
            self.pitch_rnd_buttons[_v] = _b
        self._label(
            rr, "押すたびに振り直します。気に入らなければ"
                "もう1回押してね",
            10, "normal", SUB).pack(side="left", padx=(12, 0))
        self._pitch_set_rnd(self.pitch_rnd)
        # 音程コントロール
        crow = ctk.CTkFrame(self.pitch_seg_panel, fg_color=PANEL,
                            corner_radius=0,
                            border_color=BORDER, border_width=1)
        crow.pack(fill="x", pady=(8, 0))
        r1 = ctk.CTkFrame(crow, fg_color=PANEL)
        r1.pack(fill="x", padx=10, pady=(8, 2))
        self._label(r1, "ずらす音程", 12, "bold").pack(side="left")
        self.pitch_shift_label = self._label(
            r1, "+2.0 半音", 14, "bold", ACCENT)
        self.pitch_shift_label.pack(side="left", padx=(10, 0))
        self._cut_btn(r1, "−1", 44,
                      lambda: self._pitch_shift_add(-1.0)).pack(
                          side="left", padx=(12, 2))
        self._cut_btn(r1, "+1", 44,
                      lambda: self._pitch_shift_add(1.0)).pack(
                          side="left", padx=2)
        for v in (-4.0, -2.0, 2.0, 4.0, 7.0, 12.0):
            self._cut_btn(
                r1, f"{v:+.0f}", 44,
                lambda vv=v: self._pitch_shift_set(vv)).pack(
                    side="left", padx=2)
        self.pitch_slider = ctk.CTkSlider(
            crow, from_=-12, to=12, number_of_steps=48,
            command=self._pitch_slider_moved)
        self.pitch_slider.set(self.pitch_shift)
        self.pitch_slider.pack(fill="x", padx=10, pady=(2, 2))
        r2 = ctk.CTkFrame(crow, fg_color=PANEL)
        r2.pack(fill="x", padx=10, pady=(2, 8))
        self._cut_btn(r2, "この範囲に適用", 150,
                      self._pitch_add_segment,
                      accent=True).pack(side="left")
        self._cut_btn(r2, "選択を試聴", 110,
                      self._pitch_preview_sel).pack(
                          side="left", padx=(8, 0))
        self._cut_btn(r2, "全体を試聴", 110,
                      self._pitch_preview_all).pack(
                          side="left", padx=(8, 0))
        self._cut_btn(r2, "⏹ 停止", 80,
                      self._pitch_stop).pack(side="left",
                                             padx=(8, 0))
        self._label(
            r2, "波形をドラッグで範囲選択。区間が重なったら"
                "後から追加した方が優先されます",
            10, "normal", SUB).pack(side="left", padx=(12, 0))
        # 区間リスト
        lrow = ctk.CTkFrame(self.pitch_seg_panel, fg_color=BG)
        lrow.pack(fill="both", expand=True, pady=(10, 0))
        left = ctk.CTkFrame(lrow, fg_color=BG)
        left.pack(side="left", fill="both", expand=True)
        self._label(left, "音程をずらす区間（クリックで試聴）",
                    12, "bold").pack(anchor="w")
        self.pitch_list = tk.Listbox(
            left, height=6, bg=PANEL, fg=TEXT,
            selectbackground=SEL_BG, selectforeground=TEXT,
            highlightthickness=1, highlightbackground=BORDER,
            font=("Yu Gothic UI", 11), activestyle="none")
        self.pitch_list.pack(fill="both", expand=True,
                             pady=(4, 0))
        self.pitch_list.bind("<ButtonRelease-1>",
                             self._pitch_list_click)
        btns = ctk.CTkFrame(lrow, fg_color=BG)
        btns.pack(side="left", fill="y", padx=(10, 0), pady=(22, 0))
        self._cut_btn(btns, "区間を削除", 110,
                      self._pitch_del_segment).pack(anchor="w")
        self._cut_btn(btns, "全部消す", 110,
                      self._pitch_clear_segments).pack(
                          anchor="w", pady=(6, 0))
        # 音符編集パネル (2026-12-14 Suzu 依頼)
        self.pitch_note_panel = ctk.CTkFrame(body, fg_color=BG)
        _np = self.pitch_note_panel
        _nr = ctk.CTkFrame(_np, fg_color=BG)
        _nr.pack(fill="x", pady=(8, 0))
        self._cut_btn(_nr, "主旋律を抽出", 130,
                      self._pitch_detect_notes,
                      accent=True).pack(side="left")
        self.pitch_engine_buttons = {}
        for _v, _t in (("piano", "ピアノ専用"),
                       ("basic", "汎用")):
            _b = self._cut_btn(
                _nr, _t, 92,
                lambda vv=_v: self._pitch_set_engine(vv))
            _b.pack(side="left", padx=(8, 0))
            self.pitch_engine_buttons[_v] = _b
        self._pitch_set_engine(self.pitch_engine)
        self._cut_btn(_nr, "🎲 メロディをランダムに", 200,
                      self._pitch_notes_random).pack(
                          side="left", padx=(8, 0))
        self._label(_nr, "強さは上のランダム設定と共通", 10,
                    "normal", SUB).pack(side="left", padx=(8, 0))
        self._cut_btn(_nr, "全体表示", 84,
                      lambda: self._pitch_roll_zoom(99)).pack(
                          side="right")
        self._cut_btn(_nr, "−", 40,
                      lambda: self._pitch_roll_zoom(1.6)).pack(
                          side="right", padx=(6, 0))
        self._cut_btn(_nr, "＋", 40,
                      lambda: self._pitch_roll_zoom(0.6)).pack(
                          side="right", padx=(6, 0))
        self.pitch_roll = tk.Canvas(
            _np, height=185, bg=PANEL, highlightthickness=1,
            highlightbackground=BORDER)
        self.pitch_roll.pack(fill="both", expand=True,
                             pady=(8, 4))
        self.pitch_roll.bind("<Configure>",
                             lambda e: self._pitch_roll_draw())
        self.pitch_roll.bind("<ButtonPress-1>",
                             self._pitch_roll_press)
        self.pitch_roll.bind("<B1-Motion>",
                             self._pitch_roll_drag)
        self.pitch_roll.bind("<ButtonRelease-1>",
                             self._pitch_roll_release)
        self.pitch_roll.bind(
            "<Double-Button-1>",
            lambda e: self._pitch_note_add_at(e.x, e.y))
        self.pitch_roll.bind(
            "<Button-3>",
            lambda e: self._pitch_note_delete(
                self._pitch_roll_note_at(e.x, e.y)[0]))
        self.pitch_roll.bind("<MouseWheel>",
                             self._pitch_roll_wheel)
        self.pitch_minimap = tk.Canvas(
            _np, height=30, bg=PANEL, highlightthickness=1,
            highlightbackground=BORDER)
        self.pitch_minimap.pack(fill="x", pady=(0, 4))
        self.pitch_minimap.bind("<ButtonPress-1>",
                                self._pitch_minimap_click)
        self.pitch_minimap.bind("<B1-Motion>",
                                self._pitch_minimap_click)
        self.pitch_minimap.bind(
            "<Configure>", lambda e: self._pitch_minimap_draw())
        dlg.bind("<KeyPress>", self._pitch_key)
        dlg.bind("<Control-z>",
                 lambda e: self._pitch_notes_undo())
        _nr2 = ctk.CTkFrame(_np, fg_color=BG)
        _nr2.pack(fill="x")
        self.pitch_note_label = self._label(_nr2, "", 11,
                                            "bold", ACCENT)
        self.pitch_note_label.pack(side="left")
        self._cut_btn(_nr2, "−1 半音", 84,
                      lambda: self._pitch_note_shift(-1)).pack(
                          side="left", padx=(14, 0))
        self._cut_btn(_nr2, "+1 半音", 84,
                      lambda: self._pitch_note_shift(1)).pack(
                          side="left", padx=(6, 0))
        self._cut_btn(_nr2, "元に戻す", 84,
                      lambda: self._pitch_note_shift(0)).pack(
                          side="left", padx=(6, 0))
        self._cut_btn(_nr2, "副音を消す", 100,
                      self._pitch_main_only).pack(
                          side="left", padx=(6, 0))
        self._cut_btn(_nr2, "全体を試聴", 110,
                      self._pitch_preview_all).pack(
                          side="left", padx=(14, 0))
        self._cut_btn(_nr2, "⏹ 停止", 80,
                      self._pitch_stop).pack(side="left",
                                             padx=(6, 0))
        _nr3 = ctk.CTkFrame(_np, fg_color=BG)
        _nr3.pack(fill="x", pady=(6, 0))
        self._label(_nr3, "楽譜として演奏", 11, "bold").pack(
            side="left")
        self.pitch_timbre_buttons = {}
        for _v, _t in (("piano", "ピアノ"),
                       ("musicbox", "オルゴール")):
            _b = self._cut_btn(
                _nr3, _t, 96,
                lambda vv=_v: self._pitch_set_timbre(vv))
            _b.pack(side="left", padx=(8, 0))
            self.pitch_timbre_buttons[_v] = _b
        self.pitch_style_buttons = {}
        for _v, _t in (("song", "曲っぽく"),
                       ("plain", "そのまま")):
            _b = self._cut_btn(
                _nr3, _t, 84,
                lambda vv=_v: self._pitch_set_style(vv))
            _b.pack(side="left", padx=(8, 0))
            self.pitch_style_buttons[_v] = _b
        self._cut_btn(_nr3, "▶ 演奏", 84,
                      self._pitch_melody_play,
                      accent=True).pack(side="left", padx=(12, 0))
        self._cut_btn(_nr3, "🎲 一音だけずらす", 160,
                      self._pitch_one_note_random).pack(
                          side="left", padx=(8, 0))
        self._cut_btn(_nr3, "演奏を書き出す", 130,
                      self._pitch_melody_export).pack(
                          side="left", padx=(8, 0))
        self._cut_btn(_nr3, "MIDI書き出し", 120,
                      self._pitch_melody_midi).pack(
                          side="left", padx=(8, 0))
        self._pitch_set_timbre(self.pitch_timbre)
        self._pitch_set_style(self.pitch_style)
        self._label(
            _np, "主音=明るい色 / 副音=暗い色。クリック選択、"
                 "上下ドラッグで音程変更（音が出ます）、"
                 "ダブルクリックで追加、右クリック/Deleteで削除、"
                 "ホイールで拡大縮小、Spaceで演奏/停止、"
                 "↑↓で半音、←→で音符移動、Ctrl+Zで戻す",
            10, "normal", SUB).pack(anchor="w", pady=(4, 0))
        # 書き出し
        erow = ctk.CTkFrame(body, fg_color=BG)
        self.pitch_export_row = erow
        erow.pack(fill="x", pady=(10, 0))
        self._label(erow, "保存形式", 12, "bold").pack(side="left")
        self.pitch_fmt_buttons = {}
        for v, t in (("wav", "WAV"), ("mp3", "MP3"),
                     ("flac", "FLAC")):
            b = self._cut_btn(
                erow, t, 58,
                lambda vv=v: self._pitch_set_fmt(vv))
            b.pack(side="left", padx=(6, 0))
            self.pitch_fmt_buttons[v] = b
        self.pitch_name_entry = ctk.CTkEntry(
            erow, height=26, width=280, corner_radius=0,
            fg_color=ENTRY_BG, border_color=BTN_BORDER,
            border_width=1)
        self.pitch_name_entry.pack(side="left", padx=(14, 0))
        self.fonts.append((self.pitch_name_entry, 12, "normal"))
        self._cut_btn(erow, "書き出す", 130, self._pitch_export,
                      accent=True).pack(side="right")
        self._pitch_set_fmt(self.pitch_format)
        self._pitch_shift_set(self.pitch_shift)
        # 音程ずらしは廃止 (2026-12-14 Suzu 指示):
        # 区間ずらしUIを隠して音符編集だけ表示する
        self.pitch_mode_row.pack_forget()
        self.pitch_seg_panel.pack_forget()
        self.pitch_export_row.pack_forget()
        self._pitch_set_edit_mode("note")
        self.pitch_export_row.pack_forget()

    # ----- 音程ずらし: ファイルと波形 -----
    def _pitch_set_status(self, text):
        try:
            self.pitch_status.configure(text=text)
        except Exception:
            pass

    def _pitch_pick_file(self):
        paths = filedialog.askopenfilenames(
            parent=getattr(self, "pitch_win", self),
            filetypes=AUDIO_EXTS)
        if paths:
            self._pitch_load(paths[0])

    def _pitch_on_drop(self, event):
        try:
            paths = self.tk.splitlist(event.data)
        except Exception:
            paths = []
        for p in paths:
            if os.path.isfile(p):
                self._pitch_load(p)
                break
        return "break"

    def _pitch_load(self, path):
        self._pitch_stop()
        self.pitch_path = path
        self.pitch_ent = None
        self.pitch_sel = [0.0, 0.0]
        self.pitch_cursor = 0.0
        self.pitch_segments = []
        self.pitch_notes = []
        self.pitch_note_sel = -1
        self.pitch_roll_view = [0.0, 0.0]
        try:
            self.pitch_file_label.configure(
                text=os.path.basename(path))
            stem = os.path.splitext(os.path.basename(path))[0]
            self.pitch_name_entry.delete(0, "end")
            self.pitch_name_entry.insert(0, stem + "_音程ずらし")
        except Exception:
            pass
        self._pitch_segments_refresh()
        self._pitch_draw()
        self._pitch_set_status("読み込み中…")

        def work():
            try:
                ent = self._cut_decode(path)
                err = None
            except Exception as e:
                ent, err = None, str(e)

            def done():
                if self.pitch_path != path:
                    return
                if ent is not None:
                    self.pitch_ent = ent
                    self.pitch_sel = [0.0, ent["duration"]]
                    self._pitch_set_status(
                        f"長さ {_cut_fmt_time(ent['duration'])}")
                else:
                    self._pitch_set_status(
                        f"読み込めませんでした（{err}）")
                self._pitch_draw()
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _pitch_dur(self):
        ent = getattr(self, "pitch_ent", None)
        return ent["duration"] if ent else 0.0

    def _pitch_x_to_sec(self, x):
        w = max(1, self.pitch_wave.winfo_width())
        return max(0.0, min(self._pitch_dur(),
                            x / w * self._pitch_dur()))

    def _pitch_draw(self):
        cv = getattr(self, "pitch_wave", None)
        if cv is None:
            return
        try:
            w = cv.winfo_width()
            h = cv.winfo_height()
        except Exception:
            return
        if w < 10 or h < 10:
            return
        cv.delete("all")
        dur = self._pitch_dur()
        ent = getattr(self, "pitch_ent", None)
        if not dur or ent is None:
            cv.create_text(w // 2, h // 2,
                           text="ファイルを選んでね",
                           fill=SUB, font=("Yu Gothic UI", 13))
            return
        mid = h / 2
        # ずらす区間を先に塗る (上向き=暖色 / 下向き=寒色)
        for seg in self.pitch_segments:
            x0 = seg["start"] / dur * w
            x1 = seg["end"] / dur * w
            col = "#4A2E14" if seg["shift"] > 0 else "#14304A"
            cv.create_rectangle(x0, 0, x1, h, fill=col, outline="")
            cv.create_text(
                (x0 + x1) / 2, 14,
                text=f"{seg['shift']:+.1f}".rstrip("0").rstrip("."),
                fill="#FFB35C" if seg["shift"] > 0 else "#6CC4FF",
                font=("Yu Gothic UI", 11, "bold"))
        # 選択範囲
        s0, s1 = self.pitch_sel
        if s1 > s0:
            cv.create_rectangle(s0 / dur * w, 0, s1 / dur * w, h,
                                outline=ACCENT, width=2)
        peaks = ent["peaks"]
        n = len(peaks)
        step = max(1, n // max(1, w))
        for x in range(w):
            i0 = x * n // w
            pk = max(peaks[i0:i0 + step], default=0.0)
            y = pk * (mid - 4)
            cv.create_line(x, mid - y, x, mid + y, fill="#9FB4C8")
        cv.create_line(0, mid, w, mid, fill=BORDER)
        # カーソル / 再生バー
        pos = None
        if getattr(self, "pitch_play", None):
            pos = self.pitch_play["offset"] + \
                (time.monotonic() - self.pitch_play["t0"])
            if pos > dur:
                pos = dur
        elif self.pitch_cursor > 0:
            pos = self.pitch_cursor
        if pos is not None:
            x = pos / dur * w
            cv.create_line(x, 0, x, h, fill="#FF3B30", width=2)
            cv.create_polygon(x - 5, 0, x + 5, 0, x, 8,
                              fill="#FF3B30", outline="")
        try:
            self.pitch_time_label.configure(
                text=f"選択 {_cut_fmt_time(s0)} 〜 "
                     f"{_cut_fmt_time(s1)}"
                     f"（{_cut_fmt_time(max(0.0, s1 - s0))}）"
                     f"　全体 {_cut_fmt_time(dur)}")
        except Exception:
            pass

    def _pitch_wave_press(self, e):
        if not self._pitch_dur():
            return
        self._pitch_drag_x = e.x
        self.pitch_cursor = self._pitch_x_to_sec(e.x)
        self.pitch_sel = [self.pitch_cursor, self.pitch_cursor]
        self._pitch_draw()

    def _pitch_wave_drag(self, e):
        if not self._pitch_dur() or \
                getattr(self, "_pitch_drag_x", None) is None:
            return
        a = self._pitch_x_to_sec(self._pitch_drag_x)
        b = self._pitch_x_to_sec(e.x)
        self.pitch_sel = [min(a, b), max(a, b)]
        self.pitch_cursor = self.pitch_sel[0]
        self._pitch_draw()

    def _pitch_wave_release(self, e):
        self._pitch_drag_x = None
        s0, s1 = self.pitch_sel
        if s1 - s0 < 0.05:
            # クリックだけならカーソル位置に置く
            self.pitch_sel = [self.pitch_cursor,
                              self.pitch_cursor]
        self._pitch_draw()

    # ----- 音程ずらし: 区間と音程 -----
    def _pitch_shift_set(self, v):
        v = max(-12.0, min(12.0, round(float(v) * 2) / 2))
        self.pitch_shift = v
        try:
            self.pitch_shift_label.configure(
                text=f"{v:+.1f} 半音")
            if abs(self.pitch_slider.get() - v) > 0.01:
                self.pitch_slider.set(v)
        except Exception:
            pass

    def _pitch_shift_add(self, d):
        self._pitch_shift_set(self.pitch_shift + d)

    def _pitch_slider_moved(self, v):
        self._pitch_shift_set(float(v))

    def _pitch_set_rnd(self, v):
        self.pitch_rnd = v if v in (
            "weak", "normal", "strong") else "normal"
        self.settings["pitch_rnd"] = self.pitch_rnd
        save_settings(self.settings)
        for rv, b in getattr(self, "pitch_rnd_buttons",
                             {}).items():
            try:
                self._chip(b, rv == self.pitch_rnd)
            except Exception:
                pass

    def _pitch_randomize(self):
        """曲を数秒ごとの区間に割って、ランダムに一部だけ
        音程をずらす区間を自動で作る (押すたび振り直し)。
        区切れ目は近くの静かな場所に寄せて自然にする。"""
        dur = self._pitch_dur()
        if not self.pitch_path or dur < 4:
            self._pitch_set_status("先にファイルを選んでね")
            return
        conf = {
            # ずらす割合, 区間長(秒), ずらす半音の候補(重み付き)
            "weak": (0.25, (4.0, 8.0),
                     [1, -1, 2, -2, 1, -1]),
            "normal": (0.45, (3.0, 7.0),
                       [1, -1, 2, -2, 3, -3, 4, -4, 2, -2]),
            "strong": (0.70, (2.5, 6.0),
                       [2, -2, 3, -3, 4, -4, 5, -5, 7, -7,
                        3, -3]),
        }[self.pitch_rnd]
        ratio, (lo_len, hi_len), choices = conf
        ent = getattr(self, "pitch_ent", None)
        frame_db = ent.get("frame_db") if ent else None

        def snap(t):
            # ±0.5秒で一番静かな所へ区切れ目を寄せる
            if not frame_db:
                return t
            c = int(t / 0.02)
            best, best_db = t, None
            for i in range(max(0, c - 25),
                           min(len(frame_db), c + 25)):
                if best_db is None or frame_db[i] < best_db:
                    best_db = frame_db[i]
                    best = i * 0.02
            return best

        segs = []
        t = 0.0
        prev_shift = 0
        while t < dur - 1.0:
            length = random.uniform(lo_len, hi_len)
            end = min(dur, t + length)
            if end < dur:
                end = max(t + 1.5, min(dur - 0.5, snap(end)))
            if random.random() < ratio:
                shift = random.choice(choices)
                if shift == prev_shift:
                    shift = -shift
                segs.append({"start": round(t, 3),
                             "end": round(end, 3),
                             "shift": float(shift)})
                prev_shift = shift
            else:
                prev_shift = 0
            t = end
        self.pitch_segments = segs
        self._pitch_segments_refresh()
        self._pitch_draw()
        self._pitch_set_status(
            f"ランダムに{len(segs)}区間ずらしました。"
            "「全体を試聴」で聴いてみてね")

    # ----- 音程ずらし: 音符編集 (2026-12-14 Suzu 依頼) -----
    def _pitch_set_edit_mode(self, mode):
        self.pitch_edit_mode = mode if mode in (
            "segment", "note") else "segment"
        for v, b in getattr(self, "pitch_mode_buttons",
                            {}).items():
            try:
                self._chip(b, v == self.pitch_edit_mode)
            except Exception:
                pass
        seg = getattr(self, "pitch_seg_panel", None)
        note = getattr(self, "pitch_note_panel", None)
        if seg is None or note is None:
            return
        erow = getattr(self, "pitch_export_row", None)
        before = erow if erow is not None and \
            erow.winfo_ismapped() else None
        if self.pitch_edit_mode == "note":
            seg.pack_forget()
            if before is not None:
                note.pack(fill="both", expand=True, pady=(8, 0),
                          before=before)
            else:
                note.pack(fill="both", expand=True, pady=(8, 0))
            self._pitch_roll_draw()
        else:
            note.pack_forget()
            if before is not None:
                seg.pack(fill="both", expand=True, before=before)
            else:
                seg.pack(fill="both", expand=True)

    def _pitch_detect_notes(self):
        if not self.pitch_path:
            self._pitch_set_status("先にファイルを選んでね")
            return
        ff = self._ffmpeg_gui()
        if not ff:
            self._pitch_set_status("ffmpegが見つかりません")
            return
        self._pitch_set_status(
            "主旋律を抽出しています…"
            "きれいに取れます）")
        src = self.pitch_path

        def work():
            notes, err = [], None
            try:
                workdir = os.path.join(BASE, "work", "_pitch")
                os.makedirs(workdir, exist_ok=True)
                wav = os.path.join(workdir, "note_in.wav")
                r = subprocess.run(
                    [ff, "-y", "-v", "error", "-i", src,
                     "-vn", "-ac", "1", "-ar", "22050", wav],
                    capture_output=True,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=600)
                if r.returncode != 0:
                    raise RuntimeError("音声を読み取れませんでした")
                script = os.path.join(BASE, "pitch_notes.py")
                r = subprocess.run(
                    [VENV_PY, script, wav, self.pitch_engine],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace",
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=900)
                import json as _json
                data = _json.loads(
                    (r.stdout or "").strip().splitlines()[-1])
                notes = data.get("notes") or []
                err = data.get("error")
            except Exception as e:
                err = str(e)

            def done():
                if self.pitch_path != src:
                    return
                if err and not notes:
                    self._pitch_set_status(
                        f"音符を検出できませんでした（{err}）")
                    return
                self.pitch_notes = [
                    {"start": float(n["start"]),
                     "end": float(n["end"]),
                     "midi": int(n["midi"]), "offset": 0,
                     "main": bool(n.get("main", True))}
                    for n in notes]
                self.pitch_undo = []
                self.pitch_note_sel = -1
                self.pitch_roll_view = [0.0, self._pitch_dur()]
                self._pitch_notes_sync()
                self._pitch_roll_draw()
                self._pitch_set_status(
                    f"主旋律を{len(self.pitch_notes)}個の音符に"
                    "抽出しました。"
                    "音符を上下にドラッグすると音程が変わります")
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _pitch_notes_sync(self):
        """音符のずらし量を区間リストへ反映する
        (試聴・書き出しは区間ベースの既存処理を使う)。"""
        self.pitch_segments = [
            {"start": n["start"], "end": n["end"],
             "shift": float(n["offset"])}
            for n in self.pitch_notes
            if n["offset"] and n.get("main", True)]
        self._pitch_segments_refresh()
        self._pitch_draw()

    def _pitch_roll_range(self):
        notes = getattr(self, "pitch_notes", [])
        if not notes:
            return 55, 79
        lo = min(n["midi"] + min(0, n["offset"]) for n in notes)
        hi = max(n["midi"] + max(0, n["offset"]) for n in notes)
        return lo - 3, hi + 3

    def _pitch_roll_draw(self):
        cv = getattr(self, "pitch_roll", None)
        if cv is None:
            return
        try:
            w, h = cv.winfo_width(), cv.winfo_height()
        except Exception:
            return
        if w < 10 or h < 10:
            return
        cv.delete("all")
        dur = self._pitch_dur()
        notes = getattr(self, "pitch_notes", [])
        if not dur or not notes:
            cv.create_text(
                w // 2, h // 2,
                text="「主旋律を抽出」を押してね"
                     "（ボーカル単体がおすすめ）",
                fill=SUB, font=("Yu Gothic UI", 13))
            return
        v0, v1 = self.pitch_roll_view
        if v1 - v0 < 1:
            v0, v1 = 0.0, dur
        lo, hi = self._pitch_roll_range()
        row_h = h / max(1, hi - lo + 1)
        names = ["C", "C#", "D", "D#", "E", "F", "F#", "G",
                 "G#", "A", "A#", "B"]
        for m in range(lo, hi + 1):
            y = h - (m - lo + 1) * row_h
            if m % 12 == 0:
                cv.create_line(0, y + row_h, w, y + row_h,
                               fill=BORDER)
                cv.create_text(
                    22, y + row_h / 2,
                    text=f"{names[m % 12]}{m // 12 - 1}",
                    fill=SUB, font=("Yu Gothic UI", 9))
            elif "#" not in names[m % 12]:
                cv.create_line(0, y + row_h, w, y + row_h,
                               fill="#1E2833")
        for i, n in enumerate(notes):
            if n["end"] < v0 or n["start"] > v1:
                continue
            x0 = 44 + (n["start"] - v0) / (v1 - v0) * (w - 48)
            x1 = 44 + (n["end"] - v0) / (v1 - v0) * (w - 48)
            # 元の音符 (薄い枠)
            y0 = h - (n["midi"] - lo + 1) * row_h
            cv.create_rectangle(
                x0, y0 + 1, max(x0 + 3, x1), y0 + row_h - 1,
                outline="#5A6B7A", fill="")
            # ずらした後の音符 (本体)
            m2 = n["midi"] + n["offset"]
            y1 = h - (m2 - lo + 1) * row_h
            main = n.get("main", True)
            col = (ACCENT if n["offset"] else "#7FA8C9") \
                if main else "#33465A"
            play_t = getattr(self, "pitch_play_t", None)
            sounding = play_t is not None and main and \
                n["start"] <= play_t < n["end"]
            if sounding:
                col = "#FF3B30"
            elif i == self.pitch_note_sel:
                col = "#FFB35C"
            cv.create_rectangle(
                x0, y1 + 1, max(x0 + 3, x1), y1 + row_h - 1,
                outline=col, fill=col)
        play_t = getattr(self, "pitch_play_t", None)
        if play_t is not None and v0 <= play_t <= v1:
            px = 44 + (play_t - v0) / (v1 - v0) * (w - 48)
            cv.create_line(px, 0, px, h, fill="#FF3B30",
                           width=2)
            cv.create_polygon(px - 6, 0, px + 6, 0, px, 9,
                              fill="#FF3B30")
        self._pitch_minimap_draw()
        try:
            sel = self.pitch_note_sel
            if 0 <= sel < len(notes):
                n = notes[sel]
                self.pitch_note_label.configure(
                    text=f"選択中: {_cut_fmt_time(n['start'])}〜"
                         f"{_cut_fmt_time(n['end'])} "
                         f"{names[n['midi'] % 12]}"
                         f"{n['midi'] // 12 - 1} "
                         f"({n['offset']:+d} 半音)")
            else:
                self.pitch_note_label.configure(
                    text=f"主音{sum(1 for n in notes if n.get('main', True))}個"
                         f" / 副音{sum(1 for n in notes if not n.get('main', True))}個")
        except Exception:
            pass

    def _pitch_roll_note_at(self, x, y):
        cv = self.pitch_roll
        w, h = cv.winfo_width(), cv.winfo_height()
        v0, v1 = self.pitch_roll_view
        if v1 - v0 < 1:
            v0, v1 = 0.0, self._pitch_dur()
        t = v0 + (x - 44) / max(1, w - 48) * (v1 - v0)
        lo, hi = self._pitch_roll_range()
        row_h = h / max(1, hi - lo + 1)
        midi = lo + int((h - y) / row_h)
        best, best_d = -1, 1e9
        for i, n in enumerate(self.pitch_notes):
            if n["start"] - 0.05 <= t <= n["end"] + 0.05:
                d = abs(n["midi"] + n["offset"] - midi)
                if d < best_d:
                    best, best_d = i, d
        return best, midi

    def _pitch_roll_press(self, e):
        if not self.pitch_notes:
            return
        idx, _midi = self._pitch_roll_note_at(e.x, e.y)
        if idx >= 0:
            self._pitch_notes_snapshot()
        self._pitch_roll_drag = {"idx": idx, "y": e.y,
                                 "moved": False}
        if idx >= 0:
            self.pitch_note_sel = idx
            self._pitch_roll_draw()

    def _pitch_roll_drag(self, e):
        drag = getattr(self, "_pitch_roll_drag", None)
        if not drag or drag["idx"] < 0:
            return
        cv = self.pitch_roll
        lo, hi = self._pitch_roll_range()
        row_h = cv.winfo_height() / max(1, hi - lo + 1)
        steps = int(round((drag["y"] - e.y) / max(4.0, row_h)))
        if steps:
            n = self.pitch_notes[drag["idx"]]
            new = max(-12, min(12, n["offset"] + steps))
            if new != n["offset"]:
                n["offset"] = new
                drag["y"] = e.y
                drag["moved"] = True
                self._pitch_roll_draw()

    def _pitch_roll_release(self, e):
        drag = getattr(self, "_pitch_roll_drag", None)
        self._pitch_roll_drag = None
        if not drag or drag["idx"] < 0:
            return
        self._pitch_notes_sync()
        n = self.pitch_notes[drag["idx"]]
        self._pitch_rt_update()
        self._pitch_audition(n["midi"] + n["offset"])

    def _pitch_note_shift(self, d):
        sel = self.pitch_note_sel
        if not (0 <= sel < len(self.pitch_notes)):
            self._pitch_set_status("先に音符を選んでね")
            return
        self._pitch_notes_snapshot()
        n = self.pitch_notes[sel]
        n["offset"] = max(-12, min(12, n["offset"] + d)) \
            if d else 0
        self._pitch_notes_sync()
        self._pitch_roll_draw()
        self._pitch_rt_update()
        self._pitch_audition(n["midi"] + n["offset"])

    def _pitch_notes_random(self):
        if not self.pitch_notes:
            self._pitch_set_status(
                "先に「主旋律を抽出」してね")
            return
        conf = {
            "weak": (0.25, [1, -1, 2, -2]),
            "normal": (0.45, [1, -1, 2, -2, 3, -3, 4, -4]),
            "strong": (0.70, [2, -2, 3, -3, 4, -4, 5, -5,
                              7, -7]),
        }[self.pitch_rnd]
        ratio, choices = conf
        changed = 0
        for n in [x for x in self.pitch_notes
                  if x.get("main", True)]:
            if random.random() < ratio:
                n["offset"] = random.choice(choices)
                changed += 1
            else:
                n["offset"] = 0
        self._pitch_notes_sync()
        self._pitch_roll_draw()
        self._pitch_set_status(
            f"メロディをランダムに変えました"
            f"（{changed}/{len(self.pitch_notes)}音）。"
            "「全体を試聴」で聴いてみてね")

    def _pitch_roll_zoom(self, factor):
        dur = self._pitch_dur()
        if dur <= 0:
            return
        v0, v1 = self.pitch_roll_view
        if v1 - v0 < 1:
            v0, v1 = 0.0, dur
        center = (v0 + v1) / 2
        sel = self.pitch_note_sel
        if 0 <= sel < len(self.pitch_notes):
            center = self.pitch_notes[sel]["start"]
        span = max(4.0, min(dur, (v1 - v0) * factor))
        v0 = max(0.0, min(dur - span, center - span / 2))
        self.pitch_roll_view = [v0, v0 + span]
        self._pitch_roll_draw()

    # ----- 音程ずらし: メロディ楽譜化 (2026-12-14 Suzu 依頼) -----
    def _pitch_set_timbre(self, v):
        self.pitch_timbre = v if v in (
            "piano", "musicbox") else "piano"
        self.settings["pitch_timbre"] = self.pitch_timbre
        save_settings(self.settings)
        for tv, b in getattr(self, "pitch_timbre_buttons",
                             {}).items():
            try:
                self._chip(b, tv == self.pitch_timbre)
            except Exception:
                pass

    def _pitch_set_engine(self, v):
        self.pitch_engine = v if v in (
            "piano", "basic") else "piano"
        self.settings["pitch_engine"] = self.pitch_engine
        save_settings(self.settings)
        for ev, b in getattr(self, "pitch_engine_buttons",
                             {}).items():
            try:
                self._chip(b, ev == self.pitch_engine)
            except Exception:
                pass

    def _pitch_set_style(self, v):
        self.pitch_style = v if v in (
            "song", "plain") else "song"
        self.settings["pitch_style"] = self.pitch_style
        save_settings(self.settings)
        for sv, b in getattr(self, "pitch_style_buttons",
                             {}).items():
            try:
                self._chip(b, sv == self.pitch_style)
            except Exception:
                pass

    def _pitch_melody_notes(self):
        return [{"start": n["start"], "end": n["end"],
                 "midi": n["midi"] + n["offset"]}
                for n in self.pitch_notes
                if n.get("main", True)]

    def _pitch_melody_render(self, out_wav):
        import json as _json
        workdir = os.path.join(BASE, "work", "_pitch")
        os.makedirs(workdir, exist_ok=True)
        notes_json = os.path.join(workdir, "melody_notes.json")
        with open(notes_json, "w", encoding="utf-8") as f:
            _json.dump(self._pitch_melody_notes(), f)
        script = os.path.join(BASE, "melody_synth.py")
        r = subprocess.run(
            [VENV_PY, script, notes_json, self.pitch_timbre,
             out_wav, self.pitch_style],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess,
                                  "CREATE_NO_WINDOW", 0),
            timeout=300)
        if r.returncode != 0 or not os.path.exists(out_wav):
            raise RuntimeError(
                (r.stderr or "演奏を作れませんでした")[-200:])

    def _pitch_melody_play(self):
        if not self.pitch_notes:
            self._pitch_set_status(
                "先に「主旋律を抽出」してね")
            return
        # リアルタイム演奏: 生成待ちなしで即鳴る
        if self._pitch_rt_send({
                "cmd": "play",
                "notes": self._pitch_melody_notes(),
                "timbre": self.pitch_timbre,
                "style": self.pitch_style, "from": 0}):
            self.pitch_play_t = 0.0
            self._pitch_set_status(
                "演奏中…（Spaceで停止、音符を触ると"
                "その場で反映されます）")
            self._pitch_roll_draw()
            return
        self._pitch_set_status("演奏エンジンを起動できませんでした")

    def _pitch_melody_export(self):
        if not self.pitch_notes:
            self._pitch_set_status(
                "先に「主旋律を抽出」してね")
            return
        stem = os.path.splitext(os.path.basename(
            self.pitch_path or "メロディ"))[0]
        timbre_jp = "ピアノ" if self.pitch_timbre == "piano" \
            else "オルゴール"
        os.makedirs(OUTDIR, exist_ok=True)
        out_dir = OUTDIR
        out = os.path.join(
            out_dir, f"{stem}_メロディ_{timbre_jp}.wav")
        n = 2
        while os.path.exists(out):
            out = os.path.join(
                out_dir, f"{stem}_メロディ_{timbre_jp}_{n}.wav")
            n += 1
        try:
            self._pitch_melody_render(out)
        except Exception as e:
            self._pitch_set_status(
                f"書き出せませんでした（{e}）")
            return
        self._pitch_set_status(
            f"書き出しました: {os.path.basename(out)}")

    def _pitch_melody_midi(self):
        if not self.pitch_notes:
            self._pitch_set_status(
                "先に「主旋律を抽出」してね")
            return
        import json as _json
        stem = os.path.splitext(os.path.basename(
            self.pitch_path or "メロディ"))[0]
        os.makedirs(OUTDIR, exist_ok=True)
        out_dir = OUTDIR
        out = os.path.join(out_dir, f"{stem}_メロディ.mid")
        n = 2
        while os.path.exists(out):
            out = os.path.join(out_dir,
                               f"{stem}_メロディ_{n}.mid")
            n += 1
        workdir = os.path.join(BASE, "work", "_pitch")
        os.makedirs(workdir, exist_ok=True)
        notes_json = os.path.join(workdir, "melody_notes.json")
        with open(notes_json, "w", encoding="utf-8") as f:
            _json.dump(self._pitch_melody_notes(), f)
        script = os.path.join(BASE, "melody_synth.py")
        r = subprocess.run(
            [VENV_PY, script, "--midi", notes_json, out],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess,
                                  "CREATE_NO_WINDOW", 0),
            timeout=120)
        if r.returncode != 0 or not os.path.exists(out):
            self._pitch_set_status("MIDIを書き出せませんでした")
            return
        self._pitch_set_status(
            f"MIDIを書き出しました: {os.path.basename(out)}")

    def _pitch_one_note_random(self):
        """一音だけずらす: 後半寄りの音符を1つ選んで
        少しだけ音程を変える (似てるけど違う、用)。"""
        if not self.pitch_notes:
            self._pitch_set_status(
                "先に「主旋律を抽出」してね")
            return
        mains = [i for i, n in enumerate(self.pitch_notes)
                 if n.get("main", True)]
        for n in self.pitch_notes:
            n["offset"] = 0
        start_idx = int(len(mains) * 0.4)
        idx = mains[random.randrange(start_idx, len(mains))] \
            if len(mains) > 2 else (mains[0] if mains else 0)
        offset = random.choice([1, 2, 1, 2, -1, -2])
        self.pitch_notes[idx]["offset"] = offset
        self.pitch_note_sel = idx
        self._pitch_notes_sync()
        self._pitch_roll_draw()
        self._pitch_set_status(
            f"{_cut_fmt_time(self.pitch_notes[idx]['start'])}"
            f" の音を {offset:+d} 半音ずらしました。"
            "「楽譜として演奏」で聴いてみてね")

    # ----- メロディ編集: 追加/削除/赤バー/RT演奏 -----
    def _pitch_notes_snapshot(self):
        import copy
        self.pitch_undo.append(copy.deepcopy(self.pitch_notes))
        if len(self.pitch_undo) > 30:
            self.pitch_undo.pop(0)

    def _pitch_notes_undo(self):
        if not self.pitch_undo:
            return
        self.pitch_notes = self.pitch_undo.pop()
        self.pitch_note_sel = -1
        self._pitch_notes_sync()
        self._pitch_roll_draw()
        self._pitch_rt_update()

    def _pitch_note_delete(self, idx=None):
        if idx is None:
            idx = self.pitch_note_sel
        if not (0 <= idx < len(self.pitch_notes)):
            return
        self._pitch_notes_snapshot()
        del self.pitch_notes[idx]
        self.pitch_note_sel = -1
        self._pitch_notes_sync()
        self._pitch_roll_draw()
        self._pitch_rt_update()
        self._pitch_set_status("音符を消しました")

    def _pitch_main_only(self):
        """副音を全部消して主音だけ残す (Ctrl+Zで戻せる)。"""
        subs = [n for n in self.pitch_notes
                if not n.get("main", True)]
        if not subs:
            self._pitch_set_status("副音はありません")
            return
        self._pitch_notes_snapshot()
        self.pitch_notes = [n for n in self.pitch_notes
                            if n.get("main", True)]
        self.pitch_note_sel = -1
        self._pitch_notes_sync()
        self._pitch_roll_draw()
        self._pitch_rt_update()
        self._pitch_set_status(
            f"副音{len(subs)}個を消して主音だけにしました"
            "（Ctrl+Zで戻せます）")

    def _pitch_note_add_at(self, x, y):
        cv = self.pitch_roll
        w, h = cv.winfo_width(), cv.winfo_height()
        v0, v1 = self.pitch_roll_view
        if v1 - v0 < 1:
            v0, v1 = 0.0, self._pitch_dur()
        t = v0 + (x - 44) / max(1, w - 48) * (v1 - v0)
        lo, hi = self._pitch_roll_range()
        row_h = h / max(1, hi - lo + 1)
        midi = lo + int((h - y) / row_h)
        if t < 0 or not (21 <= midi <= 108):
            return
        self._pitch_notes_snapshot()
        self.pitch_notes.append({
            "start": round(max(0.0, t), 3),
            "end": round(max(0.0, t) + 0.5, 3),
            "midi": int(midi), "offset": 0, "main": True})
        self.pitch_notes.sort(key=lambda n: n["start"])
        self.pitch_note_sel = self.pitch_notes.index(
            min(self.pitch_notes,
                key=lambda n: abs(n["start"] - t)
                + abs(n["midi"] - midi) * 10))
        self._pitch_notes_sync()
        self._pitch_roll_draw()
        self._pitch_rt_update()
        self._pitch_audition(midi)

    def _pitch_roll_wheel(self, e):
        # カット編集と同じくホイールで拡大縮小 (カーソル中心)
        dur = self._pitch_dur()
        if dur <= 0:
            return
        v0, v1 = self.pitch_roll_view
        if v1 - v0 < 1:
            v0, v1 = 0.0, dur
        w = self.pitch_roll.winfo_width()
        center = v0 + (e.x - 44) / max(1, w - 48) * (v1 - v0)
        factor = 0.8 if e.delta > 0 else 1.25
        span = max(3.0, min(dur, (v1 - v0) * factor))
        frac = (center - v0) / max(0.001, v1 - v0)
        nv0 = max(0.0, min(dur - span, center - span * frac))
        self.pitch_roll_view = [nv0, nv0 + span]
        self._pitch_roll_draw()

    def _pitch_minimap_draw(self):
        cv = getattr(self, "pitch_minimap", None)
        if cv is None:
            return
        try:
            w, h = cv.winfo_width(), cv.winfo_height()
        except Exception:
            return
        if w < 10 or h < 10:
            return
        cv.delete("all")
        dur = self._pitch_dur()
        if dur <= 0:
            return
        notes = getattr(self, "pitch_notes", [])
        if notes:
            lo = min(n["midi"] for n in notes)
            hi = max(n["midi"] for n in notes)
            span = max(12, hi - lo)
            for n in notes:
                x0 = 44 + n["start"] / dur * (w - 48)
                x1 = 44 + n["end"] / dur * (w - 48)
                y = h - 3 - (n["midi"] - lo) / span * (h - 6)
                col = ACCENT if n.get("main", True) else "#44586B"
                cv.create_line(x0, y, max(x0 + 2, x1), y,
                               fill=col, width=2)
        v0, v1 = self.pitch_roll_view
        if v1 - v0 >= 1:
            x0 = 44 + v0 / dur * (w - 48)
            x1 = 44 + v1 / dur * (w - 48)
            cv.create_rectangle(x0, 1, x1, h - 1,
                                outline="#37C8D9", width=2)
        t = getattr(self, "pitch_play_t", None)
        if t is not None:
            x = 44 + t / dur * (w - 48)
            cv.create_line(x, 0, x, h, fill="#FF3B30", width=2)

    def _pitch_minimap_click(self, e):
        dur = self._pitch_dur()
        if dur <= 0:
            return
        w = self.pitch_minimap.winfo_width()
        center = (e.x - 44) / max(1, w - 48) * dur
        v0, v1 = self.pitch_roll_view
        span = (v1 - v0) if v1 - v0 >= 1 else dur
        nv0 = max(0.0, min(dur - span, center - span / 2))
        self.pitch_roll_view = [nv0, nv0 + span]
        self._pitch_roll_draw()

    # ----- リアルタイム演奏 (melody_rt.py サブプロセス) -----
    def _pitch_rt_ensure(self):
        proc = getattr(self, "pitch_rt_proc", None)
        if proc is not None and proc.poll() is None:
            return proc
        script = os.path.join(BASE, "melody_rt.py")
        try:
            proc = subprocess.Popen(
                [VENV_PY, script], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess,
                                      "CREATE_NO_WINDOW", 0))
        except Exception:
            return None
        self.pitch_rt_proc = proc

        def reader():
            try:
                for line in proc.stdout:
                    try:
                        data = json.loads(line)
                    except Exception:
                        continue
                    if "t" in data:
                        t = data["t"]

                        def upd(tt=t):
                            self.pitch_play_t = tt
                            self._pitch_roll_draw()
                        try:
                            self.after(0, upd)
                        except Exception:
                            pass
            except Exception:
                pass
        threading.Thread(target=reader, daemon=True).start()
        return proc

    def _pitch_rt_send(self, obj):
        proc = self._pitch_rt_ensure()
        if proc is None:
            return False
        try:
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()
            return True
        except Exception:
            self.pitch_rt_proc = None
            return False

    def _pitch_rt_update(self):
        if getattr(self, "pitch_play_t", None) is not None:
            self._pitch_rt_send({
                "cmd": "update",
                "notes": self._pitch_melody_notes()})

    def _pitch_audition(self, midi):
        """音程を触った時にその音をすぐ鳴らす。"""
        self._pitch_rt_send({
            "cmd": "audition", "midi": int(midi),
            "timbre": self.pitch_timbre})

    def _pitch_key(self, e):
        # 入力欄にフォーカスがある時はショートカット無効
        try:
            focus = str(self.focus_get())
        except Exception:
            focus = ""
        if "entry" in focus.lower():
            return
        key = e.keysym
        if key == "space":
            if getattr(self, "pitch_play_t", None) is not None:
                self._pitch_stop()
            else:
                self._pitch_melody_play()
            return "break"
        if key in ("Delete", "BackSpace"):
            self._pitch_note_delete()
            return "break"
        if key == "Up":
            self._pitch_note_shift(1)
            return "break"
        if key == "Down":
            self._pitch_note_shift(-1)
            return "break"
        if key in ("Left", "Right"):
            mains = [i for i, n in enumerate(self.pitch_notes)
                     if n.get("main", True)]
            if mains:
                cur = self.pitch_note_sel
                if cur not in mains:
                    nxt = mains[0]
                else:
                    pos = mains.index(cur)
                    pos = max(0, min(len(mains) - 1,
                                     pos + (1 if key == "Right"
                                            else -1)))
                    nxt = mains[pos]
                self.pitch_note_sel = nxt
                n = self.pitch_notes[nxt]
                self._pitch_roll_draw()
                self._pitch_audition(n["midi"] + n["offset"])
            return "break"
        if key in ("plus", "equal"):
            self._pitch_roll_zoom(0.6)
            return "break"
        if key == "minus":
            self._pitch_roll_zoom(1.6)
            return "break"
        return None

    def _pitch_add_segment(self):
        s0, s1 = self.pitch_sel
        if not self.pitch_path or s1 - s0 < 0.05:
            self._pitch_set_status(
                "先に波形をドラッグして範囲を選んでね")
            return
        if abs(self.pitch_shift) < 0.01:
            self._pitch_set_status(
                "音程が ±0 だよ。スライダーでずらしてね")
            return
        self.pitch_segments.append(
            {"start": round(s0, 3), "end": round(s1, 3),
             "shift": self.pitch_shift})
        self._pitch_segments_refresh()
        self._pitch_draw()
        self._pitch_set_status(
            f"{_cut_fmt_time(s0)}〜{_cut_fmt_time(s1)} を "
            f"{self.pitch_shift:+.1f} 半音にしました")

    def _pitch_segments_refresh(self):
        lb = getattr(self, "pitch_list", None)
        if lb is None:
            return
        try:
            lb.delete(0, "end")
            for i, seg in enumerate(self.pitch_segments, 1):
                lb.insert(
                    "end",
                    f"{i}. {_cut_fmt_time(seg['start'])} 〜 "
                    f"{_cut_fmt_time(seg['end'])}　"
                    f"{seg['shift']:+.1f} 半音")
        except Exception:
            pass

    def _pitch_list_click(self, _e=None):
        try:
            sel = self.pitch_list.curselection()
        except Exception:
            return
        if not sel or sel[0] >= len(self.pitch_segments):
            return
        seg = self.pitch_segments[sel[0]]
        self.pitch_sel = [seg["start"], seg["end"]]
        self.pitch_cursor = seg["start"]
        self._pitch_shift_set(seg["shift"])
        self._pitch_draw()
        self._pitch_preview_range(seg["start"], seg["end"],
                                  seg["shift"])

    def _pitch_del_segment(self):
        try:
            sel = self.pitch_list.curselection()
        except Exception:
            sel = ()
        if sel and sel[0] < len(self.pitch_segments):
            self.pitch_segments.pop(sel[0])
            self._pitch_segments_refresh()
            self._pitch_draw()

    def _pitch_clear_segments(self):
        self.pitch_segments = []
        self._pitch_segments_refresh()
        self._pitch_draw()

    def _pitch_key_delete(self, _e=None):
        try:
            if isinstance(self.focus_get(), tk.Entry):
                return
        except Exception:
            pass
        self._pitch_del_segment()

    def _pitch_key_space(self, _e=None):
        try:
            if isinstance(self.focus_get(), tk.Entry):
                return
        except Exception:
            pass
        if getattr(self, "pitch_play", None):
            self._pitch_stop()
        else:
            self._pitch_preview_all()
        return "break"

    def _pitch_set_fmt(self, v):
        self.pitch_format = v if v in ("wav", "mp3", "flac") \
            else "wav"
        self.settings["pitch_format"] = self.pitch_format
        save_settings(self.settings)
        for fv, b in getattr(self, "pitch_fmt_buttons",
                             {}).items():
            self._chip(b, fv == self.pitch_format)

    # ----- 音程ずらし: レンダリングと試聴・書き出し -----
    def _pitch_render(self, out_path, fmt, segments=None,
                      start=0.0, end=None):
        """区間ごとの移調を適用して out_path へ書き出す (同期)。
        segments=None なら全体、start/end 指定時はその範囲だけを
        1区間として扱う。失敗時は RuntimeError。"""
        ff = self._ffmpeg_gui()
        if not ff:
            raise RuntimeError("ffmpegが見つかりません")
        dur = self._pitch_dur()
        if end is None:
            end = dur
        if segments is None:
            spans = _pitch_spans(self.pitch_segments, dur)
        else:
            spans = [(start, end, segments)]
        script = _pitch_filter_script(spans)
        workdir = os.path.join(BASE, "work", "_pitch")
        os.makedirs(workdir, exist_ok=True)
        spath = os.path.join(
            workdir, f"filter_{os.getpid()}_"
                     f"{int(time.time() * 1000)}.txt")
        with open(spath, "w", encoding="utf-8") as f:
            f.write(script)
        cmd = [ff, "-y", "-v", "error", "-i", self.pitch_path,
               "-/filter_complex", spath,
               "-map", "[out]", "-ac", "2", "-ar", "44100"]
        if fmt == "mp3":
            cmd += ["-codec:a", "libmp3lame", "-b:a", "320k"]
        elif fmt == "flac":
            cmd += ["-codec:a", "flac"]
        cmd.append(out_path)
        try:
            r = subprocess.run(
                cmd, capture_output=True,
                creationflags=getattr(subprocess,
                                      "CREATE_NO_WINDOW", 0),
                timeout=1800)
        finally:
            try:
                os.remove(spath)
            except Exception:
                pass
        if r.returncode != 0 or not os.path.exists(out_path):
            raise RuntimeError(
                "書き出しに失敗しました: "
                + (r.stderr or b"").decode("utf-8", "replace")[-300:])

    def _pitch_stop(self):
        if getattr(self, "pitch_play_t", None) is not None:
            self._pitch_rt_send({"cmd": "stop"})
        self.pitch_play_t = None
        self._pitch_roll_draw()
        self.pitch_play = None
        if getattr(self, "_pitch_after", None):
            try:
                self.after_cancel(self._pitch_after)
            except Exception:
                pass
            self._pitch_after = None
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
        self._pitch_draw()

    def _pitch_play_file(self, path, offset, length):
        self._pitch_stop()
        if self._play_wav(path):
            self.pitch_play = {"t0": time.monotonic(),
                               "offset": offset,
                               "end": offset + length}
            self._pitch_tick()

    def _pitch_tick(self):
        play = getattr(self, "pitch_play", None)
        if not play:
            return
        pos = play["offset"] + (time.monotonic() - play["t0"])
        if pos >= play["end"]:
            self.pitch_cursor = min(play["end"],
                                    self._pitch_dur())
            self.pitch_play = None
            self._pitch_draw()
            return
        self._pitch_draw()
        self._pitch_after = self.after(50, self._pitch_tick)

    def _pitch_preview_range(self, start, end, shift):
        if not self.pitch_path or end - start < 0.05:
            return
        self._pitch_set_status("試聴を用意しています…")

        def work():
            tmp = os.path.join(BASE, "work", "_pitch",
                               "preview_sel.wav")
            try:
                os.makedirs(os.path.dirname(tmp), exist_ok=True)
                self._pitch_render(tmp, "wav", segments=shift,
                                   start=start, end=end)
                err = None
            except Exception as e:
                err = str(e)

            def done():
                if err:
                    self._pitch_set_status(err)
                else:
                    self._pitch_set_status(
                        f"試聴中 {_cut_fmt_time(start)}〜"
                        f"{_cut_fmt_time(end)} "
                        f"{shift:+.1f} 半音")
                    self._pitch_play_file(tmp, start, end - start)
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _pitch_preview_sel(self):
        s0, s1 = self.pitch_sel
        if s1 - s0 < 0.05:
            self._pitch_set_status(
                "先に波形をドラッグして範囲を選んでね")
            return
        self._pitch_preview_range(s0, s1, self.pitch_shift)

    def _pitch_preview_all(self):
        if not self.pitch_path or not self._pitch_dur():
            self._pitch_set_status("先にファイルを選んでね")
            return
        self._pitch_set_status("全体の試聴を用意しています…")

        def work():
            tmp = os.path.join(BASE, "work", "_pitch",
                               "preview_all.wav")
            try:
                os.makedirs(os.path.dirname(tmp), exist_ok=True)
                self._pitch_render(tmp, "wav")
                err = None
            except Exception as e:
                err = str(e)

            def done():
                if err:
                    self._pitch_set_status(err)
                else:
                    self._pitch_set_status("全体を試聴中")
                    self._pitch_play_file(tmp, 0.0,
                                          self._pitch_dur())
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _pitch_export(self):
        if not self.pitch_path or not self._pitch_dur():
            self._pitch_set_status("先にファイルを選んでね")
            return
        if not self.pitch_segments:
            self._pitch_set_status(
                "区間がまだないよ。範囲を選んで「この範囲に適用」"
                "してね")
            return
        name = ""
        try:
            name = self.pitch_name_entry.get().strip()
        except Exception:
            pass
        if not name:
            stem = os.path.splitext(
                os.path.basename(self.pitch_path))[0]
            name = stem + "_音程ずらし"
        for ch in '\\/:*?"<>|':
            name = name.replace(ch, "_")
        os.makedirs(OUTDIR, exist_ok=True)
        out = os.path.join(OUTDIR, f"{name}.{self.pitch_format}")
        if os.path.exists(out):
            i = 2
            while os.path.exists(
                    os.path.join(
                        OUTDIR,
                        f"{name}_{i}.{self.pitch_format}")):
                i += 1
            out = os.path.join(
                OUTDIR, f"{name}_{i}.{self.pitch_format}")
        self._pitch_set_status("書き出しています…")

        def work():
            try:
                self._pitch_render(out, self.pitch_format)
                err = None
            except Exception as e:
                err = str(e)

            def done():
                if err:
                    self._pitch_set_status(err)
                else:
                    self._pitch_set_status(
                        f"書き出しました: {os.path.basename(out)}")
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _cut_btn(self, parent, text, width, command, accent=False):
        b = ctk.CTkButton(
            parent, text=text, width=width, height=26, corner_radius=0,
            fg_color=ACCENT if accent else BTN_BG,
            hover_color=HOVER_BLUE if accent else "#2A3644",
            text_color=ACCENT_TEXT if accent else TEXT,
            border_color=ACCENT if accent else BTN_BORDER,
            border_width=1, command=command)
        self.fonts.append((b, 12, "bold"))
        return b

    def _open_cut_editor(self):
        win = getattr(self, "cut_win", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    self._cut_raise_editor()
                    win.focus_force()
                    return
            except Exception:
                pass
            self.cut_win = None
        # メインで選んでいるファイルがあれば最初に入れておく
        if not self.cut_files and self.input_path \
                and os.path.isfile(self.input_path):
            self.cut_files = [self.input_path]
            self.cut_cur = 0
        dlg = ctk.CTkToplevel(self)
        self.cut_win = dlg
        dlg.title("VOXFORGE カット編集")
        dlg.configure(fg_color=BG)
        # transient (所有関係) を付けるとメインを押した後に
        # 編集ウィンドウを押しても手前に来ないことがあるため
        # 独立ウィンドウにする (2026-12-13 Suzu 報告)
        dlg.geometry("1000x640")
        dlg.minsize(760, 520)
        self._mod_dialog_shell(dlg, "カット編集")
        close_btn = ctk.CTkButton(
            dlg, text="✕", width=30, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=self._cut_close)
        close_btn.place(relx=1.0, x=-8, y=4, anchor="ne")
        self.fonts.append((close_btn, 11, "bold"))
        # 右上の最大化ボタン (2026-12-13 Suzu 依頼)
        self._cut_maximized = False
        self._cut_prev_geom = None
        self.cut_max_btn = ctk.CTkButton(
            dlg, text="⤢", width=30, height=22, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER,
            border_width=1, command=self._cut_toggle_maximize)
        self.cut_max_btn.place(relx=1.0, x=-44, y=4, anchor="ne")
        self.fonts.append((self.cut_max_btn, 11, "bold"))
        dlg.protocol("WM_DELETE_WINDOW", self._cut_close)
        self._build_cut_editor(dlg)
        grip = self._label(dlg, "⤡", 14, "bold", SUB)
        grip.place(relx=1.0, rely=1.0, x=-4, y=-2, anchor="se")
        grip._no_drag = True
        _rs = {}

        def _rs_start(e):
            _rs["x"] = e.x_root
            _rs["y"] = e.y_root
            _rs["w"] = dlg.winfo_width()
            _rs["h"] = dlg.winfo_height()

        def _rs_move(e):
            if "w" not in _rs:
                return
            nw = max(760, _rs["w"] + e.x_root - _rs["x"])
            nh = max(520, _rs["h"] + e.y_root - _rs["y"])
            dlg.geometry(f"{nw}x{nh}")
        grip.bind("<ButtonPress-1>", _rs_start)
        grip.bind("<B1-Motion>", _rs_move)
        # どこを押しても編集ウィンドウを手前に出す。
        # 最前面表示ONの間はメイン側の最前面を外したままにする。
        dlg.bind("<ButtonPress-1>",
                 lambda e: self._cut_raise_editor(), add="+")
        dlg.bind("<FocusIn>",
                 lambda e: self._cut_raise_editor(), add="+")
        dlg.bind("<Control-z>", self._cut_key_undo)
        dlg.bind("<space>", self._cut_key_space)
        dlg.bind("<Return>", self._cut_key_enter)
        dlg.bind("<Delete>", self._cut_key_delete)
        if _DND:
            for w in (dlg, self.cut_wave, self.cut_map,
                      self.cut_file_list, self.cut_list):
                try:
                    w.drop_target_register(DND_FILES)
                    w.dnd_bind("<<Drop>>", self._cut_on_drop)
                except Exception:
                    pass
        self._cut_files_refresh()
        self._cut_segments_refresh()
        self._cut_chips_refresh()
        if self.cut_cur >= 0:
            self._cut_show_current()

    def _cut_raise_editor(self):
        """カット編集ウィンドウを必ずメインより手前に出す。"""
        win = getattr(self, "cut_win", None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                return
            if getattr(self, "always_on_top", False):
                self.attributes("-topmost", False)
                win.attributes("-topmost", True)
            win.lift()
        except Exception:
            pass

    def _cut_toggle_maximize(self):
        """編集ウィンドウを画面いっぱい⇔元の大きさに切り替える。"""
        win = getattr(self, "cut_win", None)
        if win is None:
            return
        try:
            if not win.winfo_exists():
                return
            if getattr(self, "_cut_maximized", False):
                prev = self._cut_prev_geom
                self._cut_maximized = False
                self._cut_prev_geom = None
                if prev:
                    win.geometry(prev)
                self.cut_max_btn.configure(text="⤢")
            else:
                self._cut_prev_geom = win.geometry()
                x, y = 0, 0
                w = win.winfo_screenwidth()
                h = win.winfo_screenheight()
                try:
                    # タスクバーを除いた作業領域 (Windows)
                    import ctypes
                    from ctypes import wintypes
                    rect = wintypes.RECT()
                    if ctypes.windll.user32.SystemParametersInfoW(
                            0x0030, 0, ctypes.byref(rect), 0):
                        x, y = rect.left, rect.top
                        w = rect.right - rect.left
                        h = rect.bottom - rect.top
                except Exception:
                    pass
                win.geometry(f"{w}x{h}+{x}+{y}")
                self._cut_maximized = True
                self.cut_max_btn.configure(text="⧉")
            self._cut_raise_editor()
        except Exception:
            pass

    def _cut_close(self):
        self._cut_vid_stop_pipe()
        self._cut_stop_playback()
        win = getattr(self, "cut_win", None)
        self.cut_win = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _build_cut_editor(self, dlg):
        def hair(parent):
            ctk.CTkFrame(parent, fg_color=BORDER, height=1).pack(
                fill="x", padx=6)

        def chips(parent, items, store):
            btns = {}
            for v, t, w in items:
                b = ctk.CTkButton(
                    parent, text=t, width=w, height=24, corner_radius=0,
                    fg_color=BTN_BG, border_color=BTN_BORDER,
                    border_width=1,
                    command=lambda vv=v: store(vv))
                b.pack(side="left", padx=2)
                btns[v] = b
                self.fonts.append((b, 11, "bold"))
            return btns

        # --- 上段1: ファイル追加 / 無音カット / 元に戻す ---
        top1 = ctk.CTkFrame(dlg, fg_color=PANEL2)
        top1.pack(fill="x", padx=8, pady=(6, 2))
        self._cut_btn(top1, "ファイルを追加", 118,
                      self._cut_add_files).pack(side="left", padx=2)
        self._label(top1, "無音カット", 11, "bold", SUB).pack(
            side="left", padx=(12, 2))
        self.cut_sens_buttons = chips(
            top1, (("weak", "弱め", 52), ("normal", "標準", 52),
                   ("strong", "強め", 52)), self._cut_set_sens)
        self._cut_btn(top1, "このファイルに適用", 132,
                      lambda: self._cut_auto_silence(False)).pack(
            side="left", padx=(8, 2))
        self._cut_btn(top1, "全ファイルに適用", 118,
                      lambda: self._cut_auto_silence(True)).pack(
            side="left", padx=2)
        self.cut_undo_btn = self._cut_btn(
            top1, "元に戻す", 84, self._cut_undo)
        self.cut_undo_btn.pack(side="right", padx=2)
        # --- 上段2: 書き出し設定 ---
        top2 = ctk.CTkFrame(dlg, fg_color=PANEL2)
        top2.pack(fill="x", padx=8, pady=2)
        self._label(top2, "形式", 11, "bold", SUB).pack(
            side="left", padx=(2, 2))
        self.cut_fmt_buttons = chips(
            top2, (("wav", "WAV", 52), ("mp3", "MP3", 52),
                   ("flac", "FLAC", 56), ("mp4", "MP4（動画）", 84)),
            self._cut_set_format)
        self._label(top2, "繋ぎの無音", 11, "bold", SUB).pack(
            side="left", padx=(10, 2))
        self.cut_gap_buttons = chips(
            top2, ((0.0, "なし", 48), (0.3, "0.3秒", 56),
                   (0.6, "0.6秒", 56)), self._cut_set_gap)
        self.cut_norm_btn = self._cut_btn(
            top2, "音量をそろえる", 108,
            lambda: self._cut_set_toggle("normalize"))
        self.cut_norm_btn.pack(side="left", padx=(10, 2))
        self.cut_mono_btn = self._cut_btn(
            top2, "モノラル（学習用）", 128,
            lambda: self._cut_set_toggle("mono"))
        self.cut_mono_btn.pack(side="left", padx=2)
        hair(dlg)
        top3 = ctk.CTkFrame(dlg, fg_color=PANEL2)
        top3.pack(fill="x", padx=8, pady=2)
        self._label(top3, "ファイル名", 11, "bold", SUB).pack(
            side="left", padx=(2, 4))
        self.cut_name_entry = ctk.CTkEntry(
            top3, height=26, corner_radius=0, fg_color=ENTRY_BG,
            border_color=BTN_BORDER, border_width=1)
        self.cut_name_entry.insert(
            0, "カット編集_" + time.strftime("%Y%m%d_%H%M%S"))
        self.cut_name_entry.pack(side="left", fill="x", expand=True)
        self.fonts.append((self.cut_name_entry, 12, "normal"))
        self.cut_export_btn = self._cut_btn(
            top3, "書き出す", 104, self._cut_export, accent=True)
        self.cut_export_btn.pack(side="left", padx=(8, 2))
        self.cut_send_btn = self._cut_btn(
            top3, "学習素材に送る", 124, self._cut_send_to_train)
        self.cut_send_btn.pack(side="left", padx=2)
        if not self.cut_last_export:
            self.cut_send_btn.configure(state="disabled")
        hair(dlg)
        # --- 中段: 左ファイル一覧 / 右波形 (+動画プレビュー) ---
        mid = ctk.CTkFrame(dlg, fg_color=PANEL2)
        self.cut_mid = mid
        mid.pack(fill="both", expand=True, padx=8, pady=2)
        left = ctk.CTkFrame(mid, fg_color=PANEL2, width=210)
        left.pack(side="left", fill="y", padx=(0, 6))
        left.pack_propagate(False)
        self._label(left, "読み込んだファイル", 11, "bold", SUB).pack(
            anchor="w", pady=(2, 2))
        self.cut_file_list = tk.Listbox(
            left, height=8, bg=ENTRY_BG, fg=TEXT,
            selectbackground=ACCENT, selectforeground="#04222B",
            highlightthickness=1, highlightbackground=BORDER,
            activestyle="none", exportselection=False,
            font=("Yu Gothic UI", 10))
        self.cut_file_list.pack(fill="both", expand=True)
        self.cut_file_list._no_drag = True
        self.cut_file_list.bind("<<ListboxSelect>>",
                                self._cut_file_selected)
        self._cut_btn(left, "このファイルを外す", 150,
                      self._cut_remove_file).pack(
            anchor="w", pady=(4, 2))
        right = ctk.CTkFrame(mid, fg_color=PANEL2)
        right.pack(side="left", fill="both", expand=True)
        # 声/伴奏分離トラック切替 (2026-12-13 Suzu 依頼)。
        # 左列下部に置くと高さ不足で潰れて見えなかったため、
        # 波形の真上に大きく置く。分離前も灰色で常時表示。
        trow = ctk.CTkFrame(right, fg_color=PANEL2)
        trow.pack(fill="x", pady=(0, 4))
        self._label(trow, "トラック", 12, "bold", SUB).pack(
            side="left", padx=(2, 6))
        self.cut_track_buttons = {}
        for _v, _t, _w in (("orig", "元音声", 84),
                           ("vocal", "ボーカル", 100),
                           ("accomp", "伴奏", 72)):
            _b = ctk.CTkButton(
                trow, text=_t, width=_w, height=28, corner_radius=0,
                fg_color=BTN_BG, border_color=BTN_BORDER,
                border_width=1,
                command=lambda vv=_v: self._cut_set_track(vv))
            _b.pack(side="left", padx=2)
            self.cut_track_buttons[_v] = _b
            self.fonts.append((_b, 12, "bold"))
        self.cut_sep_btn = self._cut_btn(
            trow, "声と伴奏に分ける", 176, self._cut_separate)
        self.cut_sep_btn.pack(side="left", padx=(12, 2))
        self.cut_sep_cancel_btn = self._cut_btn(
            trow, "分離をやめる", 116, self._cut_sep_cancel)
        self.cut_sep_hint = self._label(
            trow, "分離するとボーカル/伴奏に切り替えできます",
            11, "normal", SUB)
        self.cut_sep_hint.pack(side="left", padx=(10, 0))
        self.cut_wave = tk.Canvas(
            right, height=128, bg=ENTRY_BG, highlightthickness=1,
            highlightbackground=BORDER)
        self.cut_wave.pack(fill="x")
        self.cut_wave._no_drag = True
        self.cut_wave.bind("<Configure>",
                           lambda e: self._cut_wave_draw())
        self.cut_wave.bind("<ButtonPress-1>", self._cut_wave_press)
        self.cut_wave.bind("<B1-Motion>", self._cut_wave_motion)
        self.cut_wave.bind("<ButtonRelease-1>",
                           self._cut_wave_release)
        self.cut_wave.bind("<Motion>", self._cut_wave_hover)
        self.cut_wave.bind("<MouseWheel>", self._cut_wave_wheel)
        # 全体マップ: ファイル全体の中で今どこを拡大表示して
        # いるかを示し、枠をドラッグして表示位置を動かせる
        # (2026-12-13 Suzu 依頼)
        self.cut_map = tk.Canvas(
            right, height=34, bg=ENTRY_BG, highlightthickness=1,
            highlightbackground=BORDER)
        self.cut_map.pack(fill="x", pady=(3, 0))
        self.cut_map._no_drag = True
        self.cut_map.bind("<Configure>",
                          lambda e: self._cut_map_draw())
        self.cut_map.bind("<ButtonPress-1>", self._cut_map_press)
        self.cut_map.bind("<B1-Motion>", self._cut_map_motion)
        self.cut_map.bind("<ButtonRelease-1>",
                          self._cut_map_release)
        self.cut_map.bind("<Motion>", self._cut_map_hover)
        self.cut_map.bind("<MouseWheel>", self._cut_map_wheel)
        wrow = ctk.CTkFrame(right, fg_color=PANEL2)
        wrow.pack(fill="x", pady=(3, 0))
        self.cut_time_label = self._label(
            wrow, "ファイルを追加してね", 11, "normal", SUB)
        self.cut_time_label.pack(side="left")
        self._cut_btn(wrow, "全体表示", 76,
                      self._cut_zoom_fit).pack(side="right", padx=2)
        self._cut_btn(wrow, "＋ 拡大", 64,
                      lambda: self._cut_zoom(0.5)).pack(
            side="right", padx=2)
        self._cut_btn(wrow, "－ 縮小", 64,
                      lambda: self._cut_zoom(2.0)).pack(
            side="right", padx=2)
        self._cut_btn(wrow, "▶", 36,
                      lambda: self._cut_pan(0.5)).pack(
            side="right", padx=2)
        self._cut_btn(wrow, "◀", 36,
                      lambda: self._cut_pan(-0.5)).pack(
            side="right", padx=2)
        rrow = ctk.CTkFrame(right, fg_color=PANEL2)
        rrow.pack(fill="x", pady=(4, 0))
        self._label(rrow, "開始", 11, "bold", SUB).pack(
            side="left", padx=(0, 3))
        self.cut_start_entry = ctk.CTkEntry(
            rrow, width=84, height=26, corner_radius=0,
            fg_color=ENTRY_BG, border_color=BTN_BORDER,
            border_width=1)
        self.cut_start_entry.pack(side="left")
        self._label(rrow, "終了", 11, "bold", SUB).pack(
            side="left", padx=(8, 3))
        self.cut_end_entry = ctk.CTkEntry(
            rrow, width=84, height=26, corner_radius=0,
            fg_color=ENTRY_BG, border_color=BTN_BORDER,
            border_width=1)
        self.cut_end_entry.pack(side="left")
        for ent in (self.cut_start_entry, self.cut_end_entry):
            ent.bind("<Return>", lambda e: self._cut_entries_apply())
            ent.bind("<FocusOut>",
                     lambda e: self._cut_entries_apply())
            self.fonts.append((ent, 12, "normal"))
        self._cut_btn(rrow, "▶ 選択範囲を再生", 128,
                      self._cut_play_selection).pack(
            side="left", padx=(10, 2))
        self._cut_btn(rrow, "▶ 全体を再生", 104,
                      self._cut_play_all).pack(side="left", padx=2)
        self._cut_btn(rrow, "⏹ 停止", 68,
                      self._cut_stop_playback).pack(
            side="left", padx=2)
        self.cut_add_btn = self._cut_btn(
            rrow, "この範囲をリストに追加", 168,
            self._cut_add_selection, accent=True)
        self.cut_add_btn.pack(side="right", padx=2)
        # 動画プレビュー (動画ファイルのときだけ右端に出る。
        # 2026-12-13 Suzu 依頼: 再生位置に同期して映像も流す)
        self.cut_vid_frame = ctk.CTkFrame(
            mid, fg_color=PANEL2, width=340)
        self.cut_vid_frame.pack_propagate(False)
        self._label(self.cut_vid_frame, "映像プレビュー", 11,
                    "bold", SUB).pack(anchor="w", pady=(2, 2))
        self.cut_vid_label = tk.Label(
            self.cut_vid_frame, bg="#000000", fg=SUB,
            text="動画ファイルを開くと\nここに映像が出ます",
            font=("Yu Gothic UI", 11))
        self.cut_vid_label.pack(fill="both", expand=True)
        self.cut_vid_label._no_drag = True
        self.cut_vid_info = self._label(
            self.cut_vid_frame, "", 11, "normal", SUB,
            wraplength=320)
        self.cut_vid_info.pack(anchor="w", pady=(4, 2))
        hair(dlg)
        # --- 下段: カットリスト ---
        lhdr = ctk.CTkFrame(dlg, fg_color=PANEL2)
        lhdr.pack(fill="x", padx=8, pady=(3, 2))
        self._label(lhdr, "繋げる区間リスト", 12, "bold").pack(
            side="left")
        self.cut_total_label = self._label(
            lhdr, "合計 0秒（0区間）", 12, "bold", ACCENT)
        self.cut_total_label.pack(side="left", padx=(12, 0))
        self._label(
            lhdr, "Space=再生/停止 Enter=追加 Delete=削除 "
                  "Ctrl+Z=元に戻す（区間をクリックで再生）",
            10, "normal", SUB).pack(side="right")
        lframe = ctk.CTkFrame(dlg, fg_color=PANEL2)
        lframe.pack(fill="x", padx=8)
        self.cut_list = tk.Listbox(
            lframe, height=6, bg=ENTRY_BG, fg=TEXT,
            selectbackground=ACCENT, selectforeground="#04222B",
            highlightthickness=1, highlightbackground=BORDER,
            activestyle="none", exportselection=False,
            font=("Yu Gothic UI", 11))
        self.cut_list.pack(side="left", fill="x", expand=True)
        self.cut_list._no_drag = True
        sb = tk.Scrollbar(lframe, orient="vertical",
                          command=self.cut_list.yview)
        sb.pack(side="right", fill="y")
        self.cut_list.configure(yscrollcommand=sb.set)
        self.cut_list.bind("<ButtonRelease-1>",
                           self._cut_list_jump)
        brow = ctk.CTkFrame(dlg, fg_color=PANEL2)
        brow.pack(fill="x", padx=8, pady=(4, 2))
        self._cut_btn(brow, "上へ", 64,
                      lambda: self._cut_list_move(-1)).pack(
            side="left", padx=2)
        self._cut_btn(brow, "下へ", 64,
                      lambda: self._cut_list_move(1)).pack(
            side="left", padx=2)
        self._cut_btn(brow, "削除", 64,
                      self._cut_list_delete).pack(side="left", padx=2)
        self._cut_btn(brow, "全部消す", 84,
                      self._cut_list_clear).pack(side="left", padx=2)
        self._cut_btn(brow, "▶ 区間リストを試聴", 156,
                      self._cut_preview_list).pack(
            side="left", padx=(12, 2))
        self._label(brow, "試聴の仕方", 11, "bold").pack(
            side="left", padx=(12, 2))
        self.cut_play_mode_buttons = {}
        for _v, _t in (("seq", "順番に再生"),
                       ("joined", "繋げて再生"),
                       ("repeat", "リピート")):
            _b = self._cut_btn(
                brow, _t, 92,
                lambda vv=_v: self._cut_set_play_mode(vv))
            _b.pack(side="left", padx=2)
            self.cut_play_mode_buttons[_v] = _b
        self._cut_set_play_mode(self.cut_play_mode)
        self.cut_note_label = self._label(
            dlg, "波形をクリックすると赤いバーがその位置に来て、"
                 "範囲を選んでいなくてもSpaceでそこから再生できます。"
                 "波形をドラッグすると範囲選択、"
                 "区間リストはクリックでその区間を再生、"
                 "再生中の赤いバーはドラッグで移動できて、"
                 "波形下の全体図は枠をドラッグすると表示位置が動きます。"
                 "ファイルはこのウィンドウにドロップでも追加できます。"
            "動画ファイルは映像プレビュー付きで、"
            "MP4形式で映像ごと書き出せます。"
            "波形の上の「声と伴奏に分ける」で分離すると、"
            "映像とリンクしたまま元音声/ボーカル/伴奏を"
            "切り替えて切り取れます。",
            11, "normal", SUB, wraplength=960)
        self.cut_note_label.pack(anchor="w", padx=10, pady=(2, 8))

    def _cut_set_status(self, text):
        try:
            self.cut_note_label.configure(text=text)
        except Exception:
            pass
        try:
            self.status_label.configure(text=text)
        except Exception:
            pass

    # ----- カット編集: ファイルと解析 -----
    def _cut_add_files(self):
        paths = filedialog.askopenfilenames(
            parent=getattr(self, "cut_win", self),
            filetypes=AUDIO_EXTS)
        if paths:
            self._cut_add_paths(list(paths))

    def _cut_on_drop(self, event):
        try:
            paths = self.tk.splitlist(event.data)
        except Exception:
            paths = []
        files = []
        for p in paths:
            if os.path.isfile(p):
                files.append(p)
            elif os.path.isdir(p):
                try:
                    for name in sorted(os.listdir(p)):
                        fp = os.path.join(p, name)
                        if os.path.isfile(fp) and \
                                os.path.splitext(name)[1].lower() \
                                in AUDIO_FILE_EXTS:
                            files.append(fp)
                except Exception:
                    pass
        if files:
            self._cut_add_paths(files)
        return "break"

    def _cut_add_paths(self, paths):
        added = []
        for p in paths:
            if os.path.isfile(p) and p not in self.cut_files:
                self.cut_files.append(p)
                added.append(p)
        if not added:
            self._cut_set_status("追加できる新しいファイルがありません")
            return
        self._cut_stop_playback()
        self.cut_cur = self.cut_files.index(added[0])
        self.cut_sel = [0.0, 0.0]
        self._cut_files_refresh()
        self._cut_show_current()
        self._cut_set_status(f"{len(added)}ファイルを追加しました")

    def _cut_files_refresh(self):
        try:
            lb = self.cut_file_list
            if not lb.winfo_exists():
                return
        except Exception:
            return
        lb.delete(0, "end")
        for p in self.cut_files:
            mark = "🎬 " if self._cut_video_cached(p)[1] else ""
            if self._cut_sep_cached(p):
                mark += "🎤 "
            lb.insert("end", mark + _ellipsis_mid(
                os.path.basename(p), 30))
        if 0 <= self.cut_cur < len(self.cut_files):
            lb.selection_clear(0, "end")
            lb.selection_set(self.cut_cur)
            lb.see(self.cut_cur)

    def _cut_file_selected(self, _event=None):
        try:
            sel = self.cut_file_list.curselection()
        except Exception:
            return
        if sel and sel[0] != self.cut_cur:
            self._cut_stop_playback()
            self.cut_cur = sel[0]
            self.cut_sel = [0.0, 0.0]
            self._cut_show_current()

    def _cut_remove_file(self):
        if not (0 <= self.cut_cur < len(self.cut_files)):
            return
        self._cut_stop_playback()
        path = self.cut_files.pop(self.cut_cur)
        self.cut_cache.pop(path, None)
        if self.cut_cur >= len(self.cut_files):
            self.cut_cur = len(self.cut_files) - 1
        self.cut_sel = [0.0, 0.0]
        self._cut_files_refresh()
        self._cut_show_current()
        self._cut_set_status(
            f"「{os.path.basename(path)}」を一覧から外しました"
            "（リストの区間はそのままです）")

    def _cut_cur_path(self):
        if 0 <= self.cut_cur < len(self.cut_files):
            return self.cut_files[self.cut_cur]
        return None

    def _cut_decode(self, path):
        # ffmpeg で 8kHz モノラルに落として波形ピークと
        # フレームRMS/ピークdB を作る (stdlib のみ)。
        ff = self._ffmpeg_gui()
        if not ff:
            raise RuntimeError("ffmpegが見つかりません")
        r = subprocess.run(
            [ff, "-v", "error", "-i", path, "-vn", "-ac", "1",
             "-ar", "8000", "-f", "s16le", "-"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=900)
        raw = r.stdout or b""
        if r.returncode != 0 or len(raw) < 320:
            raise RuntimeError("音声を読み取れませんでした")
        sr = 8000
        n = len(raw) // 2
        duration = n / sr
        try:
            import audioop
            peak = audioop.max(raw, 2)
            peak_db = 20.0 * math.log10(peak / 32768.0 + 1e-12)
            frame_bytes = int(sr * 0.02) * 2
            frame_db = []
            frame_peak_db = []
            for off in range(0, len(raw) - frame_bytes + 1,
                             frame_bytes):
                frag = raw[off:off + frame_bytes]
                rms = audioop.rms(frag, 2)
                frame_db.append(
                    20.0 * math.log10(rms / 32768.0 + 1e-9))
                pk = audioop.max(frag, 2)
                frame_peak_db.append(
                    20.0 * math.log10(pk / 32768.0 + 1e-12))
            buckets = 3000
            blen = max(2, (len(raw) // buckets // 2) * 2)
            peaks = []
            for off in range(0, len(raw), blen):
                peaks.append(audioop.max(raw[off:off + blen], 2)
                             / 32768.0)
        except Exception:
            samples = array.array("h")
            samples.frombytes(raw[:n * 2])
            if sys.byteorder == "big":
                samples.byteswap()
            frame_db, peak_db = _cut_frame_db(samples, sr)
            frame_peak_db = list(frame_db)
            buckets = 3000
            blen = max(1, n // buckets)
            peaks = []
            for off in range(0, n, blen):
                seg = samples[off:off + blen]
                peaks.append(max((abs(v) for v in seg),
                                 default=0) / 32768.0)
        return {"mtime": os.path.getmtime(path),
                "duration": duration, "peaks": peaks,
                "frame_db": frame_db,
                "frame_peak_db": frame_peak_db,
                "peak_db": peak_db}

    def _cut_track_of(self, path):
        t = self.cut_track.get(path, "orig")
        if t != "orig" and not self._cut_sep_cached(path):
            return "orig"
        return t

    def _cut_audio_path(self, path, track=None):
        """区間/再生で実際に読む音声ファイル (分離トラック含む)。"""
        track = track or self._cut_track_of(path)
        if track in ("vocal", "accomp"):
            sep = self._cut_sep_cached(path)
            if sep:
                return sep[track]
            return None
        return path

    def _cut_entry(self, path, track=None):
        # 解析キャッシュは実際に読む音声ファイル単位で持つ
        ap = self._cut_audio_path(path, track) if path else None
        if not ap:
            return None
        ent = self.cut_cache.get(ap)
        if ent is not None:
            try:
                if ent["mtime"] == os.path.getmtime(ap):
                    return ent
            except Exception:
                pass
        return None

    def _cut_analyze_async(self, path, track=None):
        track = track or self._cut_track_of(path)
        ap = self._cut_audio_path(path, track)
        if not ap or self._cut_entry(path, track) is not None:
            return
        if track == "orig":
            self._cut_set_status(
                f"読み込み中… {os.path.basename(path)}")

        def work():
            try:
                ent = self._cut_decode(ap)
                err = None
            except Exception as e:
                ent, err = None, str(e)

            def done():
                if ent is not None:
                    self.cut_cache[ap] = ent
                    if self._cut_cur_path() == path and \
                            self._cut_track_of(path) == track:
                        if track == "orig":
                            self._cut_show_current()
                            self._cut_set_status(
                                f"{os.path.basename(path)}"
                                f"（{_cut_fmt_time(ent['duration'])}）"
                                "を読み込みました")
                        else:
                            self._cut_wave_draw()
                            self._cut_sel_sync()
                else:
                    self._cut_set_status(
                        f"読み込めませんでした: "
                        f"{os.path.basename(path)}（{err}）")
                    if self._cut_cur_path() == path:
                        self._cut_wave_draw()
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _cut_duration(self, path=None, track=None):
        path = path or self._cut_cur_path()
        if not path:
            return 0.0
        ent = self._cut_entry(path, track)
        if ent:
            return ent["duration"]
        # トラック解析中でも長さは元音声と同じなのでそちらで代用
        ent = self._cut_entry(path, "orig")
        return ent["duration"] if ent else 0.0

    def _cut_show_current(self):
        path = self._cut_cur_path()
        self.cut_view = [0.0, 0.0]
        self.cut_cursor = 0.0
        self._cut_sep_refresh_ui()
        if path is None:
            self.cut_sel = [0.0, 0.0]
            try:
                self.cut_time_label.configure(
                    text="ファイルを追加してね")
            except Exception:
                pass
            self._cut_sel_sync()
            self._cut_wave_draw()
            self._cut_vid_refresh()
            return
        ent = self._cut_entry(path)
        if ent is None:
            if self._cut_duration(path) <= 0:
                self.cut_sel = [0.0, 0.0]
            self._cut_sel_sync()
            self._cut_wave_draw()
            self._cut_analyze_async(path)
            self._cut_vid_refresh()
            return
        # 選択が範囲外なら全体を選択しておく
        if self.cut_sel[1] <= self.cut_sel[0] or \
                self.cut_sel[1] > ent["duration"] + 0.01:
            self.cut_sel = [0.0, ent["duration"]]
        self._cut_sel_sync()
        self._cut_wave_draw()
        self._cut_vid_refresh()

    # ----- カット編集: 波形表示と選択 -----
    def _cut_view_range(self):
        dur = self._cut_duration()
        if dur <= 0:
            return 0.0, 1.0
        v0, v1 = self.cut_view
        if v1 <= v0 or v1 - v0 >= dur:
            return 0.0, dur
        v0 = max(0.0, min(v0, dur - (v1 - v0)))
        return v0, v0 + (v1 - v0)

    def _cut_wave_draw(self):
        cv = getattr(self, "cut_wave", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            w = cv.winfo_width()
            h = cv.winfo_height()
        except Exception:
            return
        if w <= 1:
            w = 720
        if h <= 1:
            h = 140
        cv.delete("all")
        cv.create_rectangle(0, 0, w, h, fill=ENTRY_BG, outline="")
        path = self._cut_cur_path()
        ent = self._cut_entry(path) if path else None
        if ent is None:
            cv.create_text(
                w // 2, h // 2,
                text="ファイルを追加してね" if path is None
                else "読み込み中…",
                fill=SUB, font=("Yu Gothic UI", 12))
            self._cut_map_draw()
            return
        dur = ent["duration"]
        v0, v1 = self._cut_view_range()
        span = max(0.01, v1 - v0)

        def x_of(sec):
            return (sec - v0) / span * w
        # 選択範囲の背景
        s0, s1 = self.cut_sel
        if s1 > s0:
            cv.create_rectangle(
                max(0, x_of(s0)), 0, min(w, x_of(s1)), h,
                fill=SEL_BG, outline="")
        mid = h // 2
        cv.create_line(0, mid, w, mid, fill=BORDER)
        peaks = ent["peaks"]
        npk = len(peaks)
        for x in range(w):
            sec = v0 + span * x / w
            idx = int(sec / dur * npk) if dur > 0 else 0
            idx = max(0, min(npk - 1, idx))
            bh = max(1.0, peaks[idx] * (mid - 14))
            color = ACCENT if s0 <= sec <= s1 and s1 > s0 else SUB
            cv.create_line(x, mid - bh, x, mid + bh, fill=color)
        # 追加済み区間を紫の枠で囲う (表示中ファイルの分だけ)。
        # 重なる区間は枠を少しずらして全部見えるようにする。
        _lanes = []
        for _idx, _s in enumerate(self.cut_segments, 1):
            if _s["path"] != path or _s["end"] <= v0 \
                    or _s["start"] >= v1:
                continue
            _lane = 0
            for _ls, _le, _ll in _lanes:
                if _s["start"] < _le and _ls < _s["end"]:
                    _lane = max(_lane, _ll + 1)
            _lanes.append((_s["start"], _s["end"], _lane))
            _in = 3 + min(_lane, 3) * 3
            _x0 = max(0.0, x_of(_s["start"]))
            _x1 = min(float(w), x_of(_s["end"]))
            if _x1 - _x0 < 2:
                _x1 = _x0 + 2
            # 今のトラックの区間は濃い紫、他トラックは薄い紫
            _same = _cut_seg_track(_s) == self._cut_track_of(path)
            cv.create_rectangle(
                _x0, _in, _x1, h - 18 - min(_lane, 3) * 3,
                fill=CUT_SEG_FILL,
                stipple="gray12" if _same else "gray25",
                outline=CUT_SEG_PURPLE if _same else "#6D5A8F",
                width=2 if _same else 1)
            if _x1 - _x0 >= 20 and _s["start"] >= v0:
                cv.create_text(
                    _x0 + 4, _in + 2, text=str(_idx),
                    fill=CUT_SEG_LABEL if _same else "#9A8AB5",
                    anchor="nw",
                    font=("Yu Gothic UI", 9, "bold"))
        # 選択端 (クリック位置は赤バーで示す)
        for sec in (s0, s1):
            if v0 <= sec <= v1:
                x = x_of(sec)
                cv.create_line(x, 0, x, h, fill=ACCENT)
        # 時間目盛り (表示範囲を4分割)
        for i in range(5):
            sec = v0 + span * i / 4
            x = min(w - 2, max(2, x_of(sec)))
            anchor = "w" if i == 0 else ("e" if i == 4 else "center")
            cv.create_text(x, h - 8, text=_cut_fmt_time(sec),
                           fill=SUB, anchor=anchor,
                           font=("Yu Gothic UI", 9))
        # 再生位置の赤ラインは一番上に描く
        self._cut_draw_play_line()
        self._cut_map_draw()

    def _cut_wave_sec(self, x):
        cv = self.cut_wave
        w = max(1, cv.winfo_width())
        v0, v1 = self._cut_view_range()
        sec = v0 + (v1 - v0) * max(0.0, min(1.0, x / w))
        return max(0.0, min(self._cut_duration(), sec))

    def _cut_wave_press(self, event):
        if self._cut_cur_path() is None:
            return
        # 再生中の赤バーの近くを掴んだらシークドラッグ
        # (範囲選択ドラッグとは競合させない)
        line_x = self._cut_play_line_x()
        if line_x is not None:
            grab = 10 if event.y <= 14 else 7
            if abs(event.x - line_x) <= grab:
                bounds = self._cut_seek_bounds()
                if bounds is not None:
                    lo, hi, span = bounds
                    sec = max(lo, min(hi,
                                      self._cut_wave_sec(event.x)))
                    self._cut_seek_drag = {
                        "sec": sec, "lo": lo, "hi": hi,
                        "span": dict(span) if span else None}
                    self._cut_drag_x = None
                    self._cut_draw_play_line()
                    return
        sec = self._cut_wave_sec(event.x)
        self._cut_drag_x = event.x
        self.cut_cursor = sec
        self.cut_sel = [sec, sec]
        self._cut_sel_sync()
        self._cut_wave_draw()

    def _cut_wave_motion(self, event):
        drag = getattr(self, "_cut_seek_drag", None)
        if drag is not None:
            # ドラッグ中は赤バーがマウスに付いてくる。
            # 音のシークは離したときに行う。
            drag["sec"] = max(drag["lo"], min(
                drag["hi"], self._cut_wave_sec(event.x)))
            self._cut_draw_play_line()
            self._cut_vid_static(drag["sec"], force=True)
            return
        if self._cut_drag_x is None:
            return
        sec = self._cut_wave_sec(event.x)
        a = self._cut_wave_sec(self._cut_drag_x)
        self.cut_sel = [min(a, sec), max(a, sec)]
        self.cut_cursor = sec
        self._cut_sel_sync()
        if not getattr(self, "_cut_draw_pending", False):
            self._cut_draw_pending = True

            def _draw():
                self._cut_draw_pending = False
                self._cut_wave_draw()
            try:
                self.after_idle(_draw)
            except Exception:
                self._cut_draw_pending = False

    def _cut_wave_release(self, event):
        drag = getattr(self, "_cut_seek_drag", None)
        if drag is not None:
            self._cut_seek_drag = None
            self._cut_seek_to(drag["sec"], drag.get("span"))
            return
        if self._cut_drag_x is not None:
            if abs(event.x - self._cut_drag_x) < 3:
                # クリック: 赤バーをその位置へ置く (選択はなし)
                sec = self._cut_wave_sec(event.x)
                self.cut_cursor = sec
                self.cut_sel = [sec, sec]
            else:
                # 範囲選択: 赤バーは選択の頭に置く
                self.cut_cursor = self.cut_sel[0]
            self._cut_sel_sync()
            self._cut_wave_draw()
            if abs(event.x - self._cut_drag_x) < 3 and \
                    getattr(self, "cut_play", None):
                # 再生中にクリックしたらその位置から再生し直す
                self._cut_play_from_cursor()
        self._cut_drag_x = None

    def _cut_wave_hover(self, event):
        # 赤バーの上では掴めるカーソルにする
        try:
            line_x = self._cut_play_line_x()
            near = bool(getattr(self, "cut_play", None)) and \
                line_x is not None and \
                abs(event.x - line_x) <= \
                (10 if event.y <= 14 else 7)
            self.cut_wave.configure(
                cursor="sb_h_double_arrow" if near else "")
        except Exception:
            pass

    def _cut_wave_wheel(self, event):
        # ホイールでカーソル位置中心にズーム
        sec = self._cut_wave_sec(event.x)
        self.cut_cursor = sec
        self._cut_zoom(0.7 if event.delta > 0 else 1.4,
                       center=sec)
        return "break"

    def _cut_zoom(self, factor, center=None):
        dur = self._cut_duration()
        if dur <= 0:
            return
        v0, v1 = self._cut_view_range()
        span = (v1 - v0) * factor
        span = max(0.5, min(dur, span))
        if center is None:
            s0, s1 = self.cut_sel
            center = (s0 + s1) / 2 if s1 > s0 else (v0 + v1) / 2
        nv0 = max(0.0, min(center - span / 2, dur - span))
        self.cut_view = [nv0, nv0 + span]
        self._cut_wave_draw()
        self._cut_sel_sync()

    def _cut_zoom_fit(self):
        self.cut_view = [0.0, 0.0]
        self._cut_wave_draw()
        self._cut_sel_sync()

    def _cut_pan(self, frac):
        dur = self._cut_duration()
        if dur <= 0:
            return
        v0, v1 = self._cut_view_range()
        span = v1 - v0
        if span >= dur:
            return
        nv0 = max(0.0, min(v0 + span * frac, dur - span))
        self.cut_view = [nv0, nv0 + span]
        self._cut_wave_draw()
        self._cut_sel_sync()

    # ----- カット編集: 全体マップ (ミニマップ) -----
    def _cut_map_draw(self):
        cv = getattr(self, "cut_map", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            w = cv.winfo_width()
            h = cv.winfo_height()
        except Exception:
            return
        if w <= 1:
            w = 720
        if h <= 1:
            h = 34
        cv.delete("all")
        cv.create_rectangle(0, 0, w, h, fill=ENTRY_BG, outline="")
        path = self._cut_cur_path()
        ent = self._cut_entry(path) if path else None
        self._cut_map_rect = None
        if ent is None:
            cv.create_text(6, h // 2, text="全体", fill=SUB,
                           anchor="w", font=("Yu Gothic UI", 9))
            return
        dur = ent["duration"]
        if dur <= 0:
            return

        def x_of(sec):
            return _cut_map_x(sec, dur, w)
        # 選択範囲の背景
        s0, s1 = self.cut_sel
        if s1 > s0:
            cv.create_rectangle(x_of(s0), 0, x_of(s1), h,
                                fill=SEL_BG, outline="")
        # ミニ波形
        mid = h // 2
        peaks = ent["peaks"]
        npk = len(peaks)
        for x in range(w):
            idx = int(x / w * npk)
            idx = max(0, min(npk - 1, idx))
            bh = max(1.0, peaks[idx] * (mid - 3))
            cv.create_line(x, mid - bh, x, mid + bh, fill=SUB)
        # 追加済み区間は紫 (他トラックは薄く)
        for s in self.cut_segments:
            if s["path"] != path:
                continue
            x0 = x_of(s["start"])
            x1 = max(x0 + 2, x_of(s["end"]))
            _same = _cut_seg_track(s) == self._cut_track_of(path)
            cv.create_rectangle(
                x0, 2, x1, h - 2, fill=CUT_SEG_FILL,
                stipple="gray25",
                outline=CUT_SEG_PURPLE if _same else "#6D5A8F",
                width=1)
        # 表示範囲の外を暗くして、枠で今のズーム位置を示す
        v0, v1 = self._cut_view_range()
        rx0, rx1 = x_of(v0), x_of(v1)
        if rx0 > 0:
            cv.create_rectangle(0, 0, rx0, h, fill=ENTRY_BG,
                                stipple="gray50", outline="")
        if rx1 < w:
            cv.create_rectangle(rx1, 0, w, h, fill=ENTRY_BG,
                                stipple="gray50", outline="")
        cv.create_rectangle(rx0, 1, max(rx0 + 3, rx1), h - 1,
                            outline=ACCENT, width=2)
        self._cut_map_rect = (rx0, rx1, w, h)
        cv.create_text(6, 2, text="全体", fill=SUB, anchor="nw",
                       font=("Yu Gothic UI", 8))
        self._cut_map_tick_draw()

    def _cut_map_tick_draw(self):
        # 全体マップ上の赤い再生位置 (タイマーから安く更新)
        cv = getattr(self, "cut_map", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            w = cv.winfo_width()
            h = cv.winfo_height()
            cv.delete("cut_map_tick")
        except Exception:
            return
        if w <= 1:
            return
        dur = self._cut_duration()
        if dur <= 0:
            return
        drag = getattr(self, "_cut_seek_drag", None)
        if drag is not None:
            sec = drag["sec"]
        else:
            pos = self._cut_play_pos()
            if pos is not None:
                if pos[0] != self._cut_cur_path():
                    return
                sec = pos[1]
            elif self._cut_cur_path() is not None:
                sec = self.cut_cursor
            else:
                return
        x = _cut_map_x(sec, dur, w)
        cv.create_line(x, 0, x, h, fill=CUT_PLAY_RED, width=2,
                       tags="cut_map_tick")

    def _cut_map_sec_at(self, x):
        cv = self.cut_map
        w = max(1, cv.winfo_width())
        return _cut_map_sec(x, self._cut_duration(), w)

    def _cut_map_set_view(self, v0, v1):
        dur = self._cut_duration()
        if dur <= 0:
            return
        span = max(0.5, min(v1 - v0, dur))
        nv0, nv1 = _cut_clamp_view(v0, span, dur)
        self.cut_view = [nv0, nv1]
        self._cut_wave_draw()
        self._cut_sel_sync()

    def _cut_map_press(self, event):
        dur = self._cut_duration()
        if dur <= 0:
            return
        v0, v1 = self._cut_view_range()
        span = v1 - v0
        sec = self._cut_map_sec_at(event.x)
        rect = getattr(self, "_cut_map_rect", None)
        mode = None
        if rect is not None and span < dur - 0.01:
            rx0, rx1 = rect[0], rect[1]
            if rx1 - rx0 >= 14 and abs(event.x - rx0) <= 5:
                mode = "left"
            elif rx1 - rx0 >= 14 and abs(event.x - rx1) <= 5:
                mode = "right"
            elif rx0 <= event.x <= rx1:
                mode = "pan"
        if mode is None:
            # 枠の外をクリック: その位置を中心に表示を移して
            # そのままドラッグで動かせるようにする
            nv0, _nv1 = _cut_clamp_view(sec - span / 2, span, dur)
            self._cut_map_set_view(nv0, nv0 + span)
            mode = "pan"
            v0 = nv0
        self._cut_map_drag = {"mode": mode,
                              "grab": sec - v0,
                              "v0": v0, "v1": v1}

    def _cut_map_motion(self, event):
        drag = getattr(self, "_cut_map_drag", None)
        if drag is None:
            return
        dur = self._cut_duration()
        if dur <= 0:
            return
        sec = self._cut_map_sec_at(event.x)
        v0, v1 = self._cut_view_range()
        if drag["mode"] == "pan":
            span = v1 - v0
            nv0, _ = _cut_clamp_view(sec - drag["grab"], span, dur)
            self._cut_map_set_view(nv0, nv0 + span)
        elif drag["mode"] == "left":
            nv0 = max(0.0, min(sec, v1 - 0.5))
            self._cut_map_set_view(nv0, v1)
        elif drag["mode"] == "right":
            nv1 = min(dur, max(sec, v0 + 0.5))
            self._cut_map_set_view(v0, nv1)

    def _cut_map_release(self, _event=None):
        self._cut_map_drag = None

    def _cut_map_hover(self, event):
        try:
            rect = getattr(self, "_cut_map_rect", None)
            cur = ""
            if rect is not None and self._cut_duration() > 0:
                rx0, rx1 = rect[0], rect[1]
                if rx0 - 5 <= event.x <= rx1 + 5:
                    cur = "sb_h_double_arrow"
            self.cut_map.configure(cursor=cur)
        except Exception:
            pass

    def _cut_map_wheel(self, event):
        if self._cut_duration() <= 0:
            return "break"
        sec = self._cut_map_sec_at(event.x)
        self._cut_zoom(0.7 if event.delta > 0 else 1.4,
                       center=sec)
        return "break"

    def _cut_sel_sync(self):
        s0, s1 = self.cut_sel
        path = self._cut_cur_path()
        dur = self._cut_duration()
        try:
            for ent, val in ((self.cut_start_entry, s0),
                             (self.cut_end_entry, s1)):
                ent.delete(0, "end")
                ent.insert(0, _cut_fmt_time(val))
        except Exception:
            pass
        try:
            if path is None:
                text = "ファイルを追加してね"
            elif dur <= 0:
                text = f"{os.path.basename(path)}（読み込み中…）"
            else:
                v0, v1 = self._cut_view_range()
                zoom = "" if v1 - v0 >= dur - 0.01 else \
                    f"　表示 {_cut_fmt_time(v0)}–{_cut_fmt_time(v1)}"
                _trk = self._cut_track_of(path)
                _tmark = (f" [{_cut_track_label(_trk)}]"
                          if _trk != "orig" else "")
                if s1 > s0:
                    text = (f"{os.path.basename(path)}{_tmark}"
                            f"（長さ {_cut_fmt_time(dur)}）　"
                            f"選択 {_cut_fmt_time(s0)}–"
                            f"{_cut_fmt_time(s1)}"
                            f"（{s1 - s0:.1f}秒）{zoom}")
                else:
                    text = (f"{os.path.basename(path)}{_tmark}"
                            f"（長さ {_cut_fmt_time(dur)}）　"
                            f"位置 {_cut_fmt_time(self.cut_cursor)}"
                            f"{zoom}")
            self.cut_time_label.configure(text=text)
        except Exception:
            pass
        if not getattr(self, "cut_play", None):
            self._cut_vid_static(s0 if s1 > s0 else self.cut_cursor)

    def _cut_entries_apply(self):
        dur = self._cut_duration()
        if dur <= 0:
            return
        s0 = _cut_parse_time(self.cut_start_entry.get())
        s1 = _cut_parse_time(self.cut_end_entry.get())
        if s0 is None or s1 is None:
            self._cut_set_status(
                "時刻は 1:23.4 のような形で入れてね")
            self._cut_sel_sync()
            return
        s0 = max(0.0, min(s0, dur))
        s1 = max(0.0, min(s1, dur))
        if s1 < s0:
            s0, s1 = s1, s0
        self.cut_sel = [s0, s1]
        self.cut_cursor = s0
        self._cut_sel_sync()
        self._cut_wave_draw()

    # ----- カット編集: 再生 (赤ライン付き) -----
    # winsound は再生位置を返さないので、開始時刻からの経過で
    # 位置を推定して赤ラインを動かす (2026-12-13 Suzu 依頼)。
    def _cut_play_clear(self):
        """赤ラインのタイマーと状態だけ消す (音は止めない)。"""
        after_id = getattr(self, "_cut_play_after", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass
            self._cut_play_after = None
        self.cut_play = None
        self._cut_seek_drag = None
        self._cut_vid_stop_pipe()
        for attr, tag in (("cut_wave", "cut_play_line"),
                          ("cut_map", "cut_map_tick")):
            try:
                cv = getattr(self, attr, None)
                if cv is not None and cv.winfo_exists():
                    cv.delete(tag)
            except Exception:
                pass

    def _cut_stop_playback(self):
        """カット編集の再生を止める。赤バーは止めた位置に残す。"""
        self.cut_seq = None
        pos = self._cut_play_pos()
        if pos is not None and pos[0] == self._cut_cur_path():
            self.cut_cursor = pos[1]
            if self.cut_sel[1] <= self.cut_sel[0]:
                self.cut_sel = [pos[1], pos[1]]
        self._cut_play_token = \
            getattr(self, "_cut_play_token", 0) + 1
        self._cut_play_clear()
        self._stop_sound()
        self._cut_draw_play_line()
        self._cut_vid_refresh()

    def _cut_play_span(self):
        """いま鳴っている区間 (span, ファイル内秒)。無ければ None。"""
        play = getattr(self, "cut_play", None)
        if not play:
            return None
        elapsed = time.monotonic() - play["t0"]
        for span in play["spans"]:
            off = span["offset"]
            end = span["end"]
            length = (end - span["start"]) if end is not None \
                else None
            if elapsed < off:
                return None  # 繋ぎの無音の最中
            if length is None or elapsed < off + length:
                return span, span["start"] + (elapsed - off)
        return None

    def _cut_play_pos(self):
        """いま鳴っている場所 (path, 秒)。無音の繋ぎ等は None。"""
        got = self._cut_play_span()
        if got is None:
            return None
        span, sec = got
        return span["path"], sec

    def _cut_play_line_x(self):
        """波形上の赤バーの x。表示外/停止中は None。"""
        drag = getattr(self, "_cut_seek_drag", None)
        if drag is not None:
            sec = drag["sec"]
        else:
            pos = self._cut_play_pos()
            if pos is not None:
                if pos[0] != self._cut_cur_path():
                    return None
                sec = pos[1]
            elif self._cut_cur_path() is not None:
                sec = self.cut_cursor
            else:
                return None
        v0, v1 = self._cut_view_range()
        if not (v0 <= sec <= v1):
            return None
        try:
            w = self.cut_wave.winfo_width()
        except Exception:
            return None
        if w <= 1:
            w = 720
        return (sec - v0) / max(0.01, v1 - v0) * w

    def _cut_seek_bounds(self):
        """赤バーを動かせる範囲 (下限, 上限, 現在区間)。"""
        play = getattr(self, "cut_play", None)
        if not play:
            return None
        got = self._cut_play_span()
        if got is None:
            return None
        span, _sec = got
        if span["path"] != self._cut_cur_path():
            return None
        info = play.get("seek") or {}
        if info.get("kind") == "seq":
            return None
        if info.get("kind") == "range":
            lo, hi = info["start"], info["end"]
        else:
            # 試聴中は今鳴っている区間の中で動かせる
            lo = span["start"]
            hi = span["end"]
            if hi is None:
                hi = self._cut_duration(span["path"])
        if hi is None or hi - lo < 0.1:
            return None
        return lo, max(lo, hi - 0.05), span

    def _cut_play_extract(self, src, start, dur, spans, total,
                          seek_info, status=None):
        """src の start から dur 秒を切り出して再生する (シーク用)。"""
        ff = self._ffmpeg_gui()
        if not ff:
            self._mod_msg_dialog("VOXFORGE",
                                 "ffmpegが見つかりません")
            return False
        self._cut_stop_playback()
        token = self._cut_play_token
        if status:
            self._cut_set_status(status)

        def work():
            try:
                workdir = os.path.join(BASE, "work", "_cut")
                os.makedirs(workdir, exist_ok=True)
                tmp = os.path.join(
                    workdir,
                    "cut_seek_%d.wav" % int(time.time() * 1000))
                r = subprocess.run(
                    [ff, "-y", "-v", "error", "-ss", f"{start:.3f}",
                     "-t", f"{dur:.3f}", "-i", src,
                     "-ac", "2", "-ar", "44100", tmp],
                    capture_output=True,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=300)
                if r.returncode == 0 and os.path.exists(tmp):
                    self.after(0, lambda: self._cut_play_wav_tracked(
                        tmp, spans, total, token, seek_info))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()
        return True

    def _cut_seek_to(self, sec, span=None):
        """赤バーを離した位置から再生し直す。"""
        play = getattr(self, "cut_play", None)
        if not play:
            self._cut_draw_play_line()
            return False
        info = play.get("seek") or {}
        kind = info.get("kind")
        if kind == "range":
            path = info["path"]
            lo, hi = info["start"], info["end"]
            new_start = max(lo, min(sec, hi - 0.05))
            spans = [{"offset": 0.0, "path": path,
                      "start": new_start, "end": hi}]
            return self._cut_play_extract(
                info.get("src") or path, new_start,
                hi - new_start, spans,
                hi - new_start, info,
                status=f"再生中: {_cut_fmt_time(new_start)} から")
        if kind == "preview" and span is not None:
            # ファイル内秒 -> 試聴全体の位置へ換算して飛ぶ
            base = info.get("base", 0.0)
            total_all = info["total_all"]
            target = base + span["offset"] + (sec - span["start"])
            target = max(0.0, min(target, total_all - 0.1))
            spans = _cut_shift_spans(info["spans_all"], target)
            new_info = dict(info, base=target)
            return self._cut_play_extract(
                info["tmp"], target, total_all - target, spans,
                total_all - target, new_info,
                status="繋げた結果を再生中…")
        self._cut_draw_play_line()
        return False

    def _cut_draw_play_line(self):
        cv = getattr(self, "cut_wave", None)
        if cv is None:
            return
        try:
            if not cv.winfo_exists():
                return
            w = cv.winfo_width()
            h = cv.winfo_height()
        except Exception:
            return
        if w <= 1:
            w = 720
        if h <= 1:
            h = 140
        try:
            cv.delete("cut_play_line")
        except Exception:
            return
        drag = getattr(self, "_cut_seek_drag", None)
        if drag is not None:
            sec = drag["sec"]
        else:
            pos = self._cut_play_pos()
            if pos is not None:
                path, sec = pos
                if path != self._cut_cur_path():
                    self._cut_map_tick_draw()
                    return  # 別ファイルの区間を再生中は出さない
            elif self._cut_cur_path() is not None and \
                    self._cut_duration() > 0:
                sec = self.cut_cursor
            else:
                self._cut_map_tick_draw()
                return
        v0, v1 = self._cut_view_range()
        if not (v0 <= sec <= v1):
            self._cut_map_tick_draw()
            return  # 表示範囲の外は描かない (自動スクロールしない)
        x = (sec - v0) / max(0.01, v1 - v0) * w
        cv.create_line(x, 0, x, h, fill=CUT_PLAY_RED, width=2,
                       tags="cut_play_line")
        cv.create_polygon(x - 5, 0, x + 5, 0, x, 8,
                          fill=CUT_PLAY_RED, outline="",
                          tags="cut_play_line")
        if drag is not None:
            # ドラッグ中は飛び先の時刻を出す
            label = _cut_fmt_time(sec)
            lx = min(max(x + 8, 34), w - 34)
            cv.create_rectangle(lx - 32, 10, lx + 32, 28,
                                fill=PANEL, outline=CUT_PLAY_RED,
                                tags="cut_play_line")
            cv.create_text(lx, 19, text=label, fill=TEXT,
                           font=("Yu Gothic UI", 10, "bold"),
                           tags="cut_play_line")
        self._cut_map_tick_draw()

    def _cut_play_tick(self):
        self._cut_play_after = None
        play = getattr(self, "cut_play", None)
        if not play:
            return
        total = play["total"]
        if getattr(self, "_cut_seek_drag", None) is not None:
            # ドラッグ中は音が終わっても状態を残して
            # 離した位置から再生し直せるようにする
            self._cut_draw_play_line()
            try:
                self._cut_play_after = self.after(
                    40, self._cut_play_tick)
            except Exception:
                self._cut_play_after = None
            return
        if total is not None and \
                time.monotonic() - play["t0"] >= total:
            # 再生終了: 赤バーは終わった位置に残す
            spans = play.get("spans") or []
            if spans and spans[-1]["path"] == \
                    self._cut_cur_path():
                end = spans[-1]["end"]
                if end is None:
                    end = self._cut_duration()
                self.cut_cursor = end
                if self.cut_sel[1] <= self.cut_sel[0]:
                    self.cut_sel = [end, end]
            if getattr(self, "cut_seq", None):
                self._cut_seq_advance()
                return
            self._cut_play_clear()
            self._cut_list_highlight(None)
            self._cut_draw_play_line()
            self._now_playing = None
            self._set_play_btn(False)
            self._cut_vid_refresh()
            return
        _got = self._cut_play_span()
        if _got is not None and \
                _got[0].get("seg_index") is not None:
            self._cut_list_highlight(_got[0]["seg_index"])
        self._cut_draw_play_line()
        self._cut_vid_tick()
        try:
            self._cut_play_after = self.after(
                40, self._cut_play_tick)
        except Exception:
            self._cut_play_after = None

    def _cut_play_begin(self, spans, total, seek_info=None):
        """音が鳴り始めた瞬間に呼ぶ。赤ラインの追跡を開始。"""
        self._cut_play_clear()
        self.cut_play = {"spans": spans, "total": total,
                         "t0": time.monotonic(),
                         "seek": seek_info}
        if spans and spans[0].get("seg_index") is not None:
            self._cut_list_highlight(spans[0]["seg_index"])
        self._cut_draw_play_line()
        self._cut_vid_playback_start()
        try:
            self._cut_play_after = self.after(
                40, self._cut_play_tick)
        except Exception:
            self._cut_play_after = None

    def _cut_play_wav_tracked(self, tmp, spans, total, token,
                              seek_info=None):
        if token != getattr(self, "_cut_play_token", 0):
            return  # 途中で停止/別の再生に切り替わった
        if self._play_wav(tmp):
            self._cut_play_begin(spans, total, seek_info)

    def _cut_play_all(self):
        path = self._cut_cur_path()
        if not path:
            return
        src_path = self._cut_audio_path(path)
        if not src_path:
            self._cut_set_status("分離トラックが見つかりません")
            return
        dur = self._cut_duration(path)
        spans = [{"offset": 0.0, "path": path, "start": 0.0,
                  "end": dur if dur > 0 else None}]
        total = dur if dur > 0 else None
        seek_info = {"kind": "range", "path": path,
                     "src": src_path, "start": 0.0,
                     "end": dur} if dur > 0 else None
        self._cut_stop_playback()
        token = self._cut_play_token
        self._cut_set_status(
            f"再生中: {os.path.basename(path)}"
            + (f" [{_cut_track_label(self._cut_track_of(path))}]"
               if self._cut_track_of(path) != "orig" else ""))
        if src_path.lower().endswith(".wav"):
            if self._play_wav(src_path):
                self._cut_play_begin(spans, total, seek_info)
            return
        ff = self._ffmpeg_gui()
        if not ff:
            self._mod_msg_dialog("VOXFORGE",
                                 "ffmpegが見つかりません")
            return

        def work():
            try:
                workdir = os.path.join(BASE, "work", "_cut")
                os.makedirs(workdir, exist_ok=True)
                tmp = os.path.join(
                    workdir,
                    "cut_all_%d.wav" % int(time.time() * 1000))
                r = subprocess.run(
                    [ff, "-y", "-v", "error", "-i", src_path,
                     "-ac", "2", "-ar", "44100", tmp],
                    capture_output=True,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=300)
                if r.returncode == 0 and os.path.exists(tmp):
                    self.after(0, lambda: self._cut_play_wav_tracked(
                        tmp, spans, total, token, seek_info))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _cut_play_from_cursor(self):
        """範囲選択がないとき: 赤バーの位置から最後まで再生。"""
        path = self._cut_cur_path()
        src_path = self._cut_audio_path(path) if path else None
        dur = self._cut_duration(path) if path else 0.0
        if not path or not src_path or dur <= 0:
            self._cut_set_status("先にファイルを追加してね")
            return
        start = max(0.0, min(self.cut_cursor, dur))
        if dur - start < 0.05:
            start = 0.0  # 最後まで来ていたら頭から
        self.cut_cursor = start
        self.cut_sel = [start, start]
        spans = [{"offset": 0.0, "path": path,
                  "start": start, "end": dur}]
        seek_info = {"kind": "range", "path": path,
                     "src": src_path, "start": 0.0, "end": dur}
        self._cut_sel_sync()
        self._cut_play_extract(
            src_path, start, dur - start, spans, dur - start,
            seek_info,
            status=f"再生中: {_cut_fmt_time(start)} から")

    def _cut_play_selection(self, seg_index=None):
        path = self._cut_cur_path()
        s0, s1 = self.cut_sel
        src_path = self._cut_audio_path(path) if path else None
        if not path or not src_path:
            self._cut_set_status("先にファイルを追加してね")
            return
        if s1 - s0 < 0.05:
            # 範囲選択なし: 赤バーの位置から再生
            self._cut_play_from_cursor()
            return
        ff = self._ffmpeg_gui()
        if not ff:
            self._mod_msg_dialog("VOXFORGE",
                                 "ffmpegが見つかりません")
            return
        self._cut_stop_playback()
        token = self._cut_play_token
        spans = [{"offset": 0.0, "path": path,
                  "start": s0, "end": s1,
                  "seg_index": seg_index}]
        seek_info = {"kind": "range", "path": path,
                     "src": src_path, "start": s0, "end": s1}
        self._cut_set_status("選択範囲を再生中…")

        def work():
            try:
                workdir = os.path.join(BASE, "work", "_cut")
                os.makedirs(workdir, exist_ok=True)
                tmp = os.path.join(
                    workdir,
                    "cut_play_%d.wav" % int(time.time() * 1000))
                r = subprocess.run(
                    [ff, "-y", "-v", "error", "-ss", f"{s0:.3f}",
                     "-t", f"{s1 - s0:.3f}", "-i", src_path,
                     "-ac", "2", "-ar", "44100", tmp],
                    capture_output=True,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=300)
                if r.returncode == 0 and os.path.exists(tmp):
                    self.after(0, lambda: self._cut_play_wav_tracked(
                        tmp, spans, s1 - s0, token, seek_info))
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    # ----- カット編集: 動画プレビュー (2026-12-13 Suzu 依頼) -----
    # Tkinter に動画は埋め込めないので、ffmpeg でフレームを
    # 取り出して再生位置に同期表示する (12fps・位置確認用)。
    _CUT_VID_FPS = 12

    def _cut_video_cached(self, path):
        # (既知か, 情報 or None)
        ent = self.cut_video_info.get(path)
        if ent is None:
            return False, None
        try:
            if ent[0] != os.path.getmtime(path):
                return False, None
        except Exception:
            return False, None
        return True, ent[1]

    def _cut_probe_video(self, path):
        known, info = self._cut_video_cached(path)
        if known:
            return info
        info = None
        ff = self._ffmpeg_gui()
        if ff:
            try:
                r = subprocess.run(
                    [ff, "-hide_banner", "-i", path],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace",
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=60)
                info = _cut_parse_video_info(
                    (r.stderr or "") + (r.stdout or ""))
            except Exception:
                info = None
        try:
            self.cut_video_info[path] = (os.path.getmtime(path),
                                         info)
        except Exception:
            pass
        return info

    def _cut_video_probe_async(self, path):
        known, _info = self._cut_video_cached(path)
        if known or path in self._cut_vid_probing:
            return
        self._cut_vid_probing.add(path)

        def work():
            info = self._cut_probe_video(path)

            def done():
                self._cut_vid_probing.discard(path)
                self._cut_files_refresh()
                if getattr(self, "cut_play", None):
                    # 再生中に判明したらそのまま映像も出す
                    self._cut_vid_playback_start()
                elif self._cut_cur_path() == path:
                    self._cut_vid_refresh()
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _cut_vid_pane_show(self, show):
        frame = getattr(self, "cut_vid_frame", None)
        win = getattr(self, "cut_win", None)
        if frame is None or win is None:
            return
        try:
            if not frame.winfo_exists():
                return
            shown = bool(frame.winfo_ismapped())
            if show and not shown:
                frame.pack(side="right", fill="y", padx=(6, 0))
                win.update_idletasks()
                if not getattr(self, "_cut_maximized", False) \
                        and win.winfo_width() < 1340:
                    self._cut_vid_prev_w = win.winfo_width()
                    win.geometry(
                        f"1340x{win.winfo_height()}")
            elif not show and shown:
                frame.pack_forget()
                win.update_idletasks()
                prev = self._cut_vid_prev_w
                if prev and not getattr(
                        self, "_cut_maximized", False) \
                        and abs(win.winfo_width() - 1340) <= 24:
                    win.geometry(f"{prev}x{win.winfo_height()}")
                self._cut_vid_prev_w = None
        except Exception:
            pass

    def _cut_vid_placeholder(self, text):
        self._cut_vid_frame_sec = None
        try:
            self.cut_vid_img = None
            self.cut_vid_label.configure(image="", text=text)
        except Exception:
            pass

    def _cut_vid_set_image(self, rgb, w, h, path, sec):
        try:
            if len(rgb) < w * h * 3:
                return False
            ppm = b"P6\n%d %d\n255\n" % (w, h) + rgb[:w * h * 3]
            img = tk.PhotoImage(data=ppm)
            self.cut_vid_img = img
            self.cut_vid_label.configure(image=img, text="")
            self._cut_vid_frame_sec = sec
            self._cut_vid_frame_path = path
            info = self._cut_video_cached(path)[1]
            head = ""
            if info:
                head = (f"{info['width']}x{info['height']}"
                        + (f" / {info['fps']:.0f}fps"
                           if info.get("fps") else "")
                        + "　")
            self.cut_vid_info.configure(
                text=head + _cut_fmt_time(sec) + "　"
                + os.path.basename(path))
            return True
        except Exception:
            return False

    def _cut_vid_refresh(self):
        """表示中ファイルに合わせてプレビュー枠を出し入れする。"""
        if getattr(self, "cut_win", None) is None:
            return
        if getattr(self, "cut_play", None):
            return  # 再生中は _cut_vid_tick が管理する
        path = self._cut_cur_path()
        if path is None:
            self._cut_vid_pane_show(False)
            return
        known, info = self._cut_video_cached(path)
        if not known:
            self._cut_video_probe_async(path)
            ext = os.path.splitext(path)[1].lower()
            if ext in (".mp4", ".mov", ".mkv", ".webm"):
                self._cut_vid_pane_show(True)
                self._cut_vid_placeholder("映像を読み込み中…")
            else:
                self._cut_vid_pane_show(False)
            return
        if not info:
            self._cut_vid_pane_show(False)
            return
        self._cut_vid_pane_show(True)
        s0, s1 = self.cut_sel
        self._cut_vid_static(s0 if s1 > s0 else self.cut_cursor,
                             path)

    def _cut_vid_static(self, sec, path=None, force=False):
        """停止中に sec のフレームを1枚出す (デバウンス付き)。"""
        path = path or self._cut_cur_path()
        if not path:
            return
        known, info = self._cut_video_cached(path)
        if not known:
            self._cut_video_probe_async(path)
            return
        if not info:
            return
        if getattr(self, "cut_play", None) and not force:
            return
        sec = max(0.0, float(sec))
        key = (path, round(sec * 10))
        if key == self._cut_vid_static_key and \
                self._cut_vid_frame_sec is not None:
            return
        after_id = self._cut_vid_static_after
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass

        def fire():
            self._cut_vid_static_after = None
            self._cut_vid_static_key = key
            w, h = _cut_frame_size(info["width"], info["height"])
            ff = self._ffmpeg_gui()
            if not ff:
                return

            def work():
                rgb = None
                try:
                    r = subprocess.run(
                        _cut_frame_cmd(ff, path, sec, w, h),
                        capture_output=True,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0),
                        timeout=60)
                    if r.returncode == 0:
                        rgb = r.stdout
                except Exception:
                    rgb = None
                if rgb:
                    try:
                        self.after(0, lambda: (
                            self._cut_vid_static_key == key
                            and self._cut_vid_set_image(
                                rgb, w, h, path, sec)))
                    except Exception:
                        pass
            threading.Thread(target=work, daemon=True).start()
        try:
            self._cut_vid_static_after = self.after(120, fire)
        except Exception:
            self._cut_vid_static_after = None

    def _cut_vid_stop_pipe(self):
        self._cut_vid_token = getattr(self, "_cut_vid_token", 0) + 1
        proc = getattr(self, "_cut_vid_proc", None)
        self._cut_vid_proc = None
        self._cut_vid_state = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass

    def _cut_vid_start_pipe(self, path, start_sec, span_key):
        info = self._cut_video_cached(path)[1]
        ff = self._ffmpeg_gui()
        if not info or not ff:
            return False
        self._cut_vid_stop_pipe()
        token = self._cut_vid_token
        w, h = _cut_frame_size(info["width"], info["height"])
        fps = self._CUT_VID_FPS
        try:
            proc = subprocess.Popen(
                _cut_frame_cmd(ff, path, start_sec, w, h, fps=fps),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            return False
        self._cut_vid_proc = proc
        self._cut_vid_state = {
            "path": path, "start": start_sec, "fps": fps,
            "span_key": span_key, "w": w, "h": h,
            "t0": time.monotonic(), "last_restart": time.monotonic()}
        self._cut_vid_static_key = None
        q = self._cut_vid_queue
        while not q.empty():
            try:
                q.get_nowait()
            except Exception:
                break
        frame_bytes = w * h * 3

        def reader():
            idx = 0
            t_start = time.monotonic()
            try:
                while token == self._cut_vid_token:
                    buf = b""
                    while len(buf) < frame_bytes:
                        chunk = proc.stdout.read(
                            frame_bytes - len(buf))
                        if not chunk:
                            return
                        buf += chunk
                    # 実時間に合わせて流す (ffmpeg は速く出すため)
                    deadline = t_start + idx / fps
                    wait = deadline - time.monotonic()
                    if wait > 0:
                        time.sleep(min(wait, 0.5))
                    elif wait < -0.75:
                        idx += 1
                        continue  # 遅れた分は捨てて追いつく
                    try:
                        q.put_nowait((token, idx, buf))
                    except Exception:
                        try:
                            q.get_nowait()
                            q.put_nowait((token, idx, buf))
                        except Exception:
                            pass
                    idx += 1
            except Exception:
                pass
            finally:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
        threading.Thread(target=reader, daemon=True).start()
        return True

    def _cut_vid_playback_start(self):
        """再生開始/区間切替時に映像側を合わせる。"""
        got = self._cut_play_span()
        if got is None:
            return
        span, sec = got
        path = span["path"]
        known, info = self._cut_video_cached(path)
        if not known:
            self._cut_video_probe_async(path)
            return
        span_key = (path, span["offset"], span["start"])
        state = self._cut_vid_state
        if info:
            self._cut_vid_pane_show(True)
            if state and state["span_key"] == span_key and \
                    self._cut_vid_proc is not None:
                return
            self._cut_vid_start_pipe(path, sec, span_key)
        else:
            # 音声だけの区間: 枠が出ているときは黒+名前
            self._cut_vid_stop_pipe()
            frame = getattr(self, "cut_vid_frame", None)
            try:
                if frame is not None and frame.winfo_ismapped():
                    self._cut_vid_placeholder(
                        "（音声だけの区間）\n"
                        + os.path.basename(path))
                    self.cut_vid_info.configure(text="")
            except Exception:
                pass

    def _cut_vid_tick(self):
        """赤ラインのタイマーから映像を進める。"""
        if not getattr(self, "cut_play", None):
            return
        got = self._cut_play_span()
        if got is not None:
            span, sec = got
            span_key = (span["path"], span["offset"],
                        span["start"])
            state = self._cut_vid_state
            if state is None or state["span_key"] != span_key:
                self._cut_vid_playback_start()
                state = self._cut_vid_state
        else:
            sec = None
            state = self._cut_vid_state
        # キューから最新フレームだけ表示
        latest = None
        q = self._cut_vid_queue
        while True:
            try:
                item = q.get_nowait()
            except Exception:
                break
            if item[0] == self._cut_vid_token:
                latest = item
        if latest is not None and state is not None:
            _tok, idx, buf = latest
            fsec = state["start"] + idx / state["fps"]
            self._cut_vid_set_image(buf, state["w"], state["h"],
                                    state["path"], fsec)
        # ずれが大きくなったら現在位置から出し直す
        if sec is not None and state is not None and \
                self._cut_vid_frame_sec is not None and \
                abs(sec - self._cut_vid_frame_sec) > 0.6 and \
                time.monotonic() - state["last_restart"] > 2.0:
            self._cut_vid_start_pipe(state["path"], sec,
                                     state["span_key"])

    # ----- カット編集: 区間リスト -----
    def _cut_push_undo(self):
        self.cut_undo.append([dict(s) for s in self.cut_segments])
        if len(self.cut_undo) > 30:
            self.cut_undo.pop(0)

    def _cut_undo(self):
        if not self.cut_undo:
            self._cut_set_status("戻せる操作がありません")
            return
        self.cut_segments = self.cut_undo.pop()
        self._cut_segments_refresh()
        self._cut_set_status("1つ前の状態に戻しました")

    def _cut_total_sec(self):
        return sum(max(0.0, s["end"] - s["start"])
                   for s in self.cut_segments)

    def _cut_segments_refresh(self, select_idx=None):
        try:
            lb = self.cut_list
            if not lb.winfo_exists():
                return
        except Exception:
            return
        lb.delete(0, "end")
        for i, s in enumerate(self.cut_segments, 1):
            lb.insert("end", _cut_segment_label(i, s))
        if select_idx is not None and self.cut_segments:
            idx = max(0, min(select_idx, len(self.cut_segments) - 1))
            lb.selection_clear(0, "end")
            lb.selection_set(idx)
            lb.see(idx)
        total = self._cut_total_sec()
        gaps = self.cut_gap * max(0, len(self.cut_segments) - 1)
        text = (f"合計 {_cut_fmt_total(total)}"
                f"（{len(self.cut_segments)}区間）")
        if gaps > 0:
            text += f"　書き出しは約{_cut_fmt_total(total + gaps)}"
        try:
            self.cut_total_label.configure(text=text)
        except Exception:
            pass
        # 追加/削除/並べ替え/元に戻すを紫枠へ即反映する
        self._cut_wave_draw()
        _pi = getattr(self, "_cut_playing_idx", None)
        if _pi is not None:
            self._cut_playing_idx = None
            self._cut_list_highlight(_pi)

    def _cut_add_selection(self):
        path = self._cut_cur_path()
        s0, s1 = self.cut_sel
        if not path or s1 - s0 < 0.05:
            self._cut_set_status(
                "追加する範囲を波形で選んでね")
            return
        self._cut_push_undo()
        track = self._cut_track_of(path)
        self.cut_segments.append(
            {"path": path, "start": round(s0, 3),
             "end": round(s1, 3), "track": track})
        self._cut_segments_refresh(len(self.cut_segments) - 1)
        self._cut_set_status(
            f"区間を追加しました"
            + (f" [{_cut_track_label(track)}]"
               if track != "orig" else "")
            + f"（合計 {_cut_fmt_total(self._cut_total_sec())}）")

    def _cut_list_index(self):
        try:
            sel = self.cut_list.curselection()
        except Exception:
            return None
        return sel[0] if sel else None

    def _cut_list_move(self, delta):
        idx = self._cut_list_index()
        if idx is None:
            return
        j = idx + delta
        if j < 0 or j >= len(self.cut_segments):
            return
        self._cut_push_undo()
        seg = self.cut_segments.pop(idx)
        self.cut_segments.insert(j, seg)
        self._cut_segments_refresh(j)

    def _cut_list_delete(self):
        idx = self._cut_list_index()
        if idx is None:
            self._cut_set_status("消す区間を選んでね")
            return
        self._cut_push_undo()
        self.cut_segments.pop(idx)
        self._cut_segments_refresh(idx)

    def _cut_list_clear(self):
        if not self.cut_segments:
            return
        if not self._mod_confirm_dialog(
                "カット編集",
                f"区間リスト（{len(self.cut_segments)}区間）を"
                "全部消しますか？",
                yes_text="全部消す"):
            return
        self._cut_push_undo()
        self.cut_segments = []
        self._cut_segments_refresh()
        self._cut_set_status("区間リストを空にしました")

    def _cut_list_jump(self, _event=None):
        idx = self._cut_list_index()
        if idx is None or idx >= len(self.cut_segments):
            return
        seg = self.cut_segments[idx]
        if seg["path"] not in self.cut_files:
            if os.path.isfile(seg["path"]):
                self.cut_files.append(seg["path"])
                self._cut_files_refresh()
            else:
                self._cut_set_status(
                    "この区間のファイルが見つかりません")
                return
        self._cut_stop_playback()
        self.cut_cur = self.cut_files.index(seg["path"])
        # 区間のトラックに合わせて表示する
        self.cut_track[seg["path"]] = _cut_seg_track(seg)
        self._cut_files_refresh()
        self.cut_sel = [seg["start"], seg["end"]]
        self.cut_cursor = seg["start"]
        self._cut_show_current()
        # _cut_show_current は範囲外選択を全体に戻すので再設定
        self.cut_sel = [seg["start"], seg["end"]]
        self.cut_cursor = seg["start"]
        self._cut_sel_sync()
        self._cut_wave_draw()
        # クリックした区間から再生する (方式による)
        if self.cut_play_mode in ("seq", "repeat"):
            self._cut_seq_start(idx)
        else:
            self._cut_play_selection(seg_index=idx)

    # ----- カット編集: 無音の自動カット -----
    def _cut_auto_silence(self, all_files):
        if all_files:
            targets = list(self.cut_files)
        else:
            path = self._cut_cur_path()
            targets = [path] if path else []
        if not targets:
            self._cut_set_status("先にファイルを追加してね")
            return
        replace = False
        if self.cut_segments:
            # 「置き換える」を押したときだけ置き換え。
            # ダイアログを閉じた場合は安全側の「足す」になる。
            replace = self._mod_confirm_dialog(
                "カット編集",
                f"いまのリスト（{len(self.cut_segments)}区間）に"
                "足しますか？\nそれとも置き換えますか？",
                yes_text="置き換える", no_text="足す")
        sens = self.cut_silence_sens
        self._cut_set_status("無音を調べています…")

        track_of = {p: self._cut_track_of(p) for p in targets}

        def work():
            found = []
            errors = []
            for path in targets:
                try:
                    track = track_of[path]
                    ap = self._cut_audio_path(path, track)
                    if not ap:
                        raise RuntimeError("track missing")
                    ent = self._cut_entry(path, track)
                    if ent is None:
                        ent = self._cut_decode(ap)
                        self.cut_cache[ap] = ent
                    for s0, s1 in _cut_detect_voiced_db(
                            ent["frame_db"], ent["peak_db"], sens):
                        found.append({"path": path,
                                      "start": s0, "end": s1,
                                      "track": track})
                except Exception as e:
                    errors.append(os.path.basename(path))

            def done():
                if not found:
                    self._cut_set_status(
                        "声のある部分が見つかりませんでした"
                        "（感度を「弱め」にすると残りやすくなります）")
                    return
                self._cut_push_undo()
                if replace:
                    self.cut_segments = found
                else:
                    self.cut_segments.extend(found)
                self._cut_segments_refresh(
                    len(self.cut_segments) - 1)
                voiced = sum(s["end"] - s["start"] for s in found)
                msg = (f"無音カット: {len(found)}区間"
                       f"（声の部分 合計{_cut_fmt_total(voiced)}）を"
                       + ("置き換えました" if replace
                          else "追加しました"))
                if errors:
                    msg += f"　読めなかったファイル: {len(errors)}件"
                self._cut_set_status(msg)
                if self._cut_cur_path() in targets:
                    self._cut_show_current()
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    # ----- カット編集: 設定チップ -----
    def _cut_chips_refresh(self):
        for store, cur in (
                (getattr(self, "cut_fmt_buttons", {}),
                 self.cut_format),
                (getattr(self, "cut_gap_buttons", {}),
                 self.cut_gap),
                (getattr(self, "cut_sens_buttons", {}),
                 self.cut_silence_sens)):
            for v, b in store.items():
                try:
                    self._chip(b, v == cur)
                except Exception:
                    pass
        for btn, on in ((getattr(self, "cut_norm_btn", None),
                         self.cut_normalize),
                        (getattr(self, "cut_mono_btn", None),
                         self.cut_mono)):
            if btn is not None:
                try:
                    self._chip(btn, bool(on))
                except Exception:
                    pass
        self._cut_sep_refresh_ui()

    def _cut_set_format(self, fmt):
        self.cut_format = fmt
        self.settings["cut_format"] = fmt
        save_settings(self.settings)
        self._cut_chips_refresh()

    def _cut_set_gap(self, gap):
        self.cut_gap = float(gap)
        self.settings["cut_gap"] = self.cut_gap
        save_settings(self.settings)
        self._cut_chips_refresh()
        self._cut_segments_refresh(self._cut_list_index())

    def _cut_set_sens(self, sens):
        self.cut_silence_sens = sens
        self.settings["cut_silence_sens"] = sens
        save_settings(self.settings)
        self._cut_chips_refresh()

    def _cut_set_toggle(self, which):
        if which == "normalize":
            self.cut_normalize = not self.cut_normalize
            self.settings["cut_normalize"] = self.cut_normalize
            self._cut_set_status(
                "区間ごとに音量をそろえます（ピークを-1dBに）"
                if self.cut_normalize else "音量はそのまま書き出します")
        else:
            self.cut_mono = not self.cut_mono
            self.settings["cut_mono"] = self.cut_mono
            self._cut_set_status(
                "モノラルで書き出します（学習用）"
                if self.cut_mono else "ステレオで書き出します")
        save_settings(self.settings)
        self._cut_chips_refresh()

    # ----- カット編集: 書き出し -----
    def _cut_prepare_segments(self):
        # 音量そろえ用に区間ごとのピークからゲインを付ける。
        # ピークは解析済み 8kHz モノラルのフレームピークから近似。
        # 分離トラックの区間は audio_path にステムwavを入れる
        # (映像は元ファイルから取るので path はそのまま)。
        segs = [dict(s) for s in self.cut_segments]
        for seg in segs:
            track = _cut_seg_track(seg)
            seg["track"] = track
            ap = self._cut_audio_path(seg["path"], track)
            if not ap or not os.path.isfile(ap):
                raise RuntimeError(
                    f"分離トラックが見つかりません: "
                    f"{os.path.basename(seg['path'])}"
                    f" [{_cut_track_label(track)}]"
                    "（もう一度分離してね）")
            seg["audio_path"] = ap
        if not self.cut_normalize:
            return segs
        for seg in segs:
            try:
                ent = self._cut_entry(seg["path"], seg["track"])
                if ent is None:
                    ent = self._cut_decode(seg["audio_path"])
                    self.cut_cache[seg["audio_path"]] = ent
                f0 = max(0, int(seg["start"] / 0.02))
                f1 = min(len(ent["frame_peak_db"]),
                         int(seg["end"] / 0.02) + 1)
                if f1 > f0:
                    peak_db = max(ent["frame_peak_db"][f0:f1])
                    gain = -1.0 - peak_db
                    seg["gain_db"] = round(
                        max(-24.0, min(24.0, gain)), 2)
            except Exception:
                pass
        return segs

    def _cut_out_path(self):
        stem = ""
        try:
            stem = self.cut_name_entry.get().strip()
        except Exception:
            pass
        stem = re.sub(r'[/:*?"<>|]', "_", stem).strip(" .")
        if not stem:
            return _cut_unique_out_path(OUTDIR, self.cut_format)
        base = os.path.join(OUTDIR, f"{stem}.{self.cut_format}")
        if not os.path.exists(base):
            return base
        for i in range(2, 1000):
            cand = os.path.join(
                OUTDIR, f"{stem}_{i}.{self.cut_format}")
            if not os.path.exists(cand):
                return cand
        return base

    def _cut_video_codec(self, ff):
        if self._cut_vid_codec is None:
            self._cut_vid_codec = "mpeg4"
            try:
                r = subprocess.run(
                    [ff, "-hide_banner", "-encoders"],
                    capture_output=True, text=True,
                    encoding="utf-8", errors="replace",
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=30)
                if "libx264" in (r.stdout or ""):
                    self._cut_vid_codec = "libx264"
            except Exception:
                pass
        return self._cut_vid_codec

    def _cut_render(self, out_path, fmt):
        # 書き出し/試聴共通。成功したら out_path、失敗は例外。
        ff = self._ffmpeg_gui()
        if not ff:
            raise RuntimeError("ffmpegが見つかりません")
        segs = self._cut_prepare_segments()
        self._cut_render_note = ""
        if fmt == "mp4":
            n_vid = 0
            for seg in segs:
                seg["video"] = self._cut_probe_video(seg["path"])
                if seg["video"]:
                    n_vid += 1
            if n_vid == 0:
                self._cut_render_note = \
                    "（映像がないので黒画面+音声です）"
            elif n_vid < len(segs):
                self._cut_render_note = \
                    "（音声だけの区間は黒画面です）"
        # 区間が多いと filter_complex がコマンドライン上限
        # (Windows 約8191文字) を超えて WinError 206 になるため、
        # グラフは常に一時ファイル経由で渡す (2026-12-13 128区間)
        script_dir = os.path.join(BASE, "work", "_cut")
        os.makedirs(script_dir, exist_ok=True)
        script = os.path.join(
            script_dir,
            "cut_filter_%d.txt" % int(time.time() * 1000))
        try:
            if fmt == "mp4":
                cmd = _cut_video_export_cmd(
                    ff, segs, self.cut_gap, out_path,
                    mono=self.cut_mono,
                    vcodec=self._cut_video_codec(ff),
                    filter_script=script)
            else:
                cmd = _cut_export_cmd(
                    ff, segs, self.cut_gap, fmt, out_path,
                    mono=self.cut_mono, filter_script=script)
            r = subprocess.run(
                cmd, capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0),
                timeout=1800)
        finally:
            try:
                os.remove(script)
            except Exception:
                pass
        if r.returncode != 0 or not os.path.exists(out_path):
            tail = (r.stderr or "").strip()[-300:]
            raise RuntimeError(tail or "ffmpegが失敗しました")
        return out_path

    def _cut_export(self):
        if self.cut_exporting:
            return
        if not self.cut_segments:
            self._mod_msg_dialog(
                "カット編集",
                "繋げる区間がありません。\n"
                "波形で範囲を選んで追加するか、"
                "無音カットを使ってね")
            return
        missing = [s["path"] for s in self.cut_segments
                   if not os.path.isfile(s["path"])]
        if missing:
            self._mod_msg_dialog(
                "カット編集",
                "見つからないファイルがあります:\n"
                + os.path.basename(missing[0]))
            return
        os.makedirs(OUTDIR, exist_ok=True)
        out_path = self._cut_out_path()
        fmt = self.cut_format
        self.cut_exporting = True
        try:
            self.cut_export_btn.configure(state="disabled",
                                          text="書き出し中…")
        except Exception:
            pass
        self._cut_set_status("書き出しています…")

        def work():
            try:
                self._cut_render(out_path, fmt)
                err = None
            except Exception as e:
                err = str(e)

            def done():
                self.cut_exporting = False
                try:
                    self.cut_export_btn.configure(
                        state="normal", text="書き出す")
                except Exception:
                    pass
                if err:
                    self._cut_set_status("書き出せませんでした")
                    self._mod_msg_dialog(
                        "カット編集",
                        "書き出せませんでした。\n" + err)
                    return
                self.cut_last_export = out_path
                try:
                    self.cut_send_btn.configure(state="normal")
                    # 次回用にファイル名の日時を新しくする
                    self.cut_name_entry.delete(0, "end")
                    self.cut_name_entry.insert(
                        0, "カット編集_"
                        + time.strftime("%Y%m%d_%H%M%S"))
                except Exception:
                    pass
                total = self._cut_total_sec() + self.cut_gap * \
                    max(0, len(self.cut_segments) - 1)
                self._cut_set_status(
                    f"書き出しました: {os.path.basename(out_path)}"
                    f"（約{_cut_fmt_total(total)}）"
                    + self._cut_render_note)
                try:
                    self._show_recent_outputs()
                except Exception:
                    pass
                self._mod_msg_dialog(
                    "カット編集",
                    "書き出しました。\n"
                    + os.path.basename(out_path)
                    + f"\n（約{_cut_fmt_total(total)}、"
                    "出力フォルダに入っています）"
                    + ("\n" + self._cut_render_note
                       if self._cut_render_note else ""))
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    # ----- カット編集: 区間リストの順番再生 (2026-12-14) -----
    # 繋げた結果の試聴は合成 (レンダリング) していたが、区間を
    # 1→2→3…と順番に鳴らす方式も選べるようにする。再生中の
    # 区間はリストでハイライトする。
    def _cut_set_play_mode(self, mode):
        self.cut_play_mode = mode if mode in (
            "seq", "joined", "repeat") else "seq"
        self.settings["cut_play_mode"] = self.cut_play_mode
        save_settings(self.settings)
        for v, b in getattr(self, "cut_play_mode_buttons",
                            {}).items():
            try:
                self._chip(b, v == self.cut_play_mode)
            except Exception:
                pass

    def _cut_list_highlight(self, idx):
        """再生中の区間をリストで目立たせる (None で解除)。"""
        prev = getattr(self, "_cut_playing_idx", None)
        if prev == idx:
            return
        self._cut_playing_idx = idx
        lb = getattr(self, "cut_list", None)
        if lb is None:
            return
        try:
            if not lb.winfo_exists():
                return
            if prev is not None and prev < lb.size():
                lb.itemconfig(prev, background=ENTRY_BG,
                              foreground=TEXT)
            if idx is not None and idx < lb.size():
                lb.itemconfig(idx, background=ACCENT,
                              foreground="#04222B")
                lb.selection_clear(0, "end")
                lb.selection_set(idx)
                lb.see(idx)
        except Exception:
            pass

    def _cut_preview_list(self):
        """区間リスト試聴ボタン: 選択中の方式で再生する。"""
        if not self.cut_segments:
            self._cut_set_status("試聴する区間がありません")
            return
        if self.cut_play_mode == "joined":
            self._cut_preview_joined()
        else:
            self._cut_seq_start(0)

    def _cut_seq_start(self, start_idx):
        """区間を順番に再生する (repeat 方式では最後まで行ったら
        頭に戻って繰り返す)。合成はせず区間ごとに切り出して鳴らす。"""
        if not self.cut_segments:
            return
        ff = self._ffmpeg_gui()
        if not ff:
            self._mod_msg_dialog("VOXFORGE",
                                 "ffmpegが見つかりません")
            return
        self._cut_stop_playback()
        token = getattr(self, "_cut_play_token", 0)
        n = len(self.cut_segments)
        start_idx = max(0, min(start_idx, n - 1))
        order = list(range(start_idx, n))
        if self.cut_play_mode == "repeat":
            order += list(range(0, start_idx))
        segs = [dict(self.cut_segments[i]) for i in order]
        self._cut_set_status("区間を順番に再生します…")

        def work():
            tmps = {}
            workdir = os.path.join(BASE, "work", "_cut")
            os.makedirs(workdir, exist_ok=True)
            stamp = int(time.time() * 1000)
            for pos, seg in enumerate(segs):
                src = self._cut_audio_path(
                    seg["path"], _cut_seg_track(seg)) \
                    or seg["path"]
                tmp = os.path.join(
                    workdir, f"cut_seq_{stamp}_{pos}.wav")
                try:
                    r = subprocess.run(
                        [ff, "-y", "-v", "error",
                         "-ss", f"{seg['start']:.3f}",
                         "-t", f"{seg['end'] - seg['start']:.3f}",
                         "-i", src, "-ac", "2", "-ar", "44100",
                         tmp],
                        capture_output=True,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0),
                        timeout=300)
                    if r.returncode == 0 and os.path.exists(tmp):
                        tmps[pos] = tmp
                except Exception:
                    pass
                if pos == 0:
                    # 1区間目が用意できたらすぐ鳴らし始める
                    self.after(0, lambda: self._cut_seq_begin(
                        order, segs, tmps, token))
            # 残りは再生中に用意が進む (tmps は共有 dict)

        threading.Thread(target=work, daemon=True).start()

    def _cut_seq_begin(self, order, segs, tmps, token):
        if token != getattr(self, "_cut_play_token", 0):
            return
        self.cut_seq = {"order": order, "segs": segs,
                        "tmps": tmps, "pos": 0, "token": token}
        self._cut_seq_play_pos(0)

    def _cut_seq_play_pos(self, pos):
        seq = getattr(self, "cut_seq", None)
        if not seq:
            return
        if pos >= len(seq["order"]):
            if self.cut_play_mode == "repeat" and seq["order"]:
                pos = 0
            else:
                self.cut_seq = None
                self._cut_list_highlight(None)
                self._cut_set_status("区間リストの再生が終わりました")
                return
        seq["pos"] = pos
        idx = seq["order"][pos]
        seg = seq["segs"][pos]
        tmp = seq["tmps"].get(pos)
        if not tmp or not os.path.exists(tmp):
            # 用意が間に合っていない/失敗:少し待って再試行
            seq["wait"] = seq.get("wait", 0) + 1
            if seq["wait"] > 40:
                seq["wait"] = 0
                self._cut_seq_play_pos(pos + 1)
                return
            self.after(100, lambda: self._cut_seq_play_pos(pos))
            return
        seq["wait"] = 0
        # 表示中のファイル/範囲を再生中の区間に合わせる
        if seg["path"] in self.cut_files:
            self.cut_cur = self.cut_files.index(seg["path"])
            self.cut_track[seg["path"]] = _cut_seg_track(seg)
            self._cut_files_refresh()
            self.cut_sel = [seg["start"], seg["end"]]
            self.cut_cursor = seg["start"]
            self._cut_show_current()
            self.cut_sel = [seg["start"], seg["end"]]
            self.cut_cursor = seg["start"]
            self._cut_sel_sync()
            self._cut_wave_draw()
        spans = [{"offset": 0.0, "path": seg["path"],
                  "start": seg["start"], "end": seg["end"],
                  "seg_index": idx}]
        length = max(0.05, seg["end"] - seg["start"])
        self._cut_list_highlight(idx)
        self._cut_set_status(
            f"区間 {idx + 1}/{len(self.cut_segments)} を再生中…")
        if self._play_wav(tmp):
            self._cut_play_begin(spans, length,
                                 {"kind": "seq"})
        else:
            self._cut_seq_play_pos(pos + 1)

    def _cut_seq_advance(self):
        """順番再生で今の区間が終わったときに次へ進む。"""
        seq = getattr(self, "cut_seq", None)
        if not seq:
            return False
        gap = max(0.0, float(getattr(self, "cut_gap", 0.0)))
        nxt = seq["pos"] + 1
        if gap > 0.01 and nxt < len(seq["order"]):
            self._cut_play_clear()
            self.after(int(gap * 1000),
                       lambda: self._cut_seq_play_pos(nxt))
        else:
            self._cut_seq_play_pos(nxt)
        return True

    def _cut_preview_joined(self):
        if not self.cut_segments:
            self._cut_set_status("試聴する区間がありません")
            return
        if self.cut_exporting:
            return
        self._cut_stop_playback()
        token = self._cut_play_token
        spans = []
        offset = 0.0
        for i, s in enumerate(self.cut_segments):
            if i:
                offset += self.cut_gap
            spans.append({"offset": offset, "path": s["path"],
                          "start": s["start"], "end": s["end"],
                          "seg_index": i})
            offset += max(0.0, s["end"] - s["start"])
        total = offset
        self._cut_set_status("繋げた結果を作っています…")

        def work():
            try:
                workdir = os.path.join(BASE, "work", "_cut")
                os.makedirs(workdir, exist_ok=True)
                tmp = os.path.join(
                    workdir,
                    "cut_preview_%d.wav" % int(time.time() * 1000))
                self._cut_render(tmp, "wav")
                err = None
            except Exception as e:
                tmp, err = None, str(e)

            def done():
                if err:
                    self._cut_set_status(
                        "試聴を作れませんでした: " + err)
                    return
                seek_info = {"kind": "preview", "tmp": tmp,
                             "spans_all": spans,
                             "total_all": total, "base": 0.0}
                self._cut_play_wav_tracked(
                    tmp, spans, total, token, seek_info)
                self._cut_set_status("繋げた結果を再生中…")
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _cut_send_to_train(self):
        path = self.cut_last_export
        if not path or not os.path.isfile(path):
            self._mod_msg_dialog(
                "カット編集",
                "先に「書き出す」でファイルを作ってね")
            return
        # 学習モードへ移ってから素材をセットすると素材チェックが走る
        self._set_mode("train")
        self._set_input(path)
        self.status_label.configure(
            text=f"学習素材にセットしました: "
                 f"{os.path.basename(path)}")


    # ----- カット編集: 声/伴奏分離 (2026-12-13 Suzu 依頼) -----
    # 既存の分離パイプライン (engine.py --mode separate、
    # BS-Roformer ep_317 固定) をそのまま使い、結果を
    # work/cut_sep/<キー>/ にキャッシュして元ファイル/動画と
    # リンクしたトラックとして切り替える。
    def _cut_sep_dir(self, path):
        try:
            st = os.stat(path)
        except Exception:
            return None
        key = _cut_sep_cache_key(path, st.st_size, st.st_mtime)
        return os.path.join(BASE, "work", "cut_sep", key)

    def _cut_sep_cached(self, path):
        """分離済みなら {vocal, accomp, dir}、無ければ None。"""
        if not path:
            return None
        got = self.cut_sep.get(path)
        if got and os.path.isfile(got["vocal"]) and \
                os.path.isfile(got["accomp"]):
            return got
        cache_dir = self._cut_sep_dir(path)
        if not cache_dir:
            return None
        vocal = os.path.join(cache_dir, "vocal.wav")
        accomp = os.path.join(cache_dir, "accomp.wav")
        meta_path = os.path.join(cache_dir, "meta.json")
        if not (os.path.isfile(vocal) and os.path.isfile(accomp)
                and os.path.isfile(meta_path)):
            return None
        try:
            with open(meta_path, encoding="utf-8") as f:
                meta = json.load(f)
            st = os.stat(path)
            if meta.get("source") != os.path.abspath(path) or \
                    int(meta.get("size", -1)) != st.st_size or \
                    int(meta.get("mtime", -1)) != int(st.st_mtime):
                return None
        except Exception:
            return None
        got = {"vocal": vocal, "accomp": accomp, "dir": cache_dir}
        self.cut_sep[path] = got
        return got

    def _cut_sep_refresh_ui(self):
        btn = getattr(self, "cut_sep_btn", None)
        if btn is None:
            return
        try:
            if not btn.winfo_exists():
                return
        except Exception:
            return
        path = self._cut_cur_path()
        running = getattr(self, "cut_sep_proc", None) is not None
        cached = self._cut_sep_cached(path) if path else None
        try:
            if running and self.cut_sep_path == path:
                btn.configure(text="分離中…", state="disabled")
            elif running:
                btn.configure(text="別のファイルを分離中",
                              state="disabled")
            elif not path:
                btn.configure(text="声と伴奏に分ける",
                              state="disabled")
            elif cached:
                btn.configure(text="分離し直す", state="normal")
            else:
                btn.configure(text="声と伴奏に分ける",
                              state="normal")
        except Exception:
            pass
        track = self._cut_track_of(path) if path else "orig"
        for v, b in getattr(self, "cut_track_buttons", {}).items():
            try:
                b.configure(state="normal" if v == "orig"
                            or cached else "disabled")
                self._chip(b, v == track)
            except Exception:
                pass
        cancel = getattr(self, "cut_sep_cancel_btn", None)
        if cancel is not None:
            try:
                if running:
                    cancel.pack(side="left", padx=(4, 2),
                                before=self.cut_sep_hint)
                else:
                    cancel.pack_forget()
            except Exception:
                pass
        hint = getattr(self, "cut_sep_hint", None)
        if hint is not None:
            try:
                if running:
                    hint.configure(text="分離中です…")
                elif cached:
                    hint.configure(
                        text="分離済み：左のボタンで切り替えできます")
                elif path:
                    hint.configure(
                        text="分離するとボーカル/伴奏に"
                             "切り替えできます")
                else:
                    hint.configure(text="")
            except Exception:
                pass

    def _cut_set_track(self, track):
        path = self._cut_cur_path()
        if not path:
            return
        if track != "orig" and not self._cut_sep_cached(path):
            self._cut_set_status(
                "先に「声と伴奏に分ける」を押してね")
            self._cut_sep_refresh_ui()
            return
        if self._cut_track_of(path) == track:
            self._cut_sep_refresh_ui()
            return
        self._cut_stop_playback()
        self.cut_track[path] = track
        # 選択範囲・ズーム・紫枠はそのまま、波形だけ切り替える。
        # 映像プレビューも同じタイムラインなので触らない。
        if self._cut_entry(path, track) is None:
            self._cut_analyze_async(path, track)
        self._cut_wave_draw()
        self._cut_sel_sync()
        self._cut_sep_refresh_ui()
        self._cut_set_status(
            f"{_cut_track_label(track)}トラックを表示中"
            "（このまま範囲を選んで追加できます）")

    def _cut_probe_duration(self, path):
        ff = self._ffmpeg_gui()
        if not ff:
            return 0.0
        try:
            r = subprocess.run(
                [ff, "-hide_banner", "-i", path],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace",
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0), timeout=60)
            m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)",
                          r.stderr or "")
            if m:
                return (int(m.group(1)) * 3600
                        + int(m.group(2)) * 60
                        + float(m.group(3)))
        except Exception:
            pass
        return 0.0

    def _cut_has_audio(self, path):
        ff = self._ffmpeg_gui()
        if not ff:
            return True
        try:
            r = subprocess.run(
                [ff, "-hide_banner", "-i", path],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace",
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0), timeout=60)
            return "Audio:" in (r.stderr or "")
        except Exception:
            return True

    def _cut_separate(self):
        path = self._cut_cur_path()
        if not path:
            self._cut_set_status("先にファイルを追加してね")
            return
        if getattr(self, "cut_sep_proc", None):
            self._cut_set_status("いま別のファイルを分離中です")
            return
        if self.proc:
            self._mod_msg_dialog(
                "カット編集",
                "いまメイン画面で変換中です。\n"
                "終わってから分離してね")
            return
        if not os.path.exists(VENV_PY):
            self._mod_msg_dialog(
                "カット編集",
                "変換エンジンが見つかりません（venv）")
            return
        sep_py = os.path.join(BASE, "sep_venv", "Scripts",
                              "python.exe")
        sep_model = os.path.join(BASE, "sep_models",
                                 ROFORMER_MODEL_DEFAULT)
        if not (os.path.exists(sep_py)
                and os.path.exists(sep_model)):
            self._mod_msg_dialog(
                "カット編集",
                "高品質分離の部品が入っていません。\n"
                "設定の「追加セットアップ」で"
                "「高品質分離（Roformer）」を入れてください")
            return
        if not self._cut_has_audio(path):
            self._mod_msg_dialog(
                "カット編集",
                "このファイルには音声が入っていないので"
                "分離できません")
            return
        if self._cut_sep_cached(path):
            if not self._mod_confirm_dialog(
                    "カット編集",
                    "このファイルは分離済みです。\n"
                    "分離し直しますか？",
                    yes_text="分離し直す"):
                return
        orphans = self._cut_sep_orphans()
        if orphans:
            if not self._mod_confirm_dialog(
                    "カット編集",
                    "別の分離がまだ動いています。\n"
                    "（アプリを閉じても分離だけ残ることがあります）\n"
                    "そのまま始めると GPU を取り合って両方遅く"
                    "なります。\n古い分離を止めて始めますか？",
                    yes_text="止めて始める"):
                return
            for _pid in orphans:
                self._cut_sep_kill_tree(_pid)
            time.sleep(1.0)
        dur = self._cut_duration(path)
        note = ""
        if dur >= 600:
            note = "（長いファイルなので時間がかかります）"
        self.cut_sep_cancelled = False
        self.cut_sep_path = path
        self.cut_sep_started = time.time()
        self._cut_sep_info = {"pct": 0, "text": "分離の準備中…",
                              "dur": dur}
        self._cut_sep_refresh_ui()
        self._cut_set_status(
            f"声と伴奏に分けています…{note}"
            "（他のファイルの編集はそのままできます）")
        self._cut_sep_tick()
        threading.Thread(target=self._cut_sep_work, args=(path,),
                         daemon=True).start()

    def _cut_sep_tick(self):
        # 分離中の経過表示。エンジンの進捗は 20% の次が 85% まで
        # 飛ばない (分離本体の間ずっと 20%) ため、その間は
        # ファイル長から予想進捗・残り時間を補間して出す。
        # 実測 (2026-12-13): 10.7分のファイルで分離本体が約10.7分
        # = ほぼ実時間。予想は「長さ+30秒」を全体とする。
        if not getattr(self, "cut_sep_proc", None) and \
                not getattr(self, "cut_sep_path", None):
            return
        info = getattr(self, "_cut_sep_info", {}) or {}
        elapsed = int(time.time() - self.cut_sep_started)
        pct = info.get("pct", 0)
        text = info.get("text", "分離中…")
        if self.cut_sep_path:
            dur = float(info.get("dur") or 0)
            if pct <= 20 and dur > 0:
                expected = dur + 30.0
                frac = min(1.0, elapsed / expected)
                est = int(20 + 64 * frac)
                remain = int(expected - elapsed)
                if remain > 0:
                    rm = (f"残り約{remain // 60}分{remain % 60}秒"
                          if remain >= 60 else f"残り約{remain}秒")
                    self._cut_set_status(
                        f"分離中 約{est}%（予想・{rm}、"
                        f"{elapsed}秒経過）: {text}")
                else:
                    self._cut_set_status(
                        f"分離中 約{est}%（予想より長くかかって"
                        f"います、{elapsed}秒経過）: {text}")
            else:
                self._cut_set_status(
                    f"分離中 {pct}%（{elapsed}秒経過）: {text}")
        try:
            self._cut_sep_after = self.after(2000,
                                             self._cut_sep_tick)
        except Exception:
            self._cut_sep_after = None

    def _cut_sep_orphans(self):
        """別の (前のアプリ等の) 分離エンジンが残っていたら PID 一覧。
        アプリを閉じても分離子プロセスが残ると、次に始めた分離と
        GPU を取り合って両方遅くなる (2026-12-13 実例)。"""
        if os.name != "nt":
            return []
        try:
            ps = ("Get-CimInstance Win32_Process | Where-Object { "
                  "$_.Name -eq 'python.exe' -and "
                  "$_.CommandLine -like '*engine.py*--mode separate*' "
                  "} | ForEach-Object { $_.ProcessId }")
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0))
            own = getattr(self, "cut_sep_proc", None)
            own_pid = own.pid if own else -1
            return [int(x) for x in r.stdout.split()
                    if x.strip().isdigit()
                    and int(x) != own_pid]
        except Exception:
            return []

    def _cut_sep_kill_tree(self, pid):
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0),
                capture_output=True, timeout=15)
        except Exception:
            pass

    def _cut_sep_cancel(self):
        proc = getattr(self, "cut_sep_proc", None)
        if not proc:
            return
        self.cut_sep_cancelled = True
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0),
                capture_output=True, timeout=15)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        self._cut_set_status("分離をやめています…")

    def _cut_sep_work(self, path):
        cache_dir = self._cut_sep_dir(path)
        staging = None
        err = None
        try:
            if not cache_dir:
                raise RuntimeError("ファイルが見つかりません")
            parent = os.path.dirname(cache_dir)
            os.makedirs(parent, exist_ok=True)
            staging = os.path.join(
                parent, ".tmp_%d_%d" % (os.getpid(),
                                        int(time.time() * 1000)))
            eng_out = os.path.join(staging, "engine_out")
            os.makedirs(eng_out)
            cmd = [VENV_PY, ENGINE, "--input", path,
                   "--mode", "separate", "--format", "wav",
                   "--outdir", eng_out,
                   "--shifts", SEP_SHIFTS_FIXED,
                   "--sep-engine", SEP_ENGINE_FIXED,
                   "--sep-roformer-model", ROFORMER_MODEL_DEFAULT,
                   "--stems", "2"] + self._settings_args()
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace",
                env=self._sub_env(),
                creationflags=getattr(
                    subprocess, "CREATE_NO_WINDOW", 0))
            self.cut_sep_proc = proc
            done_paths = []
            last_err = ""
            for line in proc.stdout:
                line = line.rstrip("\n")
                if line.startswith("STATUS "):
                    self._cut_sep_info["text"] = line[7:]
                elif line.startswith("PROGRESS "):
                    try:
                        self._cut_sep_info["pct"] = int(
                            float(line[9:]))
                    except Exception:
                        pass
                elif line.startswith("DONE "):
                    done_paths.append(line[5:].strip())
                elif line.startswith("ERROR "):
                    last_err = line[6:]
            proc.wait()
            self.cut_sep_proc = None
            if self.cut_sep_cancelled:
                raise RuntimeError("__cancelled__")
            if proc.returncode != 0:
                raise RuntimeError(
                    last_err or "分離エンジンが失敗しました")
            vocal_src = next(
                (p for p in done_paths
                 if "_ボーカル" in os.path.basename(p)), None)
            accomp_src = next(
                (p for p in done_paths
                 if "_伴奏" in os.path.basename(p)), None)
            if not (vocal_src and accomp_src
                    and os.path.isfile(vocal_src)
                    and os.path.isfile(accomp_src)):
                raise RuntimeError("分離結果が見つかりませんでした")
            # 長さを元ファイルにそろえる (映像とずれないように)
            src_dur = self._cut_probe_duration(path)
            ff = self._ffmpeg_gui()
            finals = {}
            for track, src_p in (("vocal", vocal_src),
                                 ("accomp", accomp_src)):
                dst = os.path.join(staging, track + ".wav")
                stem_dur = self._cut_probe_duration(src_p)
                if ff and src_dur > 0 and \
                        abs(stem_dur - src_dur) > 0.05:
                    r = subprocess.run(
                        [ff, "-y", "-v", "error", "-i", src_p,
                         "-af",
                         f"apad,atrim=0:{src_dur:.3f},"
                         "asetpts=PTS-STARTPTS",
                         "-ac", "2", "-ar", "44100", dst],
                        capture_output=True,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0),
                        timeout=600)
                    if r.returncode != 0 or not os.path.exists(dst):
                        shutil.copyfile(src_p, dst)
                else:
                    shutil.copyfile(src_p, dst)
                finals[track] = dst
            st = os.stat(path)
            meta = {"source": os.path.abspath(path),
                    "size": st.st_size, "mtime": int(st.st_mtime),
                    "duration": src_dur,
                    "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "model": ROFORMER_MODEL_DEFAULT}
            with open(os.path.join(staging, "meta.json"), "w",
                      encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=1)
            shutil.rmtree(eng_out, ignore_errors=True)
            # 完成してから差し替える (失敗しても旧キャッシュは残る)
            old = None
            if os.path.isdir(cache_dir):
                old = cache_dir + ".old_%d" % int(time.time() * 1000)
                os.rename(cache_dir, old)
            try:
                os.rename(staging, cache_dir)
                staging = None
            except Exception:
                if old and os.path.isdir(old) and \
                        not os.path.isdir(cache_dir):
                    os.rename(old, cache_dir)
                raise
            if old:
                shutil.rmtree(old, ignore_errors=True)
            self.cut_sep[path] = {
                "vocal": os.path.join(cache_dir, "vocal.wav"),
                "accomp": os.path.join(cache_dir, "accomp.wav"),
                "dir": cache_dir}
            # トラック波形の解析キャッシュは作り直す
            for track in ("vocal", "accomp"):
                self.cut_cache.pop(self.cut_sep[path][track], None)
        except Exception as e:
            err = str(e)
        finally:
            self.cut_sep_proc = None
            if staging and os.path.isdir(staging):
                shutil.rmtree(staging, ignore_errors=True)
        elapsed = int(time.time() - self.cut_sep_started)
        try:
            self.after(0, lambda: self._cut_sep_done(path, err,
                                                      elapsed))
        except Exception:
            pass

    def _cut_sep_done(self, path, err, elapsed):
        after_id = getattr(self, "_cut_sep_after", None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass
            self._cut_sep_after = None
        self.cut_sep_path = None
        self.cut_sep_cancelled = False
        self._cut_sep_refresh_ui()
        self._cut_files_refresh()
        name = os.path.basename(path)
        if err == "__cancelled__":
            self._cut_set_status("分離をやめました")
            return
        if err:
            self._cut_set_status(f"分離できませんでした: {name}")
            if getattr(self, "cut_win", None) is not None:
                self._mod_msg_dialog(
                    "カット編集",
                    f"分離できませんでした。\n{name}\n{err}")
            return
        if self._cut_cur_path() == path:
            self._cut_sep_refresh_ui()
            self._cut_set_status(
                f"分離できました（{elapsed}秒）: {name}\n"
                "波形の上の「ボーカル / 伴奏」ボタンで"
                "トラックを切り替えてね")
        else:
            self._cut_set_status(
                f"分離できました（{elapsed}秒）: {name}")

    # ----- カット編集: キーボード -----
    def _cut_key_guard(self):
        # 入力欄やボタンにフォーカスがあるときは通常動作を優先
        try:
            w = self.cut_win.focus_get()
            cls = w.winfo_class() if w is not None else ""
        except Exception:
            cls = ""
        return cls in ("Entry", "TEntry", "Text", "TCombobox")

    def _cut_key_undo(self, _event=None):
        if self._cut_key_guard():
            return None
        self._cut_undo()
        return "break"

    def _cut_key_space(self, _event=None):
        if self._cut_key_guard():
            return None
        try:
            w = self.cut_win.focus_get()
            if w is not None and w.winfo_class() in (
                    "Button", "TButton"):
                return None
        except Exception:
            pass
        if self._now_playing or getattr(self, "cut_play", None):
            self._cut_stop_playback()
        else:
            self._cut_play_selection()
        return "break"

    def _cut_key_enter(self, _event=None):
        if self._cut_key_guard():
            return None
        try:
            w = self.cut_win.focus_get()
            if w is not None and w.winfo_class() in (
                    "Button", "TButton"):
                return None
        except Exception:
            pass
        self._cut_add_selection()
        return "break"

    def _cut_key_delete(self, _event=None):
        if self._cut_key_guard():
            return None
        self._cut_list_delete()
        return "break"

    def _rec_set_source(self, src):
        self.rec_source = src
        self.settings["rec_source"] = src
        save_settings(self.settings)
        for v, b in getattr(self, "rec_src_buttons", {}).items():
            try:
                b.configure(
                    fg_color=ACCENT if v == src else BTN_BG,
                    text_color="#04222B" if v == src else TEXT)
            except Exception:
                pass
        mic_row = getattr(self, "rec_mic_row", None)
        app_row = getattr(self, "rec_app_row", None)
        fmt_row = getattr(self, "rec_fmt_row", None)
        kw = {"fill": "x", "padx": 10, "pady": 2}
        if fmt_row is not None:
            kw["before"] = fmt_row
        try:
            if src == "app":
                if mic_row is not None:
                    mic_row.pack_forget()
                if app_row is not None:
                    app_row.pack(**kw)
                self._rec_refresh_apps()
            else:
                if app_row is not None:
                    app_row.pack_forget()
                if mic_row is not None:
                    mic_row.pack(**kw)
        except Exception:
            pass

    def _rec_refresh_apps(self):
        apps = self._rt_list_apps()
        self.rec_app_map = {a["label"]: a for a in apps}
        labels = [a["label"] for a in apps]
        try:
            self.rec_app_menu.configure(
                values=labels or ["（アプリがありません）"])
            sel = next((a["label"] for a in apps
                        if a["exe"].lower()
                        == self.rec_app_exe.lower()), None)
            if sel:
                self.rec_app_menu.set(sel)
            elif labels:
                self.rec_app_menu.set(labels[0])
                self.rec_app_exe = apps[0]["exe"]
        except Exception:
            pass

    def _rec_set_app(self, label):
        a = self.rec_app_map.get(label)
        if a:
            self.rec_app_exe = a["exe"]
            self.settings["rec_app_exe"] = a["exe"]
            save_settings(self.settings)

    def _rec_resolve_app_pid(self):
        if not self.rec_app_exe:
            return None
        for a in self._rt_list_apps():
            if a["exe"].lower() == self.rec_app_exe.lower():
                return a["pid"]
        return None

    def _rec_set_dev(self, display):
        self.rec_in_dev = display
        self.settings["rec_in_dev"] = display
        save_settings(self.settings)

    def _rec_set_format(self, fmt):
        self.rec_format = fmt
        self.settings["rec_format"] = fmt
        save_settings(self.settings)
        for v, b in getattr(self, "rec_fmt_buttons", {}).items():
            try:
                b.configure(
                    fg_color=ACCENT if v == fmt else BTN_BG,
                    text_color="#04222B" if v == fmt else TEXT)
            except Exception:
                pass

    def _rec_path(self):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        if self.rec_source == "app" and self.rec_app_exe:
            stem = self.rec_app_exe[:-4] \
                if self.rec_app_exe.lower().endswith(".exe") \
                else self.rec_app_exe
            name = f"録音_{stem}_{stamp}.{self.rec_format}"
        else:
            name = f"録音_マイク_{stamp}.{self.rec_format}"
        return os.path.join(OUTDIR, name)

    def _rec_set_controls(self, enabled):
        if not enabled:
            try:
                self.rec_report_btn.pack_forget()
            except Exception:
                pass
        st = "normal" if enabled else "disabled"
        for w in (getattr(self, "rec_in_menu", None),
                  getattr(self, "rec_app_menu", None),
                  getattr(self, "rec_app_btn", None)):
            try:
                if w is not None:
                    w.configure(state=st)
            except Exception:
                pass
        for d in (getattr(self, "rec_src_buttons", {}),
                  getattr(self, "rec_fmt_buttons", {})):
            for b in d.values():
                try:
                    b.configure(state=st)
                except Exception:
                    pass

    def _rec_start(self):
        if self.rec_proc or self.proc or self.rt_proc:
            return
        if not os.path.isfile(RVC_VENV_PY) \
                or not os.path.isfile(REC_ENGINE):
            self._mod_msg_dialog(
                "VOXFORGE", "録音の実行環境が見つかりません")
            return
        out = self._rec_path()
        cmd = [RVC_VENV_PY, REC_ENGINE, "--out", out,
               "--format", self.rec_format]
        if self.rec_source == "app":
            pid = self._rec_resolve_app_pid()
            if pid is None:
                self._mod_msg_dialog(
                    "VOXFORGE",
                    "対象のアプリが見つかりません"
                    "（起動してから録音してね）")
                return
            cmd += ["--app-pid", str(pid)]
        else:
            idx = self.rt_dev_map.get(self.rec_in_dev)
            if idx is None:
                self._mod_msg_dialog(
                    "VOXFORGE", "マイクが選ばれていません")
                return
            cmd += ["--input-device", str(idx)]
        try:
            self.rec_proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace",
                env=self._sub_env(),
                creationflags=subprocess.CREATE_NO_WINDOW)
        except Exception as e:
            self._mod_msg_dialog(
                "VOXFORGE", f"録音を開始できませんでした: {e}")
            self.rec_proc = None
            return
        self.rec_out_path = out
        threading.Thread(target=self._rec_reader,
                         daemon=True).start()
        self._rec_set_controls(False)
        try:
            self.rec_status_label.configure(text="録音準備中…")
            self.start_btn.configure(text="録音を停止")
            self.status_label.configure(text="録音中")
        except Exception:
            pass
        self.after(150, self._rec_poll)

    def _rec_reader(self):
        try:
            for line in self.rec_proc.stdout:
                self.rec_queue.put(line.rstrip("\n"))
        except Exception:
            pass

    def _rec_send(self, s):
        try:
            if self.rec_proc and self.rec_proc.stdin:
                self.rec_proc.stdin.write(s + "\n")
                self.rec_proc.stdin.flush()
        except Exception:
            pass

    def _rec_stop(self):
        if self.rec_proc:
            self._rec_send("stop")
            try:
                self.rec_status_label.configure(
                    text="保存しています…")
            except Exception:
                pass

    def _rec_poll(self):
        if not self.rec_proc:
            return
        done_path = None
        err = None
        try:
            while True:
                line = self.rec_queue.get_nowait()
                if line.startswith("REC_READY"):
                    self.rec_status_label.configure(
                        text="● 録音中 0:00")
                elif line.startswith("REC_STAT"):
                    try:
                        sec = float(line.split("sec=")[1]
                                    .split()[0])
                        mm = int(sec) // 60
                        ss = int(sec) % 60
                        self.rec_status_label.configure(
                            text=f"● 録音中 {mm}:{ss:02d}")
                    except Exception:
                        pass
                elif line.startswith("REC_WARN"):
                    self.rec_status_label.configure(
                        text=line[len("REC_WARN "):].strip())
                elif line.startswith("REC_ERROR"):
                    err = line[len("REC_ERROR "):].strip()
                    self._note_error("record", err)
                elif line.startswith("REC_DONE"):
                    done_path = line[len("REC_DONE "):].strip()
        except queue.Empty:
            pass
        if err:
            self.rec_status_label.configure(text="エラー: " + err)
            try:
                self.rec_report_btn.pack(side="right", padx=(0, 6))
            except Exception:
                pass
        if done_path is not None or self.rec_proc.poll() is not None:
            self.rec_proc = None
            self._rec_set_controls(True)
            try:
                self.start_btn.configure(text="録音開始")
                if done_path:
                    self.rec_status_label.configure(
                        text="保存しました: "
                        + os.path.basename(done_path))
                    self.status_label.configure(
                        text="録音を保存しました")
                elif not err:
                    self.rec_status_label.configure(text="待機中")
            except Exception:
                pass
            try:
                self._refresh_recent()
            except Exception:
                pass
            return
        self.after(150, self._rec_poll)

    def _rt_start(self):
        if self.rt_proc or self.proc:
            return
        if not self._train_env_available():
            self._mod_msg_dialog(
                "VOXFORGE",
                "RVC の実行環境が見つかりません（この PC では使えません）")
            return
        if not self.rvc_models:
            self._mod_msg_dialog(
                "VOXFORGE",
                "学習モデルがまだ入っていません。rvc_models フォルダに"
                "学習モデルを置くと使えます")
            return
        pth, index = self._rt_model_files()
        if not pth:
            self._mod_msg_dialog("VOXFORGE",
                                "モデルのファイルが見つかりません")
            return
        if not self.rt_dev_loaded:
            self._mod_msg_dialog("VOXFORGE",
                                "デバイスを読み込み中です。少し待ってね")
            self._rt_refresh_devices()
            return
        out_idx = self.rt_dev_map.get(self.rt_out_dev)
        in_idx = self.rt_dev_map.get(self.rt_in_dev)
        app_pid = None
        if self.rt_source == "app":
            app_pid = self._rt_resolve_app_pid()
            if app_pid is None:
                self._mod_msg_dialog(
                    "VOXFORGE",
                    "選んだアプリが見つかりません。"
                    "アプリを起動してから「更新」してね")
                return
            if out_idx is None:
                self._mod_msg_dialog("VOXFORGE",
                                    "出力デバイスを選んでね")
                return
        elif in_idx is None or out_idx is None:
            self._mod_msg_dialog("VOXFORGE",
                                "入力と出力のデバイスを選んでね")
            return
        cmd = [RVC_VENV_PY, RT_ENGINE, "--pth", pth,
               "--pitch", str(self.rt_pitch),
               "--index-rate", str(self.rt_index_rate),
               "--protect", str(self.rt_protect),
               "--gate", str(self.rt_gate),
               "--gain-db", str(self.rt_gain_db),
               "--reverb", str(self.rt_reverb),
               "--nr", "1" if self.rt_nr_strength >= 0.03 else "0",
               "--nr-strength", str(self.rt_nr_strength),
               "--block", str(self.rt_block),
               "--device", self.process_device,
               "--output-device", str(out_idx)]
        if app_pid is not None:
            cmd += ["--app-pid", str(app_pid)]
        else:
            cmd += ["--input-device", str(in_idx)]
        if index:
            cmd += ["--index", index]
        mon_idx = self.rt_dev_map.get(self.rt_mon_dev) \
            if self.rt_mon_dev else None
        if mon_idx is not None:
            cmd += ["--monitor-device", str(mon_idx)]
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", env=self._sub_env(),
                creationflags=subprocess.CREATE_NO_WINDOW)
        except Exception as e:
            self._mod_msg_dialog(
                "VOXFORGE", _wrap_error(f"起動に失敗しました: {e}"))
            return
        self.rt_proc = proc
        self.rt_end_msg = ""
        self.rt_bypass = False
        self.rt_stopping_at = None
        self.rt_active_model = self.rt_model
        self.rt_active_in = self.rt_in_dev
        self.rt_active_out = self.rt_out_dev
        self.rt_active_source = self.rt_source
        self.rt_pending_in = None
        self.rt_pending_out = None
        self.rt_pending_model = None
        self.rt_active_mon = self.rt_mon_dev
        self.rt_pending_mon = None
        threading.Thread(target=self._rt_reader, args=(proc,),
                         daemon=True).start()
        self.rt_status_label.configure(
            text="起動中…（モデルの読み込みに少し時間がかかります）")
        self.status_label.configure(text="リアルタイム変換を起動中…")
        self.start_btn.configure(text="変換を停止", state="normal")
        # 入力/出力/アプリ/モデル/モニターは変換中も操作できる
        # (エンジン側でライブ切替する) ので無効化しない。

    def _rt_reader(self, proc):
        try:
            for line in proc.stdout:
                self.rt_queue.put(("line", line.rstrip("\n")))
        except Exception:
            pass
        try:
            proc.wait()
        except Exception:
            pass
        self.rt_queue.put(("exit", None))

    def _rt_stop(self):
        if not self.rt_proc:
            return
        self.rt_stopping_at = time.time()
        self._rt_send("stop")
        self.rt_status_label.configure(text="停止しています…")

    def _rt_cleanup_ui(self):
        self.rt_proc = None
        self.rt_active_model = ""
        self.rt_pending_model = None
        self.rt_active_mon = ""
        self.rt_pending_mon = None
        self.rt_pending_in = None
        self.rt_pending_out = None
        self.rt_device_actual = ""
        try:
            self.rt_level_bar.set(0)
            self.rt_level_label.configure(text="--- dB")
        except Exception:
            pass
        self.rt_stopping_at = None
        self.rt_bypass = False
        try:
            self.rt_bypass_btn.configure(
                text="素の声に切替（変換しない）", state="disabled",
                fg_color=BTN_BG)
        except Exception:
            pass
        try:
            self.rt_status_label.configure(text="待機中")
            self.status_label.configure(text="待機中")
            if self.mode == "realtime":
                self.start_btn.configure(text="変換開始", state="normal")
            _en = [self.rt_model_menu, self.rt_in_menu,
                   self.rt_out_menu, self.rt_mon_menu,
                   self.rt_dev_btn, self.rt_app_menu,
                   self.rt_app_btn]
            _en += list(getattr(self, "rt_src_buttons",
                                {}).values())
            for w in _en:
                w.configure(state="normal")
            if self.rt_end_msg:
                self.rt_status_label.configure(
                    text=self.rt_end_msg)
                self.rt_end_msg = "" 
        except Exception:
            pass

    def _rt_poll(self):
        try:
            while True:
                kind, payload = self.rt_queue.get_nowait()
                if kind == "devices":
                    self._rt_apply_devices(payload)
                elif kind == "devices_error":
                    self._rt_dev_loading = False
                    try:
                        self.rt_note.configure(text=payload)
                    except Exception:
                        pass
                elif kind == "line":
                    line = payload
                    if line.startswith("Realtime computation device:"):
                        self.rt_device_actual = "GPU" \
                            if "cuda" in line else "CPU"
                    elif line.startswith("RT_READY"):
                        self.rt_status_label.configure(
                            text="変換中（マイクの声が変換されています）")
                        self.status_label.configure(
                            text="リアルタイム変換中")
                        try:
                            self.rt_bypass_btn.configure(state="normal")
                        except Exception:
                            pass
                    elif line.startswith("RT_BYPASS"):
                        self.rt_bypass = line.strip().endswith("1")
                        self._rt_paint_bypass_btn()
                        self.rt_status_label.configure(
                            text="素の声を出力中（変換していません）"
                            if self.rt_bypass else "変換中")
                    elif line.startswith("RT_MONITOR_ERROR"):
                        self.rt_pending_mon = None
                        self._rt_revert_mon_menu()
                        self.rt_status_label.configure(
                            text="モニターの切り替えに失敗しました")
                    elif line.startswith("RT_MONITOR"):
                        if self.rt_pending_mon is not None:
                            self.rt_active_mon = self.rt_pending_mon
                            self.rt_pending_mon = None
                        self.rt_status_label.configure(text="変換中")
                    elif line.startswith("RT_MODEL_ERROR"):
                        self.rt_pending_model = None
                        self._rt_revert_model_menu()
                        self.rt_status_label.configure(
                            text="モデルの切り替えに失敗しました"
                                 "（前のモデルのまま変換中）")
                    elif line.startswith("RT_LOADING"):
                        name = line[len("RT_LOADING "):]
                        self.rt_status_label.configure(
                            text=f"モデル「{name}」を読み込み中…")
                    elif line.startswith("RT_MODEL"):
                        name = line[len("RT_MODEL "):]
                        self.rt_active_model = name
                        self.rt_pending_model = None
                        self.rt_status_label.configure(
                            text=f"変換中（モデル: {name}）")
                    elif line.startswith("RT_STAT"):
                        ms = ""
                        vol = None
                        for part in line.split():
                            if part.startswith("infer_ms="):
                                ms = part.split("=", 1)[1]
                            elif part.startswith("vol="):
                                try:
                                    vol = float(part.split("=", 1)[1])
                                except Exception:
                                    vol = None
                        if vol is not None:
                            db = 20 * math.log10(max(vol, 0.0001))
                            db = max(-60.0, min(0.0, db))
                            try:
                                self.rt_level_bar.set((db + 60) / 60)
                                self.rt_level_label.configure(
                                    text=f"{db:.0f} dB")
                            except Exception:
                                pass
                        if ms:
                            if self.rt_bypass:
                                self.rt_status_label.configure(
                                    text="素の声を出力中"
                                         "（変換していません）")
                            else:
                                dev = f"・{self.rt_device_actual}" \
                                    if self.rt_device_actual else ""
                                self.rt_status_label.configure(
                                    text=f"変換中（推論 {ms} ms / "
                                         f"{int(self.rt_block * 1000)}"
                                         f" ms{dev}）")
                    elif line.startswith("RT_OUTPUT_ERROR"):
                        self.rt_pending_out = None
                        self._rt_revert_dev_menu("out")
                        self.rt_status_label.configure(
                            text="出力の切り替えに失敗しました")
                    elif line.startswith("RT_OUTPUT"):
                        if self.rt_pending_out is not None:
                            self.rt_active_out = \
                                self.rt_pending_out
                            self.rt_pending_out = None
                        self.rt_status_label.configure(
                            text="変換中")
                    elif line.startswith("RT_INPUT_ERROR"):
                        self.rt_pending_in = None
                        self._rt_revert_dev_menu("in")
                        self.rt_status_label.configure(
                            text="入力の切り替えに失敗しました")
                    elif line.startswith("RT_INPUT"):
                        if self.rt_pending_in is not None:
                            self.rt_active_in = self.rt_pending_in
                            self.rt_pending_in = None
                        self.rt_active_source = "mic"
                        self.rt_status_label.configure(
                            text="変換中")
                    elif line.startswith("RT_APP "):
                        self.rt_active_source = "app"
                        self.rt_status_label.configure(
                            text="変換中")
                    elif line.startswith("RT_APP_END"):
                        self.rt_end_msg = \
                            "対象のアプリが終了しました"
                    elif line.startswith("RT_REC_DONE"):
                        _p = line[len("RT_REC_DONE "):].strip()
                        try:
                            self.rt_note.configure(
                                text="録音を保存しました: "
                                + os.path.basename(_p))
                        except Exception:
                            pass
                    elif line.startswith("RT_REC "):
                        try:
                            self.rt_note.configure(
                                text="入力を録音中…")
                        except Exception:
                            pass
                    elif line.startswith("RT_ERROR"):
                        self._note_error(
                            "realtime", line[len("RT_ERROR"):].strip())
                        if self.rt_proc:
                            self._show_error_dialog(
                                _wrap_error(line[len("RT_ERROR "):]))
                elif kind == "exit":
                    if self.rt_proc is not None:
                        self._rt_cleanup_ui()
        except queue.Empty:
            pass
        # 停止が効かないときの保険 (2秒で terminate)
        if self.rt_proc is not None and self.rt_stopping_at \
                and time.time() - self.rt_stopping_at > 2:
            try:
                self.rt_proc.terminate()
            except Exception:
                pass
            self.rt_stopping_at = None
        self.after(350, self._rt_poll)

    # ---------- テーマ (2026-12-01 試作) ----------
    def _paint_theme_chips(self):
        cur = self.settings.get("theme", "normal")
        for v, b in getattr(self, "theme_buttons", {}).items():
            self._chip(b, v == cur)

    def _set_theme(self, v):
        self.settings["theme"] = v
        save_settings(self.settings)
        self._paint_theme_chips()

    # ---------- 設定ダイアログ (v1.6.4) ----------
    def _open_settings(self):
        """設定は別ウィンドウではなく、メニュー内の設定ビューで開く。"""
        self._set_mode("settings")

    def _open_settings_dialog(self):
        """(旧) 設定ダイアログ。現在は使わない。"""
        dlg = getattr(self, "_settings_dlg", None)
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    dlg.lift()
                    dlg.focus_force()
                    return
            except Exception:
                pass
            self._settings_dlg = None
        dlg = ctk.CTkToplevel(self)
        self._settings_dlg = dlg
        dlg.title("設定")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._schedule_center_on_main(dlg)
        self._label(dlg, "⚙ 設定", 17, "bold").pack(
            anchor="w", padx=18, pady=(14, 2))
        self._label(dlg, "通知", 15, "bold").pack(
            anchor="w", padx=18, pady=(10, 2))
        self._label(dlg, "終わったら音で知らせる", 13, "normal",
                    SUB).pack(anchor="w", padx=18, pady=(0, 4))
        cbtns = ctk.CTkFrame(dlg, fg_color=BG)
        cbtns.pack(anchor="w", padx=18, pady=(0, 6))
        self.chime_buttons = {}
        for cv, cl in ((True, "鳴らす"), (False, "鳴らさない")):
            b = ctk.CTkButton(cbtns, text=cl, width=110, height=36,
                              corner_radius=18, fg_color=BTN_BG,
                              border_color=BTN_BORDER, border_width=2,
                              command=lambda v=cv: self._set_chime(v))
            b.pack(side="left", padx=3)
            self.chime_buttons[cv] = b
            self.fonts.append((b, 14, "bold"))
        self._set_chime(self.chime)
        self._label(dlg, "処理デバイス", 15, "bold").pack(
            anchor="w", padx=18, pady=(12, 2))
        self._label(
            dlg,
            "モデル学習・声の変換・分離・リアルタイム変換の処理先です。"
            "GPUが速いです。画像生成などでGPUが混んでいる時はCPUにも"
            "できますが、かなり遅くなります。実行中の処理には影響せず、"
            "次に始める処理から適用されます。",
            13, "normal", SUB, wraplength=440).pack(
            anchor="w", padx=18, pady=(0, 4))
        dbtns2 = ctk.CTkFrame(dlg, fg_color=BG)
        dbtns2.pack(anchor="w", padx=18, pady=(0, 6))
        self.device_buttons = {}
        for dv, dl in (("cuda", "GPU（速い）"), ("cpu", "CPU")):
            b = ctk.CTkButton(dbtns2, text=dl, width=110, height=36,
                              corner_radius=18, fg_color=BTN_BG,
                              border_color=BTN_BORDER, border_width=2,
                              command=lambda v=dv: self._rt_set_device(v))
            b.pack(side="left", padx=3)
            self.device_buttons[dv] = b
            self.fonts.append((b, 14, "bold"))
        self._paint_device_chips()
        self._label(dlg, "ホットキー", 15, "bold").pack(
            anchor="w", padx=18, pady=(12, 2))
        self._label(
            dlg,
            "他のアプリ（Discordやゲーム）の画面のままでも効くキーです。"
            "「変更」を押して、使いたいキーを押してください。"
            "ボイスプリセットのキーは、リアルタイム変換の"
            "「管理」から設定できます。",
            13, "normal", SUB, wraplength=440).pack(
            anchor="w", padx=18, pady=(0, 4))
        self._hk_labels = {}
        for hk_key, hk_title in (
                ("menu", "メニューの表示 / 非表示"),
                ("bypass", "素の声（変換しない）に切替"),
                ("rt", "リアルタイム変換の開始 / 停止")):
            hrow = ctk.CTkFrame(dlg, fg_color=BG)
            hrow.pack(anchor="w", padx=18, pady=(0, 4), fill="x")
            self._label(hrow, hk_title, 13, "normal").pack(side="left")
            hlab = self._label(hrow, "", 13, "bold", ACCENT)
            hlab.pack(side="left", padx=(10, 0))
            self._hk_labels[hk_key] = hlab
            hcb = ctk.CTkButton(
                hrow, text="変更", width=70, height=32, corner_radius=16,
                fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
                command=lambda k=hk_key: self._hotkey_capture_for(k))
            hcb.pack(side="right")
            self.fonts.append((hcb, 12, "bold"))
            hxb = ctk.CTkButton(
                hrow, text="なし", width=70, height=32, corner_radius=16,
                fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
                command=lambda k=hk_key: self._set_hotkey(k, ""))
            hxb.pack(side="right", padx=(0, 6))
            self.fonts.append((hxb, 12, "bold"))
        self._refresh_hotkey_labels()
        self._label(dlg, "追加セットアップ", 15, "bold").pack(
            anchor="w", padx=18, pady=(12, 2))
        self._label(
            dlg,
            "あとから機能を追加したり、壊れた部品を直したりできます。",
            13, "normal", SUB, wraplength=440).pack(
            anchor="w", padx=18, pady=(0, 4))
        sbtn = ctk.CTkButton(
            dlg, text="追加セットアップを開く", width=220, height=40,
            corner_radius=18, fg_color=BTN_BG, border_color=BTN_BORDER,
            border_width=2, command=self._open_setup)
        sbtn.pack(anchor="w", padx=18, pady=(0, 6))
        self.fonts.append((sbtn, 14, "bold"))
        cbtn = ctk.CTkButton(
            dlg, text="閉じる", width=120, height=38, corner_radius=18,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            command=dlg.destroy)
        cbtn.pack(anchor="w", padx=18, pady=(8, 16))
        self.fonts.append((cbtn, 14, "bold"))

    # ---------- 状態の反映 ----------
    def _apply_text_size(self):
        # 文字サイズは通常 (1.0倍) 固定 (v1.3.0 で切替を廃止した)。
        # 新しく作られたウィジェットにも基本サイズを適用するために残す。
        for w, base, weight in self.fonts:
            try:
                w.configure(font=ctk.CTkFont(size=base, weight=weight))
            except Exception:
                pass

    def _chip(self, btn, selected):
        if selected:
            btn.configure(fg_color=ACCENT, text_color=ACCENT_TEXT, border_color=ACCENT,
                          hover_color=HOVER_BLUE)
        else:
            btn.configure(fg_color=BTN_BG, text_color=TEXT, border_color=BTN_BORDER,
                          hover_color="#2A3644")

    def _fix_default_hovers(self):
        """hover_color 未指定のボタンに残る CTk 既定の濃紺
        (#144870) を、テーマに合う色へ置き換える。"""
        try:
            import customtkinter as _c3

            def walk(w):
                try:
                    if isinstance(w, _c3.CTkButton):
                        hv = w.cget("hover_color")
                        if isinstance(hv, str) and \
                                hv.upper() == "#144870":
                            fg = w.cget("fg_color")
                            if isinstance(fg, str) and \
                                    fg.upper() == ACCENT.upper():
                                w.configure(hover_color=HOVER_BLUE)
                            else:
                                w.configure(hover_color="#2A3644")
                except Exception:
                    pass
                try:
                    kids = w.winfo_children()
                except Exception:
                    kids = []
                for k in kids:
                    walk(k)

            walk(self)
        except Exception:
            pass

    def _set_mode(self, key):
        if key == "pitch":
            # 音程ずらしも横長の別ウィンドウ (2026-12-14 Suzu 指示)。
            self._open_pitch_editor()
            return
        if key == "cut":
            # カット編集は横長の別ウィンドウ (2026-12-13 Suzu 指示)。
            # メイン側のモードは変えず、前の画面のまま開く。
            self._open_cut_editor()
            return
        if key == "settings":
            # 設定はモードではなくビュー (保存しない・RTも止めない)
            self.mode = "settings"
            self._apply_mode()
            return
        if key not in [m[0] for m in MODES]:
            return  # 廃止したモードは選べない (プリセット経由でも落とさない)
        if key != "realtime" and self.rt_proc:
            self._rt_stop()  # モードを離れたらリアルタイム変換も止める
        if key != "record" and getattr(self, "rec_proc", None):
            self._rec_stop()  # モードを離れたら録音も止める
        self.mode = key
        self.settings["mode"] = key
        save_settings(self.settings)
        self._apply_mode()

    def _apply_mode(self):
        for key, b in self.mode_buttons.items():
            if THEME == "mod":
                if key == self.mode:
                    b.configure(fg_color=ACCENT, text_color="#04222B")
                else:
                    b.configure(fg_color=PANEL, text_color=TEXT)
            elif key == self.mode:
                b.configure(border_color=ACCENT, fg_color=SEL_BG)
            else:
                b.configure(border_color=BORDER, fg_color=PANEL)
        if THEME == "mod":
            self.step1_label.pack_forget()
            self.step2_label.pack_forget()
            try:
                _sz = (600, 740)
                self.geometry(f"{_sz[0]}x{_sz[1]}")
            except Exception:
                pass
            self._refresh_model_menus()
            _sb = getattr(self, "settings_row_btn", None)
            if _sb is not None:
                if self.mode == "settings":
                    _sb.configure(fg_color=ACCENT,
                                  text_color="#04222B")
                else:
                    _sb.configure(fg_color=PANEL, text_color=TEXT)
        self._fix_default_hovers()
        self._set_key(self.key_shift)
        self._set_fmt(self.fmt)
        self._set_sep_quality(self.sep_shifts)
        self._set_sep_stems(self.sep_stems)
        self._set_sep_engine(self.sep_engine)
        self._set_accomp_key_mode(self.accomp_key_mode)
        self._set_sep_echo(self.sep_echo)
        self._set_sep_backing(self.sep_backing)
        _scb = getattr(self, "sep_clean_box", None)
        if _scb is not None:
            if self.mode == "separate":
                _scb.pack(fill="x")
            else:
                _scb.pack_forget()
        if self.mode == "separate":
            self.fmt_note.configure(text="ボーカルと伴奏の2ファイルができます")
        elif self.mode == "zunda":
            self.fmt_note.configure(text="選んだ声の歌声＋伴奏と、歌声だけの2ファイルができます")
        if self.mode == "separate":
            self.rt_desc.configure(
                text="試聴をはじめると、冒頭30秒で声と音楽を分けて試せます。下のミキサーでバランスを調整して、決まったら「この設定で出力」で全体を分離します（バランスも反映されます）")
        # ずんだもん化は声質変換が既定: 歌詞パネルは出さず説明パネルを出す
        self.lyrics_panel.pack_forget()
        if self.mode == "zunda":
            self.vc_row.pack_forget()  # 変換対象の選択は削除済み
            self.vc_note_panel.pack(fill="x", pady=(0, 12))
        else:
            self.vc_row.pack_forget()
            self.vc_note_panel.pack_forget()
        self._set_vc_source(self.vc_source)
        self.sep_preview_panel.pack_forget()  # リアルタイム編集は削除済み
        self.rt_panel.pack_forget()
        if self.mode == "realtime":
            self.rt_panel.pack(fill="both", expand=True, pady=(0, 12))
            if not self.rt_dev_loaded:
                self._rt_refresh_devices()
        _rp = getattr(self, "record_panel", None)
        if _rp is not None:
            if self.mode == "record":
                _rp.pack(fill="x", pady=(0, 12))
                if not self.rt_dev_loaded:
                    self._rt_refresh_devices()
                if self.rec_source == "app":
                    self._rec_refresh_apps()
            else:
                _rp.pack_forget()
        if self.mode == "train":
            self.train_panel.pack(fill="x", pady=(0, 12))
            self.fmt_note.configure(text="学習では保存形式は使いません")
        else:
            self.train_panel.pack_forget()
        if self.mode == "settings":
            self.settings_panel.pack(fill="both", expand=True,
                                     pady=(0, 12))
        else:
            self.settings_panel.pack_forget()
        # カスタム設定は学習・リアルタイム変換では使わないので隠す
        if self.mode in ("train", "realtime", "settings", "record"):
            self.custom_panel.pack_forget()
        else:
            self.custom_panel.pack(fill="x")
        # 左列が空になるモードでは列ごと隠して、右側のパネルに横幅を
        # 譲る (v1.6.5 UI見直し: 余白の割にボタンが画面に入らない問題)
        if self.mode in ("train", "realtime", "settings", "record"):
            self.center_col_b.pack_forget()
        else:
            if THEME == "mod":
                self.center_col_b.pack(side="top", fill="x",
                                       pady=(0, 4),
                                       before=self.right_col)
            else:
                self.center_col_b.pack(side="left", fill="y",
                                       padx=(0, 5),
                                       before=self.right_col)
        # リアルタイム変換・設定ではファイル選択 (STEP 1) を隠す
        if self.mode in ("realtime", "settings", "record"):
            if self.mode == "realtime":
                self.step1_label.configure(
                    text="1  リアルタイム変換（ファイルは不要です）")
            elif self.mode == "record":
                self.step1_label.configure(
                    text="1  録音（ファイルは不要です）")
            self.drop_frame.pack_forget()
            self.file_label.pack_forget()
        else:
            self.step1_label.configure(text="1  ファイルを選ぶ")
            self.drop_frame.pack(fill="x", pady=(0, 2),
                                 before=self.center_col_b.master)
            self.file_label.pack(fill="x", pady=(0, 2),
                                 before=self.center_col_b.master)
        try:
            if self.mode == "settings":
                self.start_btn.configure(text="設定",
                                         state="disabled")
            else:
                _was_settings = (
                    self.start_btn.cget("text") == "設定")
                self.start_btn.configure(
                    text="学習スタート" if self.mode == "train"
                    else "録音を停止" if self.mode == "record"
                    and getattr(self, "rec_proc", None)
                    else "録音開始" if self.mode == "record"
                    else "変換を停止" if self.rt_proc
                    else "変換開始" if self.mode == "realtime"
                    else "変換スタート")
                if _was_settings:
                    self.start_btn.configure(state="normal")
        except Exception:
            pass
        self._refresh_train_note()
        self._apply_text_size()

    def _set_sep_quality(self, v=None):
        # 分離精度は高精度に固定 (旧プリセット互換のため引数は受ける)。
        self.sep_shifts = SEP_SHIFTS_FIXED
        self.settings["sep_shifts"] = self.sep_shifts
        save_settings(self.settings)
        for qv, b in getattr(self, "sep_buttons", {}).items():
            self._chip(b, qv == self.sep_shifts)

    def _set_sep_stems(self, v=None):
        # 高品質分離は歌声・伴奏の2つに固定する。
        self.sep_stems = "2"
        self.settings["sep_stems"] = self.sep_stems
        save_settings(self.settings)
        for sv, b in getattr(self, "sep_stem_buttons", {}).items():
            self._chip(b, sv == self.sep_stems)

    def _set_sep_engine(self, v=None):
        # 分離エンジンは高品質 (Roformer) に固定する。
        self.sep_engine = SEP_ENGINE_FIXED
        self.settings["sep_engine"] = self.sep_engine
        save_settings(self.settings)
        for ev, b in getattr(self, "sep_engine_buttons", {}).items():
            self._chip(b, ev == self.sep_engine)

    def _set_sep_roformer_model(self, v=None):
        # 品質モデルは BS ep_317 に固定する。
        self.sep_roformer_model = ROFORMER_MODEL_DEFAULT
        self.settings["sep_roformer_model"] = self.sep_roformer_model
        save_settings(self.settings)
        for mv, b in getattr(self, "sep_model_buttons", {}).items():
            self._chip(b, mv == self.sep_roformer_model)

    def _set_accomp_key_mode(self, v):
        self.accomp_key_mode = v if v in ("keep", "auto") else "auto"
        self.settings["accomp_key_mode"] = self.accomp_key_mode
        save_settings(self.settings)
        for av, b in getattr(self, "accomp_key_buttons", {}).items():
            self._chip(b, av == self.accomp_key_mode)

    def _set_sep_echo(self, v):
        self.sep_echo = int(v) if int(v) in (0, 1, 2) else 0
        self.settings["sep_echo"] = self.sep_echo
        save_settings(self.settings)
        for ev, b in getattr(self, "sep_echo_buttons", {}).items():
            self._chip(b, ev == self.sep_echo)

    def _set_sep_backing(self, v):
        self.sep_backing = 1 if int(v) else 0
        self.settings["sep_backing"] = self.sep_backing
        save_settings(self.settings)
        for bv, b in getattr(self,
                             "sep_backing_buttons", {}).items():
            self._chip(b, bv == self.sep_backing)

    def _set_vc_source(self, v):
        # 2026-11-27: 「① どっちを変換する？」は Suzu の指示で削除。
        # 変換対象は標準の「元の曲」(song) に固定する (設定/プリセット
        # 経由でも変わらない)。
        v = "song"
        self.vc_source = v
        self.settings["vc_source"] = v
        save_settings(self.settings)
        for vv, b in getattr(self, "vc_buttons", {}).items():
            self._chip(b, vv == v)
        # 説明文を選んでいる変換元に合わせて切り替える
        try:
            self.vc_source_note.configure(
                text="曲の中の歌声だけ、選んだ声に変えます"
                if v == "song" else
                "自分で歌った録音を、選んだ声に変えます")
        except Exception:
            pass

    def _ref_options(self):
        """声の選択肢 [(表示名, パス)] を返す。パス "" は内蔵ずんだもん。
        表示名が重なる登録声には「（登録）」を付けて区別する。"""
        items = [("ずんだもん", "")]
        used = {"ずんだもん"}
        for r in self.builtin_refs:
            items.append((r["name"], r["path"]))
            used.add(r["name"])
        for r in self.vc_refs:
            label = r["name"]
            if label in used:
                label = label + "（登録）"
            base, n = label, 2
            while label in used:
                label = f"{base}{n}"
                n += 1
            used.add(label)
            items.append((label, r["path"]))
        return items

    def _rebuild_ref_menu(self):
        opts = self._ref_options()
        self._ref_label2path = {label: path for label, path in opts}
        cur = next((label for label, path in opts
                    if path == self.vc_ref_sel), "ずんだもん")
        try:
            self.ref_menu.configure(values=[label for label, _ in opts])
            self.ref_menu.set(cur)
        except Exception:
            pass
        self._update_vc_title()

    def _update_vc_title(self):
        """右パネルの見出しを選んでいる声に合わせる (例: 四国めたんに歌わせる)。"""
        try:
            if getattr(self, "sing_engine", "seedvc") == "rvc":
                disp = next((m["display"] for m in self.rvc_models
                             if m["name"] == self.rvc_model), "")
                if disp:
                    self.vc_title_label.configure(
                        text=f"{disp}の声に変換")
                    return
            label = next((lb for lb, p in self._ref_options()
                          if p == self.vc_ref_sel), "ずんだもん")
            self.vc_title_label.configure(text=f"{label}の声に変換")
        except Exception:
            pass

    def _current_vc_name(self):
        """出力ファイル名に使う、選択中の声の名前 (表示名そのまま)。"""
        if not self.vc_ref_sel:
            return "ずんだもん"
        for r in self.builtin_refs:
            if r["path"] == self.vc_ref_sel:
                return r["name"]
        for r in self.vc_refs:
            if r["path"] == self.vc_ref_sel:
                return r["name"]
        return "ずんだもん"

    def _on_ref_menu(self, label):
        path = getattr(self, "_ref_label2path", {}).get(label, "")
        self._set_vc_ref(path)

    def _set_vc_ref(self, path):
        self.vc_ref_sel = path
        self.settings["vc_ref_sel"] = path
        save_settings(self.settings)
        # プルダウンの表示も選択に合わせる
        try:
            label = next((lb for lb, p in self._ref_options()
                          if p == path), "ずんだもん")
            self.ref_menu.set(label)
        except Exception:
            pass
        # 削除ボタンは自分で登録した声 (vc_refs) を選んでいるときだけ有効
        # (内蔵ボイスはずんだもん含め消せない)
        try:
            self.ref_del_btn.configure(
                state="normal" if path in
                [r["path"] for r in self.vc_refs] else "disabled")
        except Exception:
            pass
        self._update_vc_title()

    def _set_vc_trim(self, v):
        self.vc_trim = bool(v)
        self.settings["vc_trim"] = self.vc_trim
        save_settings(self.settings)
        for tv, b in getattr(self, "trim_buttons", {}).items():
            self._chip(b, tv == self.vc_trim)

    def _set_vc_steps(self, v):
        self.vc_steps = int(v)
        self.settings["vc_steps"] = self.vc_steps
        save_settings(self.settings)
        for sv, b in getattr(self, "steps_buttons", {}).items():
            self._chip(b, sv == self.vc_steps)

    def _set_whisper(self, v):
        self.whisper = v if v in ("normal", "high") else "normal"
        self.settings["whisper"] = self.whisper
        save_settings(self.settings)
        for wv, b in getattr(self, "whisper_buttons", {}).items():
            self._chip(b, wv == self.whisper)

    def _set_vc_keyauto(self, v):
        self.vc_keyauto = bool(v)
        self.settings["vc_keyauto"] = self.vc_keyauto
        save_settings(self.settings)
        for kv, b in getattr(self, "keyauto_buttons", {}).items():
            self._chip(b, kv == self.vc_keyauto)

    def _set_vc_clean(self, v):
        self.vc_clean = bool(v)
        self.settings["vc_clean"] = self.vc_clean
        save_settings(self.settings)
        for cv, b in getattr(self, "clean_buttons", {}).items():
            self._chip(b, cv == self.vc_clean)

    def _set_vc_preclean(self, v):
        self.vc_preclean = bool(v)
        self.settings["vc_preclean"] = self.vc_preclean
        save_settings(self.settings)
        for pv, b in getattr(self, "preclean_buttons", {}).items():
            self._chip(b, pv == self.vc_preclean)

    # ---------- 変換エンジン切替 (Seed-VC / 学習モデル RVC) ----------
    def _set_sing_engine(self, v):
        self.sing_engine = "rvc"  # Seed-VC 廃止のため常に RVC
        self.settings["sing_engine"] = self.sing_engine
        save_settings(self.settings)
        self._apply_sing_engine()
        self._update_vc_title()

    def _apply_sing_engine(self):
        """エンジン選択に合わせて、歌わせるパネルの表示を切り替える。
        RVC のときは Seed-VC 専用の項目 (参照ボイス・速さ・聞き取り・
        聴き比べ) を隠し、学習モデルの選択を出す。"""
        rvc = getattr(self, "sing_engine", "seedvc") == "rvc"
        for ev, b in getattr(self, "engine_buttons", {}).items():
            self._chip(b, ev == self.sing_engine)
        seed_widgets = []
        for attr in ("ref_title_label", "ref_row_frame", "ref_add_row",
                     "ref_note_label", "steps_row", "steps_note",
                     "whisper_row", "whisper_note"):
            w = getattr(self, attr, None)
            if w is not None:
                seed_widgets.append(w)
        try:
            if rvc:
                for w in seed_widgets:
                    w.pack_forget()
                if getattr(self, "compare_btn", None) is not None:
                    self.compare_btn.pack_forget()
                if getattr(self, "compare_results", None) is not None:
                    # 聴き比べ結果欄は Seed-VC 専用。空でも高さ200を
                    # 要求するので、RVC では隠して読み上げ欄の場所を空ける
                    self.compare_results.pack_forget()
                if getattr(self, "tts_panel", None) is not None:
                    self.tts_panel.pack_forget()  # 読み上げは廃止
                self.rvc_row2.pack(fill="x", padx=14, pady=(0, 4),
                                   after=self.engine_row)
                self.rvc_note.pack(anchor="w", padx=14, pady=(0, 4),
                                   after=self.rvc_row2)
                self.vc_desc_label.configure(
                    text="学習モデルで、元の歌い方そのままに声を変えます。")
            else:
                self.rvc_row2.pack_forget()
                self.rvc_note.pack_forget()
                if getattr(self, "tts_panel", None) is not None:
                    self.tts_panel.pack_forget()
                self.ref_title_label.pack(anchor="w", padx=14, pady=(2, 2),
                                          before=self.trim_row)
                self.ref_row_frame.pack(fill="x", padx=14,
                                        before=self.trim_row)
                self.ref_add_row.pack(fill="x", padx=14, pady=(4, 2),
                                      before=self.trim_row)
                self.ref_note_label.pack(anchor="w", padx=14, pady=(0, 4),
                                         before=self.trim_row)
                self.steps_row.pack(fill="x", padx=14, pady=2,
                                    before=self.keyauto_row)
                self.steps_note.pack(anchor="w", padx=14, pady=(0, 4),
                                     before=self.keyauto_row)
                self.whisper_row.pack(fill="x", padx=14, pady=2,
                                      before=self.vc_btn_row)
                self.whisper_note.pack(anchor="w", padx=14, pady=(0, 4),
                                       before=self.vc_btn_row)
                if getattr(self, "compare_btn", None) is not None:
                    self.compare_btn.pack(side="left", padx=(8, 0))
                if getattr(self, "compare_results", None) is not None:
                    if not self.compare_results.winfo_manager():
                        self.compare_results.pack(
                            fill="x", padx=14, pady=(0, 10),
                            after=self.vc_btn_row)
                self.vc_desc_label.configure(
                    text="元の歌い方そのままに、声だけを選んだ声に変えます。歌詞は元のまま変わりません。歌詞を変えたいときは「自分の歌声」で、変えたい歌詞で歌った録音を使ってね。変換には曲の長さくらい（5分の曲で約8分）かかります。")
        except Exception:
            pass
        self._refresh_rvc_note()
        self._refresh_tts_note()
        # Seed-VC 廃止に伴い、エンジン切替・冒頭30秒/聴き比べの
        # ボタン列・テキスト読み上げは二度と表示しない (pack の
        # アンカーに使われるので、並び替えが終わった最後に隠す)
        for _attr in ("engine_row", "vc_btn_row", "tts_panel"):
            _w = getattr(self, _attr, None)
            if _w is not None:
                try:
                    _w.pack_forget()
                except Exception:
                    pass

    def _refresh_tts_note(self):
        """読み上げ欄の下の案内文を、VOICEVOX の有無で切り替える。"""
        note = getattr(self, "tts_note", None)
        if note is None:
            return
        try:
            if voicevox_available():
                note.configure(
                    text="書いた文章を、学習した声で読み上げます")
            else:
                note.configure(
                    text="読み上げ用の音声エンジン（VOICEVOX）が見つかりません")
        except Exception:
            pass

    def _refresh_rvc_note(self):
        """RVC 行の下の案内文を、使えるかどうかで切り替える。"""
        note = getattr(self, "rvc_note", None)
        if note is None:
            return
        try:
            if not self.rvc_models:
                note.configure(
                    text="学習モデルがまだ入っていません。rvc_models フォルダに学習モデルを置くと使えます")
            elif not os.path.exists(RVC_VENV_PY):
                if setup_available():
                    note.configure(
                        text="RVC の実行環境がまだ入っていません。右上の「⚙ 設定」→「追加セットアップ」から入れられます")
                else:
                    note.configure(
                        text="RVC の実行環境が見つかりません（この PC では使えません）")
            else:
                note.configure(
                    text="学習した声で変換します")
        except Exception:
            pass

    def _refresh_model_menus(self):
        """モデルフォルダを再スキャンして、歌わせる/RT 両方の
        モデルプルダウンを作り直す (選択は維持)。"""
        try:
            self.rvc_models = scan_rvc_models()
        except Exception:
            return
        self._rebuild_rvc_menu()
        try:
            vals = [m["display"] for m in self.rvc_models]
            cur = next((m["display"] for m in self.rvc_models
                        if m["name"] == self.rt_model), None)
            if vals:
                self.rt_model_menu.configure(values=vals,
                                             state="normal")
                if cur:
                    self.rt_model_menu.set(cur)
            else:
                self.rt_model_menu.configure(
                    values=["（モデルがありません）"],
                    state="disabled")
        except Exception:
            pass

    def _model_watch_poll(self):
        """モデルフォルダの変化を4秒ごとに見る (追加されたら
        プルダウンへ自動反映)。"""
        try:
            names = {m["name"] for m in scan_rvc_models()}
            if names != {m["name"] for m in self.rvc_models}:
                self._refresh_model_menus()
        except Exception:
            pass
        self.after(4000, self._model_watch_poll)

    def _rebuild_rvc_menu(self):
        self._rvc_label2name = {m["display"]: m["name"]
                                for m in self.rvc_models}
        cur = next((m["display"] for m in self.rvc_models
                    if m["name"] == self.rvc_model), None)
        try:
            if self.rvc_models:
                self.rvc_menu.configure(
                    values=[m["display"] for m in self.rvc_models],
                    state="normal")
                if cur:
                    self.rvc_menu.set(cur)
            else:
                self.rvc_menu.configure(values=["（モデルがありません）"],
                                        state="disabled")
                self.rvc_menu.set("（モデルがありません）")
        except Exception:
            pass
        self._refresh_rvc_note()

    def _on_rvc_menu(self, label):
        name = getattr(self, "_rvc_label2name", {}).get(label, "")
        if name:
            self._set_rvc_model(name)

    def _open_rvc_model_folder(self):
        """rvc_models フォルダをエクスプローラで開く。"""
        try:
            os.makedirs(RVC_MODELS_DIR, exist_ok=True)
            os.startfile(RVC_MODELS_DIR)
        except Exception:
            pass

    def _pick_rvc_model(self, target):
        """「参照」: モデルの .pth ファイルを選んで、そのモデルに
        切り替える (歌わせる / リアルタイム変換 共通)。"""
        try:
            from tkinter import filedialog
            path = filedialog.askopenfilename(
                parent=self, title="モデルファイルを選ぶ",
                initialdir=RVC_MODELS_DIR,
                filetypes=[("RVCモデル (*.pth)", "*.pth"),
                           ("すべてのファイル", "*.*")])
        except Exception:
            return
        if not path:
            return
        name = ""
        try:
            rel = os.path.relpath(path, RVC_MODELS_DIR)
            parts = rel.split(os.sep)
            if len(parts) > 1:
                name = parts[0]
        except Exception:
            name = ""
        self.rvc_models = scan_rvc_models()
        if name not in [m["name"] for m in self.rvc_models]:
            self._mod_msg_dialog(
                "モデルを選べませんでした",
                "選んだファイルはモデルとして認識できませんでした。\n"
                "rvc_models の中の、モデル名のフォルダにある "
                ".pth を選んでください。")
            return
        disp = next(m["display"] for m in self.rvc_models
                    if m["name"] == name)
        try:
            self._refresh_model_menus()
        except Exception:
            pass
        if target == "rt":
            try:
                self.rt_model_menu.set(disp)
            except Exception:
                pass
            self._rt_set_model(disp)
        else:
            self._set_rvc_model(name)

    def _set_rvc_model(self, name):
        if name not in [m["name"] for m in self.rvc_models]:
            return
        self.rvc_model = name
        self.settings["rvc_model"] = name
        save_settings(self.settings)
        try:
            disp = next(m["display"] for m in self.rvc_models
                        if m["name"] == name)
            self.rvc_menu.set(disp)
        except Exception:
            pass
        self._update_vc_title()

    def _rvc_ready(self):
        return bool(self.rvc_models) and os.path.exists(RVC_VENV_PY)

    def _rvc_blocked(self):
        """RVC が選ばれているのに使える状態でないとき True。
        案内を出して呼び出し側に止めてもらう (落とさない)。"""
        if getattr(self, "sing_engine", "seedvc") != "rvc":
            return False
        if self._rvc_ready():
            return False
        if setup_available() and not os.path.exists(RVC_VENV_PY):
            self._mod_msg_dialog(
                "VOXFORGE",
                "RVC の実行環境がまだ入っていません。\n"
                "右上の「⚙ 設定」→「追加セットアップ」から RVC を入れると使えます")
            return True
        self._mod_msg_dialog(
            "VOXFORGE",
            "学習モデルがまだ使える状態ではありません。\n"
            "rvc_models フォルダに学習モデルを置くと使えます")
        return True

    def _set_chime(self, v):
        self.chime = bool(v)
        self.settings["chime"] = self.chime
        save_settings(self.settings)
        for cv, b in getattr(self, "chime_buttons", {}).items():
            try:
                self._chip(b, cv == self.chime)
            except Exception:
                pass  # 設定ダイアログを閉じた後の死んだチップは無視

    # ---------- モデル学習モード ----------
    def _train_env_available(self):
        """学習の実行環境 (rvc\\venv + Applio) があるかどうか。"""
        applio_core = os.path.join(os.path.dirname(BASE), "rvc",
                                   "Applio", "core.py")
        return os.path.exists(RVC_VENV_PY) and os.path.exists(applio_core)

    def _set_train_gender(self, v):
        self.train_gender = v if v in ("female", "male") else "female"
        self.settings["train_gender"] = self.train_gender
        save_settings(self.settings)
        for gv, b in getattr(self, "train_gender_buttons", {}).items():
            self._chip(b, gv == self.train_gender)

    def _set_train_epochs(self, v):
        try:
            v = int(v)
        except Exception:
            v = 150
        self.train_epochs = v if v in (100, 150) else 150
        self.settings["train_epochs"] = self.train_epochs
        save_settings(self.settings)
        for ev, b in getattr(self, "train_epochs_buttons", {}).items():
            self._chip(b, ev == self.train_epochs)

    def _refresh_train_note(self):
        """学習パネルの案内文を、環境の有無で切り替える。
        環境があるときは性別選択の意味 (読み上げの土台) を案内する。"""
        note = getattr(self, "train_note", None)
        if note is None:
            return
        try:
            if self._train_env_available():
                note.configure(
                    text="読み上げのときの声の土台が、選んだ性別に合う方になります（女性→女の子の声／男性→男の人の声）")
            else:
                note.configure(
                    text="学習の実行環境が見つかりません（この PC では学習できません）")
        except Exception:
            pass
        # 学習モードで素材が既に選ばれていたらチェックも回す (v1.6.6)
        if getattr(self, "mode", "") == "train" \
                and getattr(self, "input_path", None) \
                and getattr(self, "_material_path", "") != self.input_path:
            self._material_check_start(self.input_path,
                                       self._probe_token)

    # ---------- 設定プリセット ----------
    def _preset_snapshot(self):
        """今の設定一式 (モード＋主な設定) をプリセット用に写す。"""
        return {"mode": self.mode, "format": self.fmt,
                "accomp_key_mode": self.accomp_key_mode,
                "sep_echo": self.sep_echo,
                "sep_backing": self.sep_backing,
                "vc_source": self.vc_source,
                "vc_trim": self.vc_trim, "vc_steps": self.vc_steps,
                "whisper": self.whisper,
                "vc_keyauto": self.vc_keyauto, "vc_clean": self.vc_clean,
                "sing_engine": self.sing_engine,
                "rvc_model": self.rvc_model,
                "chime": self.chime}

    def _store_presets(self):
        self.settings["presets"] = self.presets
        save_settings(self.settings)
        self._rebuild_preset_chips()

    def _rebuild_preset_chips(self):
        for b in getattr(self, "preset_buttons", {}).values():
            b.destroy()
        self.preset_buttons = {}
        if getattr(self, "preset_hint", None) is not None:
            try:
                self.preset_hint.destroy()
            except Exception:
                pass
            self.preset_hint = None
        if not self.presets:
            self.preset_hint = self._label(
                self.preset_chips,
                "「＋保存」で今の設定（モード＋主な設定）を覚えられます",
                11, "normal", SUB)
            self.preset_hint.pack(anchor="w")
        for i, p in enumerate(self.presets):
            b = ctk.CTkButton(self.preset_chips, text=p["name"], width=104, corner_radius=16,
                              height=36, border_width=2,
                              command=lambda n=p["name"]:
                              self._apply_preset(n))
            b.grid(row=i // 4, column=i % 4, padx=3, pady=3)
            self.preset_buttons[p["name"]] = b
            self.fonts.append((b, 13, "bold"))
            self._chip(b, p["name"] == self.preset_sel)
        try:
            self.preset_del_btn.configure(
                state="normal" if self.preset_sel else "disabled")
        except Exception:
            pass
        self._apply_text_size()

    def _save_preset(self):
        dlg = ctk.CTkInputDialog(text="プリセットの名前を入れてね",
                                 title="設定プリセットの保存")
        name = dlg.get_input()
        if name is None:
            return
        name = name.strip()[:12]
        if not name:
            return
        if len(self.presets) >= 4 and \
                name not in [p["name"] for p in self.presets]:
            self._mod_msg_dialog(
                "VOXFORGE",
                "プリセットは4つまでです。いらないものを削除してから保存してね")
            return
        data = self._preset_snapshot()
        for p in self.presets:
            if p["name"] == name:
                p["data"] = data
                break
        else:
            self.presets.append({"name": name, "data": data})
        self.preset_sel = name
        self._store_presets()
        self._mod_msg_dialog("VOXFORGE", f"「{name}」を保存しました")

    def _apply_preset(self, name):
        p = next((x for x in self.presets if x["name"] == name), None)
        if not p:
            return
        d = p["data"]
        self.preset_sel = name
        if d.get("vc_source") in ("song", "own"):
            self._set_vc_source(d["vc_source"])
        if "vc_trim" in d:
            self._set_vc_trim(bool(d["vc_trim"]))
        if d.get("vc_steps") in (15, 25, 35):
            self._set_vc_steps(int(d["vc_steps"]))
        if d.get("whisper") in ("normal", "high"):
            self._set_whisper(d["whisper"])
        if "vc_keyauto" in d:
            self._set_vc_keyauto(bool(d["vc_keyauto"]))
        if "vc_clean" in d:
            self._set_vc_clean(bool(d["vc_clean"]))
        if d.get("sing_engine") in ("seedvc", "rvc"):
            self._set_sing_engine(d["sing_engine"])
        if d.get("rvc_model"):
            self._set_rvc_model(str(d["rvc_model"]))
        if "chime" in d:
            self._set_chime(bool(d["chime"]))
        if d.get("accomp_key_mode") in ("keep", "auto"):
            self._set_accomp_key_mode(d["accomp_key_mode"])
        if d.get("sep_echo") in (0, 1, 2):
            self._set_sep_echo(d["sep_echo"])
        if d.get("sep_backing") in (0, 1):
            self._set_sep_backing(d["sep_backing"])
        if d.get("format") in ("mp3", "wav", "flac"):
            self._set_fmt(d["format"])
        # 廃止したモード (ピアノ化など) を指す古いプリセットでも
        # 落ちないよう、現行モードに無いものは読み飛ばす
        mode = d.get("mode")
        if mode in [m[0] for m in MODES]:
            self._set_mode(mode)
        self._rebuild_preset_chips()
        self.status_label.configure(
            text=f"プリセット「{name}」を読み込みました")

    def _delete_preset(self):
        name = self.preset_sel
        if not name:
            return
        if not self._mod_confirm_dialog(
                "VOXFORGE", f"プリセット「{name}」を削除しますか？"):
            return
        self.presets = [p for p in self.presets if p["name"] != name]
        self.preset_sel = ""
        self._store_presets()
        self._mod_msg_dialog("VOXFORGE", f"「{name}」を削除しました")

    def _play_chime(self):
        """変換完了の通知音 (小さなシステム音を1回だけ)。"""
        try:
            winsound.PlaySound("SystemAsterisk",
                               winsound.SND_ALIAS | winsound.SND_ASYNC)
        except Exception:
            try:
                winsound.MessageBeep(winsound.MB_OK)
            except Exception:
                pass

    def _current_vc_ref(self):
        if self.vc_ref_sel and os.path.exists(self.vc_ref_sel):
            return self.vc_ref_sel
        return ""

    def _add_vc_ref(self):
        path = filedialog.askopenfilename(filetypes=AUDIO_EXTS)
        if not path:
            return
        dlg = ctk.CTkInputDialog(text="この声の名前を入れてね",
                                 title="声の追加")
        name = dlg.get_input()
        if name is None:
            return
        name = name.strip() or \
            os.path.splitext(os.path.basename(path))[0]
        safe = name.strip().rstrip(". ")
        for ch in '\\/:*?"<>|':
            safe = safe.replace(ch, "_")
        safe = safe or "voice"
        refdir = os.path.join(BASE, "vc_refs")
        os.makedirs(refdir, exist_ok=True)
        ext = os.path.splitext(path)[1].lower() or ".wav"
        dst = os.path.join(refdir, safe + ext)
        n = 2
        while os.path.exists(dst):
            dst = os.path.join(refdir, f"{safe}{n}{ext}")
            n += 1
        try:
            shutil.copyfile(path, dst)
        except Exception:
            self._mod_msg_dialog("VOXFORGE",
                                 "声ファイルのコピーに失敗しました")
            return
        self.vc_refs.append({"name": name, "path": dst})
        self.settings["vc_refs"] = self.vc_refs
        save_settings(self.settings)
        self._rebuild_ref_menu()
        self._set_vc_ref(dst)
        self._mod_msg_dialog("VOXFORGE", f"「{name}」を追加しました")

    def _delete_vc_ref(self):
        """選択中の登録ボイスを削除する。内蔵ずんだもん (path="") は消せない。
        消したら選択は自動でずんだもんに戻る。"""
        path = self.vc_ref_sel
        if not path:
            return
        refdir = os.path.join(BASE, "vc_refs")
        if os.path.dirname(os.path.abspath(path)) != \
                os.path.abspath(refdir):
            self._mod_msg_dialog("VOXFORGE",
                                 "登録フォルダの外のファイルは消せません")
            return
        name = next((r["name"] for r in self.vc_refs
                     if r["path"] == path), "この声")
        if not self._mod_confirm_dialog(
                "VOXFORGE",
                f"「{name}」を削除しますか？\n"
                "（内蔵の声は消えません）"):
            return
        try:
            os.remove(path)
        except Exception:
            self._mod_msg_dialog("VOXFORGE",
                                 "声ファイルを消せませんでした")
            return
        self.vc_refs = [r for r in self.vc_refs if r["path"] != path]
        self.settings["vc_refs"] = self.vc_refs
        save_settings(self.settings)
        self._rebuild_ref_menu()
        self._set_vc_ref("")
        self._mod_msg_dialog("VOXFORGE", f"「{name}」を削除しました")

    def _show_recent_outputs(self):
        try:
            files = []
            if os.path.isdir(OUTDIR):
                for f in os.listdir(OUTDIR):
                    if f.lower().endswith((".mp3", ".wav", ".flac",
                                           ".mid", ".musicxml")):
                        p = os.path.join(OUTDIR, f)
                        files.append((os.path.getmtime(p), f))
            files.sort(reverse=True)
            if files:
                lines = ["最近できたファイル："]
                for mt, f in files[:2]:
                    ts = datetime.datetime.fromtimestamp(mt).strftime(
                        "%m/%d %H:%M")
                    lines.append(f"・{f}（{ts}）")
                try:
                    recent = "\n".join(
                        f"\u30fb{f} ({ts})" for mt, f, ts in
                        [(m, n, datetime.datetime.fromtimestamp(m).strftime(
                            "%m/%d %H:%M")) for m, n in files[:3]])
                    self.recent_label.configure(text=recent)
                except Exception:
                    pass
        except Exception:
            pass

    def _set_key(self, v=None):
        # キーの高さは廃止し、手動シフトは常に0にする。
        self.key_shift = 0
        self.settings["key"] = 0
        save_settings(self.settings)
        for kv, b in getattr(self, "key_buttons", {}).items():
            self._chip(b, kv == 0)

    def _set_fmt(self, v):
        self.fmt = v
        self.settings["format"] = v
        save_settings(self.settings)
        for fv, b in self.fmt_buttons.items():
            self._chip(b, fv == v)

    # ---------- ファイル入力 ----------
    def _pick_file(self):
        paths = filedialog.askopenfilenames(filetypes=AUDIO_EXTS)
        if paths:
            self._set_inputs(list(paths))

    def _set_inputs(self, paths):
        files = [p for p in paths if os.path.isfile(p)]
        if not files:
            return
        self._set_input(files[0])
        if len(files) > 1:
            self.input_paths = files
            self.batch_total = len(files)
            self.file_label.configure(
                text=f"{_ellipsis_mid(os.path.basename(files[0]), 40)}"
                     f" Load +{len(files) - 1}",
                text_color=GREEN)

    def _update_video_out_visibility(self):
        # 隠さずブラックアウト (動画入力の時だけ選べる)
        path = getattr(self, "input_path", None) or ""
        is_video = os.path.splitext(path)[1].lower() in (
            ".mp4", ".mov", ".mkv", ".webm")
        for v, b in getattr(self, "video_out_buttons",
                            {}).items():
            try:
                if is_video:
                    b.configure(state="normal")
                    self._chip(b, v == self.video_out_mode)
                else:
                    b.configure(state="disabled",
                                fg_color="#14181D",
                                text_color="#4A5560",
                                border_color="#232A32")
            except Exception:
                pass

    def _set_input(self, path):
        self.input_path = path
        self._update_video_out_visibility()
        self.input_paths = [path]
        self.batch_queue = []
        self.batch_total = 0
        self.mix_vocal = None
        self.mix_accomp = None
        try:
            self.mixer.pack_forget()
        except Exception:
            pass
        name = _ellipsis_mid(os.path.basename(path), 44)
        self.file_label.configure(text=f"{name} Load",
                                  text_color=GREEN)
        # 長さ・形式を裏で調べてラベルに足す (軽い probe)
        self._probe_token += 1
        threading.Thread(target=self._probe_thread,
                         args=(path, self._probe_token),
                         daemon=True).start()
        if self.mode == "train":
            self._material_check_start(path, self._probe_token)

    def _probe_thread(self, path, token):
        """engine の probe モードで長さとコーデックを調べる。"""
        try:
            if not os.path.exists(VENV_PY):
                return
            r = subprocess.run(
                [VENV_PY, ENGINE, "--mode", "probe", "--input", path],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
            for line in (r.stdout or "").splitlines():
                if line.startswith("INFO "):
                    import json as _json
                    info = _json.loads(line[5:])
                    self.msg_queue.put(
                        f"__INFO__ {token}|{info.get('duration', 0)}"
                        f"|{info.get('codec', '')}")
                    return
        except Exception:
            pass

    def _setup_dnd(self):
        if not _DND:
            return
        for w in (self, self.drop_frame, self.file_label):
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                pass

    def _on_drop(self, event):
        try:
            paths = self.tk.splitlist(event.data)
        except Exception:
            paths = []
        files = []
        for p in paths:
            if os.path.isfile(p):
                files.append(p)
            elif os.path.isdir(p):
                # フォルダが落とされたら中の音声ファイルを拾う (非再帰)
                try:
                    for name in sorted(os.listdir(p)):
                        fp = os.path.join(p, name)
                        if os.path.isfile(fp) and \
                                os.path.splitext(name)[1].lower() \
                                in AUDIO_FILE_EXTS:
                            files.append(fp)
                except Exception:
                    pass
        seen = set()
        uniq = []
        for f in files:
            if f not in seen:
                seen.add(f)
                uniq.append(f)
        if uniq:
            self._set_inputs(uniq)

    # ---------- 再生 ----------
    def _ffmpeg_gui(self):
        """GUI 側で使える ffmpeg の場所 (venv の imageio-ffmpeg か vc_bin)。"""
        pat = os.path.join(BASE, "venv", "Lib", "site-packages",
                           "imageio_ffmpeg", "binaries", "ffmpeg*.exe")
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[0]
        alt = os.path.join(BASE, "vc_bin", "ffmpeg.exe")
        if os.path.exists(alt):
            return alt
        return None

    def _play(self, path, loop=False):
        """音声を鳴らす。WAV はそのまま、それ以外 (mp3/flac等) は
        winsound が直接扱えないので WAV に変換してから鳴らす。"""
        if not path:
            return
        if path.lower().endswith(".wav"):
            self._play_wav(path, loop)
        else:
            threading.Thread(target=self._transcode_and_play,
                             args=(path, loop), daemon=True).start()

    def _play_wav(self, path, loop=False):
        # 別の音が鳴り始めたらカット編集の赤ラインは消す
        # (カット編集自身の再生は直後に _cut_play_begin で再開)
        try:
            self._cut_play_clear()
        except Exception:
            pass
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
            flags = (winsound.SND_FILENAME | winsound.SND_ASYNC |
                     winsound.SND_NODEFAULT)
            if loop:
                flags |= winsound.SND_LOOP
            winsound.PlaySound(path, flags)
            self._now_playing = path
            self._set_play_btn(True)
            return True
        except Exception:
            return False

    def _transcode_and_play(self, path, loop):
        ff = self._ffmpeg_gui()
        if not ff:
            return
        try:
            workdir = os.path.join(BASE, "work", "_play")
            os.makedirs(workdir, exist_ok=True)
            tmp = os.path.join(workdir, "play_tmp.wav")
            r = subprocess.run(
                [ff, "-y", "-v", "error", "-i", path,
                 "-ac", "2", "-ar", "44100", tmp],
                capture_output=True,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
            if r.returncode == 0 and os.path.exists(tmp):
                self.msg_queue.put(
                    f"__PLAYWAV__ {tmp}|{1 if loop else 0}")
        except Exception:
            pass

    def _set_play_btn(self, playing):
        try:
            self.play_latest_btn.configure(
                text="⏹ 停止" if playing else "▶ 最新の出力を再生")
        except Exception:
            pass

    def _stop_sound(self):
        try:
            self._cut_play_token = \
                getattr(self, "_cut_play_token", 0) + 1
            self._cut_play_clear()
        except Exception:
            pass
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass
        self._now_playing = None
        self._set_play_btn(False)

    def _newest_output(self):
        """output フォルダで一番新しい音声ファイル (再生用)。"""
        try:
            best = None
            best_mt = -1.0
            if os.path.isdir(OUTDIR):
                for f in os.listdir(OUTDIR):
                    if f.lower().endswith((".mp3", ".wav", ".flac")):
                        p = os.path.join(OUTDIR, f)
                        mt = os.path.getmtime(p)
                        if mt > best_mt:
                            best_mt = mt
                            best = p
            return best
        except Exception:
            return None

    def _play_latest(self):
        """ヘッダーのボタン: 最新の出力を再生 / 再生中なら停止。"""
        if self._now_playing:
            self._stop_sound()
            return
        path = self._newest_output()
        if not path:
            self._mod_msg_dialog("VOXFORGE",
                                "まだ出力ファイルがありません")
            return
        self._play(path, loop=False)
        self.status_label.configure(
            text=f"再生中: {os.path.basename(path)}")

    def _play_vc_ref(self):
        """選んでいる参照ボイスを試聴する (内蔵ずんだもんも可)。"""
        if self._now_playing:
            self._stop_sound()
            return
        ref = self._current_vc_ref()
        if not ref:
            ref = os.path.join(BASE, "vc_ref.wav")
        if os.path.exists(ref):
            self._play(ref, loop=False)
            self.status_label.configure(text="声を試聴中")

    def _on_close(self):
        busy = []
        if getattr(self, "rt_proc", None):
            busy.append("リアルタイム変換")
        if getattr(self, "proc", None):
            busy.append("分離・歌わせる・学習の処理")
        if getattr(self, "rec_proc", None):
            busy.append("録音")
        if getattr(self, "cut_exporting", False):
            busy.append("カット編集の書き出し")
        if getattr(self, "cut_sep_proc", None):
            busy.append("カット編集の分離")
        if busy and not getattr(self, "_close_ok", False):
            self._confirm_close("と".join(busy))
            return
        self._close_ok = False
        if self.rt_proc:
            try:
                self.rt_proc.terminate()
            except Exception:
                pass
        _sep = getattr(self, "cut_sep_proc", None)
        if _sep is not None:
            # 分離子プロセスを残すと次回起動時の分離と GPU を
            # 取り合うため、アプリ終了時に必ず止める
            self._cut_sep_kill_tree(_sep.pid)
        self._stop_sound()
        self.destroy()

    def _confirm_close(self, what):
        """変換・処理・録音の最中に閉じようとしたときの確認 (MOD 風)。"""
        dlg = getattr(self, "_close_dlg", None)
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    dlg.lift()
                    dlg.focus_force()
                    return
            except Exception:
                pass
            self._close_dlg = None
        dlg = ctk.CTkToplevel(self)
        self._close_dlg = dlg
        dlg.title("VOXFORGE")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._mod_dialog_shell(dlg, "確認")
        self._label(dlg, f"今、{what}中です。", 13, "bold").pack(
            anchor="w", padx=18, pady=(14, 2))
        self._label(dlg, "ツールを閉じてもいいですか？\n"
                         "（今の処理は中断されます）",
                    12, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=18, pady=(0, 8))
        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(fill="x", padx=18, pady=(2, 14))

        def _yes():
            self._close_ok = True
            try:
                dlg.destroy()
            except Exception:
                pass
            self._on_close()

        yb = ctk.CTkButton(brow, text="閉じる", fg_color=ACCENT,
                           text_color=ACCENT_TEXT, width=110,
                           corner_radius=0, command=_yes)
        yb.pack(side="left")
        self.fonts.append((yb, 12, "bold"))
        nb = ctk.CTkButton(brow, text="やめる", fg_color=PANEL,
                           width=110, corner_radius=0,
                           border_color=BTN_BORDER, border_width=1,
                           command=dlg.destroy)
        nb.pack(side="left", padx=(10, 0))
        self.fonts.append((nb, 12, "bold"))
        dlg.geometry("440x200")
        dlg.lift()
        dlg.focus_force()
        try:
            dlg.grab_set()
        except Exception:
            pass

    # ---------- 追加セットアップ ----------
    def _open_setup(self):
        """追加セットアップのダイアログを開く。
        setup 一式のある環境 (配布版) では未導入グループを入れられる。
        無い環境では「不要です」の案内だけを出して壊れないようにする。"""
        dlg = getattr(self, "_setup_dlg", None)
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    if getattr(self, "always_on_top", False):
                        dlg.attributes("-topmost", True)
                    dlg.lift()
                    dlg.focus_force()
                    return
            except Exception:
                pass
            self._setup_dlg = None
        if (self.proc or self.rt_proc) and not self.setup_running:
            self._mod_msg_dialog("VOXFORGE",
                                "変換中は追加セットアップを開けません")
            return
        dlg = ctk.CTkToplevel(self)
        self._setup_dlg = dlg
        self._setup_ui = {}
        dlg.title("追加セットアップ")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        # 中身を作る前に中心位置へ置く (既定位置で一瞬出るのを防ぐ)。
        _setup_h = 700 if setup_available() else 185
        try:
            _setup_x = self.winfo_rootx() + \
                (self.winfo_width() - 500) // 2
            _setup_y = self.winfo_rooty() + \
                (self.winfo_height() - _setup_h) // 2
            dlg.geometry(
                f"500x{_setup_h}{_setup_x:+d}{_setup_y:+d}")
        except Exception:
            pass
        self._schedule_center_on_main(dlg)
        if THEME == "mod":
            dlg.overrideredirect(True)
            _ss = ctk.CTkFrame(dlg, fg_color=PANEL,
                               corner_radius=0, height=30)
            _ss.pack(fill="x")
            _ss.pack_propagate(False)
            _stl = self._label(_ss, "追加セットアップ", 13, "bold")
            _stl.pack(side="left", padx=(10, 0), pady=4)
            _sx = ctk.CTkButton(
                _ss, text="✕", width=30, height=22, corner_radius=0,
                fg_color=PANEL, hover_color=BORDER,
                text_color=TEXT, command=dlg.destroy)
            _sx.pack(side="right", padx=(0, 6), pady=4)
            self.fonts.append((_sx, 12, "bold"))
            _sdd = {"x": 0, "y": 0}

            def _sd_start(e):
                _sdd["x"] = e.x_root - dlg.winfo_x()
                _sdd["y"] = e.y_root - dlg.winfo_y()

            def _sd_move(e):
                dlg.geometry(
                    f"+{e.x_root - _sdd['x']}"
                    f"+{e.y_root - _sdd['y']}")

            for _w in (_ss, _stl):
                _w.bind("<Button-1>", _sd_start)
                _w.bind("<B1-Motion>", _sd_move)
            if getattr(self, "always_on_top", False):
                try:
                    dlg.attributes("-topmost", True)
                    dlg.lift()
                except Exception:
                    pass
            _sdrag = {"on": False}

            def _sd_maybe(e):
                try:
                    import customtkinter as _c
                    blocked = (_c.CTkButton, _c.CTkSlider,
                               _c.CTkEntry, _c.CTkOptionMenu,
                               _c.CTkCheckBox, _c.CTkRadioButton,
                               _c.CTkSwitch, _c.CTkTextbox,
                               _c.CTkSegmentedButton)
                    w = e.widget
                    depth = 0
                    while w is not None and depth < 8:
                        if isinstance(w, blocked):
                            return
                        w = getattr(w, "master", None)
                        depth += 1
                    _sdrag["on"] = True
                    _sd_start(e)
                except Exception:
                    pass

            def _sd_motion(e):
                if _sdrag["on"]:
                    _sd_move(e)

            def _sd_end(e):
                _sdrag["on"] = False

            dlg.bind("<Button-1>", _sd_maybe, add="+")
            dlg.bind("<B1-Motion>", _sd_motion, add="+")
            dlg.bind("<ButtonRelease-1>", _sd_end, add="+")
        else:
            self._label(dlg, "⚙ 追加セットアップ", 17,
                        "bold").pack(anchor="w", padx=18,
                                     pady=(14, 2))
        if not setup_available():
            self._label(
                dlg,
                "この環境では追加セットアップは不要です。\n"
                "すべての機能がそのまま利用できます。",
                13, "normal", SUB, wraplength=440).pack(
                anchor="w", padx=18, pady=(2, 10))
            height = 185
        else:
            self._label(
                dlg,
                "あとから入れられる機能です。入れたいものを選んでね"
                "（ダウンロードするのでネット接続が必要です）",
                12, "normal", SUB, wraplength=440).pack(
                anchor="w", padx=18, pady=(2, 8))
            for group in SETUP_GROUPS:
                card = ctk.CTkFrame(dlg, fg_color=PANEL2,
                                    border_color=BORDER, border_width=2,
                                    corner_radius=24)
                card.pack(fill="x", padx=18, pady=5)
                trow = ctk.CTkFrame(card, fg_color=PANEL2)
                trow.pack(fill="x", padx=14, pady=(10, 0))
                self._label(trow, group["title"], 15, "bold").pack(
                    side="left")
                status = self._label(trow, "", 13, "bold", SUB)
                status.pack(side="right")
                self._label(card, group["desc"], 12, "normal", SUB,
                            wraplength=430).pack(anchor="w", padx=14,
                                                 pady=(2, 0))
                fail = self._label(card, "", 11, "normal", "#ffb86b",
                                   wraplength=430)
                fail.pack(anchor="w", padx=14, pady=(2, 0))
                brow = ctk.CTkFrame(card, fg_color=PANEL2)
                brow.pack(fill="x", padx=14, pady=(4, 10))
                self._label(brow, f"必要容量: {group['size']}",
                            12, "normal", SUB).pack(side="left")
                btn = ctk.CTkButton(
                    brow, text="インストール", width=250, height=36,
                    corner_radius=18, fg_color=BLUE, text_color=ACCENT_TEXT,
                    hover_color=HOVER_BLUE,
                    font=ctk.CTkFont(size=14, weight="bold"),
                    command=lambda g=group: self._start_setup_group(g))
                btn.pack(side="right")
                self.fonts.append((btn, 14, "bold"))
                self._setup_ui[group["key"]] = {"status": status,
                                                "btn": btn,
                                                "fail": fail}
            height = 700
        self._setup_status_label = self._label(
            dlg, "", 12, "normal", SUB, wraplength=440)
        self._setup_status_label.pack(anchor="w", padx=18, pady=(8, 0))
        self._setup_bar = ctk.CTkProgressBar(
            dlg, height=14, corner_radius=7, progress_color=ACCENT,
            fg_color=BTN_BG)
        self._setup_bar.set(0)
        if setup_available():
            self._setup_bar.pack(fill="x", padx=18, pady=(4, 0))
        else:
            self._setup_status_label.pack_forget()
        btnrow = ctk.CTkFrame(dlg, fg_color=BG)
        btnrow.pack(fill="x", padx=18, pady=(12, 16))
        closeb = ctk.CTkButton(
            btnrow, text="閉じる", width=130, height=40, corner_radius=20,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=2,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=dlg.destroy)
        closeb.pack(side="right")
        self.fonts.append((closeb, 14, "bold"))
        dlg.geometry(f"500x{height}")
        try:
            dlg.grab_set()
        except Exception:
            pass
        self._refresh_setup_cards()
        if self.setup_running:
            self._poll_setup_progress()

    def _refresh_setup_cards(self):
        """カードの状態表示とボタンを、検出結果に合わせて更新する。
        状態は3つ: 導入済み / 未導入 / 一部完了・失敗あり (グループ内の
        一部の工程だけ終わっている)。一部完了のときは、終わっていない
        工程だけをやり直すボタンにする (setup_engines.ps1 が冪等で、
        完了済み工程は検出でスキップされる)。"""
        failed_steps = _setup_last_failed_steps()
        for group in SETUP_GROUPS:
            ui = self._setup_ui.get(group["key"])
            if not ui:
                continue
            try:
                flags = [_setup_step_done(s) for s in group["steps"]]
                group_failed = [s for s in group["steps"]
                                if s in failed_steps]
                if all(flags):
                    ui["status"].configure(text="導入済み",
                                           text_color=GREEN)
                    ui["btn"].configure(text="導入済み", state="disabled",
                                        fg_color=BTN_BG,
                                        text_color=SUB)
                    ui["fail"].configure(text="")
                elif any(flags):
                    ui["status"].configure(text="一部完了・失敗あり",
                                           text_color="#ffb86b")
                    if self.setup_running:
                        ui["btn"].configure(state="disabled")
                    else:
                        ui["btn"].configure(
                            text="失敗した工程だけやり直す",
                            state="normal",
                            fg_color=BLUE, text_color=ACCENT_TEXT)
                    ui["fail"].configure(
                        text=("前回失敗した工程: " + "、".join(
                            SETUP_STEP_LABELS.get(s, s)
                            for s in group_failed))
                        if group_failed else "")
                else:
                    ui["status"].configure(text="未導入",
                                           text_color="#ff6b6b")
                    if self.setup_running:
                        ui["btn"].configure(state="disabled")
                    else:
                        ui["btn"].configure(
                            text="インストール", state="normal",
                            fg_color=BLUE, text_color=ACCENT_TEXT)
                    ui["fail"].configure(
                        text=("前回失敗した工程: " + "、".join(
                            SETUP_STEP_LABELS.get(s, s)
                            for s in group_failed))
                        if group_failed else "")
            except Exception:
                pass

    def _start_setup_group(self, group):
        if self.proc:
            self._mod_msg_dialog(
                "VOXFORGE",
                "変換中は追加セットアップを実行できません")
            return
        if self.setup_running:
            return
        steps = [s for s in group["steps"] if not _setup_step_done(s)]
        # RVC の環境構築には Python が要るので、未完了なら先に入れる
        if group["key"] == "rvc" and not _setup_step_done("python") \
                and "python" not in steps:
            steps = ["python"] + steps
        # キャラクター歌唱 (Seed-VC) は Python に加えて、vc_bin が
        # 分離エンジン側 venv の ffmpeg を流用するので venv も要る
        if group["key"] == "seedvc":
            for pre in ("venv", "python"):
                if not _setup_step_done(pre) and pre not in steps:
                    steps = [pre] + steps
        if not steps:
            self._refresh_setup_cards()
            return
        partial = any(_setup_step_done(s) for s in group["steps"])
        if partial:
            confirm = (f"「{group['title']}」の、終わっていない工程だけを"
                       "やり直します。\n"
                       f"必要容量: {group['size']}（残りの分だけ）\n"
                       "ダウンロードしながら構築するので、時間と通信量が"
                       "かかります。はじめますか？")
        else:
            confirm = (f"「{group['title']}」を入れます。\n"
                       f"必要容量: {group['size']}\n"
                       "ダウンロードしながら構築するので、時間と通信量が"
                       "かかります。はじめますか？")
        if not self._mod_confirm_dialog("VOXFORGE", confirm):
            return
        self.setup_running = True
        self._setup_run = {"group": group, "steps": steps, "idx": 0,
                           "step": steps[0],
                           "step_started": time.time(),
                           "failed": None, "finished": False,
                           "reported": False}
        self._refresh_setup_cards()
        try:
            self._setup_bar.set(0)
            self._setup_status_label.configure(
                text="セットアップをはじめます…")
        except Exception:
            pass
        threading.Thread(target=self._run_setup_steps,
                         daemon=True).start()
        self._poll_setup_progress()

    def _run_setup_steps(self):
        """setup_engines.ps1 を工程ごとに隠し実行する (ワーカースレッド)。
        インストーラーと同じ -Step 単独実行モードを使い、成否は
        終了コード (0=成功) で判定する。"""
        run = self._setup_run
        ps = os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"),
            "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        failed = None
        for i, step in enumerate(run["steps"]):
            run["idx"] = i
            run["step"] = step
            run["step_started"] = time.time()
            try:
                if os.path.exists(SETUP_PROGRESS_PATH):
                    os.remove(SETUP_PROGRESS_PATH)
            except Exception:
                pass
            cmd = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-WindowStyle", "Hidden", "-File", SETUP_SCRIPT,
                   "-Root", SETUP_ROOT, "-Components", "engine,seedvc,rvc,vbcable,roformer",
                   "-Step", step, "-NoPause"]
            try:
                rc = subprocess.run(
                    cmd, creationflags=subprocess.CREATE_NO_WINDOW
                ).returncode
            except Exception:
                rc = 1
            if rc != 0:
                failed = step
                break
        run["failed"] = failed
        run["finished"] = True
        self.setup_running = False

    def _poll_setup_progress(self):
        """progress.txt と経過時間からダイアログの進捗表示を更新する。
        ダウンロード中は GB と %、pip 工程は経過秒数を出す
        (インストーラーの表示と同じ考え方)。"""
        dlg = self._setup_dlg
        if dlg is None:
            return
        try:
            if not dlg.winfo_exists():
                return
        except Exception:
            return
        run = self._setup_run
        if run is None:
            return
        if run["finished"]:
            if not run["reported"]:
                run["reported"] = True
                self._finish_setup_ui(run)
            return
        try:
            total = max(1, len(run["steps"]))
            idx = run["idx"]
            label = SETUP_STEP_LABELS.get(run["step"], run["step"])
            text = None
            frac = 0.0
            try:
                with open(SETUP_PROGRESS_PATH, encoding="utf-8",
                          errors="ignore") as f:
                    lines = f.read().splitlines()
                if len(lines) >= 4 and lines[0].strip() == "dl":
                    cur_kb = int(lines[1])
                    tot_kb = int(lines[2])
                    fname = lines[3].strip()
                    if tot_kb > 0:
                        frac = min(1.0, cur_kb / tot_kb)
                        text = (f"{label}（{idx + 1} / {total}）\n"
                                f"{fname}: {_fmt_kb(cur_kb)} / "
                                f"{_fmt_kb(tot_kb)}"
                                f"（{int(frac * 100)}%）")
                    else:
                        text = (f"{label}（{idx + 1} / {total}）\n"
                                f"{fname}: {_fmt_kb(cur_kb)} "
                                "ダウンロード済み")
            except Exception:
                text = None
            if text is None:
                elapsed = int(time.time() - run["step_started"])
                text = (f"{label}（{idx + 1} / {total}）を実行中…"
                        f"（{elapsed} 秒経過）")
            self._setup_status_label.configure(text=text)
            self._setup_bar.set((idx + frac) / total)
        except Exception:
            pass
        dlg.after(700, self._poll_setup_progress)

    def _refresh_env_status(self):
        """ヘッダーの状態ドットを最新の検出結果に合わせる。"""
        colors = {"done": GREEN, "partial": STATUS_ORANGE,
                  "none": STATUS_RED}
        for key, lbl in getattr(self, "env_status_labels",
                                {}).items():
            group = next((g for g in SETUP_GROUPS
                          if g["key"] == key), None)
            if group is None:
                continue
            try:
                st = _setup_group_state(group)
            except Exception:
                st = "none"
            try:
                lbl.configure(text_color=colors[st])
            except Exception:
                pass

    def _finish_setup_ui(self, run):
        """セットアップ終了後のダイアログ表示と、歌わせる側の再検出。"""
        group = run["group"]
        failed = run["failed"]
        self._refresh_setup_cards()
        self._refresh_env_status()
        # RVC が入ったら学習モデルの一覧と案内文も最新にする
        self.rvc_models = scan_rvc_models()
        if not self.rvc_model and self.rvc_models:
            self.rvc_model = self.rvc_models[0]["name"]
        self._rebuild_rvc_menu()
        self._refresh_train_note()
        try:
            if failed is None:
                self._setup_bar.set(1)
                self._setup_status_label.configure(
                    text=f"「{group['title']}」のセットアップが"
                         "完了しました！")
            else:
                label = SETUP_STEP_LABELS.get(failed, failed)
                self._setup_status_label.configure(
                    text=f"「{label}」で失敗しました。\n"
                         f"ログ: {SETUP_LOG_PATH}\n"
                         "ボタンから、失敗した工程だけをやり直せます")
        except Exception:
            pass

    # ---------- ジョブ実行 ----------
    # ---------- ジョブキュー (v2.4.0) ----------
    def _queue_refresh_label(self):
        try:
            n = len(getattr(self, "job_queue", []))
            self.queue_label.configure(
                text=f"キュー {n}件" if n else "")
        except Exception:
            pass

    def _queue_label_for_current(self):
        base = os.path.basename(self.input_path or "")
        if self.mode == "train":
            return f"学習：{getattr(self, 'train_name', '')}"
        if self.mode == "zunda":
            if self.sing_engine == "rvc":
                return f"歌わせる：{base}（{self.rvc_model}）"
            return f"歌わせる：{base}"
        if self.mode == "separate":
            return f"分離：{base}"
        return base

    def _enqueue_current(self):
        if self.mode in ("realtime", "record", "settings", "cut"):
            self._mod_msg_dialog(
                "VOXFORGE",
                "キューに入れられるのは音声分離・歌わせる・学習だけです")
            return
        if not self.input_path:
            self._mod_msg_dialog("VOXFORGE", "先にファイルを選んでね")
            return
        cmd = self._build_main_cmd()
        if cmd is None:
            return
        self.job_queue.append(
            {"cmd": cmd, "label": self._queue_label_for_current(),
             "mode": self.mode})
        self._queue_refresh_label()
        self.status_label.configure(
            text=f"キューに入れました（{len(self.job_queue)}件待ち）")
        if not self.proc:
            self._queue_next()

    def _queue_next(self):
        if self.proc or not getattr(self, "job_queue", None):
            return
        entry = self.job_queue.pop(0)
        self._queue_current = entry
        self._queue_refresh_label()
        if self._launch(entry["cmd"], "main"):
            try:
                self.start_btn.configure(state="disabled",
                                         text="変換中…")
            except Exception:
                pass
            self.progress.set(0)
            self.status_label.configure(
                text=f"キューの処理中：{entry['label']}"
                     f"（残り{len(self.job_queue)}件）")
        else:
            self._queue_current = None

    def _show_queue_dialog(self):
        dlg = ctk.CTkToplevel(self)
        dlg.title("キュー")
        dlg.geometry("440x360")
        self._mod_dialog_shell(dlg, "キュー")
        body = ctk.CTkFrame(dlg, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=14, pady=(8, 4))
        qlines = []
        cur = getattr(self, "_queue_current", None)
        if cur:
            qlines.append("処理中：" + cur["label"])
        for i, e in enumerate(getattr(self, "job_queue", []), 1):
            qlines.append(f"{i}. {e['label']}")
        tb = ctk.CTkTextbox(body, wrap="word", fg_color=ENTRY_BG,
                            text_color=TEXT, corner_radius=0)
        tb.pack(fill="both", expand=True)
        tb.insert("1.0", "\n".join(qlines) if qlines
                  else "キューは空です")
        tb.configure(state="disabled")
        brow = ctk.CTkFrame(dlg, fg_color="transparent")
        brow.pack(fill="x", padx=14, pady=(4, 12))

        def _clear():
            self.job_queue = []
            self._queue_refresh_label()
            try:
                dlg.destroy()
            except Exception:
                pass
        ctk.CTkButton(
            brow, text="全部消す", width=100, height=28, corner_radius=0,
            fg_color=BTN_BG, border_color=BTN_BORDER, border_width=1,
            command=_clear).pack(side="left")
        ctk.CTkButton(
            brow, text="閉じる", width=100, height=28, corner_radius=0,
            fg_color=ACCENT, hover_color=HOVER_BLUE,
            text_color=ACCENT_TEXT,
            command=dlg.destroy).pack(side="right")
        dlg.lift()
        dlg.focus_force()

    def _launch(self, cmd, kind):
        if self.proc:
            return False
        if getattr(self, "cut_sep_proc", None):
            self._mod_msg_dialog(
                "VOXFORGE",
                "カット編集で分離中です。終わるまで待ってね")
            return False
        if getattr(self, "setup_running", False):
            self._mod_msg_dialog(
                "VOXFORGE",
                "追加セットアップ中は変換できません。終わるまで待ってね")
            return False
        if not os.path.exists(VENV_PY):
            self._mod_msg_dialog("VOXFORGE",
                                 "変換エンジンが見つかりません（venv）")
            return False
        self.job_kind = kind
        try:
            self.job_report_btn.pack_forget()
        except Exception:
            pass
        self.job_done_paths = []
        self.job_error = False
        self.job_started = time.time()
        self.last_failed = None
        try:
            self.retry_btn.pack_forget()
        except Exception:
            pass
        if kind in ("main", "vcprev", "vcmp", "tts", "cleanmat"):
            try:
                self.cancel_btn.configure(state="normal")
            except Exception:
                pass
        threading.Thread(target=self._run_engine, args=(cmd,),
                         daemon=True).start()
        return True

    def _cancel_job(self):
        """実行中の変換をプロセスツリーごと止める (VC の子プロセスも)。"""
        proc = self.proc
        if not proc:
            return
        self.batch_queue = []
        self.batch_total = 0
        self.job_queue = []
        self._queue_current = None
        self._queue_refresh_label()
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           creationflags=subprocess.CREATE_NO_WINDOW,
                           capture_output=True, timeout=15)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        self.status_label.configure(text="変換をやめました")

    def _retry(self):
        """エラーになった変換を、同じファイル・同じ設定でもう一度。"""
        kind = self.last_failed
        self.last_failed = None
        try:
            self.retry_btn.pack_forget()
        except Exception:
            pass
        if self.proc:
            return
        if kind == "vcprev":
            self._vc_preview()
        elif kind == "tts":
            self._start_tts()
        else:
            self._start()

    def _settings_args(self):
        # キーの高さは廃止したため、手動シフトは常に0。
        return ["--key", "0"]

    def _start(self):
        if self.mode == "settings":
            return
        if self.mode == "realtime":
            if self.rt_proc:
                self._rt_stop()
            else:
                self._rt_start()
            return
        if self.mode == "record":
            if self.rec_proc:
                self._rec_stop()
            else:
                self._rec_start()
            return
        if self.proc:
            return
        if not self.input_path:
            self._mod_msg_dialog("VOXFORGE", "先にファイルを選んでね")
            return
        if self.mode == "train":
            # 学習は素材1つだけ使う (まとめて変換はしない)
            self.batch_queue = []
            self.batch_total = 0
            self._launch_main()
            return
        if len(self.input_paths) > 1:
            self.batch_queue = list(self.input_paths[1:])
            self.batch_total = len(self.input_paths)
        else:
            self.batch_queue = []
            self.batch_total = 0
        self._launch_main()

    def _clean_then_train(self):
        """項目1: 素材をクリーニングしてから、その素材で学習を始める。
        クリーニングは engine の clean_material モードで実行し、
        終わったら入力をクリーニング版に差し替えて学習を開始する
        (ジョブの直列化は通常の _launch の仕組みに従う)。"""
        if self.proc:
            self._mod_msg_dialog(
                "VOXFORGE", "いま別の処理中です。終わってから押してね")
            return
        if not self.input_path:
            self._mod_msg_dialog("VOXFORGE", "先にファイルを選んでね")
            return
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", "clean_material",
               "--format", self.fmt, "--outdir", OUTDIR]
        self._pending_clean_train = True
        if self._launch(cmd, "cleanmat"):
            try:
                self.start_btn.configure(state="disabled",
                                         text="処理中…")
            except Exception:
                pass
            self.progress.set(0)
            self.result_label.configure(text="")
            self.status_label.configure(
                text="素材をきれいにしています…")
        else:
            self._pending_clean_train = False

    def _on_clean_material_done(self):
        """素材クリーニングの完了処理: 入力をクリーニング版へ
        差し替えて素材チェックをやり直し、そのまま学習を開始する。"""
        pending = getattr(self, "_pending_clean_train", False)
        self._pending_clean_train = False
        if self.job_error or not self.job_done_paths:
            return
        cleaned = self.job_done_paths[-1]
        if not os.path.exists(cleaned):
            return
        self._set_input(cleaned)
        self._show_recent_outputs()
        self.status_label.configure(
            text="素材をきれいにしました。このまま学習をはじめます")
        if pending:
            self.after(1200, self._launch_train)

    def _train_cmd(self):
        """モデル学習の開始: 環境とモデル名を確かめてから engine を回す。
        同名モデルがあるときは上書き確認を出す (勝手に消さない)。"""
        if not self._train_env_available():
            self._mod_msg_dialog(
                "VOXFORGE",
                "学習の実行環境が見つかりません（この PC では学習できません）")
            return None
        name = self.train_name_entry.get().strip()
        if not name:
            self._mod_msg_dialog("VOXFORGE",
                                "モデルの名前を入れてね")
            return None
        if len(name) > 40 or \
                re.search(r'[/:*?"<>|]', name) or \
                "\\" in name or \
                name[-1] in ". " or \
                name.split(".")[0].upper() in (
                    "CON", "PRN", "AUX", "NUL") or \
                re.match(r"^(COM|LPT)[1-9]$",
                         name.split(".")[0].upper()):
            self._mod_msg_dialog(
                "VOXFORGE",
                "モデルの名前は40文字までにしてね。"
                "ファイル名に使えない文字 "
                "( \\ / : * ? \" < > | ) は使えません")
            return None
        self.train_name = name
        if self.material_warnings \
                and self._material_path == self.input_path:
            if not self._mod_confirm_dialog(
                    "VOXFORGE",
                    "素材チェックで気になる点があります。\n・"
                    + "\n・".join(self.material_warnings)
                    + "\n\nこのまま学習しますか？"):
                return None
        overwrite = 0
        applio_logs = os.path.join(os.path.dirname(BASE), "rvc",
                                   "Applio", "logs",
                                   train_internal_id(name))
        if name in [m["name"] for m in scan_rvc_models()] \
                or os.path.isdir(applio_logs):
            if not self._mod_confirm_dialog(
                    "VOXFORGE",
                    f"「{name}」という名前のモデルがもうあります。\n"
                    "消して新しく学習し直しますか？"):
                return None
            overwrite = 1
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", "train_rvc",
               "--format", self.fmt, "--outdir", OUTDIR,
               "--train-name", name,
               "--train-gender", self.train_gender,
               "--train-epochs", str(self.train_epochs),
               "--train-overwrite", str(overwrite)]
        return cmd

    def _launch_train(self):
        """モデル学習の開始 (検証とコマンド組み立ては _train_cmd)。"""
        cmd = self._train_cmd()
        if cmd is None:
            return
        if self._launch(cmd, "main"):
            self.start_btn.configure(state="disabled", text="学習中…")
            self.progress.set(0)
            self.result_label.configure(text="")
            _rr = getattr(self, "result_row", None)
            if _rr is not None and _rr.winfo_manager():
                _rr.pack_forget()
            self.status_label.configure(text="学習をはじめます…")

    def _build_main_cmd(self):
        """現在のモード・設定からエンジンコマンドを組み立てる。
        検証で止まる場合は None。学習は _train_cmd が担当。"""
        if self.mode == "train":
            return self._train_cmd()
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", self.mode,
               "--format", self.fmt, "--outdir", OUTDIR,
               "--shifts", self.sep_shifts,
               "--sep-engine", self.sep_engine,
               "--sep-roformer-model",
               self.sep_roformer_model] + self._settings_args()
        if self.mode == "separate":
            cmd += ["--stems", self.sep_stems,
                    "--sep-echo", str(self.sep_echo),
                    "--sep-backing", str(self.sep_backing)]
        if self.mode == "zunda":
            if self.sing_engine == "rvc" and self._rvc_blocked():
                return None
            cmd += ["--vc-source", self.vc_source,
                    "--vc-trim", "1" if self.vc_trim else "0",
                    "--vc-steps", str(self.vc_steps),
                    "--vc-keyauto", "1" if self.vc_keyauto else "0",
                    "--vc-clean", "1" if self.vc_clean else "0",
                    "--vc-preclean",
                    "1" if self.vc_preclean else "0",
                    "--accomp-key-mode", self.accomp_key_mode,
                    "--vc-name", self._current_vc_name(),
                    "--whisper", self.whisper]
            if self.sing_engine == "rvc":
                cmd += ["--zunda-engine", "rvc",
                        "--rvc-model", self.rvc_model]
            else:
                ref = self._current_vc_ref()
                if ref:
                    cmd += ["--vc-ref", ref]
        return cmd

    def _launch_main(self):
        os.makedirs(OUTDIR, exist_ok=True)
        self._stop_sound()
        if self.mode == "train":
            self._launch_train()
            return
        cmd = self._build_main_cmd()
        if cmd is None:
            return
        if self._launch(cmd, "main"):
            self.start_btn.configure(state="disabled", text="変換中…")
            self.progress.set(0)
            self.result_label.configure(text="")
            _rr = getattr(self, "result_row", None)
            if _rr is not None and _rr.winfo_manager():
                _rr.pack_forget()
            if self.batch_total:
                idx = self.batch_total - len(self.batch_queue)
                self.batch_index = idx
                self.status_label.configure(
                    text=f"開始しています…（{idx}/{self.batch_total}件目）")
            else:
                self.batch_index = 0
                self.status_label.configure(text="開始しています…")

    def _vc_preview(self):
        """ずんだもん化の試聴: 冒頭30秒だけ声質変換して鳴らす。"""
        if self.proc:
            return
        if not self.input_path:
            self._mod_msg_dialog("VOXFORGE", "先にファイルを選んでね")
            return
        if self.sing_engine == "rvc" and self._rvc_blocked():
            return
        os.makedirs(OUTDIR, exist_ok=True)
        self._stop_sound()
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", "zunda",
               "--format", self.fmt, "--outdir", OUTDIR,
               "--shifts", self.sep_shifts,
               "--sep-engine", self.sep_engine,
               "--sep-roformer-model", self.sep_roformer_model,
               "--vc-source", self.vc_source,
               "--vc-trim", "1" if self.vc_trim else "0",
               "--vc-steps", str(self.vc_steps),
               "--vc-keyauto", "1" if self.vc_keyauto else "0",
               "--vc-clean", "1" if self.vc_clean else "0",
               "--vc-preclean", "1" if self.vc_preclean else "0",
               "--accomp-key-mode", self.accomp_key_mode,
               "--vc-name", self._current_vc_name(),
               "--preview-sec", "30"] + self._settings_args()
        if self.sing_engine == "rvc":
            cmd += ["--zunda-engine", "rvc",
                    "--rvc-model", self.rvc_model]
        else:
            ref = self._current_vc_ref()
            if ref:
                cmd += ["--vc-ref", ref]
        if self._launch(cmd, "vcprev"):
            self.status_label.configure(text="冒頭30秒を変換しています…")
            self.progress.set(0)

    def _start_tts(self):
        """テキスト読み上げ: 書いた文章を学習モデルの声で読み上げ、
        できたら自動で再生する。"""
        if self.proc:
            return
        if getattr(self, "sing_engine", "seedvc") != "rvc":
            return
        if self._rvc_blocked():
            return
        if not voicevox_available():
            self._mod_msg_dialog(
                "VOXFORGE",
                "読み上げ用の音声エンジン（VOICEVOX）が見つかりません")
            return
        text = self.tts_box.get("1.0", "end").strip()
        if not text:
            self._mod_msg_dialog("VOXFORGE",
                                "読み上げる文章を書いてね")
            return
        if len(text) > 2000:
            self._mod_msg_dialog(
                "VOXFORGE",
                "文章が長すぎます。2000文字までに分けて読み上げてね")
            return
        self.settings["tts_text"] = text
        save_settings(self.settings)
        os.makedirs(OUTDIR, exist_ok=True)
        self._stop_sound()
        tdir = os.path.join(BASE, "work", "tts_rvc")
        os.makedirs(tdir, exist_ok=True)
        tpath = os.path.join(tdir, "tts_text.txt")
        with open(tpath, "w", encoding="utf-8") as f:
            f.write(text)
        cmd = [VENV_PY, ENGINE, "--mode", "tts_rvc",
               "--format", self.fmt, "--outdir", OUTDIR,
               "--rvc-model", self.rvc_model,
               "--tts-text-file", tpath]
        if self._launch(cmd, "tts"):
            self.tts_btn.configure(state="disabled", text="読み上げ中…")
            self.status_label.configure(text="読み上げを作っています…")
            self.progress.set(0)

    # ---------- 声の聴き比べ ----------
    def _voice_choices(self):
        """聴き比べ用の声一覧 [{"label","name","path"}] を返す。
        label は表示用 (重なる登録声には「（登録）」付き)、
        name は出力ファイル名用 (登録名そのまま)。"""
        raw = {"": "ずんだもん"}
        for r in self.builtin_refs:
            raw[r["path"]] = r["name"]
        for r in self.vc_refs:
            raw[r["path"]] = r["name"]
        return [{"label": lb, "name": raw.get(p, lb), "path": p}
                for lb, p in self._ref_options()]

    def _open_compare(self):
        if self.proc:
            self._mod_msg_dialog("VOXFORGE",
                                "変換中は聴き比べできません")
            return
        if not self.input_path:
            self._mod_msg_dialog("VOXFORGE", "先にファイルを選んでね")
            return
        choices = self._voice_choices()
        if len(choices) < 2:
            self._mod_msg_dialog("VOXFORGE",
                                "聴き比べには声が2つ以上必要です")
            return
        dlg = ctk.CTkToplevel(self)
        dlg.title("声を聴き比べ")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._schedule_center_on_main(dlg)
        self._label(dlg, "どの声で聴き比べる？", 16, "bold").pack(
            anchor="w", padx=18, pady=(14, 2))
        self._label(dlg,
                    "冒頭30秒を、選んだ声で順番に変換します（声の数だけ時間がかかります）",
                    12, "normal", SUB, wraplength=440).pack(
            anchor="w", padx=18, pady=(0, 8))
        vars_ = {}
        cur_label = next((lb for lb, p in self._ref_options()
                          if p == self.vc_ref_sel), "ずんだもん")
        defaults = {cur_label, "ずんだもん"}
        if len(defaults) < 2:
            for c in choices:
                if c["label"] not in defaults:
                    defaults.add(c["label"])
                    break
        for c in choices:
            v = tk.BooleanVar(value=c["label"] in defaults)
            vars_[c["label"]] = v
            cb = ctk.CTkCheckBox(
                dlg, text=c["label"], variable=v,
                font=ctk.CTkFont(size=14),
                fg_color=ACCENT, hover_color=HOVER_BLUE,
                text_color=TEXT, corner_radius=8)
            cb.pack(anchor="w", padx=22, pady=3)
        btnrow = ctk.CTkFrame(dlg, fg_color=BG)
        btnrow.pack(fill="x", padx=18, pady=(12, 16))
        startb = ctk.CTkButton(
            btnrow, text="聴き比べスタート", width=190, height=42,
            fg_color=BLUE, text_color=ACCENT_TEXT, hover_color=HOVER_BLUE,
            corner_radius=20, font=ctk.CTkFont(size=15, weight="bold"),
            command=lambda: self._start_compare(dlg, choices, vars_))
        startb.pack(side="left")
        self.fonts.append((startb, 15, "bold"))
        cancelb = ctk.CTkButton(
            btnrow, text="やめる", width=110, height=42,
            corner_radius=20, fg_color=BTN_BG,
            border_color=BTN_BORDER, border_width=2,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=dlg.destroy)
        cancelb.pack(side="left", padx=(8, 0))
        self.fonts.append((cancelb, 15, "bold"))
        dlg.geometry("500x" + str(196 + 34 * len(choices)))
        try:
            dlg.grab_set()
        except Exception:
            pass

    def _start_compare(self, dlg, choices, vars_):
        picked = [c for c in choices if vars_[c["label"]].get()]
        if len(picked) < 2:
            self._mod_msg_dialog("VOXFORGE", "声を2つ以上選んでね",
                                parent=dlg)
            return
        try:
            dlg.destroy()
        except Exception:
            pass
        if self.proc:
            return
        os.makedirs(OUTDIR, exist_ok=True)
        self._stop_sound()
        cfg = {"items": [{"name": c["name"], "ref": c["path"],
                          "steps": self.vc_steps} for c in picked],
               "source": self.vc_source,
               "trim": 1 if self.vc_trim else 0,
               "clean": 1 if self.vc_clean else 0,
               "keyauto": 1 if self.vc_keyauto else 0,
               "shifts": int(self.sep_shifts)}
        cdir = os.path.join(BASE, "work", "_compare")
        os.makedirs(cdir, exist_ok=True)
        cpath = os.path.join(cdir, "compare.json")
        try:
            with open(cpath, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False)
        except Exception:
            self._mod_msg_dialog("VOXFORGE",
                                 "聴き比べの準備に失敗しました")
            return
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", "vc_compare",
               "--format", self.fmt, "--outdir", OUTDIR,
               "--compare-json", cpath]
        if self._launch(cmd, "vcmp"):
            try:
                self.compare_btn.configure(state="disabled")
            except Exception:
                pass
            self._show_compare_results([])
            self.status_label.configure(
                text=f"聴き比べをはじめます（{len(picked)}つの声）")
            self.progress.set(0)

    def _show_compare_results(self, paths):
        """聴き比べの結果一覧 (▶ ボタン付き) を歌わせるパネルに出す。"""
        for w in getattr(self, "compare_rows", []):
            try:
                w.destroy()
            except Exception:
                pass
        self.compare_rows = []
        if not paths:
            return
        head = self._label(self.compare_results,
                           "聴き比べの結果（▶で再生）", 12, "bold", SUB)
        head.pack(anchor="w", pady=(2, 2))
        self.compare_rows.append(head)
        for p in paths:
            row = ctk.CTkFrame(self.compare_results, fg_color=PANEL2)
            row.pack(fill="x", pady=2)
            self.compare_rows.append(row)
            b = ctk.CTkButton(
                row, text="▶", width=52, height=32, corner_radius=16,
                fg_color=BLUE, text_color=ACCENT_TEXT,
                hover_color=HOVER_BLUE,
                font=ctk.CTkFont(size=13, weight="bold"),
                command=lambda pp=p: self._play(pp, loop=False))
            b.pack(side="left")
            self.fonts.append((b, 13, "bold"))
            lb = self._label(row,
                             _ellipsis_mid(os.path.basename(p), 34),
                             12, "normal", TEXT)
            lb.pack(side="left", padx=(8, 0))

    def _load_recognized_lyrics(self):
        if not self.input_path:
            self._mod_msg_dialog("VOXFORGE", "先にファイルを選んでね")
            return
        stem = os.path.splitext(os.path.basename(self.input_path))[0]
        stem = stem.strip().rstrip(". ")
        for ch in '\\/:*?"<>|':
            stem = stem.replace(ch, "_")
        path = os.path.join(OUTDIR, f"{stem}_ずんだもん歌詞.txt")
        if not os.path.exists(path):
            self._mod_msg_dialog(
                "VOXFORGE",
                "この曲の聞き取り歌詞はまだないよ。歌詞なしで1回変換すると作られます")
            return
        try:
            text = open(path, encoding="utf-8").read()
        except Exception:
            self._mod_msg_dialog("VOXFORGE", "歌詞ファイルを読み込めませんでした")
            return
        self.lyrics_box.delete("1.0", "end")
        self.lyrics_box.insert("1.0", text)

    def _clear_lyrics(self):
        self.lyrics_box.delete("1.0", "end")
        self.settings["lyrics"] = ""
        save_settings(self.settings)

    def _preview(self):
        if self.proc:
            return
        if self.mode == "separate":
            self._sep_preview()
            return
        self._mod_msg_dialog(
            "VOXFORGE",
            "試聴は「声と音楽を分ける」のときに使えます")

    def _sep_preview(self):
        """分離モードの試聴: 冒頭30秒を仮分離してミキサーで試せるようにする。"""
        if not self.input_path:
            self._mod_msg_dialog("VOXFORGE", "先にファイルを選んでね")
            return
        stem = os.path.splitext(os.path.basename(self.input_path))[0]
        # engine 側の safe_stem と揃える
        stem = stem.strip().rstrip(". ")
        for ch in '\\/:*?"<>|':
            stem = stem.replace(ch, "_")
        track = os.path.join(BASE, "work", stem, "sep_preview",
                             "htdemucs", "preview_src")
        vocals = os.path.join(track, "vocals.wav")
        accomp = os.path.join(track, "no_vocals.wav")
        if os.path.exists(vocals) and os.path.exists(accomp):
            self.mix_vocal, self.mix_accomp = vocals, accomp
            self._show_mixer()
            self._mix_preview()
            return
        self._stop_sound()
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", "sep_preview"]
        if self._launch(cmd, "sepprev"):
            self.status_label.configure(text="試聴用に分離しています…")
            self.progress.set(0)

    def _show_mixer(self):
        # リアルタイム編集 (ミキサー) は GUI から削除済み: 表示しない。
        pass

    def _schedule_mix(self):
        if getattr(self, "_mix_job", None):
            try:
                self.after_cancel(self._mix_job)
            except Exception:
                pass
            self._mix_job = None
        if not self.mix_vocal or not self.mix_accomp:
            return
        self._mix_job = self.after(250, self._mix_preview)

    def _mix_preview(self):
        self._mix_job = None
        if not self.mix_vocal or not self.mix_accomp:
            return
        if self.proc:
            self.mix_pending = True
            return
        self._stop_sound()
        workdir = os.path.join(BASE, "work", "_mix")
        os.makedirs(workdir, exist_ok=True)
        out = os.path.join(workdir, "mix_preview.wav")
        cmd = [VENV_PY, ENGINE, "--mode", "mix",
               "--vocal", self.mix_vocal, "--accomp", self.mix_accomp,
               "--vvol", str(int(float(self.vocal_slider.get()))),
               "--avol", str(int(float(self.accomp_slider.get()))),
               "--out", out, "--maxsec", "30"]
        if self._launch(cmd, "mix"):
            self.status_label.configure(text="ミックスを試聴用に作っています…")

    def _mix_save(self):
        if self.proc or not self.mix_vocal or not self.mix_accomp:
            return
        os.makedirs(OUTDIR, exist_ok=True)
        stem = os.path.splitext(
            os.path.basename(self.input_path or "mix"))[0]
        dst = os.path.join(OUTDIR, f"{stem}_ミックス.{self.fmt}")
        cmd = [VENV_PY, ENGINE, "--mode", "mix",
               "--vocal", self.mix_vocal, "--accomp", self.mix_accomp,
               "--vvol", str(int(float(self.vocal_slider.get()))),
               "--avol", str(int(float(self.accomp_slider.get()))),
               "--out", dst]
        if self._launch(cmd, "mixsave"):
            self.status_label.configure(text="ミックスを保存しています…")

    def _run_engine(self, cmd):
        try:
            # vc_shim\sitecustomize.py (torchaudio.save の soundfile
            # フォールバック) をエンジン側プロセスにだけ効かせる。
            # venv の site-packages には置かない (PyInstaller が解析して
            # torch 一式を同梱してしまうため)。環境変数は _sub_env に集約
            # (処理デバイスの CUDA_VISIBLE_DEVICES もここから入る)。
            env = self._sub_env()
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                env=env,
                creationflags=subprocess.CREATE_NO_WINDOW)
            for line in self.proc.stdout:
                self.msg_queue.put(line.rstrip("\n"))
            self.proc.wait()
            self.msg_queue.put("__EXIT__")
        except Exception as e:
            self.msg_queue.put(f"ERROR 起動に失敗しました: {e}")
            self.msg_queue.put("__EXIT__")
        finally:
            self.proc = None

    def _update_check_worker(self):
        """起動時の更新チェック (バックグラウンド)。新しい版が
        見つかった時だけキュー経由で1回通知する。失敗時は無言。"""
        try:
            info = _fetch_latest_release()
            if info and _version_tuple(info["version"]) > \
                    _version_tuple(APP_VERSION):
                self._update_info = info
                self.msg_queue.put(f"__UPDATE__ {info['version']}")
        except Exception:
            pass

    def _dlg_above_menu(self, dlg):
        """最前面表示 ON のとき、ダイアログがメニューの裏に
        隠れないようにする (メニュー側の最前面を一時的に外し、
        ダイアログが閉じたら戻す)。"""
        try:
            if getattr(self, "always_on_top", False):
                self.attributes("-topmost", False)
                dlg.attributes("-topmost", True)

                def _restore(e=None):
                    # <Destroy> は子ウィジェットの破棄でも
                    # バインド先に届くので、ダイアログ本体の
                    # ときだけ戻す (2026-12-13: カット編集を
                    # 開いているのにメニューが手前に戻る不具合)
                    if e is not None and e.widget is not dlg:
                        return
                    try:
                        if getattr(self, "always_on_top", False):
                            self.attributes("-topmost", True)
                    except Exception:
                        pass
                dlg.bind("<Destroy>", _restore, add="+")
        except Exception:
            pass

    def _center_on_main(self, dlg):
        """ポップアップをメインウィンドウの中心に置く。"""
        try:
            if not dlg.winfo_exists():
                return
            dlg.update_idletasks()
            # withdraw 中は winfo_width が既定サイズのままのことが
            # あるため、geometry 指定のサイズを優先する。
            w = h = 0
            try:
                import re as _re
                _m = _re.match(r"(\d+)x(\d+)", dlg.geometry() or "")
                if _m:
                    w, h = int(_m.group(1)), int(_m.group(2))
            except Exception:
                pass
            if w <= 1:
                w = dlg.winfo_width()
            if h <= 1:
                h = dlg.winfo_height()
            if w <= 1:
                w = dlg.winfo_reqwidth()
            if h <= 1:
                h = dlg.winfo_reqheight()
            x = self.winfo_rootx() + (self.winfo_width() - w) // 2
            y = self.winfo_rooty() + (self.winfo_height() - h) // 2
            try:
                vx = dlg.winfo_vrootx()
                vy = dlg.winfo_vrooty()
                vw = dlg.winfo_vrootwidth()
                vh = dlg.winfo_vrootheight()
            except Exception:
                vx, vy = 0, 0
                vw = dlg.winfo_screenwidth()
                vh = dlg.winfo_screenheight()
            if vw > w:
                x = max(vx, min(x, vx + vw - w))
            if vh > h:
                y = max(vy, min(y, vy + vh - h))
            dlg.geometry(f"{x:+d}{y:+d}")
        except Exception:
            pass

    def _schedule_center_on_main(self, dlg):
        """表示前に隠し、サイズ確定後に中心へ置いてから出す。

        先に表示すると既定位置に一瞬出てから中心へ跳ぶため、
        withdraw してから after_idle で配置・表示する。"""
        state = {"done": False}

        def _center(e=None):
            if state["done"]:
                return
            state["done"] = True
            try:
                if not dlg.winfo_exists():
                    return
                dlg.deiconify()
                dlg.update_idletasks()
                self._center_on_main(dlg)
                dlg.lift()
            except Exception:
                pass
        try:
            dlg.withdraw()
            dlg.after_idle(_center)
        except Exception:
            pass

    def _mod_dialog_shell(self, dlg, title):
        """ダイアログを MOD 風 (枠なし+タイトル帯+半透明+
        ドラッグ可) にし、最前面の競合も避ける。"""
        self._schedule_center_on_main(dlg)
        if THEME != "mod":
            self._dlg_above_menu(dlg)
            return
        try:
            dlg.overrideredirect(True)
            dlg.attributes("-alpha", getattr(self, "ui_alpha", 0.88))
        except Exception:
            pass
        strip = ctk.CTkFrame(dlg, fg_color=PANEL, corner_radius=0,
                             height=30)
        strip.pack(fill="x", side="top")
        strip.pack_propagate(False)
        tlab = self._label(strip, title, 12, "bold")
        tlab.pack(side="left", padx=(10, 0), pady=4)
        _drag = {"x": 0, "y": 0, "on": False}

        def _ds(e):
            _drag["x"] = e.x_root - dlg.winfo_x()
            _drag["y"] = e.y_root - dlg.winfo_y()
            _drag["on"] = True

        def _dm(e):
            if not _drag.get("on"):
                return
            dlg.geometry(
                f"+{e.x_root - _drag['x']}"
                f"+{e.y_root - _drag['y']}")
        for _w in (strip, tlab):
            _w.bind("<ButtonPress-1>", _ds)
            _w.bind("<B1-Motion>", _dm)

        def _ds_blank(e):
            try:
                import customtkinter as _ctk
                _blocked = (
                    _ctk.CTkButton, _ctk.CTkSlider,
                    _ctk.CTkEntry, _ctk.CTkOptionMenu,
                    _ctk.CTkCheckBox, _ctk.CTkRadioButton,
                    _ctk.CTkSwitch, _ctk.CTkTextbox,
                    _ctk.CTkSegmentedButton, _ctk.CTkScrollbar)
                _w = e.widget
                _d = 0
                while _w is not None and _d < 8:
                    if getattr(_w, "_no_drag", False):
                        return
                    if isinstance(_w, _blocked):
                        return
                    _w = getattr(_w, "master", None)
                    _d += 1
            except Exception:
                return
            _ds(e)
        dlg.bind("<ButtonPress-1>", _ds_blank)
        dlg.bind("<B1-Motion>", _dm)
        dlg.bind("<ButtonRelease-1>",
                 lambda e: _drag.update(on=False), add="+")
        self._dlg_above_menu(dlg)
        try:
            if not hasattr(self, "_dialogs"):
                self._dialogs = []
            if dlg not in self._dialogs:
                self._dialogs.append(dlg)

            def _forget(e, d=dlg):
                if e.widget is d:
                    try:
                        self._dialogs.remove(d)
                    except Exception:
                        pass
            dlg.bind("<Destroy>", _forget, add="+")
        except Exception:
            pass

    def _mod_msg_dialog(self, title, text):
        """MOD 風のメッセージウィンドウ (報告の送信完了など)。"""
        dlg = ctk.CTkToplevel(self)
        dlg.title("VOXFORGE")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._mod_dialog_shell(dlg, title)
        _size = self._msg_dialog_size(text)
        self._label(
            dlg, text, 12, "normal", TEXT, justify="center",
            wraplength=int(_size.split("x")[0]) - 36).pack(
            fill="x", padx=18, pady=(12, 6))
        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(anchor="center", padx=18, pady=(2, 14))
        okb = ctk.CTkButton(brow, text="OK", fg_color=ACCENT,
                            text_color="#04222B", width=110,
                            corner_radius=0, command=dlg.destroy)
        okb.pack(side="left")
        self.fonts.append((okb, 12, "bold"))
        dlg.geometry(_size)
        dlg.lift()
        dlg.focus_force()
        try:
            dlg.grab_set()
        except Exception:
            pass
        self.wait_window(dlg)

    def _show_update_dialog(self, ver):
        """更新通知ダイアログ。「今すぐ更新」でインストーラーを
        ダウンロードして起動し、アプリは終了する。"""
        info = getattr(self, "_update_info", None) or {}
        dlg = ctk.CTkToplevel(self)
        dlg.title("VOXFORGE")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        self._mod_dialog_shell(dlg, "VOXFORGE")
        self._label(dlg, "新しいバージョンがあります", 17, "bold").pack(
            anchor="w", padx=18, pady=(14, 2))
        self._label(
            dlg,
            f"v{ver} が公開されています。"
            f"今のバージョンは v{APP_VERSION} です。",
            13, "normal", SUB, wraplength=440).pack(
            anchor="w", padx=18, pady=(2, 6))
        status = self._label(dlg, "", 12, "normal", SUB, wraplength=440)
        status.pack(anchor="w", padx=18, pady=(0, 4))
        bar = ctk.CTkProgressBar(dlg, width=452, progress_color=ACCENT,
                                 corner_radius=0)
        bar.set(0)
        bar.pack(anchor="w", padx=18, pady=(0, 6))
        brow = ctk.CTkFrame(dlg, fg_color=BG)
        brow.pack(fill="x", padx=18, pady=(2, 14))
        busy = getattr(self, "proc", None) is not None
        state = {"finished": False, "ok": False, "done": 0, "total": 0,
                 "path": "", "error": ""}
        if info.get("asset_url"):
            upd_btn = ctk.CTkButton(
                brow, text="今すぐ更新", fg_color=ACCENT,
                text_color=ACCENT_TEXT, width=130,
                corner_radius=0,
                state="disabled" if busy else "normal")
            upd_btn.pack(side="left")
            if busy:
                status.configure(
                    text="変換中は更新できません。"
                         "終わってから起動し直すと、また通知が出ます。")
        else:
            upd_btn = None
            status.configure(
                text="GitHub のリリースページから入手できます。")
            page_btn = ctk.CTkButton(
                brow, text="リリースページを開く", fg_color=ACCENT,
                text_color=ACCENT_TEXT,
                width=170, corner_radius=0,
                command=lambda: webbrowser.open(
                    info.get("html_url") or
                    "https://github.com/aron4ron/VOXFORGE/releases"))
            page_btn.pack(side="left")
        later_btn = ctk.CTkButton(
            brow, text="後で", fg_color=PANEL, width=90,
            corner_radius=0, border_color=BTN_BORDER, border_width=1,
            command=dlg.destroy)
        later_btn.pack(side="left", padx=(10, 0))
        dlg.geometry("490x235")
        dlg.lift()
        dlg.focus_force()

        def _poll():
            try:
                if not dlg.winfo_exists():
                    return
            except Exception:
                return
            if state["finished"]:
                if state["ok"]:
                    status.configure(
                        text="ダウンロードが完了しました。"
                             "インストーラーを起動します…")
                    dlg.after(900, lambda: self._launch_update_installer(
                        state["path"]))
                else:
                    status.configure(
                        text="ダウンロードに失敗しました。ネット接続を"
                             "確認して、起動し直すとまた通知が出ます。")
                    if upd_btn is not None:
                        upd_btn.configure(state="normal")
                    later_btn.configure(text="閉じる")
                return
            total = state["total"]
            done = state["done"]
            if total > 0:
                bar.set(min(1.0, done / total))
                status.configure(
                    text=f"ダウンロード中… {done / 1048576:.0f} MB / "
                         f"{total / 1048576:.0f} MB")
            dlg.after(200, _poll)

        def _start():
            if upd_btn is not None:
                upd_btn.configure(state="disabled")
            later_btn.configure(state="disabled")
            status.configure(text="ダウンロード中…")
            threading.Thread(
                target=self._update_dl_worker, args=(info, state),
                daemon=True).start()
            dlg.after(200, _poll)

        if upd_btn is not None:
            upd_btn.configure(command=_start)

    def _update_dl_worker(self, info, state):
        """インストーラーを一時フォルダへダウンロードし、サイズと
        SHA-256 (リリース情報にあれば) を検証する。"""
        try:
            tmpdir = os.path.join(tempfile.gettempdir(), "VOXFORGE_update")
            os.makedirs(tmpdir, exist_ok=True)
            path = os.path.join(tmpdir, "VOXFORGE_install.exe")
            req = urllib.request.Request(
                info["asset_url"],
                headers={"User-Agent": f"VOXFORGE/{APP_VERSION}"})
            total = 0
            try:
                total = int(info.get("asset_size") or 0)
            except Exception:
                total = 0
            done = 0
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=30) as resp, \
                    open(path, "wb") as f:
                if not total:
                    try:
                        total = int(resp.headers.get("Content-Length")
                                    or 0)
                    except Exception:
                        total = 0
                state["total"] = total
                while True:
                    chunk = resp.read(262144)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    state["done"] = done
            if total and done != total:
                raise IOError("ダウンロードサイズが一致しません")
            dg = str(info.get("asset_digest") or "")
            if dg.startswith("sha256:") and \
                    h.hexdigest().lower() != dg.split(":", 1)[1].lower():
                raise IOError("ダウンロード内容の検証に失敗しました")
            state["path"] = path
            state["ok"] = True
        except Exception as e:
            state["error"] = str(e)
        finally:
            state["finished"] = True

    def _launch_update_installer(self, path):
        """インストーラーを起動してアプリを終了する (上書き更新の
        ため、実行中 exe のロックを外す)。"""
        try:
            subprocess.Popen([path])
        except Exception:
            pass
        self.after(600, self._exit_for_update)

    def _exit_for_update(self):
        try:
            self.destroy()
        except Exception:
            pass
        os._exit(0)

    def _poll_queue(self):
        if self.job_started:
            el = int(time.time() - self.job_started)
            try:
                txt = f"経過時間 {el // 60}:{el % 60:02d}"
                p = float(self.progress.get())
                if 0.05 <= p < 0.99 and el >= 10:
                    eta = el * (1.0 - p) / p
                    if eta >= 60:
                        txt += f"（あと約{int(eta // 60)}分）"
                    elif eta >= 5:
                        txt += f"（あと約{int(eta)}秒）"
                self.time_label.configure(text=txt)
            except Exception:
                pass
        try:
            while True:
                line = self.msg_queue.get_nowait()
                if line.startswith("__UPDATE__ "):
                    ver = line[len("__UPDATE__ "):].strip()
                    if ver and not self._update_notified:
                        self._update_notified = True
                        try:
                            self.status_label.configure(
                                text=f"新しいバージョン v{ver} があります")
                        except Exception:
                            pass
                        try:
                            self._show_update_dialog(ver)
                        except Exception:
                            pass
                    continue
                if line == "__EXIT__":
                    self.start_btn.configure(
                        state="normal",
                        text="学習スタート" if self.mode == "train"
                        else "変換スタート")
                    try:
                        self.cancel_btn.configure(state="disabled")
                    except Exception:
                        pass
                    self.job_started = None
                    try:
                        self.time_label.configure(text="")
                    except Exception:
                        pass
                    finished = self.job_kind
                    batch_next = None
                    if finished == "main" and self.batch_queue:
                        batch_next = self.batch_queue.pop(0)
                    if finished == "vcmp":
                        try:
                            self.compare_btn.configure(state="normal")
                        except Exception:
                            pass
                        if self.job_done_paths:
                            self._show_compare_results(
                                list(self.job_done_paths))
                            self.status_label.configure(
                                text="聴き比べができました")
                            if not self.job_error and self.chime:
                                self._play_chime()
                    if finished == "tts":
                        try:
                            self.tts_btn.configure(
                                state="normal", text="▶ 読み上げる")
                        except Exception:
                            pass
                        self._show_recent_outputs()
                    if finished == "cleanmat":
                        self._on_clean_material_done()
                    if finished == "main" and self.mode == "separate" \
                            and batch_next is None:
                        self._setup_mixer()
                        vv = int(float(self.vocal_slider.get()))
                        av = int(float(self.accomp_slider.get()))
                        if vv != 100 or av != 100:
                            self.after(600, self._mix_save)
                    elif finished == "sepprev":
                        for p in self.job_done_paths:
                            base = os.path.basename(p)
                            if base == "vocals.wav":
                                self.mix_vocal = p
                            elif base == "no_vocals.wav":
                                self.mix_accomp = p
                        if self.mix_vocal and self.mix_accomp:
                            self._show_mixer()
                            self.after(400, self._mix_preview)
                    if finished == "main" and \
                            not self.job_error:
                        # 動画入力なら、変換後音声を元の映像に
                        # 付け直した動画も出力する
                        self._maybe_video_output(
                            self.input_path,
                            list(self.job_done_paths))
                    if finished == "main":
                        if self.mode == "train" or (
                                getattr(self, "_queue_current", None)
                                and self._queue_current.get("mode")
                                == "train"):
                            # 学習でできたモデルを、再起動なしで
                            # 歌わせる側のプルダウンに出す
                            self.rvc_models = scan_rvc_models()
                            self._rebuild_rvc_menu()
                        self._show_recent_outputs()
                        if batch_next is None and self.job_done_paths \
                                and not self.job_error and self.chime:
                            self._play_chime()
                    self.job_kind = None
                    if batch_next is not None:
                        self.input_path = batch_next
                        idx = self.batch_total - len(self.batch_queue)
                        self.file_label.configure(
                            text=f"まとめて変換中（{idx}/{self.batch_total}件目）: "
                                 f"{_ellipsis_mid(os.path.basename(batch_next), 44)}",
                            text_color=TEXT)
                        self.after(800, self._launch_main)
                    elif getattr(self, "job_queue", None):
                        self.after(800, self._queue_next)
                    if self.mix_pending:
                        self.mix_pending = False
                        self._mix_preview()
                    self._queue_current = None
                elif line.startswith("__PLAYWAV__ "):
                    try:
                        pth, lp = line[len("__PLAYWAV__ "):].rsplit("|", 1)
                        self._play_wav(pth, loop=(lp == "1"))
                    except Exception:
                        pass
                elif line.startswith("__MATERIAL__ "):
                    try:
                        tok, js = \
                            line[len("__MATERIAL__ "):].split("|", 1)
                        if int(tok) == self._probe_token:
                            self._material_apply(json.loads(js))
                    except Exception:
                        pass
                elif line.startswith("__INFO__ "):
                    try:
                        tok, dur_s, codec = \
                            line[len("__INFO__ "):].split("|", 2)
                        if int(tok) == self._probe_token \
                                and len(self.input_paths) <= 1 \
                                and self.input_path:
                            dur = float(dur_s)
                            if dur > 0:
                                name = _ellipsis_mid(
                                    os.path.basename(self.input_path), 44)
                                size = os.path.getsize(
                                    self.input_path) / (1024 * 1024)
                                fmtname = (codec or os.path.splitext(
                                    name)[1].lstrip(".")).upper()
                                self.file_label.configure(
                                    text=f"{name} Load",
                                    text_color=GREEN)
                    except Exception:
                        pass
                elif line.startswith("STATUS "):
                    txt = line[7:]
                    if self.batch_total and self.job_kind == "main" \
                            and self.batch_index:
                        txt = (f"（{self.batch_index}/"
                               f"{self.batch_total}件目）" + txt)
                    self.status_label.configure(text=txt)
                elif line.startswith("PROGRESS "):
                    try:
                        frac = int(line[9:]) / 100.0
                        if self.batch_total \
                                and self.job_kind == "main" \
                                and self.batch_index:
                            # 一括変換では全体の進み具合を表示する
                            _all = ((self.batch_index - 1 + frac)
                                    / self.batch_total)
                            self.progress.set(_all)
                            try:
                                self.progress_pct.configure(
                                    text=f"{int(_all * 100)}%")
                            except Exception:
                                pass
                        else:
                            self.progress.set(frac)
                            try:
                                self.progress_pct.configure(
                                    text=f"{int(frac * 100)}%")
                            except Exception:
                                pass
                    except ValueError:
                        pass
                elif line.startswith("DONE "):
                    path = line[5:]
                    self.job_done_paths.append(path)
                    if self.job_kind == "sepprev":
                        self.status_label.configure(
                            text="試聴の準備ができました")
                    elif self.job_kind in ("mix", "vcprev"):
                        self._play(path, loop=True)
                        if self.job_kind == "mix":
                            self.status_label.configure(
                                text="ミックス試聴中（冒頭30秒・ループ）")
                        elif self.job_kind == "vcprev":
                            self.status_label.configure(
                                text="試聴中（冒頭30秒・ループ）")
                    elif self.job_kind == "tts":
                        self._play(path, loop=False)
                        self.status_label.configure(
                            text="読み上げを再生しています")
                        cur = self.result_label.cget("text")
                        self.result_label.configure(
                            text=(cur + "\n" if cur else "できたよ：\n") +
                            os.path.basename(path))
                        _rr = getattr(self, "result_row", None)
                        if _rr is not None and not _rr.winfo_manager():
                            _rr.pack(fill="x", padx=10, pady=(1, 3))
                    else:
                        cur = self.result_label.cget("text")
                        self.result_label.configure(
                            text=(cur + "\n" if cur else "できたよ：\n") +
                            os.path.basename(path))
                        _rr = getattr(self, "result_row", None)
                        if _rr is not None and not _rr.winfo_manager():
                            _rr.pack(fill="x", padx=10, pady=(1, 3))
                elif line.startswith("ERROR "):
                    self.job_error = True
                    self._note_error(
                        getattr(self, "job_kind", "") or "job",
                        line[len("ERROR "):])
                    try:
                        self.job_report_btn.pack(side="right",
                                                 padx=(6, 0))
                    except Exception:
                        pass
                    self.status_label.configure(text="エラー")
                    if self.job_kind in ("main", "vcprev", "tts") \
                            and not self.batch_total:
                        # 単発ジョブのエラーだけ「もう一度試す」を出す
                        self.last_failed = self.job_kind
                        try:
                            self.retry_btn.pack(side="right",
                                                padx=(6, 0))
                        except Exception:
                            pass
                    self._mod_msg_dialog("VOXFORGE",
                                         _wrap_error(line[6:]))
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _set_video_out_mode(self, v):
        self.video_out_mode = v if v in (
            "audio", "video", "both") else "both"
        self.settings["video_out_mode"] = self.video_out_mode
        save_settings(self.settings)
        for ev, b in getattr(self, "video_out_buttons",
                             {}).items():
            try:
                self._chip(b, ev == self.video_out_mode)
            except Exception:
                pass

    def _maybe_video_output(self, src, done_paths):
        if not src or not done_paths:
            return
        if getattr(self, "video_out_mode", "both") == "audio":
            return
        if os.path.splitext(src)[1].lower() not in (
                ".mp4", ".mov", ".mkv", ".webm"):
            return
        audios = [p for p in done_paths
                  if os.path.splitext(p)[1].lower() in
                  (".wav", ".mp3", ".flac", ".m4a", ".ogg")
                  and os.path.isfile(p)]
        if not audios:
            return
        self.status_label.configure(
            text="動画に音声を付け直しています…")

        def work():
            ff = self._ffmpeg_gui()
            made = []
            if ff:
                for audio in audios:
                    dst = os.path.splitext(audio)[0] + ".mp4"
                    base, ext = os.path.splitext(dst)
                    k = 2
                    while os.path.exists(dst):
                        dst = f"{base} ({k}){ext}"
                        k += 1
                    ok = False
                    for vcodec in (["copy"],
                                   ["libx264", "-preset",
                                    "veryfast", "-crf", "20",
                                    "-pix_fmt", "yuv420p"]):
                        r = subprocess.run(
                            [ff, "-y", "-v", "error",
                             "-i", src, "-i", audio,
                             "-map", "0:v:0", "-map", "1:a:0",
                             "-c:v"] + vcodec +
                            ["-c:a", "aac", "-b:a", "192k",
                             "-shortest", "-movflags",
                             "+faststart", dst],
                            capture_output=True, text=True,
                            errors="replace",
                            creationflags=getattr(
                                subprocess,
                                "CREATE_NO_WINDOW", 0),
                            timeout=1800)
                        if r.returncode == 0 and \
                                os.path.isfile(dst) and \
                                os.path.getsize(dst) > 0:
                            ok = True
                            break
                        try:
                            with open(os.path.join(
                                    BASE, "video_out.log"),
                                    "a", encoding="utf-8") as lf:
                                lf.write(
                                    f"{src} + {audio} -> {dst} "
                                    f"codec={vcodec[0]} "
                                    f"rc={r.returncode}\n"
                                    f"{(r.stderr or '')[-800:]}\n")
                        except Exception:
                            pass
                        if os.path.exists(dst):
                            try:
                                os.remove(dst)
                            except Exception:
                                pass
                    if ok:
                        made.append(dst)

            if made and getattr(
                    self, "video_out_mode", "both") == "video":
                for audio in audios:
                    try:
                        os.remove(audio)
                    except Exception:
                        pass

            def done():
                if made:
                    cur = self.result_label.cget("text")
                    self.result_label.configure(
                        text=(cur + "\n" if cur else "できたよ：\n")
                        + "\n".join(os.path.basename(m)
                                     for m in made))
                    self.status_label.configure(
                        text="動画も出力しました")
                    self._show_recent_outputs()
                else:
                    self.status_label.configure(
                        text="動画出力に失敗しました"
                             "（音声はできています）")
            try:
                self.after(0, done)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _setup_mixer(self):
        vocal = accomp = None
        for p in self.job_done_paths:
            if "ボーカル" in os.path.basename(p):
                vocal = p
            elif "伴奏" in os.path.basename(p):
                accomp = p
        if vocal and accomp:
            self.mix_vocal = vocal
            self.mix_accomp = accomp
            self.status_label.configure(text="分離できました")

    def _open_outdir(self):
        os.makedirs(OUTDIR, exist_ok=True)
        os.startfile(OUTDIR)

    def _launch_another(self):
        """もう1つ VOXFORGE を起動する (--multi で多重起動チェックを
        回避)。同じ入力ファイルを両方の窓で同時に処理すると作業
        フォルダがぶつかるので、別々のファイルで使う想定。"""
        try:
            if getattr(sys, "frozen", False):
                args = [sys.executable, "--multi"]
            else:
                args = [sys.executable, os.path.abspath(__file__),
                        "--multi"]
            subprocess.Popen(args, close_fds=True)
        except Exception as e:
            self._mod_msg_dialog(
                "VOXFORGE", f"もう1つの起動に失敗しました: {e}")


if __name__ == "__main__":
    # Single instance: a named mutex is held for the process lifetime.
    # The OS releases it automatically even after a crash, so a stale
    # lock can never block startup. A second launch just brings the
    # existing window to the front and exits. Launches with --multi
    # (the header's "もう1つ起動" button) skip this check on purpose.
    _single_mutex = None
    if "--multi" not in sys.argv:
        try:
            import ctypes
            _single_mutex = ctypes.windll.kernel32.CreateMutexW(
                None, False, "VOXFORGE_SingleInstance_v1")
            if ctypes.windll.kernel32.GetLastError() == 183:
                try:
                    _hwnd = ctypes.windll.user32.FindWindowW(
                        None, f"VOXFORGE v{APP_VERSION}")
                    if _hwnd:
                        ctypes.windll.user32.ShowWindow(_hwnd, 9)
                        ctypes.windll.user32.SetForegroundWindow(_hwnd)
                except Exception:
                    pass
                sys.exit(0)
        except Exception:
            pass
    App().mainloop()
