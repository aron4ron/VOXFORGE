# -*- coding: utf-8 -*-
r"""音声クリーニングエンジン (v2.7.0 項目1 学習素材クリーニング +
項目7 変換前ボーカル下ごしらえ の共用基盤)。

使い方:
  clean_engine.py --input <wav> --outdir <dir>
                  [--denoise] [--dereverb] [--mono] [--light]
                  [--dereverb-model <ckpt filename>]
                  [--denoise-model <ckpt filename>]
                  [--order dereverb,denoise]
出力: outdir\cleaned.wav を書き、最後に "DONE <path>" を print する
(engine.py の STATUS/PROGRESS/DONE プロトコルに合わせる。
 sep_roformer.py と同じく単体スクリプトとして sep_venv から呼ばれる)

実装メモ:
  - デリバーブ・デノイズとも audio-separator (Roformer 系モデル) で
    行う。モデルは sep_models に置く (sep_roformer.py と同じ流儀)。
  - 当初予定の DeepFilterNet は見送った: 依存の DeepFilterLib に
    Python 3.12 用の wheel が無く、導入には Rust ツールチェインが
    必要になるため (2026-12-03 実機確認)。代替として Roformer
    デノイズモデル (aufr33) を使う (下準備のフォールバック計画どおり)。
  - 処理順の既定は dereverb → denoise (リバーブ尾がノイズ推定を
    狂わせにくいため)。
  - --mono は学習素材用: モノラル化して mono 版デリバーブを使う。
  - --light は項目7用: デリバーブを弱めのモデルにする。
"""
import argparse
import glob
import os
import re
import shutil
import sys

BASE = os.path.dirname(os.path.abspath(__file__))

DEREVERB_MODEL = "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"
DEREVERB_MODEL_MONO = "dereverb_mel_band_roformer_mono_anvuew.ckpt"
DEREVERB_MODEL_LIGHT = \
    "dereverb_mel_band_roformer_less_aggressive_anvuew_sdr_18.8050.ckpt"
DENOISE_MODEL = "denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt"


def status(msg):
    print(f"STATUS {msg}", flush=True)


def _setup_ffmpeg_path():
    """sep_roformer.py と同じ: audio-separator 用に同梱 ffmpeg を PATH へ。"""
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


def _stem_token(path):
    """audio-separator の出力名から (Stem) 部分を取り出す。
    例: input_(Vocals)_model_xxx.wav -> 'vocals'"""
    b = os.path.basename(path)
    # 2段処理では前段の (noreverb) 等がファイル名に残るため、
    # 最後の括弧が今回のステム名。先頭の括弧で判定すると
    # デノイズで (other) 側を掴んでほぼ無音になる事故が起きる。
    ms = re.findall(r"\(([^)]+)\)", b)
    if ms:
        return ms[-1].lower()
    return b.lower()


def _pick_dry(paths):
    """デリバーブ出力からドライ側 (残響でない方) を選ぶ。
    実測 (2026-12-03): anvuew 系の出力ステムは (reverb) / (noreverb)。
    "noreverb" は部分文字列として "reverb" を含むので、まず
    noreverb / dry を明示的に優先し、それが無ければ reverb / wet /
    echo を含まない側を選ぶ。"""
    if len(paths) == 1:
        return paths[0]
    for p in paths:
        t = _stem_token(p)
        if "noreverb" in t or "noverb" in t or "dry" in t:
            return p
    ng = ("reverb", "wet", "echo")
    for p in paths:
        if not any(h in _stem_token(p) for h in ng):
            return p
    return paths[0]


def _pick_clean(paths):
    """デノイズ出力から本体側を選ぶ。
    実測 (2026-12-03): aufr33 デノイズの出力ステムは (dry) / (other)
    で、本体は (dry)。まず dry / clean / vocal を優先し、次点で
    noise / other / instrument を避ける。"""
    if len(paths) == 1:
        return paths[0]
    for p in paths:
        t = _stem_token(p)
        if "dry" in t or "clean" in t or "vocal" in t:
            return p
    for p in paths:
        t = _stem_token(p)
        if ("noise" not in t and "other" not in t
                and "instrument" not in t):
            return p
    return paths[0]


def _separate_pick(in_wav, workdir, model_file, picker):
    """audio-separator で1段処理し、picker で選んだ wav のパスを返す。"""
    from audio_separator.separator import Separator
    tmp = os.path.join(workdir, "_sep_tmp_" + str(os.getpid()))
    os.makedirs(tmp, exist_ok=True)
    sep = Separator(output_dir=tmp, output_format="WAV",
                    model_file_dir=os.path.join(BASE, "sep_models"))
    sep.load_model(model_filename=model_file)
    outs = sep.separate(in_wav)
    paths = [o if os.path.isabs(o) else os.path.join(tmp, o)
             for o in outs]
    if not paths:
        raise RuntimeError("分離結果が得られませんでした: " + model_file)
    picked = picker(paths)
    keep = os.path.join(workdir, "_picked_" + os.path.basename(picked))
    shutil.copy2(picked, keep)
    del sep
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)
    return keep


def _load_wav(path):
    import soundfile as sf
    data, sr = sf.read(path, always_2d=True)
    return data, sr


def _save_wav(path, data, sr):
    import soundfile as sf
    sf.write(path, data, sr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--denoise", action="store_true")
    ap.add_argument("--dereverb", action="store_true")
    ap.add_argument("--mono", action="store_true",
                    help="学習素材用: モノラル化＋mono版デリバーブ")
    ap.add_argument("--light", action="store_true",
                    help="項目7用: デリバーブを弱めのモデルにする")
    ap.add_argument("--dereverb-model", default="")
    ap.add_argument("--denoise-model", default="")
    ap.add_argument("--order", default="dereverb,denoise")
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)
    _setup_ffmpeg_path()

    cur = args.input
    if args.mono:
        data, sr = _load_wav(args.input)
        if data.shape[1] > 1:
            data = data.mean(axis=1, keepdims=True)
            cur = os.path.join(args.outdir, "_clean_in.wav")
            _save_wav(cur, data, sr)

    steps = [s.strip() for s in args.order.split(",") if s.strip()]
    for step in steps:
        if step == "dereverb" and args.dereverb:
            status("残響を取っています…")
            model = args.dereverb_model or (
                DEREVERB_MODEL_MONO if args.mono else
                DEREVERB_MODEL_LIGHT if args.light else
                DEREVERB_MODEL)
            cur = _separate_pick(cur, args.outdir, model, _pick_dry)
        elif step == "denoise" and args.denoise:
            status("ノイズを取っています…")
            model = args.denoise_model or DENOISE_MODEL
            cur = _separate_pick(cur, args.outdir, model, _pick_clean)

    out = os.path.join(args.outdir, "cleaned.wav")
    shutil.copy2(cur, out)
    print(f"DONE {out}", flush=True)


if __name__ == "__main__":
    main()
