# -*- coding: utf-8 -*-
"""RVC 推論ランナー (おとへん工房用)

rvc\\venv の Python で実行される前提の薄いラッパー。
Applio の core.py infer を子プロセスとして呼び、学習済みモデル
(.pth + .index) で声質変換する。呼び出し方は、これまでの手作業変換で
実証済みの条件 (RMVPE / index-rate 0.75 / protect 0.5) と揃えてある。

使い方:
  python rvc_infer.py --input in.wav --output out.wav
      --pth model.pth --index model.index --pitch -3
      [--index-rate 0.75] [--protect 0.5] [--f0-method rmvpe]
      [--embedder japanese-hubert-base]

成功時: 最終行に "RVC_DONE <output>" を出して exit 0。
失敗時: "RVC_ERROR <内容>" を出して exit 1。
詳細ログは出力ファイルと同じフォルダの rvc_infer_log.txt に残す。
"""
import argparse
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = os.path.dirname(os.path.abspath(__file__))
# Applio は otohen の親フォルダの下の rvc\Applio にある (この PC の配置)
APPLIO_DIR = os.path.join(os.path.dirname(BASE), "rvc", "Applio")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--pth", required=True)
    ap.add_argument("--index", default="")
    ap.add_argument("--pitch", type=int, default=0)
    ap.add_argument("--index-rate", type=float, default=0.75)
    ap.add_argument("--protect", type=float, default=0.5)
    ap.add_argument("--f0-method", default="rmvpe")
    ap.add_argument("--embedder", default="")
    args = ap.parse_args()

    for path, what in ((args.input, "変換する音声"),
                       (args.pth, "モデルファイル")):
        if not os.path.exists(path):
            print(f"RVC_ERROR {what}が見つかりません: {path}", flush=True)
            return 1
    core = os.path.join(APPLIO_DIR, "core.py")
    if not os.path.exists(core):
        print(f"RVC_ERROR Applio が見つかりません: {core}", flush=True)
        return 1

    cmd = [sys.executable, "core.py", "infer",
           "--input-path", args.input,
           "--output-path", args.output,
           "--pth-path", args.pth,
           "--index-path", args.index,
           "--pitch", str(int(args.pitch)),
           "--index-rate", str(float(args.index_rate)),
           "--protect", str(float(args.protect)),
           "--f0-method", args.f0_method,
           "--export-format", "WAV"]
    if args.embedder:
        cmd += ["--embedder-model", args.embedder]

    env = dict(os.environ)
    # パス中の絵文字などを print しても cp932 で落ちないよう UTF-8 固定
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    outdir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(outdir, exist_ok=True)
    log_path = os.path.join(outdir, "rvc_infer_log.txt")
    with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
        r = subprocess.run(cmd, cwd=APPLIO_DIR, env=env,
                           stdout=lf, stderr=subprocess.STDOUT)
    if r.returncode != 0 or not os.path.exists(args.output):
        tail = ""
        try:
            tail = open(log_path, encoding="utf-8",
                        errors="replace").read()[-400:]
        except Exception:
            pass
        print("RVC_ERROR 推論に失敗しました: " + tail, flush=True)
        return 1
    print(f"RVC_DONE {args.output}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
