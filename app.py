# -*- coding: utf-8 -*-
"""VOXFORGE - GUI アプリ

大きな文字・高コントラスト・少ないステップを優先した画面。
変換処理は engine.py を venv の Python でサブプロセス実行する。
"""
import datetime
import glob
import hashlib
import json
import math
import os
import queue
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
APP_VERSION = "2.7.4"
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
    ("zunda", "声を変えて歌わせる", "好きな声で歌わせる"),
    ("train", "声のモデルを学習する", "録音から声のモデルを作る"),
    ("realtime", "リアルタイム変換", "マイクの声をその場で変換"),
    ("record", "録音", "入力した音声をそのまま保存"),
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
        if self.mode not in [m[0] for m in MODES]:
            # 廃止したモード (ピアノ化など) が保存されていたら
            # 歌わせるモードに落とす (落とさないためのガード)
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
                                "zunda": "歌わせる",
                                "train": "声モデル学習",
                                "realtime": "リアルタイム変換"}.get(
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
            self.vc_note_panel, "ずんだもんに歌わせる", 15, "bold")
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
        self.ref_title_label = self._label(self.vc_note_panel, "歌わせる声",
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
            self._label(nrow, "モデルの名前（英数字）", 13, "bold").pack(
                anchor="w", pady=(0, 3))
            self.train_name_entry = ctk.CTkEntry(
                nrow, height=38, corner_radius=16, fg_color=ENTRY_BG,
                border_color=BTN_BORDER, border_width=2,
                placeholder_text="例: myvoice1")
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
            self.geometry(
                f"+{e.x_root - self._drag_dx}"
                f"+{e.y_root - self._drag_dy}")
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
        r = row("モデルの名前（英数字）")
        self.train_name_entry = ctk.CTkEntry(
            r, height=24, width=180, corner_radius=0,
            fg_color=ENTRY_BG, border_color=BTN_BORDER,
            border_width=1, placeholder_text="例: myvoice1")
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
                        text=f"{disp}に歌わせる")
                    return
            label = next((lb for lb, p in self._ref_options()
                          if p == self.vc_ref_sel), "ずんだもん")
            self.vc_title_label.configure(text=f"{label}に歌わせる")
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

    def _set_input(self, path):
        self.input_path = path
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
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
            flags = (winsound.SND_FILENAME | winsound.SND_ASYNC |
                     winsound.SND_NODEFAULT)
            if loop:
                flags |= winsound.SND_LOOP
            winsound.PlaySound(path, flags)
            self._now_playing = path
            self._set_play_btn(True)
        except Exception:
            pass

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
        if busy and not getattr(self, "_close_ok", False):
            self._confirm_close("と".join(busy))
            return
        self._close_ok = False
        if self.rt_proc:
            try:
                self.rt_proc.terminate()
            except Exception:
                pass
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
        if self.mode in ("realtime", "record", "settings"):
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
                                   "Applio", "logs", name)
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
            cmd += ["--stems", self.sep_stems]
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
