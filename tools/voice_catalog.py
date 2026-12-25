"""全語音量產系統：版本發布、增量清單、可續跑的工作紀錄、審聽退修、匯出。

工作資料庫放 work/catalog.sqlite（不進 git、不發布），本機單一寫入（flock，鎖在各自的 --work；--out 可共用，發布只清自己建的暫存）。
  import-audio <audio.json> --snapshot S      把既有 audio.json（例：第 1 課）匯入，沿用已驗收的檔
  import-pilot <pilot100 目錄> --snapshot S   匯入 C 款 100 筆試錄（含候選錄音與負責人的驗收）
  lesson-manifest <課> --content --core       由課程算出需求清單（jsonl，可接 add）
  add <manifest.jsonl> --snapshot S           加入需求；相同「聲線＋朗讀字＋讀法＋風格＋配方」直接重用，不重錄
  run [--limit N] [--synth real|fake]         領待錄的工作、合成、自動檢查；中斷後再跑自動續完
  status | list --state review                看進度、待聽清單
  mark <render_key 前綴> --take N --accept|--reject --by 人 --reason 理由 [--redo]
  rerecord <render_key 前綴> --reason 理由    重錄：另存新檔，舊檔和其他筆不動
  release <版本> --snapshot S [--activate]    匯出只含核准成品與播放索引的固定版本
  activate <版本> / verify <版本>             切換目前版本（含回退）／驗證版本目錄
命名沿用 docs/NAMING_AND_DESIGN.md；合成引擎（甲機 Drama 3）由 drama3-up 與 D3_LEASE 管，不在這裡另起。
"""
import argparse, array, fcntl, hashlib, html, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, time, unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import voice_audio as va
from kotext import same, sounds_same

PROFILE = 'loudnorm-16-mp3-24k-64k'
TRIES = 3          # 每次 run 內，同一筆自動檢查沒過的重試次數
STOP_SAME = 3      # 連續 3 筆同一原因失敗就停（照全域規則 6，不盲試）
LEASE = 1800
LUFS_TOL, MAX_PEAK = 3.0, -0.5


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def digest(txt):
    return hashlib.sha256(unicodedata.normalize('NFC', txt).encode()).hexdigest()


def key(value):
    return digest(json.dumps(value, ensure_ascii=False, separators=(',', ':')))


def sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ---- 資料庫與單一寫入 ----

def connect(work):
    work.mkdir(parents=True, exist_ok=True)
    new = not (work / 'catalog.sqlite').exists()
    db = sqlite3.connect(work / 'catalog.sqlite', isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=60000')   # 兩台的 run 同時寫：等對方交易結束，不直接報錯
    if new:
        db.executescript((Path(__file__).with_name('voice_catalog.sql')).read_text())
    return db


class Writer:
    """本機單一寫入：同時只有一個程序能改資料庫。run 改用各機器自己的鎖（name），兩台可同時領件，同一台不能開兩個。"""
    def __init__(self, work, name='catalog'):
        work.mkdir(parents=True, exist_ok=True)
        self.f = open(work / f'{name}.lock', 'a')
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(f'另一個程序正在用 {name}.lock（同一份工作資料庫），稍後再試')


def put(db, table, row, same_cols=None):
    """新增一列；已存在且內容相同就略過，不同就報錯（同號異文要人判定，不覆蓋）。回傳是否新增。"""
    cols = list(row)
    cur = db.execute(f'insert into {table}({",".join(cols)}) values({",".join("?" * len(cols))}) on conflict do nothing',
                     list(row.values()))
    if cur.rowcount:
        return True
    pk = [c['name'] for c in db.execute(f'pragma table_info({table})') if c['pk']]
    old = db.execute(f'select * from {table} where ' + ' and '.join(f'{c}=?' for c in pk), [row[c] for c in pk]).fetchone()
    for c in (same_cols or cols):
        if old[c] != row[c]:
            raise SystemExit(f'{table} 已有同鍵但內容不同（{c}）：{ {k: row[k] for k in pk} }，請人工判定')
    return False


# ---- 聲線與配方 ----

def voice_config():
    return json.loads((ROOT / 'voices.json').read_text())


def voice_for(role):
    return voice_config().get('roles', {}).get(role, role)


def recipe(voice_id):
    cfg = voice_config()
    v = cfg['voices'][voice_id]
    return key([cfg['model'], v.get('sha256') or v['ref'], digest(v['text']), v.get('profile', 'plain'), PROFILE])


def register_voice(db, voice_id):
    """授權狀態寫在 voices.json 各聲音的 rights；沒寫就是還沒核准公開。之後核准了，舊目錄裡的那一列跟著更新，其他欄位仍不可變。"""
    v = voice_config()['voices'][voice_id]
    rights = v.get('rights') or 'local trial; release rights pending'
    row = {'voice_id': voice_id, 'locale': 'ko-KR', 'ref_sha': v.get('sha256') or 'name:' + v['ref'],
           'reference_text_sha': digest(v['text']), 'rights_ref': rights}
    put(db, 'voice', row, [c for c in row if c != 'rights_ref'])   # 先確認是同一個聲音，不同就在這裡報錯，授權不動
    db.execute('update voice set rights_ref=? where voice_id=? and rights_ref<>?', (rights, voice_id, rights))


def render_key(voice_id, spoken, reading, style):
    return key([voice_id, unicodedata.normalize('NFC', spoken), reading, style, recipe(voice_id)])


def ensure_demand(db, snapshot, d):
    """d: kind, source_ns, source_id, role, purpose, text, spoken, file, [reading, style, exception]。回傳 (render_key, 狀態)。"""
    base = {'snapshot': snapshot, 'study': 'ko', 'kind': d['kind'], 'source_ns': d['source_ns'], 'source_id': d['source_id'],
            'reading_id': d.get('reading', ''), 'role': d['role'], 'purpose': d.get('purpose', 'teach'),
            'text': d['text'], 'file': d.get('file', ''), 'source_sha': digest(d['text'])}
    if d.get('exception'):
        put(db, 'demand', {**base, 'render_key': None, 'exception': d['exception']})
        return None, '例外'
    voice = voice_for(d['role'])
    register_voice(db, voice)
    spoken = d['spoken']
    if d['kind'] == 'word' and unicodedata.normalize('NFC', spoken) == unicodedata.normalize('NFC', d['text'].strip()) + '.':
        # 只針對系統自動加的單音節句號：原文念稿已有「人核准」的錄音才沿用，不讓新快照把核准成品作廢。
        # 沒核准的（待錄、待審、自動檢查沒過、引擎念不出聲）一律改用加句號的念稿——加句號正是為了修它們
        # （2026-12-20 負責人核准；例：탁 原文每次都沒聲音）。明確指定的其他念稿一律照送，不改回原文。
        plain = render_key(voice, d['text'], d.get('reading', ''), d.get('style', 'teach'))
        if db.execute("select 1 from take where render_key=? and verdict='accepted'", (plain,)).fetchone():
            spoken = d['text']
    rk = render_key(voice, spoken, d.get('reading', ''), d.get('style', 'teach'))
    new = put(db, 'rendering', {'render_key': rk, 'voice_id': voice, 'spoken': unicodedata.normalize('NFC', spoken),
                                'reading': d.get('reading', ''), 'style': d.get('style', 'teach'), 'recipe_sha': recipe(voice)})
    put(db, 'demand', {**base, 'render_key': rk, 'exception': None}, ['render_key', 'source_sha', 'file'])
    if new:
        db.execute("insert into job(render_key,state) values(?, 'pending') on conflict do nothing", (rk,))
        return rk, '新增'
    if db.execute("select 1 from take where render_key=? and verdict='accepted'", (rk,)).fetchone():
        return rk, '重用'
    db.execute("insert into job(render_key,state) values(?, 'pending') on conflict do nothing", (rk,))
    return rk, '待處理'


# ---- 錄音檔與匯入 ----

def take_path(rk, no):
    return f'takes/{rk[:2]}/{rk}-{no}.mp3'


def store_take(work, rk, no, src):
    """把成品放進版本化路徑。只在資料庫沒有這筆錄音時才寫檔（有檔也只是沒入庫的孤兒檔）。"""
    rel = take_path(rk, no)
    dst = work / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst.with_suffix('.part'))
    os.replace(dst.with_suffix('.part'), dst)
    return rel, sha_file(dst)


def add_take(db, work, rk, no, src, *, seed, worker, heard, match, verdict='pending', reviewer=None, reason=None, checks=None):
    # 先核對同號錄音再寫檔：已入庫的檔（可能已核准）任何情況都不覆蓋
    old = db.execute('select file_sha,path from take where render_key=? and take_no=?', (rk, no)).fetchone()
    if old:
        if sha_file(src) != old['file_sha']:
            raise SystemExit(f'take 已有同鍵但內容不同（file_sha）：{rk[:12]} 第 {no} 份，原檔與紀錄不動，請人工判定')
        return False
    rel, sha = store_take(work, rk, no, src)
    duration = round(probe_duration(work / rel) * 1000)
    row = {'render_key': rk, 'take_no': no, 'file_sha': sha, 'path': rel, 'duration_ms': duration, 'bytes': (work / rel).stat().st_size,
           'lips_sha': None, 'seed': seed, 'worker': worker, 'heard': heard, 'asr_match': None if match is None else int(bool(match)),
           'checks': json.dumps(checks, ensure_ascii=False) if checks is not None else None, 'created_utc': now(),
           'verdict': verdict, 'reviewer': reviewer, 'reason': reason}
    return put(db, 'take', row, ['file_sha'])


def settle_job(db, rk, worker):
    states = {r[0] for r in db.execute('select verdict from take where render_key=?', (rk,))}
    state = 'review' if 'pending' in states else ('accepted' if 'accepted' in states else 'pending')
    db.execute("insert into job(render_key,state,worker) values(?,?,?) on conflict(render_key) do update set state=excluded.state,"
               "worker=coalesce(excluded.worker,worker) where job.state<>'running'", (rk, state, worker))


def probe_duration(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True)
    try:
        return float(out.stdout)
    except ValueError:
        raise SystemExit(f'音檔無法解碼：{path}')


def import_audio_json(db, work, path, snapshot, repo_root):
    """沿用既有 audio.json：Whisper 相符或人工驗收的視為已核准，其餘留待審聽。"""
    path = Path(path)
    data = json.loads(path.read_text())
    rel = path.resolve().relative_to(repo_root.resolve()).parts
    ns = f'lesson:{rel[2]}' if rel[1] == 'lesson' else 'dictionary'
    added = reused = 0
    with db:
        db.execute('begin immediate')
        for it in data['items']:
            kind = 'sentence' if it['id'].startswith('ex.') else 'word'
            role = it.get('role', 'narrator') if kind == 'sentence' else 'narrator'
            f = repo_root / it['file']
            if not f.is_file():
                raise SystemExit(f'清單有但檔案不存在：{it["file"]}')
            rk, _ = ensure_demand(db, snapshot, {'kind': kind, 'source_ns': ns, 'source_id': it['id'], 'role': role,
                                                 'text': it['text'], 'spoken': it['text'], 'file': it['file']})
            ok = it.get('verified') is True or va.manually_accepted(it)
            n = add_take(db, work, rk, 1, f, seed=0, worker='legacy', heard=it.get('heard'), match=it.get('verified'),
                         verdict='accepted' if ok else 'pending', reviewer='import:audio.json' if ok else None,
                         reason='沿用 audio.json 的驗收狀態（Whisper 相符或人工驗收）' if ok else None)
            added += n
            reused += not n
            settle_job(db, rk, 'legacy')
    return added, reused


def import_pilot(db, work, pilot, snapshot, accepted_by, accepted_reason):
    pilot = Path(pilot)
    info = json.loads((pilot / 'audio.json').read_text())
    added = reused = 0
    with db:
        db.execute('begin immediate')
        for it in info['items']:
            kind = 'word' if it['group'] == '單字' else 'sentence'
            rk, _ = ensure_demand(db, snapshot, {'kind': kind, 'source_ns': it['source'], 'source_id': it['id'], 'role': 'buddy',
                                                 'text': it['text'], 'spoken': it['spoken'], 'file': it['file']})
            for f in sorted((pilot / 'takes' / str(it['num'])).glob('*.json')):
                t = json.loads(f.read_text())
                mp3 = pilot / t['path']
                if sha_file(mp3) != t['sha256']:
                    raise SystemExit(f'試錄檔摘要不符：{mp3}')
                chosen = t['path'] == it['path']
                n = add_take(db, work, rk, t['take'] + 1, mp3, seed=t['seed'], worker='w1', heard=t['heard'], match=t['match'],
                             verdict='accepted' if chosen else 'rejected', reviewer=accepted_by if chosen else None,
                             reason=accepted_reason if chosen else '試錄時未選用的候選')
                added += n
                reused += not n
            settle_job(db, rk, 'w1')
    return added, reused


# ---- 自動檢查 ----

def decode_pcm(path, rate=24000):
    p = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 's16le', '-ac', '1', '-ar', str(rate), '-'], capture_output=True)
    if p.returncode or not p.stdout:
        return None
    a = array.array('h')
    a.frombytes(p.stdout[:len(p.stdout) // 2 * 2])
    return a


def loudness(path):
    p = subprocess.run(['ffmpeg', '-nostats', '-i', str(path), '-af', 'loudnorm=print_format=json', '-f', 'null', '-'],
                       capture_output=True, text=True)
    m = json.loads(re.findall(r'\{[^{}]*\}', p.stderr)[-1])
    return float(m['input_i']), float(m['input_tp'])


def rms_db(samples):
    if not len(samples):
        return -120.0
    e = sum(x * x for x in samples) / len(samples)
    return 10 * __import__('math').log10(e / 32768 ** 2) if e else -120.0


def edge_pops(pcm, rate=24000):
    """頭尾的瞬間爆音：正式聲音前後隔了 60 毫秒以上的安靜，又冒出 50 毫秒以內的一聲。回傳 ['開頭'|'結尾', …]。
    2026-12-20 負責人聽出「最後有瞬間爆音」，整體音量與削波檢查都抓不到。"""
    hop = rate // 200      # 5 毫秒一格
    on = [k for k in range(len(pcm) // hop) if max(map(abs, pcm[k * hop:(k + 1) * hop])) > 655]   # 655 ≈ 滿刻度的 2%
    runs = []
    for k in on:
        if runs and k - runs[-1][1] <= 12:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    if len(runs) < 2:
        return []
    return [name for name, (s, e) in (('開頭', runs[0]), ('結尾', runs[-1])) if e - s + 1 <= 10]


def auto_check(path, spoken, heard):
    """解碼、靜音、截尾、爆音（削波與頭尾瞬間）、音量、字數異常、轉錄比對（同音異字算相符）。回傳 (是否全過, 結果)。"""
    pcm = decode_pcm(path)
    if pcm is None:
        return False, {'problems': ['解碼失敗']}
    rate, win = 24000, 480
    frames = [rms_db(pcm[i:i + win]) for i in range(0, len(pcm) - win + 1, win)] or [-120.0]
    voiced = [f > -45 for f in frames]
    dur = len(pcm) / rate
    problems = []
    if sum(voiced) / len(voiced) < 0.15 or max(frames) < -40:
        problems.append('幾乎靜音')
    if rms_db(pcm[-int(rate * 0.04):]) > -35:
        problems.append('截尾（結尾仍有聲音）')
    if sum(1 for x in pcm if abs(x) >= 32767) > 3:
        problems.append('爆音')
    problems += [f'{side}有瞬間爆音' for side in edge_pops(pcm, rate)]
    i, tp = loudness(path)
    if abs(i - va.LUFS) > LUFS_TOL or tp > MAX_PEAK:
        problems.append(f'音量異常（{i:.1f} LUFS，峰值 {tp:.1f}）')
    syl = len(va.SYL.findall(unicodedata.normalize('NFC', spoken)))
    if syl and not 0.06 <= (dur - 0.4) / syl <= 1.5:
        problems.append(f'長度與字數不合（{dur:.2f} 秒 / {syl} 音節）')
    loud = [k for k, f in enumerate(frames) if f > -40]   # -40：통.、그. 多出的音節較小聲，-30 抓不到
    span = (loud[-1] - loud[0] + 1) * win / rate if loud else 0.0
    if syl and syl <= 4 and span > 0.3 + 0.33 * syl:
        # 短字的實際發聲長度（不含前後補的靜音）：中位數約每音節 0.15–0.3 秒。2026-12-20 負責人聽出單音節變多音節：
        # 통.、그.、빛. 發聲約 1 秒（同類中位數 0.31 秒），舊的「總長／字數」門檻 1.5 秒/音節抓不到。
        problems.append(f'發聲過長（{span:.2f} 秒 / {syl} 音節，可能多念了音節）')
    match = same(heard, spoken)
    homophone = not match and sounds_same(heard, spoken)   # 字不同但必定同音：照過，另記一欄給審聽的人看
    if not match and not homophone:
        problems.append('轉錄與朗讀稿不符')
    return not problems, {'duration': round(dur, 3), 'lufs': round(i, 2), 'peak': round(tp, 2), 'voiced': round(sum(voiced) / len(voiced), 2), 'span': round(span, 3),
                          'asr_match': match, 'homophone': homophone, 'problems': problems}


# ---- 合成（real 走甲機；fake 只用來空跑流程）----

def synth_fake(spoken, voice_id, seed, out_mp3, tmp):
    n = len(va.SYL.findall(unicodedata.normalize('NFC', spoken))) or 1
    wav = tmp / 'fake.wav'
    # 有聲的假音（正弦波）＋前後靜音，只供空跑
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', f'sine=f={300 + seed % 200}:d={0.25 * n + 0.3}:r=24000',
                    '-af', 'adelay=300:all=1,apad=pad_dur=0.6,volume=0.5', str(wav)], check=True)
    va.loudnorm_mp3(wav, out_mp3)
    return spoken


# Fish 伺服器在模型對這句沒產生任何聲音時回 500 並帶這段訊息（fish-speech tools/server/inference.py）；
# 2026-12-20 乙機實測「탁」各種子都回 {"message":"No audio generated, please check the input text."}
NO_AUDIO = 'No audio generated'


class EngineReplyError(RuntimeError):
    """引擎有回應但這一句沒合成出來（例如模型一開始就結束、沒產生聲音）：只算這一筆失敗，換種子重試。"""


def post_engine(url, data):
    """只有 HTTP 500 且回覆寫明沒產生聲音（NO_AUDIO）才算這一句失敗（EngineReplyError），換種子重試、批次繼續；
    連不上或其他 HTTP 錯誤（503 服務不可用、其他原因的 500 等）都視為引擎不能用，整台停（SystemExit），手上這筆由 run() 退回待錄。"""
    import urllib.error, urllib.request
    req = urllib.request.Request(url, data=data, headers={'content-type': 'application/msgpack'})
    try:
        return urllib.request.urlopen(req, timeout=300).read()
    except urllib.error.HTTPError as e:
        detail = ''
        if e.code == 500:   # 只有 500 要看本文判斷；其他錯誤不等本文直接停
            try:
                detail = e.read(2000).decode('utf-8', 'replace')
            except OSError as read_err:   # 本文讀不到（逾時等）：無法確認是這句的問題，整台停
                raise SystemExit(f'合成引擎回 HTTP 500 但讀不到錯誤內容，本台停止，手上這筆退回待錄：{read_err}')
            if NO_AUDIO in detail:
                raise EngineReplyError('引擎回 HTTP 500，這句沒合成出聲音')
        raise SystemExit(f'合成引擎暫時不能用（HTTP {e.code}），本台停止，手上這筆退回待錄：{detail[:200]}')
    except OSError as e:
        raise SystemExit(f'合成引擎連不上（先 drama3-up，D3_LEASE 登記）：{e}')


def synth_real(spoken, voice_id, seed, out_mp3, tmp, voice_dirs):
    import io, urllib.request
    import numpy as np, soundfile as sf, ormsgpack, mlx_whisper
    from scipy.signal import resample_poly
    v = voice_config()['voices'][voice_id]
    ref_file = next((Path(d) / v['ref'] for d in voice_dirs if (Path(d) / v['ref']).is_file()), None)
    if ref_file is None:
        raise SystemExit(f'找不到參考錄音 {v["ref"]}（--voice-dir）')
    ref = ref_file.read_bytes()
    if v.get('sha256') and hashlib.sha256(ref).hexdigest() != v['sha256']:
        raise SystemExit(f'參考錄音摘要不符：{ref_file}')
    payload = {'text': spoken, 'seed': seed, 'format': 'wav', 'normalize': False, 'references': [{'audio': ref, 'text': v['text']}]}
    if v.get('profile') == 'single_chunk':
        payload['single_chunk'] = True
    body = post_engine(va.URL, ormsgpack.packb(payload))
    a, sr = sf.read(io.BytesIO(body))
    a = a.mean(1) if a.ndim > 1 else a
    a = resample_poly(a, va.SR, sr) if sr != va.SR else a
    nz = np.flatnonzero(abs(a) > .008)
    if len(nz):
        a = a[max(0, nz[0] - 2400):nz[-1] + 3000]
    a = np.pad(a, (480, max(480, 14400 - len(a))))
    wav = tmp / 'in.wav'
    sf.write(wav, a, va.SR)
    va.loudnorm_mp3(wav, out_mp3)
    return mlx_whisper.transcribe(str(out_mp3), path_or_hf_repo=va.WHISPER, language='ko', temperature=0.0, verbose=None)['text'].strip()


# ---- run：領件、合成、檢查，可中斷續跑 ----

def run(db, work, worker, limit, synth, die_after=None, desc=False):
    """兩台可同時跑：各自只收拾自己上次中斷的工作與暫存夾；領件在同一筆立即交易裡，不會兩台領到同一筆。
    desc：從清單尾端往前領（第二台用，兩台從兩頭做、少搶同一段）。"""
    if not re.fullmatch(r'[A-Za-z0-9_-]+', worker):
        raise SystemExit('worker 只能用英數字、_、-')
    scratch = work / 'tmp-run' / worker    # 每台自己的暫存子目錄；呼叫端持有 run-<worker> 鎖，只清這一個目錄，別台的不碰
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    # 上次中斷的工作依已入庫的錄音對帳：已有待審錄音就直接進待審，不重錄；否則退回待錄
    with db:
        db.execute('begin immediate')
        review = db.execute("update job set state='review',lease_token=null,lease_until=null where state='running' and worker=? and exists("
                            "select 1 from take t where t.render_key=job.render_key and t.verdict='pending')", (worker,)).rowcount
        stale = db.execute("update job set state='pending',lease_token=null,lease_until=null where state='running' and worker=?", (worker,)).rowcount
    if review:
        print(f'上次中斷的 {review} 筆已有待審錄音，直接轉待審')
    if stale:
        print(f'上次中斷的 {stale} 筆工作退回待錄，從斷點續跑')
    done = 0
    streak = []
    while not limit or done < limit:
        with db:
            db.execute('begin immediate')   # 查和領在同一筆寫入交易：另一台這時只能等
            row = db.execute("select j.render_key,j.tries,r.spoken,r.voice_id from job j join rendering r using(render_key) "
                             f"where j.state='pending' order by j.render_key {'desc' if desc else ''} limit 1").fetchone()
            if row:
                rk, spoken, voice = row['render_key'], row['spoken'], row['voice_id']
                token = hashlib.sha256(f'{rk}{time.time_ns()}{os.getpid()}'.encode()).hexdigest()
                db.execute("update job set state='running',lease_token=?,lease_until=?,worker=?,tries=tries+1 where render_key=?",
                           (token, int(time.time()) + LEASE, worker, rk))
        if not row:
            break
        no = (db.execute('select max(take_no) from take where render_key=?', (rk,)).fetchone()[0] or 0) + 1
        ok, info, last, lost = False, {}, '', False
        held = "render_key=? and state='running' and lease_token=?"   # 只有仍持有這筆 lease 才能寫
        for t in range(TRIES):
            seed = int(rk[:6], 16) % 90000 + 100 * no + t
            with tempfile.TemporaryDirectory(dir=scratch) as tmp:
                tmp = Path(tmp)
                mp3 = tmp / 'clip.mp3'
                try:
                    heard = synth(spoken, voice, seed, mp3, tmp)
                    ok, info = auto_check(mp3, spoken, heard)
                except SystemExit:
                    with db:
                        db.execute(f"update job set state='pending',lease_token=null,lease_until=null where {held}", (rk, token))
                    raise
                except Exception as e:
                    ok, info, heard = False, {'problems': [str(e) if isinstance(e, EngineReplyError) else f'合成或檢查出錯：{type(e).__name__}']}, ''
                if die_after is not None and done >= die_after:
                    os._exit(9)   # 測試用：模擬中途被殺
                if mp3.exists():
                    with db:
                        db.execute('begin immediate')   # 核對 lease 與寫入同一筆交易：被改動或重排的工作，舊程序不能再寫
                        lost = not db.execute(f'select 1 from job where {held}', (rk, token)).fetchone()
                        if not lost:
                            add_take(db, work, rk, no, mp3, seed=seed, worker=worker, heard=heard, match=info.get('asr_match'),
                                     verdict='pending' if ok else 'rejected', reason=None if ok else '自動檢查：' + '；'.join(info['problems']),
                                     checks=info)
                            if ok:   # 待審錄音與工作狀態同一筆交易提交
                                db.execute(f"update job set state='review',lease_token=null,lease_until=null,last_error=null where {held}", (rk, token))
                    if lost:
                        print(rk[:10], spoken, '工作已不在本機手上（被改動或重排），這次錄音不入庫', flush=True)
                        break
                    no += 1
            last = '；'.join(info.get('problems', []))
            print(rk[:10], spoken, 'OK' if ok else 'DIFF ' + last, flush=True)
            if ok:
                break
        if lost:
            continue
        if not ok:
            with db:
                db.execute('begin immediate')
                db.execute(f"update job set state='failed',lease_token=null,lease_until=null,last_error=? where {held}", (last, rk, token))
        done += 1
        streak = [] if ok else streak + [re.sub(r'[\d.\-（）]+', '', last)]
        if len(streak) >= STOP_SAME and len(set(streak[-STOP_SAME:])) == 1:
            print(f'連續 {STOP_SAME} 筆同一原因失敗（{last}），停止。換方法或請人看，不再盲試。')
            return done, 1
    return done, 0


# ---- 審聽與退修 ----

def find_job(db, prefix):
    rows = db.execute('select render_key from job where render_key like ?', (prefix + '%',)).fetchall()
    if len(rows) != 1:
        raise SystemExit(f'{prefix} 對到 {len(rows)} 筆，請給更長的前綴')
    return rows[0][0]


def mark(db, prefix, take_no, accept, by, reason, redo):
    rk = find_job(db, prefix)
    t = db.execute('select * from take where render_key=? and take_no=?', (rk, take_no)).fetchone()
    if not t:
        raise SystemExit('沒有這個錄音編號')
    if accept and t['worker'].startswith('fake'):
        raise SystemExit('空跑的假錄音不能核准')
    if not by or not reason:
        raise SystemExit('核准、退回都要寫 --by 和 --reason')
    with db:
        db.execute('begin immediate')
        refuse_running(db, rk)
        db.execute('update take set verdict=?,reviewer=?,reason=? where render_key=? and take_no=?',
                   ('accepted' if accept else 'rejected', by, reason, rk, take_no))
        if accept:
            db.execute("update job set state='accepted' where render_key=?", (rk,))
        elif redo:
            requeue(db, rk)
        else:
            settle_job(db, rk, None)
            db.execute("update job set state=case when exists(select 1 from take where render_key=? and verdict='pending') then 'review' "
                       "when exists(select 1 from take where render_key=? and verdict='accepted') then 'accepted' else 'failed' end "
                       "where render_key=?", (rk, rk, rk))
    return rk


def refuse_running(db, rk):
    # 在同一筆寫入交易裡核對：正在錄的工作不能改狀態或重排，等那台做完再處理
    if db.execute("select 1 from job where render_key=? and state='running'", (rk,)).fetchone():
        raise SystemExit(f'{rk[:12]} 正在錄（running），等這筆做完再核准、退回或重錄')


def requeue(db, rk):
    refuse_running(db, rk)
    db.execute("update job set state='pending',tries=0,last_error=null,lease_token=null,lease_until=null where render_key=?", (rk,))


# ---- 發布版本 ----

def release(db, work, out, release_id, snapshot, partial, activate):
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]*', release_id):
        raise SystemExit('版本名只用小寫英數與 . _ -')
    target = out / release_id
    if db.execute('select 1 from release where release_id=?', (release_id,)).fetchone():
        raise SystemExit(f'版本 {release_id} 已存在，已發布版本不可覆寫；請用新版本名')
    snaps = snapshot.split(',')
    demands = db.execute(f'select * from demand where snapshot in ({",".join("?" * len(snaps))}) order by source_ns,source_id,role', snaps).fetchall()
    if not demands:
        raise SystemExit(f'沒有 snapshot={snapshot} 的需求')
    items, missing, exceptions, seen = [], [], [], {}
    for d in demands:
        if d['render_key'] is None:
            exceptions.append({'id': d['source_id'], 'kind': d['kind'], 'role': d['role'], 'reason': d['exception']})
            continue
        t = db.execute("select * from take where render_key=? and verdict='accepted' and worker not like 'fake%' order by take_no desc limit 1",
                       (d['render_key'],)).fetchone()
        if not t:
            missing.append(d['source_id'])
            continue
        if seen.setdefault(d['file'], t['file_sha']) != t['file_sha']:
            raise SystemExit(f'兩筆需求用同一個檔名但內容不同：{d["file"]}')
        items.append((d, t))
    if missing and not partial:
        raise SystemExit(f'{len(missing)} 筆沒有核准錄音（例：{missing[:3]}）；確定要發不完整版本請加 --partial')
    for d, t in items:
        if sha_file(work / t['path']) != t['file_sha']:
            raise SystemExit(f'工作檔被改過：{t["path"]}')
    index = [{'id': d['source_id'], 'kind': d['kind'], 'role': d['role'], 'purpose': d['purpose'], 'text': d['text'],
              'file': d['file'], 'sha256': t['file_sha'], 'bytes': t['bytes'], 'duration_ms': t['duration_ms']} for d, t in items]
    body = {'schema': 1, 'release': release_id, 'snapshot': snapshot, 'complete': not missing, 'missing': missing,
            'exceptions': exceptions, 'items': index}
    if target.exists():
        # 上次已更名成版本目錄、但資料庫還沒記錄就中斷：內容與現在算出的一致才補記錄，否則要人判定
        old = json.loads((target / 'index.json').read_text()) if (target / 'index.json').is_file() else None
        if not old or {k: v for k, v in old.items() if k != 'created'} != body:
            raise SystemExit(f'版本目錄 {target} 已存在但資料庫沒有紀錄，且內容與目前不符；請人工判定，不覆寫')
        verify(target)
        created = old['created']
        print(f'補完上次中斷的發布：{release_id}')
    else:
        out.mkdir(parents=True, exist_ok=True)
        # 輸出目錄可能被別的工作目錄共用：只清自己這次建的暫存，別人的或舊的 .build-* 一律不碰
        tmp = Path(tempfile.mkdtemp(dir=out, prefix='.build-'))
        try:
            for d, t in items:
                dst = tmp / d['file']
                dst.parent.mkdir(parents=True, exist_ok=True)
                if not dst.exists():
                    shutil.copyfile(work / t['path'], dst)
            created = now()
            (tmp / 'index.json').write_text(json.dumps({**body, 'created': created}, ensure_ascii=False, indent=1) + '\n')
            (tmp / 'listen.html').write_text(listen_page(release_id, index))
            verify(tmp)                     # 在暫存目錄驗完才發布
            os.replace(tmp, target)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
    with db:
        db.execute('begin immediate')
        db.execute('insert into release values(?,?,?,?)', (release_id, snapshot, created, int(not missing)))
        for d, t in items:
            db.execute('insert or ignore into selection values(?,?,?)', (release_id, d['render_key'], t['take_no']))
    print(f'版本 {release_id}：{len(index)} 個檔，缺 {len(missing)}，例外 {len(exceptions)}，{target}')
    if activate:
        activate_release(out, release_id)


def listen_page(release_id, index):
    rows = ''.join(f'<li><button data-src="{html.escape(i["file"], quote=True)}" aria-label="播放 {html.escape(i["text"], quote=True)}">▶</button> '
                   f'<b>{html.escape(i["role"])}</b> <span lang="ko">{html.escape(i["text"])}</span> <small>{i["duration_ms"] / 1000:.1f}s</small></li>'
                   for i in index)
    return f'''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(release_id)} 試聽</title><style>body{{font:18px/1.6 sans-serif;margin:12px;max-width:640px}}li{{list-style:none;margin:8px 0;border-bottom:1px solid #eee}}
button{{font-size:22px;width:52px;height:44px}}ul{{padding:0}}small{{color:#666}}</style>
<h2>{html.escape(release_id)}（{len(index)} 個）</h2><ul>{rows}</ul><p id="fb" role="status"></p><script>
let a;document.querySelectorAll('button').forEach(b=>b.onclick=()=>{{if(a)a.pause();const c=new Audio(b.dataset.src);a=c;
document.getElementById('fb').textContent='';c.play().catch(()=>{{if(a===c)document.getElementById('fb').textContent='音檔無法播放，請再試一次。'}});}});
</script></html>'''


def verify(release_dir):
    release_dir = Path(release_dir)
    idx = json.loads((release_dir / 'index.json').read_text())
    for i in idx['items']:
        f = release_dir / i['file']
        if not f.is_file() or sha_file(f) != i['sha256']:
            raise SystemExit(f'版本檔案缺或摘要不符：{i["file"]}')
        if decode_pcm(f) is None:
            raise SystemExit(f'無法解碼：{i["file"]}')
    extra = {p.relative_to(release_dir).as_posix() for p in release_dir.rglob('*') if p.is_file()} - {i['file'] for i in idx['items']} - {'index.json', 'listen.html'}
    if extra:
        raise SystemExit(f'版本目錄有不該發布的檔：{sorted(extra)[:3]}')
    print(f'驗證通過：{idx["release"]}，{len(idx["items"])} 個檔，皆可解碼、摘要相符、無多餘檔案')


def activate_release(out, release_id):
    verify(out / release_id)
    fd, tmp = tempfile.mkstemp(dir=out, prefix='.current-')    # 每次自己的暫存檔，共用輸出目錄也不互相覆寫
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(json.dumps({'release': release_id, 'activated': now()}) + '\n')
        os.replace(tmp, out / 'current.json')
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    print(f'目前版本 → {release_id}（舊版都還在，可用 activate 回退）')


# ---- 需求清單 ----

def lesson_manifest(content, core, lang, lesson):
    va.check_source(content, lesson, core)
    sents, words = va.plan(content, lang, lesson)
    for s in sents:
        yield {'kind': 'sentence', 'source_ns': f'lesson:{lesson}', 'source_id': s['id'], 'role': s['role'], 'text': s['text'],
               'spoken': s['spoken'], 'file': s['file']}
    for w in words:
        yield {'kind': 'word', 'source_ns': 'dictionary', 'source_id': w['id'], 'role': 'narrator', 'text': w['text'],
               'spoken': w['spoken'], 'file': w['file']}


def status(db):
    q = lambda s, *a: db.execute(s, a).fetchall()
    print('需求：', {r[0]: r[1] for r in q('select snapshot,count(*) from demand group by 1')})
    print('工作：', {r[0]: r[1] for r in q('select state,count(*) from job group by 1')})
    print('錄音：', {r[0]: r[1] for r in q('select verdict,count(*) from take group by 1')})
    print('版本：', [r[0] for r in q('select release_id from release order by created_utc')])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['import-audio', 'import-pilot', 'lesson-manifest', 'add', 'run', 'status', 'list', 'mark',
                                    'rerecord', 'release', 'activate', 'verify'])
    ap.add_argument('arg', nargs='?')
    ap.add_argument('--work', type=Path, default=Path(os.environ.get('VOICE_WORK') or ROOT / 'work'), help='工作資料夾；本機上請固定用同一個（環境變數 VOICE_WORK），不要放在可刪的 worktree')
    ap.add_argument('--out', type=Path, default=None, help='發布版本的上層目錄，預設 work/releases')
    ap.add_argument('--snapshot')
    ap.add_argument('--content')
    ap.add_argument('--core', type=Path)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--worker', default='w1')
    ap.add_argument('--url', help='合成引擎網址，預設甲機轉接 127.0.0.1:18080；乙機用 內部啟動工具的 http://127.0.0.1:18081/v1/tts')
    ap.add_argument('--desc', action='store_true', help='從待錄清單尾端往前領（第二台用）')
    ap.add_argument('--synth', choices=['real', 'fake'], default='real')
    ap.add_argument('--voice-dir', action='append')
    ap.add_argument('--state')
    ap.add_argument('--take', type=int)
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--accept', action='store_true')
    g.add_argument('--reject', action='store_true')
    ap.add_argument('--by')
    ap.add_argument('--reason')
    ap.add_argument('--redo', action='store_true')
    ap.add_argument('--partial', action='store_true')
    ap.add_argument('--activate', action='store_true')
    ap.add_argument('--die-after', type=int, help='測試用：做完幾筆就當機')
    a = ap.parse_args()
    out = a.out or a.work / 'releases'
    if a.cmd == 'verify':
        return verify(out / a.arg if not Path(a.arg).is_dir() else a.arg)
    if a.cmd == 'lesson-manifest':
        for row in lesson_manifest(a.content, a.core, 'ko', a.arg):
            print(json.dumps(row, ensure_ascii=False))
        return
    db = connect(a.work)
    if a.cmd in ('status', 'list'):
        if a.cmd == 'status':
            return status(db)
        for r in db.execute('select j.render_key,j.state,r.spoken from job j join rendering r using(render_key) where j.state=? order by 1', (a.state or 'review',)):
            takes = db.execute('select take_no,verdict,heard,asr_match from take where render_key=?', (r[0],)).fetchall()
            print(r[0][:12], r[1], r[2], [tuple(t) for t in takes])
        return
    run_worker = a.worker if a.synth == 'real' else ('fake' if a.worker == 'w1' else f'fake-{a.worker}')
    writer = Writer(a.work, f'run-{run_worker}' if a.cmd == 'run' else 'catalog')
    if a.cmd == 'import-audio':
        print('新增 %d，已有 %d' % import_audio_json(db, a.work, a.arg, a.snapshot, ROOT, ))
    elif a.cmd == 'import-pilot':
        print('新增 %d，已有 %d' % import_pilot(db, a.work, a.arg, a.snapshot, a.by or 'owner', a.reason or '2026-12-19 負責人驗收 100 筆試錄（含 089、093 人名）'))
    elif a.cmd == 'add':
        counts = {}
        with db:
            db.execute('begin immediate')
            for line in Path(a.arg).read_text().splitlines():
                if line.strip():
                    _, st = ensure_demand(db, a.snapshot, json.loads(line))
                    counts[st] = counts.get(st, 0) + 1
        print('需求結果：', counts, '→ 要錄的只有「新增」與「待處理」')
    elif a.cmd == 'run':
        if a.synth == 'fake':
            synth = synth_fake
        else:
            dirs = a.voice_dir or [os.environ.get('VOICE_DIR') or str(ROOT / 'work/voices'),
                                   os.environ.get('BUDDY_VOICE_DIR') or str(ROOT / 'work/buddy-ko-v1')]
            synth = lambda s, v, seed, o, tmp: synth_real(s, v, seed, o, tmp, dirs)
        if a.url:
            va.URL = a.url
        worker = a.worker if a.synth == 'real' else ('fake' if a.worker == 'w1' else f'fake-{a.worker}')
        n, bad = run(db, a.work, worker, a.limit, synth, a.die_after, a.desc)
        print(f'本次處理 {n} 筆')
        sys.exit(bad)
    elif a.cmd == 'mark':
        print('已更新', mark(db, a.arg, a.take, a.accept, a.by, a.reason, a.redo))
    elif a.cmd == 'rerecord':
        if not a.reason:
            raise SystemExit('重錄要寫 --reason')
        rk = find_job(db, a.arg)
        with db:
            db.execute('begin immediate')
            requeue(db, rk)
        print('已排入重錄（舊錄音與已發布版本不動）：', rk)
    elif a.cmd == 'release':
        release(db, a.work, out, a.arg, a.snapshot, a.partial, a.activate)
    elif a.cmd == 'activate':
        activate_release(out, a.arg)


if __name__ == '__main__':
    main()
