# -*- coding: utf-8 -*-
"""BS-Roformer による高品質分離 (VOXFORGE 専用 sep_venv で実行する)。

使い方: sep_roformer.py --input <wav> --outdir <dir> [--model <ckpt>]
outdir に vocals.wav / no_vocals.wav を書き出す。
--model で sep_models 内の Roformer 系モデルを選べる
(v2.7.0: 分離モデルの選択式。既定は BS-Roformer ep_317)。
本体の共通 venv と依存が衝突するため、このスクリプトは
otohen\\sep_venv の Python で動かす (engine.py から呼ばれる)。
"""
import argparse
import glob
import os
import shutil
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--model", default=MODEL,
                    help="sep_models 内のモデルファイル名")
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    # audio-separator は PATH 上の ffmpeg を要求するので、共通 venv の
    # imageio-ffmpeg を ffmpeg.exe として見せる
    ff_cand = glob.glob(os.path.join(
        BASE, "venv", "Lib", "site-packages", "imageio_ffmpeg",
        "binaries", "ffmpeg*.exe"))
    if ff_cand:
        bindir = os.path.join(BASE, "bin_ff")
        os.makedirs(bindir, exist_ok=True)
        dst = os.path.join(bindir, "ffmpeg.exe")
        if not os.path.exists(dst):
            shutil.copy2(ff_cand[0], dst)
        os.environ["PATH"] = bindir + os.pathsep + os.environ.get("PATH", "")

    from audio_separator.separator import Separator
    tmp = os.path.join(args.outdir, "_rof_tmp")
    os.makedirs(tmp, exist_ok=True)
    sep = Separator(output_dir=tmp, output_format="WAV",
                    model_file_dir=os.path.join(BASE, "sep_models"))
    sep.load_model(model_filename=args.model or MODEL)
    outs = sep.separate(args.input)
    voc = inst = None
    for o in outs:
        p = o if os.path.isabs(o) else os.path.join(tmp, o)
        b = os.path.basename(p).lower()
        if "vocal" in b:
            voc = p
        elif "instrument" in b:
            inst = p
    if not inst:
        # Mel-Band 系は伴奏ステムが (other) という名前で出るため、
        # ボーカル以外の出力を伴奏として使う
        for o in outs:
            p = o if os.path.isabs(o) else os.path.join(tmp, o)
            if p != voc:
                inst = p
                break
    if not voc or not inst:
        raise RuntimeError("分離結果が見つかりませんでした")
    shutil.copy2(voc, os.path.join(args.outdir, "vocals.wav"))
    shutil.copy2(inst, os.path.join(args.outdir, "no_vocals.wav"))
    shutil.rmtree(tmp, ignore_errors=True)
    print("DONE")


if __name__ == "__main__":
    main()
