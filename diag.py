# -*- coding: utf-8 -*-
r"""環境診断モジュール (v2.7.0 項目3: セルフチェック＋診断つきレポート、
および「依存バージョンの画面表示」の実体)。

配置想定: otohen\diag.py (app.py と同じフォルダ)。
app.py 本体 (exe にコンパイルされる側) から import して使う想定だが、
重い・失敗しやすい調査はすべて「venv の python をサブプロセスで叩く」
形にしてある (app.py 本体の import 環境を汚さない / 失敗しても
アプリを巻き込まない)。このモジュール自体は標準ライブラリのみ。

診断項目 (友達サポートで実際に起きた問題に対応):
  - versions : venv 内の主要ライブラリ版数
               (torch / torchaudio / transformers / huggingface-hub /
                tokenizers / numpy / sounddevice / demucs)
               → 依存ずれ (g83c1 の tokenizers/hub ずれ) の検出用
  - ffmpeg   : imageio-ffmpeg 同梱バイナリ or PATH 上の ffmpeg 有無
               → [WinError 2] (ffmpeg 欠落) の検出用
  - gpu      : nvidia-smi の GPU 名・ドライバ・VRAM、
               torch.cuda.is_available() (任意・少し重い)
  - audio    : sounddevice のデバイス一覧 (名前 / 入力ch / 出力ch /
               既定サンプルレート) と既定入出力
               → 48kHz でない機器・チャンネル数エラー (Audient -9998)
                 の切り分け用。VOXFORGE は 48kHz 前提なので、
                 Windows の既定入出力機器 (WASAPI) のレートが
                 48000 でない場合に警告文を出す。

使い方:
  diag = run_all(BASE)            # dict が返る (失敗項目は空/None)
  text = format_text(diag)        # レポート添付・画面表示用の平文
  warns = diag["warnings"]        # 平易な日本語の警告リスト

レポートへの載せ方 (重要):
  受付側 (Apps Script) は決まったフィールドしかスプレッドシートに
  落とさない可能性が高い。新フィールド "diag" を足しても捨てられる
  恐れがあるため、v2.7.0 では build_report の "log" フィールド末尾に
  format_text() を連結する方式を推奨 (受付側の変更不要)。
  詳細は RISKS.md 参照。
"""
import glob
import json
import os
import shutil
import subprocess

# 依存ずれ検出用の「想定版数」(v1.6.0 統合 venv のピン留め。
# セットアップ側 setup_engines.ps1 の最終ピンと一致させること)
EXPECTED_VERSIONS = {
    "torch": "2.11.0",
    "transformers": "4.57.3",
    "huggingface-hub": "0.34.0",
    "tokenizers": "0.22.2",
    "numpy": "1.26.4",
}

_VERSION_PROBE = """
import importlib.metadata as m
import json, sys
names = ["torch", "torchaudio", "torchvision", "transformers",
         "huggingface-hub", "tokenizers", "numpy", "sounddevice",
         "demucs"]
out = {"python": sys.version.split()[0]}
for n in names:
    try:
        out[n] = m.version(n)
    except Exception:
        out[n] = None
print(json.dumps(out))
"""

_AUDIO_PROBE = """
import json
import sounddevice as sd
apis = sd.query_hostapis()
devs = []
for i, d in enumerate(sd.query_devices()):
    ha = d["hostapi"]
    devs.append({
        "idx": i,
        "name": d["name"],
        "in_ch": d["max_input_channels"],
        "out_ch": d["max_output_channels"],
        "rate": d["default_samplerate"],
        "hostapi": ha,
        "hostapi_name": apis[ha]["name"] if 0 <= ha < len(apis) else "",
    })
try:
    din, dout = sd.default.device
except Exception:
    din, dout = -1, -1


def _nm(i):
    try:
        return devs[i]["name"] if 0 <= i < len(devs) else ""
    except Exception:
        return ""


print(json.dumps({"devices": devs, "default_in": din,
                  "default_out": dout,
                  "default_in_name": _nm(din),
                  "default_out_name": _nm(dout)}))
"""

_CUDA_PROBE = (
    "import torch, json;"
    "print(json.dumps({"
    "'available': torch.cuda.is_available(),"
    "'device': (torch.cuda.get_device_name(0)"
    " if torch.cuda.is_available() else ''),"
    "'cuda': torch.version.cuda}))"
)


def _run_py(py, code, timeout=30):
    """venv python で短いコードを実行し、最後の stdout 行を JSON で読む。"""
    try:
        r = subprocess.run([py, "-c", code], capture_output=True,
                           text=True, timeout=timeout)
        lines = (r.stdout or "").strip().splitlines()
        if lines:
            return json.loads(lines[-1])
    except Exception:
        pass
    return None


def collect_versions(venv_py):
    if not venv_py or not os.path.exists(venv_py):
        return {}
    return _run_py(venv_py, _VERSION_PROBE, timeout=30) or {}


def check_ffmpeg(base):
    """sep_roformer.py と同じ手つきで同梱 ffmpeg を探す。"""
    cand = glob.glob(os.path.join(
        base, "venv", "Lib", "site-packages", "imageio_ffmpeg",
        "binaries", "ffmpeg*.exe"))
    if cand:
        return {"ok": True, "path": cand[0], "source": "bundled"}
    w = shutil.which("ffmpeg")
    if w:
        return {"ok": True, "path": w, "source": "PATH"}
    return {"ok": False, "path": "", "source": ""}


def collect_gpu(venv_py=None, with_cuda=False):
    gpu = {"name": "", "driver": "", "vram_mb": None, "cuda": None}
    try:
        r = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,driver_version,memory.total",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=6)
        lines = (r.stdout or "").strip().splitlines()
        if lines:
            parts = [p.strip() for p in lines[0].split(",")]
            if len(parts) >= 3:
                gpu["name"] = parts[0]
                gpu["driver"] = parts[1]
                try:
                    gpu["vram_mb"] = int(parts[2].split()[0])
                except Exception:
                    pass
    except Exception:
        pass
    if with_cuda and venv_py and os.path.exists(venv_py):
        gpu["cuda"] = _run_py(venv_py, _CUDA_PROBE, timeout=60)
    return gpu


def collect_audio(venv_py):
    if not venv_py or not os.path.exists(venv_py):
        return None
    return _run_py(venv_py, _AUDIO_PROBE, timeout=30)


def run_all(base, venv_py=None, with_cuda=False):
    """診断一式。venv_py 省略時は base\\venv\\Scripts\\python.exe。"""
    if venv_py is None:
        venv_py = os.path.join(base, "venv", "Scripts", "python.exe")
    warnings = []
    versions = collect_versions(venv_py)
    for name, want in EXPECTED_VERSIONS.items():
        got = versions.get(name)
        if got and not str(got).startswith(want):
            warnings.append(
                f"ライブラリ {name} の版数が想定と違います"
                f" (現在 {got} / 想定 {want} 系)。"
                "追加セットアップの入れ直しで直ることがあります")
    ffmpeg = check_ffmpeg(base)
    if not ffmpeg["ok"]:
        warnings.append(
            "音声変換に使う ffmpeg が見つかりません。"
            "追加セットアップの入れ直しで直ることがあります")
    gpu = collect_gpu(venv_py, with_cuda=with_cuda)
    if not gpu["name"]:
        warnings.append(
            "NVIDIA の GPU が見つかりませんでした。"
            "処理がとても遅くなる (または動かない) ことがあります")
    audio = collect_audio(venv_py)
    if audio:
        # レート警告は「Windows の既定入出力機器」だけを対象にする。
        # 同じ機器でも host API ごとに名目レートが違い (MME は 44100 を
        # 返しがち)、仮想デバイスも多数あるため、全機器を走査すると
        # 実害のない警告だらけになる。判定には Windows の既定形式を
        # 反映する WASAPI エントリの値を使う。機器名は API ごとに
        # 末尾が切れることがあるので前方一致でも照合する。
        targets = []
        for key in ("default_in_name", "default_out_name"):
            nm = str(audio.get(key, "") or "")
            if nm and "sound mapper" not in nm.lower():
                targets.append(nm)
        warned = set()
        for d in audio.get("devices", []):
            if "wasapi" not in str(d.get("hostapi_name", "")).lower():
                continue
            name = str(d.get("name", ""))
            hit = False
            for t in targets:
                if name == t \
                        or (len(t) >= 12 and name.startswith(t.rstrip())) \
                        or (len(name) >= 12 and t.startswith(name.rstrip())):
                    hit = True
                    break
            if not hit or name in warned:
                continue
            if not (d.get("in_ch", 0) > 0 or d.get("out_ch", 0) > 0):
                continue
            try:
                rate = float(d["rate"])
            except Exception:
                continue
            if abs(rate - 48000.0) > 1.0:
                warnings.append(
                    f"音声機器「{name}」のサンプルレートが "
                    f"{int(rate)} Hz です。VOXFORGE は "
                    "48000 Hz 前提なので、Windows のサウンド設定で "
                    "48000 Hz に合わせてください")
                warned.add(name)
    return {"versions": versions, "ffmpeg": ffmpeg, "gpu": gpu,
            "audio": audio, "warnings": warnings}


def format_text(diag):
    """レポート添付・診断ダイアログ表示用の平文。
    個人情報 (ユーザー名・ホームパス) は含めない設計:
    デバイス名と版数だけ。呼び出し側で _mask_personal を通す前提でも、
    ここにパス類を入れないこと。"""
    lines = ["[診断]"]
    v = diag.get("versions") or {}
    if v:
        lines.append("python: " + str(v.get("python", "")))
        for n in ("torch", "torchaudio", "transformers",
                  "huggingface-hub", "tokenizers", "numpy",
                  "sounddevice", "demucs"):
            if n in v:
                lines.append(f"{n}: {v[n]}")
    ff = diag.get("ffmpeg") or {}
    lines.append("ffmpeg: " + ("あり" if ff.get("ok") else "なし"))
    g = diag.get("gpu") or {}
    if g.get("name"):
        lines.append(f"GPU: {g['name']} / driver {g.get('driver', '')}"
                     f" / VRAM {g.get('vram_mb', '')} MB")
        if g.get("cuda"):
            lines.append(f"CUDA: {g['cuda']}")
    else:
        lines.append("GPU: 検出できず")
    a = diag.get("audio")
    if a:
        lines.append(f"音声機器: {len(a.get('devices', []))} 件"
                     f" (既定入力 #{a.get('default_in')}"
                     f" / 既定出力 #{a.get('default_out')})")
        for d in a.get("devices", []):
            lines.append(
                f"  #{d['idx']} {d['name']}"
                f" in{d['in_ch']}/out{d['out_ch']}"
                f" {int(float(d['rate']))}Hz")
    for w in diag.get("warnings", []):
        lines.append("⚠ " + w)
    return "\n".join(lines)
