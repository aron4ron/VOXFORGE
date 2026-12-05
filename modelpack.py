# -*- coding: utf-8 -*-
r"""モデル持ち運びパック (v2.7.0 項目5): 学習済み RVC モデルを
zip 1ファイルで書き出し / 読み込みする関数。標準ライブラリのみ。

配置想定: otohen\modelpack.py (app.py と同じフォルダ) とし、
app.py からは「書き出し」「読み込み」ボタン経由で呼ぶ (組み込み方は
CHECKLIST.md の項目5 を参照)。

パック形式:
  <モデル名>.zip の中に、モデルフォルダの中身をそのまま入れる:
    *.pth / *.index / model.json (あれば)
    pack_meta.json  ← 本モジュールが生成する台帳
      {format: "voxforge-modelpack", format_version: 1,
       model_name, display, exported_at, app_version,
       files: [{name, size, sha256}, ...]}
  読み込み時は pack_meta.json が無くても動く (素の zip も受ける)。
  その場合はフォルダ名 = zip のファイル名 (拡張子なし) を使う。

安全策:
  - zip 内のパスは basename のみ許可 (../ 等の traversal を弾く)
  - .pth が1つも無い zip はモデルパックとして扱わない
  - 読み込み先フォルダが既にある場合は上書きしない (呼び出し側が
    確認ダイアログを出して、消してから再試行する想定)
  - 展開は一時フォルダ経由で、検証が全部通ってから本フォルダへ移動

注意書き (書き出しダイアログに表示する文言。GUI 側で使う想定):
  PERMISSION_NOTICE をそのまま出す。
"""
import hashlib
import json
import os
import shutil
import time
import zipfile

FORMAT_NAME = "voxforge-modelpack"
FORMAT_VERSION = 1

PERMISSION_NOTICE = (
    "声のモデルは、本人の許可があるものだけを扱ってください。\n"
    "他人の声で作ったモデルを渡すときは、その人の許可があるか\n"
    "必ず確認してください。")

# モデル名の検証は app.py _train_cmd と同じ規則を流用する想定。
# ここでは最低限 (パス区切り・禁止文字・長さ) だけを独立に持つ。
_BAD_CHARS = set('/\\:*?"<>|')


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def valid_model_name(name):
    if not name or len(name) > 40:
        return False
    if any(c in _BAD_CHARS for c in name):
        return False
    if name[-1] in ". ":
        return False
    head = name.split(".")[0].upper()
    if head in ("CON", "PRN", "AUX", "NUL"):
        return False
    return True


def export_model(models_dir, model_name, out_zip, app_version=""):
    r"""rvc_models\<model_name> を out_zip に書き出す。
    戻り値: {"zip": path, "files": [name...], "size": bytes}"""
    src = os.path.join(models_dir, model_name)
    if not os.path.isdir(src):
        raise FileNotFoundError(f"モデルフォルダがありません: {model_name}")
    names = [f for f in sorted(os.listdir(src))
             if os.path.isfile(os.path.join(src, f))]
    pths = [f for f in names if f.lower().endswith(".pth")]
    if not pths:
        raise ValueError("このフォルダには .pth が無いため書き出せません")
    keep = [f for f in names
            if f.lower().endswith((".pth", ".index", ".json"))]
    display = model_name
    mj = os.path.join(src, "model.json")
    if os.path.exists(mj):
        try:
            meta = json.load(open(mj, encoding="utf-8-sig"))
            if meta.get("display"):
                display = str(meta["display"])
        except Exception:
            pass
    files_meta = []
    for f in keep:
        p = os.path.join(src, f)
        files_meta.append({"name": f, "size": os.path.getsize(p),
                           "sha256": _sha256(p)})
    pack_meta = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "model_name": model_name,
        "display": display,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "app_version": app_version,
        "files": files_meta,
    }
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for f in keep:
            z.write(os.path.join(src, f), arcname=f)
        z.writestr("pack_meta.json",
                   json.dumps(pack_meta, ensure_ascii=False, indent=1))
    return {"zip": out_zip, "files": keep,
            "size": os.path.getsize(out_zip)}


def inspect_pack(zip_path):
    """zip の中身を検証して台帳を返す (展開はしない)。
    戻り値: {"model_name", "display", "files", "has_index", "meta"}"""
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        names = []
        for i in infos:
            base = os.path.basename(i.filename)
            if not base:
                continue
            # traversal / サブフォルダ混入はモデルパックとして扱わない
            if i.filename.replace("\\", "/") != base:
                raise ValueError(
                    "フォルダ入りの zip は読み込めません"
                    " (モデルファイルだけを zip にしてください)")
            names.append(base)
        if not any(n.lower().endswith(".pth") for n in names):
            raise ValueError(".pth が入っていないため、モデルとして"
                             "読み込めません")
        meta = {}
        if "pack_meta.json" in names:
            try:
                meta = json.loads(
                    z.read("pack_meta.json").decode("utf-8-sig"))
            except Exception:
                meta = {}
    model_name = str(meta.get("model_name") or "").strip()
    if not model_name:
        model_name = os.path.splitext(
            os.path.basename(zip_path))[0]
    if not valid_model_name(model_name):
        raise ValueError(f"モデル名が不正です: {model_name}")
    return {"model_name": model_name,
            "display": str(meta.get("display") or model_name),
            "files": names,
            "has_index": any(n.lower().endswith(".index")
                             for n in names),
            "meta": meta}


def import_model(models_dir, zip_path, overwrite=False):
    r"""zip を rvc_models\<model_name> へ読み込む。
    戻り値: {"dir": path, "model_name", "files"}
    既存フォルダがある場合は FileExistsError (overwrite=True で
    フォルダごと入れ替え。呼び出し側で必ず確認を取ること)。"""
    info = inspect_pack(zip_path)
    name = info["model_name"]
    dest = os.path.join(models_dir, name)
    if os.path.isdir(dest) and not overwrite:
        raise FileExistsError(
            f"「{name}」というモデルがもうあります")
    tmp = os.path.join(models_dir, f".importing_{name}")
    if os.path.isdir(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        with zipfile.ZipFile(zip_path) as z:
            for i in z.infolist():
                base = os.path.basename(i.filename)
                if not base or base == "pack_meta.json":
                    continue
                with z.open(i) as r, \
                        open(os.path.join(tmp, base), "wb") as w:
                    shutil.copyfileobj(r, w)
        # 台帳がある場合はサイズ/ハッシュを照合する
        for fm in (info["meta"].get("files") or []):
            p = os.path.join(tmp, fm["name"])
            if not os.path.exists(p) \
                    or os.path.getsize(p) != fm["size"] \
                    or _sha256(p) != fm["sha256"]:
                raise ValueError(
                    f"ファイルが壊れているようです: {fm['name']}")
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        os.rename(tmp, dest)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return {"dir": dest, "model_name": name,
            "files": sorted(os.listdir(dest))}
