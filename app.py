# -*- coding: utf-8 -*-
"""おとへん工房 - GUI アプリ

大きな文字・高コントラスト・少ないステップを優先した画面。
変換処理は engine.py を venv の Python でサブプロセス実行する。
"""
import datetime
import glob
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import winsound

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
OUTDIR = os.path.join(BASE, "output")
SETTINGS_PATH = os.path.join(BASE, "otohen_settings.json")

# --- バージョンと更新チェック (GitHub Releases、通知のみ・自動更新はしない) ---
APP_VERSION = "1.0.0"
UPDATE_CHECK_URL = ("https://api.github.com/repos/aron4ron/"
                    "otohen-koubou/releases/latest")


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
            headers={"User-Agent": f"otohen-koubou/{APP_VERSION}",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name") or "").strip()
        return tag or None
    except Exception:
        return None


def _update_available():
    """APP_VERSION より新しいリリースがあればそのバージョン文字列
    ('1.2.3' 形式)、なければ None を返す。"""
    latest = _fetch_latest_version()
    if not latest:
        return None
    try:
        if _version_tuple(latest) > _version_tuple(APP_VERSION):
            return latest.strip().lstrip("vV")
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


BG = "#140a24"
PANEL = "#241239"
PANEL2 = "#1b0e30"
BORDER = "#5b2a86"
TEXT = "#f5f7fa"
SUB = "#d3c8ee"
ACCENT = "#ff4d8d"
BLUE = "#2fd4f2"
GREEN = "#3ddc97"
GREEN_TEXT = "#06270f"

# 背景ビスタ帯の空グラデーション (上→水平線), ゆっくり漂わせる3色組
_VISTA_SKIES = [
    ["#2a1150", "#4a1660", "#7a1e63", "#b03068", "#e0516a", "#ff7a59"],
    ["#31135a", "#551a66", "#86236a", "#ba356c", "#e85c70", "#ff8a5f"],
    ["#241046", "#42125a", "#6d1a5e", "#a52b64", "#d64766", "#f27055"],
]

MODES = [
    ("piano", "ピアノ化", "曲をピアノの音に"),
    ("guitar", "ギター化", "曲をギターの音に"),
    ("score", "楽譜化", "楽譜とMIDIにする"),
    ("separate", "声と音楽を分ける", "歌声と伴奏に切り離す"),
    ("zunda", "声を変えて歌わせる", "ずんだもん以外の声も選べます"),
]
TONES = {
    "piano": [("grand_piano", "グランドピアノ"), ("e_piano", "エレキピアノ"),
              ("music_box", "オルゴール"), ("bright_piano", "ブライトピアノ"),
              ("harpsichord", "チェンバロ")],
    "guitar": [("nylon_guitar", "ナイロン"), ("steel_guitar", "スチール"),
               ("clean_guitar", "クリーンエレキ"), ("jazz_guitar", "ジャズ"),
               ("muted_guitar", "ミュート")],
    "zunda": [("zunda_normal", "ふつう"), ("zunda_amama", "あまあま"),
              ("zunda_tsuntsun", "ツンツン"), ("zunda_hisohiso", "ヒソヒソ"),
              ("zunda_herohero", "ヘロヘロ"), ("zunda_namidame", "なみだめ"),
              ("zunda_sexy", "セクシー")],
}
AUDIO_EXTS = [("音楽・動画ファイル",
               "*.mp3 *.wav *.m4a *.flac *.ogg *.mp4 *.mov *.mkv *.webm"),
              ("すべてのファイル", "*.*")]
SENSITIVITIES = [("few", "少なめ"), ("normal", "ふつう"), ("many", "多め")]
SEP_QUALITIES = [("1", "ふつう"), ("4", "高精度")]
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


class App(_Base):
    def __init__(self):
        super().__init__()
        if _DND:
            try:
                self.TkdndVersion = TkinterDnD._require(self)
            except Exception:
                pass
        self.settings = load_settings()
        self.large = bool(self.settings.get("large", False))
        self.mode = self.settings.get("mode", "piano")
        self.tone = self.settings.get("tone", "grand_piano")
        self.fmt = self.settings.get("format", "mp3")
        self.key_shift = int(self.settings.get("key", 0))
        self.sensitivity = self.settings.get("sensitivity", "normal")
        self.sep_shifts = str(self.settings.get("sep_shifts", "1"))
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
        self.chime = bool(self.settings.get("chime", True))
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
        self.proc = None
        self.job_kind = None
        self.render_source = None      # 再レンダリング用 MIDI (cache)
        self.render_source_key = None  # (input_path, sensitivity)
        self.rt_base = {}              # リアルタイム編集用ベース音声 tone->path
        self.rt_pending = False
        self.mix_pending = False
        self._mix_job = None
        self.mix_vocal = None
        self.mix_accomp = None
        self._rerender_job = None
        self.msg_queue = queue.Queue()
        self._update_notified = False  # 更新通知は起動ごとに1回だけ
        self._vista_phase = 0.0      # 背景ビスタのアニメーション位相
        self._vista_scene_w = 0      # ビスタ描画済みの幅 (0=未描画)
        self._vista_sky_idx = -1     # 空パレットの現在位置
        self.fonts = []  # (widget, base_size, weight)

        self.title(f"♪ おとへん工房 v{APP_VERSION}")
        # 2026-11-20 実測: 文字おおきい(1.3x)では中カラムの要求高さが
        # 841px 必要 (ずんだもん化のもと等が下端で切れたため拡大)
        # 2026-11-21: 最下部に風景ビスタ帯 (76px) を追加したため +76
        win_h = 860 + 76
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

        self._build()
        self._apply_mode()
        self._apply_text_size()
        self._rebuild_ref_menu()
        self._rebuild_preset_chips()
        self._set_vc_trim(self.vc_trim)
        self._set_vc_steps(self.vc_steps)
        self._set_whisper(self.whisper)
        self._set_vc_keyauto(self.vc_keyauto)
        self._set_vc_clean(self.vc_clean)
        self._set_chime(self.chime)
        self._show_recent_outputs()
        self._setup_dnd()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_queue)
        # 更新チェックは裏で静かに行う (失敗しても通常起動)
        threading.Thread(target=self._update_check_worker,
                         daemon=True).start()
        self.after(350, self._vista_tick)
        # 外枠の角丸を DWM に明示指定 (ウィンドウ表示後に hwnd が確定する)
        self.after(150, lambda: _apply_dwm_round(self))
        self.after(900, lambda: _apply_dwm_round(self))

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
        # タイトルバー
        head = ctk.CTkFrame(self, fg_color="#241239", corner_radius=0)
        head.pack(fill="x")
        title = self._label(head, "♪ おとへん工房 🌴", 22, "bold")
        title.pack(side="left", padx=18, pady=10)
        self.btn_large = ctk.CTkButton(
            head, text="文字 おおきい", width=130, height=38, corner_radius=18,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=lambda: self._set_text_size(True))
        self.btn_large.pack(side="right", padx=8, pady=8)
        self.btn_normal = ctk.CTkButton(
            head, text="文字 ふつう", width=130, height=38, corner_radius=18,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=lambda: self._set_text_size(False))
        self.btn_normal.pack(side="right", padx=2, pady=8)
        self.fonts += [(self.btn_large, 14, "bold"), (self.btn_normal, 14, "bold")]
        self.play_latest_btn = ctk.CTkButton(
            head, text="▶ 最新の出力を再生", width=224, height=38, corner_radius=18,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=self._play_latest)
        self.play_latest_btn.pack(side="right", padx=8, pady=8)
        self.fonts.append((self.play_latest_btn, 14, "bold"))

        # 背景ビスタ帯 (夕焼け・ヤシ・波) — ウィンドウ最下部の細い帯。
        # パネル類には一切干渉しない (帯は body の外側に確保する)。
        self.vista = tk.Canvas(self, height=76, bg="#140a24",
                               highlightthickness=0, bd=0)
        self.vista.pack(side="bottom", fill="x")

        body = ctk.CTkFrame(self, fg_color=BG)
        body.pack(fill="both", expand=True, padx=10, pady=8)

        # ファイル選択 (横一列バー)
        drop = ctk.CTkFrame(body, fg_color=PANEL2, border_color="#ff4d8d",
                            border_width=2, corner_radius=24)
        drop.pack(fill="x", pady=(0, 4))
        self.drop_frame = drop
        dtext = ctk.CTkFrame(drop, fg_color=PANEL2)
        dtext.pack(side="left", padx=16, pady=8)
        self._label(dtext, "音楽・動画ファイルを選んでね", 17, "bold").pack(anchor="w")
        self._label(dtext, "ここにドラッグ＆ドロップでもOK（MP3 / WAV / MP4 など・複数まとめて変換もできます）",
                    12, "normal", SUB).pack(anchor="w")
        pick = ctk.CTkButton(drop, text="ファイルを選ぶ", height=46, width=210,
                             fg_color=BLUE, text_color="#07303c",
                             hover_color="#6fe5f8", corner_radius=20,
                             font=ctk.CTkFont(size=16, weight="bold"),
                             command=self._pick_file)
        pick.pack(side="right", padx=16, pady=10)
        self.fonts.append((pick, 16, "bold"))
        self.file_label = self._label(body, "まだファイルが選ばれていません",
                                      13, "bold", SUB)
        self.file_label.pack(fill="x", pady=(0, 6))

        # 3カラム (スクロールなしで全て収める)
        cols = ctk.CTkFrame(body, fg_color=BG)
        cols.pack(fill="both", expand=True)
        col_a = ctk.CTkFrame(cols, fg_color=BG, width=400)
        col_a.pack(side="left", fill="y", padx=(0, 5))
        col_a.pack_propagate(False)
        col_b = ctk.CTkFrame(cols, fg_color=BG, width=470)
        col_b.pack(side="left", fill="y", padx=5)
        col_b.pack_propagate(False)
        col_c = ctk.CTkFrame(cols, fg_color=BG)
        col_c.pack(side="left", fill="both", expand=True, padx=(5, 0))
        self.right_col = col_c

        # --- 左: モード + スタート + 進捗 ---
        self._label(col_a, "なにをする？", 17, "bold").pack(anchor="w")
        self.mode_buttons = {}
        for key, name, desc in MODES:
            # zunda は文言が長く1行では幅 (400px) に収まらないため2行にする
            txt = f"{name}\n{desc}" if key == "zunda" \
                else f"{name}　{desc}"
            b = ctk.CTkButton(
                col_a, text=txt, height=56, corner_radius=22,
                fg_color=PANEL, border_color=BORDER, border_width=3,
                text_color=TEXT, anchor="w",
                font=ctk.CTkFont(size=15, weight="bold"),
                command=lambda k=key: self._set_mode(k))
            b.pack(fill="x", pady=3)
            self.mode_buttons[key] = b
            self.fonts.append((b, 15, "bold"))

        self.start_btn = ctk.CTkButton(
            col_a, text="✦ 変換スタート", height=58, fg_color="#ff5470",
            hover_color="#ff4d8d", corner_radius=22,
            text_color="#33081c", font=ctk.CTkFont(size=21, weight="bold"),
            command=self._start)
        self.start_btn.pack(fill="x", pady=(10, 8))
        self.fonts.append((self.start_btn, 21, "bold"))

        prog = ctk.CTkFrame(col_a, fg_color=PANEL2, border_color=BORDER,
                            border_width=2, corner_radius=24)
        prog.pack(fill="x")
        srow = ctk.CTkFrame(prog, fg_color=PANEL2)
        srow.pack(fill="x", padx=14, pady=(8, 2))
        self.status_label = self._label(srow, "待機中", 15, "bold")
        self.status_label.pack(side="left")
        self.time_label = self._label(srow, "", 12, "normal", SUB)
        self.time_label.pack(side="right")
        self.retry_btn = ctk.CTkButton(
            srow, text="もう一度試す", width=118, height=30, corner_radius=15,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=self._retry)
        self.retry_btn.pack(side="right", padx=(6, 0))
        self.retry_btn.pack_forget()
        self.fonts.append((self.retry_btn, 13, "bold"))
        self.progress = ctk.CTkProgressBar(
            prog, height=16, corner_radius=8, progress_color=ACCENT,
            fg_color="#2d174e")
        self.progress.set(0)
        self.progress.pack(fill="x", padx=14, pady=(0, 4))
        btnrow = ctk.CTkFrame(prog, fg_color=PANEL2)
        btnrow.pack(anchor="w", padx=14, pady=(0, 6))
        self.open_btn = ctk.CTkButton(btnrow, text="出力フォルダを開く",
                                      height=38, width=170, corner_radius=18,
                                      fg_color="#2d174e", border_color="#7e42ad",
                                      border_width=2, command=self._open_outdir)
        self.open_btn.pack(side="left", padx=(0, 6))
        self.fonts.append((self.open_btn, 14, "bold"))
        self.cancel_btn = ctk.CTkButton(
            btnrow, text="変換をやめる", height=38, width=140, corner_radius=18,
            fg_color="#571f26", border_color="#e5484d", border_width=2,
            state="disabled", command=self._cancel_job)
        self.cancel_btn.pack(side="left")
        self.fonts.append((self.cancel_btn, 14, "bold"))
        self.result_label = self._label(prog, "", 12, "normal", SUB,
                                        wraplength=360)
        self.result_label.pack(anchor="w", padx=14, pady=(0, 8))

        # --- 中: カスタム設定 ---
        panel = ctk.CTkFrame(col_b, fg_color=PANEL2, border_color=BORDER,
                             border_width=2, corner_radius=24)
        panel.pack(fill="x")
        self.custom_panel = panel
        self._label(panel, "✦ カスタム設定", 17, "bold", ACCENT).pack(anchor="w", padx=14, pady=(10, 2))

        self.tone_row = ctk.CTkFrame(panel, fg_color=PANEL2)
        self.tone_row.pack(fill="x", padx=14, pady=3)
        self.tone_label = self._label(self.tone_row, "音の種類", 15, "bold")
        self.tone_label.pack(anchor="w", pady=(0, 3))
        self.tone_chips = ctk.CTkFrame(self.tone_row, fg_color=PANEL2)
        self.tone_chips.pack(fill="x")
        self.tone_buttons = {}

        def _row():
            f = ctk.CTkFrame(panel, fg_color=PANEL2)
            f.pack(fill="x", padx=14, pady=3)
            return f

        krow = _row()
        self._label(krow, "キーの高さ", 15, "bold").pack(anchor="w", pady=(0, 3))
        kbtns = ctk.CTkFrame(krow, fg_color=PANEL2)
        kbtns.pack(fill="x")
        self.key_buttons = {}
        for kv in (-2, -1, 0, 1, 2):
            label = "±0" if kv == 0 else f"{kv:+d}"
            b = ctk.CTkButton(kbtns, text=label, width=56, height=36, corner_radius=18,
                              fg_color="#2d174e", border_color="#7e42ad", border_width=2,
                              command=lambda v=kv: self._set_key(v))
            b.pack(side="left", padx=3)
            self.key_buttons[kv] = b
            self.fonts.append((b, 14, "bold"))

        frow = _row()
        self._label(frow, "保存形式", 15, "bold").pack(anchor="w", pady=(0, 3))
        fbtns = ctk.CTkFrame(frow, fg_color=PANEL2)
        fbtns.pack(fill="x")
        self.fmt_buttons = {}
        for fv, fl in (("mp3", "MP3"), ("wav", "WAV"), ("flac", "FLAC")):
            b = ctk.CTkButton(fbtns, text=fl, width=80, height=36, corner_radius=18,
                              fg_color="#2d174e", border_color="#7e42ad", border_width=2,
                              command=lambda v=fv: self._set_fmt(v))
            b.pack(side="left", padx=3)
            self.fmt_buttons[fv] = b
            self.fonts.append((b, 14, "bold"))
        self.fmt_note = self._label(frow, "", 12, "normal", SUB)
        self.fmt_note.pack(anchor="w", pady=(3, 0))

        srow = _row()
        self._label(srow, "採譜の細かさ（ピアノ化・ギター化・楽譜化用）", 15, "bold").pack(
            anchor="w", pady=(0, 3))
        sbtns = ctk.CTkFrame(srow, fg_color=PANEL2)
        sbtns.pack(fill="x")
        self.sens_buttons = {}
        for sv, sl in SENSITIVITIES:
            b = ctk.CTkButton(sbtns, text=sl, width=86, height=36, corner_radius=18,
                              fg_color="#2d174e", border_color="#7e42ad",
                              border_width=2,
                              command=lambda v=sv: self._set_sensitivity(v))
            b.pack(side="left", padx=3)
            self.sens_buttons[sv] = b
            self.fonts.append((b, 14, "bold"))

        qrow = _row()
        self._label(qrow, "分離の精度", 15, "bold").pack(anchor="w", pady=(0, 3))
        qbtns = ctk.CTkFrame(qrow, fg_color=PANEL2)
        qbtns.pack(fill="x")
        self.sep_buttons = {}
        for qv, ql in SEP_QUALITIES:
            b = ctk.CTkButton(qbtns, text=ql, width=86, height=36, corner_radius=18,
                              fg_color="#2d174e", border_color="#7e42ad",
                              border_width=2,
                              command=lambda v=qv: self._set_sep_quality(v))
            b.pack(side="left", padx=3)
            self.sep_buttons[qv] = b
            self.fonts.append((b, 14, "bold"))
        self._label(qrow, "高精度は時間がかかります", 12, "normal", SUB).pack(
            anchor="w", pady=(3, 2))

        crow = _row()
        self._label(crow, "変換が終わったら音で知らせる", 15, "bold").pack(
            anchor="w", pady=(0, 3))
        cbtns = ctk.CTkFrame(crow, fg_color=PANEL2)
        cbtns.pack(fill="x")
        self.chime_buttons = {}
        for cv, cl in ((True, "鳴らす"), (False, "鳴らさない")):
            b = ctk.CTkButton(cbtns, text=cl, width=110, height=36, corner_radius=18,
                              fg_color="#2d174e", border_color="#7e42ad",
                              border_width=2,
                              command=lambda v=cv: self._set_chime(v))
            b.pack(side="left", padx=3)
            self.chime_buttons[cv] = b
            self.fonts.append((b, 14, "bold"))

        prow = _row()
        pline = ctk.CTkFrame(prow, fg_color=PANEL2)
        pline.pack(fill="x")
        self._label(pline, "設定プリセット", 15, "bold").pack(side="left")
        self.preset_del_btn = ctk.CTkButton(
            pline, text="削除", width=64, height=32, corner_radius=16,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            state="disabled", command=self._delete_preset)
        self.preset_del_btn.pack(side="right")
        self.fonts.append((self.preset_del_btn, 13, "bold"))
        self.preset_save_btn = ctk.CTkButton(
            pline, text="＋保存", width=80, height=32, corner_radius=16,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=self._save_preset)
        self.preset_save_btn.pack(side="right", padx=(0, 4))
        self.fonts.append((self.preset_save_btn, 13, "bold"))
        self.preset_chips = ctk.CTkFrame(prow, fg_color=PANEL2)
        self.preset_chips.pack(fill="x", pady=(3, 0))
        self.preset_buttons = {}
        self.preset_hint = None

        # ずんだもん化の変換元 (声質変換)
        self.vc_row = ctk.CTkFrame(panel, fg_color=PANEL2)
        self._label(self.vc_row, "① どっちを変換する？", 15, "bold").pack(
            anchor="w", padx=14, pady=(3, 3))
        vcbtns = ctk.CTkFrame(self.vc_row, fg_color=PANEL2)
        vcbtns.pack(fill="x", padx=14)
        self.vc_buttons = {}
        for vv, vl in (("song", "元の曲"), ("own", "自分の歌声")):
            b = ctk.CTkButton(vcbtns, text=vl, width=170, height=36, corner_radius=18,
                              fg_color="#2d174e", border_color="#7e42ad",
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
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=self._load_recognized_lyrics)
        self.lyrics_load_btn.pack(side="left", padx=(0, 4))
        self.fonts.append((self.lyrics_load_btn, 12, "bold"))
        self.lyrics_clear_btn = ctk.CTkButton(
            lrow, text="クリア", width=76, height=34, corner_radius=17,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=self._clear_lyrics)
        self.lyrics_clear_btn.pack(side="left", padx=4)
        self.fonts.append((self.lyrics_clear_btn, 12, "bold"))
        self.lyrics_box = ctk.CTkTextbox(self.lyrics_panel, height=92,
                                         corner_radius=16,
                                         fg_color="#120826",
                                         border_color="#7e42ad",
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
        self._label(
            self.vc_note_panel,
            "元の歌い方そのままに、声だけを選んだ声に変えます。歌詞は元のまま変わりません。歌詞を変えたいときは「自分の歌声」で、変えたい歌詞で歌った録音を使ってね。変換には曲の長さくらい（5分の曲で約8分）かかります。",
            12, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=14, pady=(0, 6))
        self._label(self.vc_note_panel, "② 歌わせる声", 13,
                    "bold").pack(anchor="w", padx=14, pady=(2, 2))
        refrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        refrow.pack(fill="x", padx=14)
        self.ref_menu = ctk.CTkOptionMenu(
            refrow, values=["ずんだもん"], width=232, height=38,
            corner_radius=18, fg_color="#2d174e", button_color="#5b2a86",
            button_hover_color="#7e42ad", text_color=TEXT,
            dropdown_fg_color="#2d174e", dropdown_text_color=TEXT,
            dropdown_hover_color="#5b2a86",
            font=ctk.CTkFont(size=14, weight="bold"),
            dropdown_font=ctk.CTkFont(size=14),
            command=self._on_ref_menu)
        self.ref_menu.pack(side="left")
        self.fonts.append((self.ref_menu, 14, "bold"))
        self.ref_play_btn = ctk.CTkButton(
            refrow, text="▶ 声を試聴", width=132, height=38, corner_radius=18,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self._play_vc_ref)
        self.ref_play_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.ref_play_btn, 14, "bold"))
        addrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        addrow.pack(fill="x", padx=14, pady=(4, 2))
        self.ref_add_btn = ctk.CTkButton(
            addrow, text="＋ 声を追加する", width=210, height=36, corner_radius=18,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            command=self._add_vc_ref)
        self.ref_add_btn.pack(side="left")
        self.fonts.append((self.ref_add_btn, 13, "bold"))
        self.ref_del_btn = ctk.CTkButton(
            addrow, text="選んでいる声を削除", width=170, height=36, corner_radius=18,
            fg_color="#2d174e", border_color="#7e42ad", border_width=2,
            state="disabled",
            command=self._delete_vc_ref)
        self.ref_del_btn.pack(side="left", padx=(6, 0))
        self.fonts.append((self.ref_del_btn, 13, "bold"))
        self._label(self.vc_note_panel,
                    "スマホで録った自分の声（会話でも歌でも）も追加できます",
                    11, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=14, pady=(0, 4))
        trow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        trow.pack(fill="x", padx=14, pady=2)
        self._label(trow, "自分の歌声の前後の無音を切る", 13, "bold").pack(
            side="left", padx=(0, 8))
        self.trim_buttons = {}
        for tv, tl in ((True, "切る"), (False, "切らない")):
            b = ctk.CTkButton(trow, text=tl, width=76, height=34, corner_radius=17,
                              fg_color="#2d174e", border_color="#7e42ad",
                              border_width=2,
                              command=lambda v=tv: self._set_vc_trim(v))
            b.pack(side="left", padx=3)
            self.trim_buttons[tv] = b
            self.fonts.append((b, 13, "bold"))
        strow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        strow.pack(fill="x", padx=14, pady=2)
        self._label(strow, "速さ・きれいさ", 13, "bold").pack(
            side="left", padx=(0, 8))
        self.steps_buttons = {}
        for sv, sl in ((15, "速い"), (25, "標準"), (35, "きれい")):
            b = ctk.CTkButton(strow, text=sl, width=76, height=34, corner_radius=17,
                              fg_color="#2d174e", border_color="#7e42ad",
                              border_width=2,
                              command=lambda v=sv: self._set_vc_steps(v))
            b.pack(side="left", padx=3)
            self.steps_buttons[sv] = b
            self.fonts.append((b, 13, "bold"))
        self._label(self.vc_note_panel,
                    "速い＝変換ステップ少なめで短時間／きれい＝じっくり高音質",
                    11, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=14, pady=(0, 4))
        karow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        karow.pack(fill="x", padx=10, pady=2)
        self._label(karow, "キーを声に自動で合わせる", 13, "bold").pack(
            side="left", padx=(0, 6))
        self.keyauto_buttons = {}
        for kv, kl in ((True, "合わせる"), (False, "合わせない")):
            b = ctk.CTkButton(karow, text=kl, width=88, height=34,
                              corner_radius=17,
                              fg_color="#2d174e", border_color="#7e42ad",
                              border_width=2,
                              command=lambda v=kv: self._set_vc_keyauto(v))
            b.pack(side="left", padx=3)
            self.keyauto_buttons[kv] = b
            self.fonts.append((b, 13, "bold"))
        clrow = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        clrow.pack(fill="x", padx=10, pady=2)
        self._label(clrow, "録音をきれいにしてから変換", 13, "bold").pack(
            side="left", padx=(0, 6))
        self.clean_buttons = {}
        for cv2, cl2 in ((True, "する"), (False, "しない")):
            b = ctk.CTkButton(clrow, text=cl2, width=88, height=34,
                              corner_radius=17,
                              fg_color="#2d174e", border_color="#7e42ad",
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
        self._label(wrow, "歌詞の聞き取り", 13, "bold").pack(
            side="left", padx=(0, 8))
        self.whisper_buttons = {}
        for wv, wl, ww in (("normal", "通常", 76),
                           ("high", "高精度（少し遅い）", 168)):
            b = ctk.CTkButton(wrow, text=wl, width=ww, height=34,
                              corner_radius=17,
                              fg_color="#2d174e", border_color="#7e42ad",
                              border_width=2,
                              command=lambda v=wv: self._set_whisper(v))
            b.pack(side="left", padx=3)
            self.whisper_buttons[wv] = b
            self.fonts.append((b, 13, "bold"))
        self._label(self.vc_note_panel,
                    "歌い直し方式で歌詞を聞き取る精度です（声質変換には影響しません）",
                    11, "normal", SUB, wraplength=400).pack(
            anchor="w", padx=14, pady=(0, 4))
        vcbtn_row = ctk.CTkFrame(self.vc_note_panel, fg_color=PANEL2)
        vcbtn_row.pack(anchor="w", padx=14, pady=(6, 12))
        self.vc_preview_btn = ctk.CTkButton(
            vcbtn_row, text="▶ 冒頭30秒だけ試す", width=210,
            height=42, fg_color=BLUE, text_color="#07303c",
            hover_color="#6fe5f8", corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._vc_preview)
        self.vc_preview_btn.pack(side="left")
        self.fonts.append((self.vc_preview_btn, 15, "bold"))
        self.compare_btn = ctk.CTkButton(
            vcbtn_row, text="声を聴き比べ", width=170,
            height=42, fg_color="#2d174e", text_color=TEXT,
            border_color="#7e42ad", border_width=2,
            hover_color="#5b2a86", corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"),
            command=self._open_compare)
        self.compare_btn.pack(side="left", padx=(8, 0))
        self.fonts.append((self.compare_btn, 15, "bold"))
        self.compare_results = ctk.CTkFrame(self.vc_note_panel,
                                            fg_color=PANEL2)
        self.compare_results.pack(fill="x", padx=14, pady=(0, 10))
        self.compare_rows = []

        # --- 右: リアルタイム編集 ---
        prev = ctk.CTkFrame(col_c, fg_color=PANEL2, border_color=BORDER,
                            border_width=2, corner_radius=24)
        prev.pack(fill="x")
        self.rt_panel = prev
        self._label(prev, "リアルタイム編集", 17, "bold").pack(
            anchor="w", padx=14, pady=(12, 2))
        self.rt_desc = self._label(
            prev, "試聴をはじめると、音の種類・キーを変えた瞬間に鳴り直します（ループ再生）。決まったら「この設定で出力」で本番ファイルを作ります",
            12, "normal", SUB, wraplength=400)
        self.rt_desc.pack(anchor="w", padx=14)
        prow = ctk.CTkFrame(prev, fg_color=PANEL2)
        prow.pack(fill="x", padx=14, pady=(8, 12))
        self.preview_btn = ctk.CTkButton(
            prow, text="▶ 試聴", width=110, height=44, fg_color=BLUE,
            text_color="#07303c", hover_color="#6fe5f8", corner_radius=20,
            font=ctk.CTkFont(size=15, weight="bold"), command=self._preview)
        self.preview_btn.pack(side="left", padx=(0, 4))
        self.stop_btn = ctk.CTkButton(
            prow, text="⏹ 停止", width=88, height=44, corner_radius=20, fg_color="#2d174e",
            border_color="#7e42ad", border_width=2, command=self._stop_sound)
        self.stop_btn.pack(side="left", padx=(0, 4))
        self.finalize_btn = ctk.CTkButton(
            prow, text="この設定で出力", width=140, height=44, corner_radius=20, fg_color=GREEN,
            text_color="#08130b",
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
            button_hover_color="#ff8fb8",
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
            button_hover_color="#ff8fb8",
            command=lambda v: (self.accomp_val.configure(
                text=f"{int(float(v))}%"), self._schedule_mix()))
        self.accomp_slider.set(100)
        self.accomp_slider.pack(side="left", fill="x", expand=True)
        mrow = ctk.CTkFrame(self.mixer, fg_color=PANEL2)
        mrow.pack(fill="x", padx=14, pady=(8, 12))
        self.mix_play_btn = ctk.CTkButton(
            mrow, text="▶ ミックスを聴く", width=160, height=44, fg_color=BLUE,
            text_color="#07303c", hover_color="#6fe5f8", corner_radius=20,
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

    # ---------- 背景ビスタ (夕焼け・ヤシ・波) ----------
    # 最下部の帯だけを 180ms 間隔で描き直す控えめなアニメーション。
    # 変換ジョブ実行中 (self.proc あり) は位相も止めて完全休止する。
    def _vista_scene(self, w):
        import random
        c = self.vista
        c.delete("all")
        self._vista_bands = []
        bands = [(0, 10), (10, 20), (20, 29), (29, 37), (37, 42), (42, 47)]
        for i, (y0, y1) in enumerate(bands):
            self._vista_bands.append(
                c.create_rectangle(-2, y0, w + 2, y1 + 1, outline="",
                                   fill=_VISTA_SKIES[0][i]))
        self._vista_sun_glow = c.create_oval(0, 0, 10, 10, outline="",
                                             fill="#f2765c")
        self._vista_sun = c.create_oval(0, 0, 10, 10, outline="",
                                        fill="#ffd76a")
        c.create_rectangle(-2, 46, w + 2, 79, outline="", fill="#0b2036")
        self._vista_waves = []
        for col in ("#177e99", "#1fa8c9", "#b04a72", "#2fd4f2"):
            self._vista_waves.append(
                c.create_line(0, 0, 1, 1, fill=col, width=2, smooth=True))
        self._vista_stars = []
        rnd = random.Random(42)
        for _ in range(7):
            x = rnd.uniform(30, max(60, w - 30))
            y = rnd.uniform(3, 18)
            r = rnd.uniform(0.9, 1.7)
            self._vista_stars.append(
                (c.create_oval(x - r, y - r, x + r, y + r, outline="",
                               fill="#3a2060"), rnd.uniform(0, 6.28)))
        self._vista_palms = []
        specs = [(46, 8, 30), (110, 26, 20), (int(w * 0.30), 46, 13),
                 (w - 128, 22, 22), (w - 56, 6, 32)]
        for bx, cy, lean in specs:
            trunk = c.create_line(0, 0, 1, 1, fill="#0a0618", width=5,
                                  smooth=True, capstyle="round")
            fronds = []
            for _ in range(6):
                fronds.append(c.create_line(0, 0, 1, 1, fill="#0a0618",
                                            width=3, smooth=True,
                                            capstyle="round"))
            self._vista_palms.append((bx, cy, lean, trunk, fronds))
        self._vista_scene_w = w
        self._vista_sky_idx = 0
        self._vista_draw()

    def _vista_draw(self):
        c = self.vista
        w = self._vista_scene_w
        t = self._vista_phase
        # 太陽: 水平線の際でゆっくり上下
        sx = w * 0.62
        sy = 45 + math.sin(t * 0.45) * 1.5
        c.coords(self._vista_sun_glow, sx - 17, sy - 17, sx + 17, sy + 17)
        c.coords(self._vista_sun, sx - 10, sy - 10, sx + 10, sy + 10)
        # 波: 4本の波線が位相をずらしてゆっくり揺れる
        for i, ln in enumerate(self._vista_waves):
            base = 53 + i * 7
            amp = 1.5 + i * 0.35
            sp = 0.55 + i * 0.13
            pts = []
            x = -10
            while x <= w + 10:
                pts += [x, base + math.sin(x * 0.021 + t * sp + i * 1.3) * amp]
                x += 26
            c.coords(ln, *pts)
        # 星: ほのかに明滅
        for oid, off in self._vista_stars:
            b = 0.5 + 0.5 * math.sin(t * 0.8 + off)
            c.itemconfigure(oid, fill="#ffd7ec" if b > 0.72 else "#3a2060")
        # ヤシ: 幹の先と葉が風でゆっくり揺れる
        dxs = (-1.0, -0.72, -0.38, 0.38, 0.72, 1.0)
        for bx, cy, lean, trunk, fronds in self._vista_palms:
            sway = math.sin(t * 0.6 + bx) * 2.2
            cx = bx + lean + sway
            midx = bx + lean * 0.4 + sway * 0.4
            midy = (79 + cy) / 2 + 6
            c.coords(trunk, bx, 79, midx, midy, cx, cy)
            for i, fo in enumerate(fronds):
                dx = dxs[i]
                ln = 27 - abs(i - 2.5) * 2.0
                ex = cx + dx * ln + sway * 1.6
                ey = cy + 7 + abs(dx) * 9 + math.sin(t * 0.6 + i * 1.1) * 1.2
                mx = cx + dx * ln * 0.55
                my = cy - 5 - (1 - abs(dx)) * 3
                c.coords(fo, cx, cy, mx, my, ex, ey)

    def _vista_tick(self):
        try:
            if not self.winfo_exists():
                return
            if self.proc is None and self.winfo_viewable():
                w = self.vista.winfo_width()
                if w > 50 and (self._vista_scene_w == 0
                               or abs(w - self._vista_scene_w) > 40):
                    self._vista_scene(w)
                elif self._vista_scene_w:
                    self._vista_phase += 0.055
                    step = int(self._vista_phase // 2.2) % len(_VISTA_SKIES)
                    if step != self._vista_sky_idx:
                        self._vista_sky_idx = step
                        for oid, col in zip(self._vista_bands,
                                            _VISTA_SKIES[step]):
                            self.vista.itemconfigure(oid, fill=col)
                    self._vista_draw()
        except Exception:
            pass
        try:
            self.after(180, self._vista_tick)
        except Exception:
            pass

    # ---------- 状態の反映 ----------
    def _set_text_size(self, large):
        self.large = large
        self.settings["large"] = large
        save_settings(self.settings)
        self._apply_text_size()

    def _apply_text_size(self):
        scale = 1.3 if self.large else 1.0
        for w, base, weight in self.fonts:
            try:
                w.configure(font=ctk.CTkFont(size=int(base * scale), weight=weight))
            except Exception:
                pass
        on = {"fg_color": ACCENT, "text_color": "#14161a", "border_color": ACCENT}
        off = {"fg_color": "#2d174e", "text_color": TEXT, "border_color": "#7e42ad"}
        self.btn_large.configure(**(on if self.large else off))
        self.btn_normal.configure(**(off if self.large else on))

    def _chip(self, btn, selected):
        if selected:
            btn.configure(fg_color=ACCENT, text_color="#14161a", border_color=ACCENT)
        else:
            btn.configure(fg_color="#2d174e", text_color=TEXT, border_color="#7e42ad")

    def _set_mode(self, key):
        self.mode = key
        self.settings["mode"] = key
        if key in TONES and self.tone not in dict(TONES[key]):
            self.tone = TONES[key][0][0]
            self.settings["tone"] = self.tone
        save_settings(self.settings)
        self._apply_mode()

    def _apply_mode(self):
        for key, b in self.mode_buttons.items():
            if key == self.mode:
                b.configure(border_color=ACCENT, fg_color="#3d1638")
            else:
                b.configure(border_color=BORDER, fg_color=PANEL)
        # 音の種類チップを作り直す
        for b in self.tone_buttons.values():
            b.destroy()
        self.tone_buttons = {}
        tones = TONES.get(self.mode)
        if tones and self.mode != "zunda":
            self.tone_label.configure(text="音の種類")
            self.tone_row.pack(fill="x", padx=14, pady=4)
            for i, (tk_, tl) in enumerate(tones):
                b = ctk.CTkButton(self.tone_chips, text=tl, width=118, corner_radius=16,
                                  height=36,
                                  border_width=2,
                                  command=lambda v=tk_: self._set_tone(v))
                b.grid(row=i // 3, column=i % 3, padx=3, pady=3)
                self.tone_buttons[tk_] = b
                self.fonts.append((b, 14, "bold"))
                self._chip(b, tk_ == self.tone)
        else:
            self.tone_row.pack_forget()
        self._set_key(self.key_shift)
        self._set_fmt(self.fmt)
        self._set_sensitivity(self.sensitivity)
        self._set_sep_quality(self.sep_shifts)
        if self.mode == "score":
            self.fmt_note.configure(text="楽譜化は MIDI＋MusicXML で保存します")
        elif self.mode == "separate":
            self.fmt_note.configure(text="ボーカルと伴奏の2ファイルができます")
        elif self.mode == "zunda":
            self.fmt_note.configure(text="選んだ声の歌声＋伴奏と、歌声だけの2ファイルができます")
        else:
            self.fmt_note.configure(text="MIDIファイルも一緒に保存します")
        if self.mode in ("piano", "guitar"):
            self.rt_desc.configure(
                text="試聴をはじめると、音の種類・キーを変えた瞬間に鳴り直します（ループ再生）。決まったら「この設定で出力」で本番ファイルを作ります")
        elif self.mode == "separate":
            self.rt_desc.configure(
                text="試聴をはじめると、冒頭30秒で声と音楽を分けて試せます。下のミキサーでバランスを調整して、決まったら「この設定で出力」で全体を分離します（バランスも反映されます）")
        else:
            self.rt_desc.configure(
                text="このモードでは試聴は使えません")
        # ずんだもん化は声質変換が既定: 歌詞パネルは出さず説明パネルを出す
        self.lyrics_panel.pack_forget()
        if self.mode == "zunda":
            self.vc_row.pack(fill="x", pady=3)
            self.vc_note_panel.pack(fill="x", pady=(0, 12))
        else:
            self.vc_row.pack_forget()
            self.vc_note_panel.pack_forget()
        self._set_vc_source(self.vc_source)
        if self.mode in ("piano", "guitar", "separate"):
            self.rt_panel.pack(fill="x", pady=(0, 0))
        else:
            self.rt_panel.pack_forget()
        self._apply_text_size()

    def _set_tone(self, v):
        self.tone = v
        self.settings["tone"] = v
        save_settings(self.settings)
        for tk_, b in self.tone_buttons.items():
            self._chip(b, tk_ == v)
        self._schedule_rerender()

    def _set_sensitivity(self, v):
        self.sensitivity = v
        self.settings["sensitivity"] = v
        save_settings(self.settings)
        for sv, b in getattr(self, "sens_buttons", {}).items():
            self._chip(b, sv == v)
        # 細かさが変わると採譜し直しが必要
        if self.render_source_key and \
                self.render_source_key[1] != v:
            self.render_source = None
            self.render_source_key = None

    def _set_sep_quality(self, v):
        self.sep_shifts = str(v)
        self.settings["sep_shifts"] = self.sep_shifts
        save_settings(self.settings)
        for qv, b in getattr(self, "sep_buttons", {}).items():
            self._chip(b, qv == self.sep_shifts)

    def _set_vc_source(self, v):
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

    def _set_chime(self, v):
        self.chime = bool(v)
        self.settings["chime"] = self.chime
        save_settings(self.settings)
        for cv, b in getattr(self, "chime_buttons", {}).items():
            self._chip(b, cv == self.chime)

    # ---------- 設定プリセット ----------
    def _preset_snapshot(self):
        """今の設定一式 (モード＋主な設定) をプリセット用に写す。"""
        return {"mode": self.mode, "tone": self.tone, "format": self.fmt,
                "key": self.key_shift, "sensitivity": self.sensitivity,
                "sep_shifts": self.sep_shifts, "vc_source": self.vc_source,
                "vc_trim": self.vc_trim, "vc_steps": self.vc_steps,
                "whisper": self.whisper,
                "vc_keyauto": self.vc_keyauto, "vc_clean": self.vc_clean,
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
            messagebox.showinfo(
                "おとへん工房",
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
        messagebox.showinfo("おとへん工房", f"「{name}」を保存しました")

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
        if "chime" in d:
            self._set_chime(bool(d["chime"]))
        if isinstance(d.get("key"), int):
            self._set_key(d["key"])
        if d.get("format") in ("mp3", "wav", "flac"):
            self._set_fmt(d["format"])
        if d.get("sensitivity") in ("few", "normal", "many"):
            self._set_sensitivity(d["sensitivity"])
        if d.get("sep_shifts") in ("1", "4"):
            self._set_sep_quality(d["sep_shifts"])
        mode = d.get("mode")
        if mode in [m[0] for m in MODES]:
            self._set_mode(mode)
            tones = dict(TONES.get(mode, []))
            if d.get("tone") in tones:
                self._set_tone(d["tone"])
        self._rebuild_preset_chips()
        self.status_label.configure(
            text=f"プリセット「{name}」を読み込みました")

    def _delete_preset(self):
        name = self.preset_sel
        if not name:
            return
        if not messagebox.askyesno(
                "おとへん工房", f"プリセット「{name}」を削除しますか？"):
            return
        self.presets = [p for p in self.presets if p["name"] != name]
        self.preset_sel = ""
        self._store_presets()
        messagebox.showinfo("おとへん工房", f"「{name}」を削除しました")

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
            messagebox.showerror("おとへん工房",
                                 "声ファイルのコピーに失敗しました")
            return
        self.vc_refs.append({"name": name, "path": dst})
        self.settings["vc_refs"] = self.vc_refs
        save_settings(self.settings)
        self._rebuild_ref_menu()
        self._set_vc_ref(dst)
        messagebox.showinfo("おとへん工房", f"「{name}」を追加しました")

    def _delete_vc_ref(self):
        """選択中の登録ボイスを削除する。内蔵ずんだもん (path="") は消せない。
        消したら選択は自動でずんだもんに戻る。"""
        path = self.vc_ref_sel
        if not path:
            return
        refdir = os.path.join(BASE, "vc_refs")
        if os.path.dirname(os.path.abspath(path)) != \
                os.path.abspath(refdir):
            messagebox.showerror("おとへん工房",
                                 "登録フォルダの外のファイルは消せません")
            return
        name = next((r["name"] for r in self.vc_refs
                     if r["path"] == path), "この声")
        if not messagebox.askyesno(
                "おとへん工房",
                f"「{name}」を削除しますか？\n"
                "（内蔵の声は消えません）"):
            return
        try:
            os.remove(path)
        except Exception:
            messagebox.showerror("おとへん工房",
                                 "声ファイルを消せませんでした")
            return
        self.vc_refs = [r for r in self.vc_refs if r["path"] != path]
        self.settings["vc_refs"] = self.vc_refs
        save_settings(self.settings)
        self._rebuild_ref_menu()
        self._set_vc_ref("")
        messagebox.showinfo("おとへん工房", f"「{name}」を削除しました")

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
                self.result_label.configure(text="\n".join(lines))
        except Exception:
            pass

    def _set_key(self, v):
        self.key_shift = v
        self.settings["key"] = v
        save_settings(self.settings)
        for kv, b in self.key_buttons.items():
            self._chip(b, kv == v)
        self._schedule_rerender()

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
                text=f"まとめて変換: {len(files)}ファイル"
                     f"（1件目: {_ellipsis_mid(os.path.basename(files[0]), 40)}）",
                text_color=TEXT)

    def _set_input(self, path):
        self.input_path = path
        self.input_paths = [path]
        self.batch_queue = []
        self.batch_total = 0
        self.render_source = None
        self.render_source_key = None
        self.rt_base = {}
        self.mix_vocal = None
        self.mix_accomp = None
        try:
            self.mixer.pack_forget()
        except Exception:
            pass
        name = _ellipsis_mid(os.path.basename(path), 44)
        try:
            size = os.path.getsize(path) / (1024 * 1024)
            label = f"選択中: {name}（{size:.1f} MB）"
        except Exception:
            label = f"選択中: {name}"
        self.file_label.configure(text=label, text_color=TEXT)
        # 長さ・形式を裏で調べてラベルに足す (軽い probe)
        self._probe_token += 1
        threading.Thread(target=self._probe_thread,
                         args=(path, self._probe_token),
                         daemon=True).start()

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
            messagebox.showinfo("おとへん工房",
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
        self._stop_sound()
        self.destroy()

    # ---------- ジョブ実行 ----------
    def _launch(self, cmd, kind):
        if self.proc:
            return False
        if not os.path.exists(VENV_PY):
            messagebox.showerror("おとへん工房",
                                 "変換エンジンが見つかりません（venv）")
            return False
        self.job_kind = kind
        self.job_done_paths = []
        self.job_error = False
        self.job_started = time.time()
        self.last_failed = None
        try:
            self.retry_btn.pack_forget()
        except Exception:
            pass
        if kind in ("main", "vcprev", "vcmp"):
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
        else:
            self._start()

    def _settings_args(self):
        return ["--tone", self.tone,
                "--tempo", "100",
                "--key", str(self.key_shift),
                "--sensitivity", self.sensitivity]

    def _start(self):
        if self.proc:
            return
        if not self.input_path:
            messagebox.showinfo("おとへん工房", "先にファイルを選んでね")
            return
        if len(self.input_paths) > 1:
            self.batch_queue = list(self.input_paths[1:])
            self.batch_total = len(self.input_paths)
        else:
            self.batch_queue = []
            self.batch_total = 0
        self._launch_main()

    def _launch_main(self):
        os.makedirs(OUTDIR, exist_ok=True)
        self._stop_sound()
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", self.mode,
               "--format", self.fmt, "--outdir", OUTDIR,
               "--shifts", self.sep_shifts] + self._settings_args()
        if self.mode == "zunda":
            cmd += ["--vc-source", self.vc_source,
                    "--vc-trim", "1" if self.vc_trim else "0",
                    "--vc-steps", str(self.vc_steps),
                    "--vc-keyauto", "1" if self.vc_keyauto else "0",
                    "--vc-clean", "1" if self.vc_clean else "0",
                    "--vc-name", self._current_vc_name(),
                    "--whisper", self.whisper]
            ref = self._current_vc_ref()
            if ref:
                cmd += ["--vc-ref", ref]
        if self._launch(cmd, "main"):
            self.start_btn.configure(state="disabled", text="変換中…")
            self.progress.set(0)
            self.result_label.configure(text="")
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
            messagebox.showinfo("おとへん工房", "先にファイルを選んでね")
            return
        os.makedirs(OUTDIR, exist_ok=True)
        self._stop_sound()
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", "zunda",
               "--format", self.fmt, "--outdir", OUTDIR,
               "--shifts", self.sep_shifts,
               "--vc-source", self.vc_source,
               "--vc-trim", "1" if self.vc_trim else "0",
               "--vc-steps", str(self.vc_steps),
               "--vc-keyauto", "1" if self.vc_keyauto else "0",
               "--vc-clean", "1" if self.vc_clean else "0",
               "--vc-name", self._current_vc_name(),
               "--preview-sec", "30"] + self._settings_args()
        ref = self._current_vc_ref()
        if ref:
            cmd += ["--vc-ref", ref]
        if self._launch(cmd, "vcprev"):
            self.status_label.configure(text="冒頭30秒を変換しています…")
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
            messagebox.showinfo("おとへん工房",
                                "変換中は聴き比べできません")
            return
        if not self.input_path:
            messagebox.showinfo("おとへん工房", "先にファイルを選んでね")
            return
        choices = self._voice_choices()
        if len(choices) < 2:
            messagebox.showinfo("おとへん工房",
                                "聴き比べには声が2つ以上必要です")
            return
        dlg = ctk.CTkToplevel(self)
        dlg.title("声を聴き比べ")
        dlg.configure(fg_color=BG)
        dlg.transient(self)
        scale = 1.3 if self.large else 1.0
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
                font=ctk.CTkFont(size=int(14 * scale)),
                fg_color=ACCENT, hover_color="#ff8fb8",
                text_color=TEXT, corner_radius=8)
            cb.pack(anchor="w", padx=22, pady=3)
        btnrow = ctk.CTkFrame(dlg, fg_color=BG)
        btnrow.pack(fill="x", padx=18, pady=(12, 16))
        startb = ctk.CTkButton(
            btnrow, text="聴き比べスタート", width=190, height=42,
            fg_color=BLUE, text_color="#07303c", hover_color="#6fe5f8",
            corner_radius=20, font=ctk.CTkFont(size=15, weight="bold"),
            command=lambda: self._start_compare(dlg, choices, vars_))
        startb.pack(side="left")
        self.fonts.append((startb, 15, "bold"))
        cancelb = ctk.CTkButton(
            btnrow, text="やめる", width=110, height=42,
            corner_radius=20, fg_color="#2d174e",
            border_color="#7e42ad", border_width=2,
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
            messagebox.showinfo("おとへん工房", "声を2つ以上選んでね",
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
            messagebox.showerror("おとへん工房",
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
                fg_color=BLUE, text_color="#07303c",
                hover_color="#6fe5f8",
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
            messagebox.showinfo("おとへん工房", "先にファイルを選んでね")
            return
        stem = os.path.splitext(os.path.basename(self.input_path))[0]
        stem = stem.strip().rstrip(". ")
        for ch in '\\/:*?"<>|':
            stem = stem.replace(ch, "_")
        path = os.path.join(OUTDIR, f"{stem}_ずんだもん歌詞.txt")
        if not os.path.exists(path):
            messagebox.showinfo(
                "おとへん工房",
                "この曲の聞き取り歌詞はまだないよ。歌詞なしで1回変換すると作られます")
            return
        try:
            text = open(path, encoding="utf-8").read()
        except Exception:
            messagebox.showinfo("おとへん工房", "歌詞ファイルを読み込めませんでした")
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
        if self.mode not in ("piano", "guitar"):
            messagebox.showinfo(
                "おとへん工房",
                "試聴はピアノ化・ギター化・声と音楽を分けるのときに使えます")
            return
        if self.render_source and os.path.exists(self.render_source):
            self._apply_rt()
            return
        if not self.input_path:
            messagebox.showinfo("おとへん工房", "先にファイルを選んでね")
            return
        self._stop_sound()
        cmd = [VENV_PY, ENGINE, "--input", self.input_path,
               "--mode", "preview"] + self._settings_args()
        if self._launch(cmd, "preview"):
            self.status_label.configure(text="試聴の準備をしています…")
            self.progress.set(0)

    def _schedule_rerender(self):
        if getattr(self, "_rerender_job", None):
            try:
                self.after_cancel(self._rerender_job)
            except Exception:
                pass
            self._rerender_job = None
        if self.mode not in ("piano", "guitar"):
            return
        if not self.render_source:
            return
        self._rerender_job = self.after(250, self._apply_rt)

    def _sep_preview(self):
        """分離モードの試聴: 冒頭30秒を仮分離してミキサーで試せるようにする。"""
        if not self.input_path:
            messagebox.showinfo("おとへん工房", "先にファイルを選んでね")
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
        try:
            self.mixer.pack(fill="x", pady=(12, 0))
        except Exception:
            pass

    def _apply_rt(self):
        """現在の設定を試聴音声へ即時反映する (リアルタイム編集)。"""
        self._rerender_job = None
        if self.mode not in ("piano", "guitar") or not self.render_source:
            return
        if not os.path.exists(self.render_source):
            return
        if self.proc:
            self.rt_pending = True
            return
        tone = self.tone
        base = self.rt_base.get(tone)
        if not base or not os.path.exists(base):
            workdir = os.path.dirname(self.render_source)
            base = os.path.join(workdir, f"preview_base_{tone}.wav")
            self.rt_base[tone] = base
            cmd = [VENV_PY, ENGINE, "--mode", "render",
                   "--midi", self.render_source, "--out", base,
                   "--maxsec", "30", "--tone", tone,
                   "--tempo", "100", "--key", "0"]
            if self._launch(cmd, "rtbase"):
                self.status_label.configure(text="試聴用の音を作っています…")
            return
        tempo = 100
        key = self.key_shift
        if tempo == 100 and key == 0:
            self._play(base, loop=True)
            self.status_label.configure(text="試聴中（ループ再生）")
            return
        workdir = os.path.dirname(self.render_source)
        out = os.path.join(workdir, "preview_play.wav")
        cmd = [VENV_PY, ENGINE, "--mode", "shift",
               "--base", base, "--out", out,
               "--tempo", str(tempo), "--key", str(key)]
        if self._launch(cmd, "rtshift"):
            self.status_label.configure(text="今の設定で鳴らし直しています…")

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
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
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
            ver = _update_available()
            if ver:
                self.msg_queue.put(f"__UPDATE__ {ver}")
        except Exception:
            pass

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
                            messagebox.showinfo(
                                "おとへん工房",
                                f"新しいバージョン v{ver} があります。\n"
                                "GitHub のリリースページから入手できます。")
                        except Exception:
                            pass
                    continue
                if line == "__EXIT__":
                    self.start_btn.configure(state="normal", text="変換スタート")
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
                        self._show_recent_outputs()
                        if batch_next is None and self.job_done_paths \
                                and not self.job_error and self.chime:
                            self._play_chime()
                    self.job_kind = None
                    if batch_next is not None:
                        self.input_path = batch_next
                        self.render_source = None
                        self.render_source_key = None
                        self.rt_base = {}
                        idx = self.batch_total - len(self.batch_queue)
                        self.file_label.configure(
                            text=f"まとめて変換中（{idx}/{self.batch_total}件目）: "
                                 f"{_ellipsis_mid(os.path.basename(batch_next), 44)}",
                            text_color=TEXT)
                        self.after(800, self._launch_main)
                    if self.rt_pending:
                        self.rt_pending = False
                        self._apply_rt()
                    elif self.mix_pending:
                        self.mix_pending = False
                        self._mix_preview()
                elif line.startswith("__PLAYWAV__ "):
                    try:
                        pth, lp = line[len("__PLAYWAV__ "):].rsplit("|", 1)
                        self._play_wav(pth, loop=(lp == "1"))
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
                                    text=f"選択中: {name}（{size:.1f} MB"
                                         f" ・ {int(dur) // 60}:"
                                         f"{int(dur) % 60:02d}"
                                         f" ・ {fmtname}）",
                                    text_color=TEXT)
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
                            self.progress.set(
                                (self.batch_index - 1 + frac)
                                / self.batch_total)
                        else:
                            self.progress.set(frac)
                    except ValueError:
                        pass
                elif line.startswith("CACHED "):
                    path = line[7:]
                    if os.path.exists(path):
                        self.render_source = path
                        self.render_source_key = (self.input_path,
                                                  self.sensitivity)
                elif line.startswith("DONE "):
                    path = line[5:]
                    self.job_done_paths.append(path)
                    if self.job_kind == "sepprev":
                        self.status_label.configure(
                            text="試聴の準備ができました")
                    elif self.job_kind in ("preview", "mix", "rtshift",
                                           "vcprev"):
                        self._play(path, loop=True)
                        if self.job_kind == "mix":
                            self.status_label.configure(
                                text="ミックス試聴中（冒頭30秒・ループ）")
                        elif self.job_kind == "vcprev":
                            self.status_label.configure(
                                text="試聴中（冒頭30秒・ループ）")
                        else:
                            self.status_label.configure(
                                text="試聴中（ループ再生）")
                    elif self.job_kind == "rtbase":
                        tempo = 100
                        if tempo == 100 and self.key_shift == 0:
                            self._play(path, loop=True)
                            self.status_label.configure(
                                text="試聴中（ループ再生）")
                        else:
                            self.rt_pending = True
                    else:
                        cur = self.result_label.cget("text")
                        self.result_label.configure(
                            text=(cur + "\n" if cur else "できたよ：\n") +
                            os.path.basename(path))
                elif line.startswith("ERROR "):
                    self.job_error = True
                    self.status_label.configure(text="エラー")
                    if self.job_kind in ("main", "vcprev") \
                            and not self.batch_total:
                        # 単発ジョブのエラーだけ「もう一度試す」を出す
                        self.last_failed = self.job_kind
                        try:
                            self.retry_btn.pack(side="right",
                                                padx=(6, 0))
                        except Exception:
                            pass
                    messagebox.showerror("おとへん工房", line[6:])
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
            self.mixer.pack(fill="x", pady=(12, 0))
            self.status_label.configure(
                text="分離できました。下のスライダーでバランス調整できます")

    def _open_outdir(self):
        os.makedirs(OUTDIR, exist_ok=True)
        os.startfile(OUTDIR)


if __name__ == "__main__":
    App().mainloop()
