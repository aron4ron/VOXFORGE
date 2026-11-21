# -*- coding: utf-8 -*-
"""ずんだもん歌唱パイプライン

分離済みボーカルから (1) メロディ抽出 (Basic Pitch) (2) 歌詞認識 (Whisper)
(3) モーラ割り当て (4) VOICEVOX 歌声合成 (ずんだもん) を行う。
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
VV_PORT = 50021
VV_URL = f"http://127.0.0.1:{VV_PORT}"
TEACHER_ID = 6000  # singing teacher


def _log(msg):
    print(f"STATUS {msg}", flush=True)


# ---------------- VOICEVOX エンジン ----------------
def find_engine_exe():
    for name in ("voicevox_engine_gpu", "voicevox_engine"):
        root = os.path.join(BASE, name)
        for dirpath, _dirs, files in os.walk(root):
            if "run.exe" in files:
                return os.path.join(dirpath, "run.exe")
    return None


def _http(method, path, data=None, timeout=120):
    url = VV_URL + path
    body = None
    headers = {}
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        ctype = r.headers.get_content_type()
        if ctype == "application/json":
            return json.loads(raw.decode("utf-8"))
        return raw


def ensure_engine():
    try:
        _http("GET", "/version", timeout=5)
        return
    except Exception:
        pass
    exe = find_engine_exe()
    if not exe:
        raise RuntimeError("VOICEVOXエンジンが見つかりません")
    _log("VOICEVOXエンジンを起動しています…")
    subprocess.Popen(
        [exe, "--host", "127.0.0.1", "--port", str(VV_PORT)],
        cwd=os.path.dirname(exe),
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(2)
        try:
            _http("GET", "/version", timeout=5)
            return
        except Exception:
            continue
    raise RuntimeError("VOICEVOXエンジンの起動がタイムアウトしました")


def frame_rate():
    try:
        m = _http("GET", "/engine_manifest", timeout=10)
        return float(m.get("frame_rate", 93.75))
    except Exception:
        return 93.75


def zundamon_style_id():
    singers = _http("GET", "/singers", timeout=30)
    zunda = None
    for s in singers:
        if "ずんだもん" in s.get("name", ""):
            zunda = s
            break
    if not zunda:
        raise RuntimeError("ずんだもんの歌声が見つかりません")
    styles = zunda.get("styles", [])
    for want in ("frame_decode", "sing"):
        for st in styles:
            if st.get("type") == want:
                return st["id"]
    if styles:
        return styles[0]["id"]
    raise RuntimeError("ずんだもんの歌声スタイルがありません")


# 声の雰囲気キー -> (VOICEVOX スタイルID, スタイル名に含まれる言葉)
# ID は 0.26.2 エンジンで実測した ずんだもん frame_decode スタイル
ZUNDA_STYLES = {
    "zunda_normal": (3003, "ノーマル"),
    "zunda_amama": (3001, "あまあま"),
    "zunda_tsuntsun": (3007, "ツンツン"),
    "zunda_sexy": (3005, "セクシー"),
    "zunda_hisohiso": (3038, "ヒソヒソ"),
    "zunda_herohero": (3075, "ヘロヘロ"),
    "zunda_namidame": (3076, "なみだめ"),
}


def resolve_style_id(style_key):
    """(style_id, style_name) を返す。キーが引けない場合は自動選択。"""
    singers = _http("GET", "/singers", timeout=30)
    zunda = None
    for s in singers:
        if "ずんだもん" in s.get("name", ""):
            zunda = s
            break
    if not zunda:
        raise RuntimeError("ずんだもんの歌声が見つかりません")
    styles = zunda.get("styles", [])
    spec = ZUNDA_STYLES.get(style_key or "")
    if spec:
        want_id, want_name = spec
        for st in styles:
            if st.get("type") == "frame_decode" and st.get("id") == want_id:
                return st["id"], st.get("name", want_name)
        for st in styles:
            if st.get("type") == "frame_decode" \
                    and want_name in st.get("name", ""):
                return st["id"], st.get("name", want_name)
    sid = zundamon_style_id()
    for st in styles:
        if st.get("id") == sid:
            return sid, st.get("name", "")
    return sid, ""


def lyrics_path_for(out_mp3):
    if "_ずんだもん" in out_mp3:
        return out_mp3.split("_ずんだもん")[0] + "_ずんだもん歌詞.txt"
    return os.path.splitext(out_mp3)[0] + "_歌詞.txt"


# ---------------- メロディ抽出 ----------------
def extract_melody(vocal_wav):
    _log("ボーカルからメロディを読み取っています…")
    from basic_pitch.inference import predict
    from basic_pitch import ICASSP_2022_MODEL_PATH
    _o, midi_data, _n = predict(vocal_wav, ICASSP_2022_MODEL_PATH)
    notes = []
    for inst in midi_data.instruments:
        for n in inst.notes:
            if n.end - n.start < 0.07:
                continue
            if not (36 <= n.pitch <= 96):
                continue
            notes.append([float(n.start), float(n.end), int(n.pitch),
                          int(n.velocity)])
    notes.sort(key=lambda x: (x[0], -x[3]))
    # 重なり解消: 前のノートの終わりを次の開始で切る / 完全に内包される音は捨てる
    kept = []
    for nt in notes:
        if kept and nt[0] < kept[-1][1]:
            prev = kept[-1]
            if nt[0] >= prev[0] and nt[1] <= prev[1]:
                continue  # 内包される音は捨てる
            prev[1] = nt[0]
            if prev[1] - prev[0] < 0.05:
                kept.pop()
        kept.append(nt)
    # 同じ高さで近接するノートを連結
    merged = []
    for nt in kept:
        if merged and nt[2] == merged[-1][2] and nt[0] - merged[-1][1] < 0.08:
            merged[-1][1] = max(merged[-1][1], nt[1])
        else:
            merged.append(list(nt))
    result = [(s, e, p) for s, e, p, _v in merged]
    # 歌声の音域に収まるよう外れ音をオクターブ折り返しする
    if result:
        durs = sorted((e - s) for s, e, _p in result)
        med_w = durs[len(durs) // 2]
        pitches = sorted(p for _s, _e, p in result)
        med = pitches[len(pitches) // 2]
        fixed = []
        for s, e, p in result:
            while p > med + 14 and p - 12 >= 36:
                p -= 12
            while p < med - 14 and p + 12 <= 96:
                p += 12
            p = max(40, min(88, p))
            fixed.append((s, e, p))
        result = fixed
    # 声が途切れて聞こえないようレガート化する:
    # 短すぎる音は間引き、小さい間隔は前の音を伸ばして埋める
    if result:
        kept = []
        for s, e, p in result:
            if e - s < 0.11 and kept:
                continue  # 短い装飾音は捨てる (間は前後の音で埋まる)
            kept.append([s, e, p])
        for i in range(len(kept) - 1):
            gap = kept[i + 1][0] - kept[i][1]
            if 0 < gap <= 0.30:
                kept[i][1] = kept[i + 1][0]  # 次の音まで伸ばしてつなげる
        result = [(s, e, p) for s, e, p in kept]
    return result


def _polish_notes(result):
    """音域の外れ音をオクターブ折り返しし、短音を間引き、
    小さい間隔を前の音で埋めてレガートにする。"""
    if not result:
        return result
    pitches = sorted(p for _s, _e, p in result)
    med = pitches[len(pitches) // 2]
    fixed = []
    for s, e, p in result:
        while p > med + 14 and p - 12 >= 36:
            p -= 12
        while p < med - 14 and p + 12 <= 96:
            p += 12
        p = max(40, min(88, p))
        fixed.append((s, e, p))
    result = fixed
    kept = []
    for s, e, p in result:
        if e - s < 0.11 and kept:
            continue  # 短い装飾音は捨てる (間は前後の音で埋まる)
        kept.append([s, e, p])
    for i in range(len(kept) - 1):
        gap = kept[i + 1][0] - kept[i][1]
        if 0 < gap <= 0.30:
            kept[i][1] = kept[i + 1][0]  # 次の音まで伸ばしてつなげる
    return [(s, e, p) for s, e, p in kept]


def extract_melody_f0(vocal_wav):
    """歌声専用の音程検出 (CREPE) でメロディを取る。
    楽器向けの Basic Pitch より、歌声の音程・タイミングが正確になる。"""
    _log("ボーカルからメロディを読み取っています…")
    import numpy as np
    import librosa
    import torch
    import torchcrepe
    from scipy.signal import medfilt
    y, sr = librosa.load(vocal_wav, sr=16000, mono=True)
    if len(y) < 1600:
        return []
    device = "cuda" if torch.cuda.is_available() else "cpu"
    audio = torch.tensor(y, dtype=torch.float32, device=device).unsqueeze(0)
    f0, pd = torchcrepe.predict(
        audio, sr, hop_length=160, model="full",
        decoder=torchcrepe.decode.viterbi,
        return_periodicity=True, device=device, batch_size=1024)
    f0 = f0[0].float().cpu().numpy()
    pd = pd[0].float().cpu().numpy()
    hop = 160.0 / sr  # 0.01 秒
    n_frames = len(f0)
    rms = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        seg = y[i * 160:(i + 1) * 160]
        if len(seg):
            rms[i] = float(np.sqrt(np.mean(seg ** 2) + 1e-12))
    voiced = (pd > 0.50) & (rms > 0.012) & (f0 > 50) & (f0 < 1200)
    if int(voiced.sum()) < 10:
        return []
    midi = np.full(n_frames, np.nan, dtype=np.float32)
    midi[voiced] = 69.0 + 12.0 * np.log2(f0[voiced] / 440.0)
    idx = np.where(voiced)[0]
    midi[idx] = medfilt(midi[idx], kernel_size=5)
    keys = np.where(voiced, np.round(midi), -1).astype(int)
    runs = []
    i = 0
    while i < n_frames:
        if keys[i] < 0:
            i += 1
            continue
        j = i
        while j + 1 < n_frames and keys[j + 1] == keys[i]:
            j += 1
        runs.append([i * hop, (j + 1) * hop, int(keys[i])])
        i = j + 1
    runs = [r for r in runs if r[1] - r[0] >= 0.09]
    merged = []
    for r in runs:
        if merged and r[2] == merged[-1][2] and r[0] - merged[-1][1] <= 0.07:
            merged[-1][1] = r[1]
        else:
            merged.append(list(r))
    return _polish_notes([(s, e, p) for s, e, p in merged])


def compute_gain_envelope(vocal_wav, fr):
    """元ボーカルの音量の波を VOICEVOX フレーム単位のゲイン列にする。
    歌声の強弱 (抑揚) を合成に移すためのもの。"""
    import numpy as np
    import soundfile as sf
    import librosa
    audio, sr = sf.read(vocal_wav, dtype="float32", always_2d=False)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != 24000:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=24000)
        sr = 24000
    spf = int(round(sr / fr))
    n = len(audio) // spf
    if n == 0:
        return None
    frames = audio[:n * spf].reshape(n, spf)
    rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    ref = float(np.percentile(rms, 75)) + 1e-9
    gain = np.clip(rms / ref, 0.30, 1.70)
    k = 11
    pad = np.pad(gain, (k // 2, k // 2), mode="edge")
    gain = np.convolve(pad, np.ones(k) / k, mode="valid")
    return gain.astype(np.float32)


# ---------------- 歌詞認識 ----------------
def transcribe_lyrics(vocal_wav, model_name="large-v3-turbo"):
    _log("歌詞を聞き取っています…")
    from faster_whisper import WhisperModel
    try:
        model = WhisperModel(model_name, device="cuda",
                             compute_type="float16")
    except Exception:
        model = WhisperModel(model_name, device="cpu",
                             compute_type="int8")
    # PyAV の版差異を避けるため、音声は配列で渡す
    import soundfile as sf
    import librosa
    audio, sr = sf.read(vocal_wav, dtype="float32", always_2d=False)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != 16000:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
    segments, _info = model.transcribe(
        audio, language="ja", vad_filter=True,
        beam_size=5, without_timestamps=False)
    out = []
    for seg in segments:
        text = (seg.text or "").strip()
        if text:
            out.append((float(seg.start), float(seg.end), text))
    return out


# ---------------- モーラ変換 ----------------
_VOWEL = {}
for _row, _v in (("あかさたなはまやらわがざだばぱ", "あ"),
                 ("いきしちにひみりゐぎじぢびぴ", "い"),
                 ("うくすつぬふむゆるぐずづぶぷ", "う"),
                 ("えけせてねへめれゑげぜでべぺ", "え"),
                 ("おこそとのほもよろをごぞどぼぽ", "お")):
    for _c in _row:
        _VOWEL[_c] = _v
_VOWEL.update({"ゃ": "あ", "ゅ": "う", "ょ": "お", "ゎ": "あ"})


def _kata_to_hira(s):
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c
                   for c in s)


def text_to_morae(text):
    """Sudachi の読みを使ってモーラ列を返す。"""
    from sudachipy import Dictionary, SplitMode
    tokenizer = Dictionary().create()
    hira = ""
    for tok in tokenizer.tokenize(text, SplitMode.C):
        reading = tok.reading_form()
        if reading:
            hira += _kata_to_hira(reading)
    morae = []
    for c in hira:
        if c in "ゃゅょゎぁぃぅぇぉ" and morae:
            morae[-1] += c
        elif c == "ー":
            if morae:
                base = morae[-1][-1]
                morae.append(_VOWEL.get(base, "あ"))
        elif ("ぁ" <= c <= "ん") or c == "っ":
            morae.append(c)
        # それ以外 (記号・英数字) は無視
    return morae


def align_lyrics(notes, segments):
    """ノート列にモーラを割り当てる。戻り値: [(start, end, pitch, lyric)]"""
    seg_morae = [(s, e, text_to_morae(t)) for s, e, t in segments]
    result = []
    seg_idx = 0
    mora_pos = {}  # seg index -> next mora index
    last_vowel = "あ"
    for (start, end, pitch) in notes:
        # ノート開始を含む (最も近い) セグメントを探す
        while seg_idx < len(seg_morae) - 1 and \
                seg_morae[seg_idx][1] < start - 0.2:
            seg_idx += 1
        lyric = None
        if seg_morae:
            s0, e0, morae = seg_morae[seg_idx]
            pos = mora_pos.get(seg_idx, 0)
            if s0 - 0.5 <= start <= e0 + 0.5 and pos < len(morae):
                lyric = morae[pos]
                mora_pos[seg_idx] = pos + 1
                if lyric == "っ":
                    lyric = last_vowel  # っ単独は歌えないので前の母音で代用
                else:
                    last_vowel = _VOWEL.get(lyric[-1], "あ")
        if lyric is None:
            lyric = last_vowel  # メリスマ扱いで前の母音を伸ばす
        result.append((start, end, pitch, lyric))
    return result


def align_lyrics_text(notes, lyrics_text):
    """用意された歌詞をノートに割り当てる。
    ノートの塊 (0.45秒以上の間隔で区切る) をフレーズとし、歌詞の行を
    順に合わせる。余ったモーラは次のフレーズへ回し、足りない所は
    前の母音で伸ばす。戻り値: [(start, end, pitch, lyric)]"""
    lines = []
    for line in lyrics_text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if line:
            m = text_to_morae(line)
            if m:
                lines.append(m)
    if not lines:
        return []
    phrases = []
    cur = []
    prev_end = None
    for nt in notes:
        if prev_end is not None and nt[0] - prev_end >= 0.45 and cur:
            phrases.append(cur)
            cur = []
        cur.append(nt)
        prev_end = nt[1]
    if cur:
        phrases.append(cur)
    result = []
    last_vowel = "あ"
    carry = []
    li = 0
    for pi, phrase in enumerate(phrases):
        morae = list(carry)
        carry = []
        if li < len(lines):
            morae += lines[li]
            li += 1
        if pi == len(phrases) - 1:
            while li < len(lines):
                morae += lines[li]
                li += 1
        mi = 0
        for (start, end, pitch) in phrase:
            if mi < len(morae):
                lyric = morae[mi]
                mi += 1
                if lyric == "っ":
                    lyric = last_vowel  # っ単独は歌えないので前の母音で代用
                else:
                    last_vowel = _VOWEL.get(lyric[-1], "あ")
            else:
                lyric = last_vowel  # メリスマ扱いで前の母音を伸ばす
            result.append((start, end, pitch, lyric))
        carry = morae[mi:]
    return result


# ---------------- 歌声合成 ----------------
def build_score(sung_notes, fr):
    """(start, end, pitch, lyric) 列を VOICEVOX Score に変換。
    先頭に 15 フレームの休符を付ける (戻り値: score, lead_frames)"""
    lead = 15
    # 絶対フレームで区間リストを作る: [kind, key, lyric, f_start, f_end]
    segs = [["rest", None, "", 0, lead]]
    for (start, end, pitch, lyric) in sung_notes:
        f_start = lead + int(round(start * fr))
        f_end = lead + int(round(end * fr))
        if f_start > segs[-1][4]:
            segs.append(["rest", None, "", segs[-1][4], f_start])
        elif f_start < segs[-1][4]:
            segs[-1][4] = f_start
            if segs[-1][4] <= segs[-1][3]:
                segs.pop()
        segs.append(["note", int(pitch), lyric, f_start,
                     max(f_end, f_start + 1)])
    segs.append(["rest", None, "", segs[-1][4], segs[-1][4] + 15])
    # 同じ高さで同じ母音が間なく続く音は1つにつなげ、声を長く保つ
    merged_segs = []
    for sg in segs:
        if (sg[0] == "note" and merged_segs and merged_segs[-1][0] == "note"
                and merged_segs[-1][4] == sg[3]
                and merged_segs[-1][1] == sg[1]
                and sg[2] in "あいうえお"
                and _VOWEL.get(merged_segs[-1][2][-1], "") == sg[2]):
            merged_segs[-1][4] = sg[4]
        else:
            merged_segs.append(sg)
    segs = merged_segs
    # 短すぎるノートは前後の区間からフレームを借りて最低 20 フレームにする
    # (短い音は声がハッキリ出ないため)
    MINF = 20
    for i, sg in enumerate(segs):
        if sg[0] != "note" or sg[4] - sg[3] >= MINF:
            continue
        need = MINF - (sg[4] - sg[3])
        if i + 1 < len(segs) and segs[i + 1][0] == "rest":
            avail = (segs[i + 1][4] - segs[i + 1][3]) - 1
            take = min(need, max(0, avail))
            if take > 0:
                sg[4] += take
                segs[i + 1][3] += take
                need -= take
        if need > 0 and i > 0:
            prev = segs[i - 1]
            avail = (prev[4] - prev[3]) - (1 if prev[0] == "rest" else MINF)
            take = min(need, max(0, avail))
            if take > 0:
                prev[4] -= take
                sg[3] -= take
                need -= take
    # 極小の休符 (1〜3 フレーム) はエンジンがエラーになるので前の区間に吸収する
    folded = []
    for sg in segs:
        if sg[0] == "rest" and 0 < sg[4] - sg[3] < 4 and folded:
            folded[-1][4] = sg[4]
        else:
            folded.append(sg)
    segs = folded
    notes = []
    for i, sg in enumerate(segs):
        length = sg[4] - sg[3]
        if length <= 0:
            continue
        notes.append({"id": f"s{i}",
                      "key": sg[1] if sg[0] == "note" else None,
                      "frame_length": int(length),
                      "lyric": sg[2] if sg[0] == "note" else ""})
    return {"notes": notes}, lead


def _post_wav(path, data, timeout):
    import urllib.error
    try:
        return _http("POST", path, data=data, timeout=timeout)
    except urllib.error.HTTPError as e:
        body = e.read()[:200]
        raise RuntimeError(f"VOICEVOX {path} がエラー {e.code}: {body}")


def synthesize(score, style_id, gains=None):
    """スコアをフレーズ単位に分割して合成し、タイムライン通りに連結する。
    (一括合成は長い曲でエンジンが 500 になるため分割が必須)
    gains があれば元の歌の強弱をフレーム音量に反映する。"""
    import soundfile as sf
    import numpy as np
    notes = score["notes"]
    # 休符で区切ってチャンク化 (上限 約2000フレーム)
    CAP = 2000
    chunks = []
    cur = []
    cur_frames = 0
    for n in notes:
        cur.append(n)
        cur_frames += n["frame_length"]
        if n["key"] is None and cur_frames >= 700:
            chunks.append(cur)
            cur, cur_frames = [], 0
        elif cur_frames >= CAP:
            chunks.append(cur)
            cur, cur_frames = [], 0
    if cur:
        chunks.append(cur)
    _log(f"歌声を {len(chunks)} ブロックに分けて作っています…")
    pieces = []
    rate = None
    chunk_start = 0  # スコア先頭からのフレーム位置
    for ci, chunk in enumerate(chunks):
        mini = {"notes":
                [{"id": "lead", "key": None, "frame_length": 15,
                  "lyric": ""}] +
                [dict(n, id=f"c{ci}_{i}") for i, n in enumerate(chunk)] +
                [{"id": "tail", "key": None, "frame_length": 15,
                  "lyric": ""}]}
        query = _post_wav(f"/sing_frame_audio_query?speaker={TEACHER_ID}",
                          mini, 300)
        if gains is not None and isinstance(query, dict) \
                and isinstance(query.get("volume"), list):
            vol = query["volume"]
            adj = []
            for j, v in enumerate(vol):
                # クエリのフレーム j は曲のフレーム (chunk_start + j - 30)
                gf = chunk_start + j - 30
                g = float(gains[gf]) if 0 <= gf < len(gains) else 1.0
                adj.append(v * g)
            query["volume"] = adj
        wav = _post_wav(f"/frame_synthesis?speaker={style_id}", query, 900)
        if not isinstance(wav, (bytes, bytearray)):
            raise RuntimeError("歌声の合成に失敗しました")
        import io
        data, rate = sf.read(io.BytesIO(bytes(wav)), dtype="float32",
                             always_2d=False)
        if data.ndim > 1:
            data = data[:, 0]
        spf = int(round(rate / 93.75))  # samples per frame (24k -> 256)
        total = sum(n["frame_length"] for n in chunk)
        seg = data[15 * spf: 15 * spf + total * spf]
        if len(seg) < total * spf:
            seg = np.pad(seg, (0, total * spf - len(seg)))
        pieces.append(seg)
        chunk_start += total
        print(f"PROGRESS {75 + int(15 * (ci + 1) / len(chunks))}",
              flush=True)
    full = np.concatenate(pieces) if pieces else np.zeros(1, dtype="float32")
    import io
    buf = io.BytesIO()
    sf.write(buf, full, rate or 24000, format="WAV")
    return buf.getvalue()


# ---------------- メイン ----------------
def _codec_args(path):
    if path.lower().endswith(".wav"):
        return ["-codec:a", "pcm_s16le"]
    if path.lower().endswith(".flac"):
        return ["-codec:a", "flac"]
    return ["-codec:a", "libmp3lame", "-q:a", "2"]


def make_zundamon(vocal_wav, accomp_wav, out_mp3, solo_mp3=None,
                  style_key=None, lyrics_text=None, whisper="normal"):
    # 歌詞認識の精度: normal=large-v3-turbo (速い) / high=large-v3 (高精度)
    whisper_model = "large-v3" if whisper == "high" else "large-v3-turbo"
    ensure_engine()
    style_id, style_name = resolve_style_id(style_key)
    if style_name:
        _log(f"声の雰囲気： {style_name}")
    fr = frame_rate()
    print("PROGRESS 45", flush=True)
    notes = []
    try:
        notes = extract_melody_f0(vocal_wav)
        if notes:
            _log("歌声専用の音程検出でメロディを取りました")
    except Exception:
        notes = []
    if not notes:
        notes = extract_melody(vocal_wav)
    if not notes:
        raise RuntimeError("メロディが見つかりませんでした")
    _log(f"メロディ {len(notes)} 音を検出しました")
    print("PROGRESS 60", flush=True)
    sung = None
    if lyrics_text and lyrics_text.strip():
        sung = align_lyrics_text(notes, lyrics_text)
        if sung:
            _log("用意された歌詞で歌います")
            try:
                with open(lyrics_path_for(out_mp3), "w",
                          encoding="utf-8") as f:
                    f.write(lyrics_text.strip() + "\n")
            except Exception:
                pass
    if not sung:
        segments = transcribe_lyrics(vocal_wav, whisper_model)
        if not segments:
            raise RuntimeError("歌詞を聞き取れませんでした")
        # 認識した歌詞をテキストでも残す (聞き取りのずれ確認用)
        try:
            with open(lyrics_path_for(out_mp3), "w", encoding="utf-8") as f:
                for _s, _e, t in segments:
                    f.write(t + "\n")
        except Exception:
            pass
        sung = align_lyrics(notes, segments)
    score, lead = build_score(sung, fr)
    print("PROGRESS 75", flush=True)
    gains = None
    try:
        gains = compute_gain_envelope(vocal_wav, fr)
    except Exception:
        gains = None
    wav_bytes = synthesize(score, style_id, gains=gains)
    workdir = os.path.join(BASE, "work", "_zunda")
    os.makedirs(workdir, exist_ok=True)
    raw = os.path.join(workdir, "zunda_raw.wav")
    with open(raw, "wb") as f:
        f.write(wav_bytes)
    # 先頭の休符分を切り取ってタイミングを元に戻す
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    lead_sec = lead / fr
    vocal_out = os.path.join(workdir, "zunda_vocal.wav")
    r = subprocess.run(
        [ff, "-y", "-v", "error", "-ss", f"{lead_sec:.3f}", "-i", raw,
         "-ac", "2", "-ar", "44100", vocal_out],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("歌声の整形に失敗しました: " + (r.stderr or "")[-200:])
    # 声をはっきりさせる (EQ + コンプ + 音量そろえ) + 原曲のような響き
    # (多段エコーでリバーブ感を付ける。afir は音量が極端に落ちるため不使用)
    _log("声に響きをつけています…")
    chain = ("highpass=f=80,equalizer=f=3200:g=3,equalizer=f=6200:g=2,"
             "acompressor=threshold=0.55:ratio=2.5:attack=10:release=200,"
             "loudnorm=I=-16:TP=-2:LRA=11")
    fx = os.path.join(workdir, "zunda_vocal_fx.wav")
    r = subprocess.run(
        [ff, "-y", "-v", "error", "-i", vocal_out,
         "-af", chain + ",aecho=0.85:0.9:40|75|120|180|260|360:"
         "0.32|0.26|0.20|0.15|0.10|0.06,alimiter=limit=0.95",
         "-ac", "2", "-ar", "44100", fx],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode == 0 and os.path.exists(fx):
        vocal_out = fx
    if solo_mp3:
        subprocess.run(
            [ff, "-y", "-v", "error", "-i", vocal_out] +
            _codec_args(solo_mp3) + [solo_mp3],
            capture_output=True)
    _log("伴奏と合成しています…")
    print("PROGRESS 90", flush=True)
    r = subprocess.run(
        [ff, "-y", "-v", "error", "-i", accomp_wav, "-i", vocal_out,
         "-filter_complex",
         "[0:a]volume=0.85[a];[1:a]volume=1.05[v];"
         "[a][v]amix=inputs=2:duration=first:normalize=0,"
         "alimiter=limit=0.94[out]",
         "-map", "[out]"] + _codec_args(out_mp3) + [out_mp3],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not os.path.exists(out_mp3):
        raise RuntimeError("合成に失敗しました: " + (r.stderr or "")[-200:])
    return out_mp3


if __name__ == "__main__":
    # 単体テスト: python zunda.py <vocal.wav> <accomp.wav> <out.mp3>
    logging_out = make_zundamon(sys.argv[1], sys.argv[2], sys.argv[3],
                                solo_mp3=os.path.join(
                                    os.path.dirname(sys.argv[3]),
                                    "zunda_solo.mp3"))
    print("DONE", logging_out)
