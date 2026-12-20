"""全語音：產生計畫、檢查缺漏／過期、（本機經 18080 轉到甲機的 Drama 3）產生音檔、做試聽頁。

  plan  <課>   列出這課該有的音檔（句子＋單字），查撞號、缺檔、過期；不產生任何東西
  make  <課>   只做缺的／過期的；已有且和清單一樣的不重做（第二次執行什麼都不做）
  page  <課>   產生 listen/<課>.html（相對路徑，部署在 Pages 後手機可開）
  命名規則與設計見 docs/NAMING_AND_DESIGN.md

用法：python3 tools/voice_audio.py plan ko-a1-l001 --content <lingo-web-lite 的 public/content/ko> --core <content-ko 的課程 core>
make 要用 voice-stack 的 python（有 mlx_whisper、ormsgpack、soundfile、scipy），且 drama3-up 已開：
  VOICE_DIR=<參考錄音資料夾> python tools/voice_audio.py make ko-a1-l001 --content … --core …
"""
import argparse, fcntl, hashlib, html, io, json, os, re, subprocess, sys, tempfile, time, unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
URL = 'http://127.0.0.1:18080/v1/tts'
WHISPER = 'mlx-community/whisper-large-v3-turbo'
TRIES = 6
SR = 24000
LUFS = -16.0
SYL = re.compile(r'[가-힣]')
JAMO_HEAD = re.compile(r'[\u3131-\u318E\u1100-\u11FF]')   # 單獨字母（相容字母與組合用字母）


def nfc(s):
    return unicodedata.normalize('NFC', s)


def code(content_id, text, voice, n):
    """檔名裡的十六進位代碼：sha256(NFC(內容編號＋念的字＋聲音 id)) 取前 n 位。"""
    key = nfc('\n'.join([content_id, text, voice]))
    return hashlib.sha256(key.encode('utf-8')).hexdigest()[:n]


def sentence_file(lang, lesson, sid, text, voice):
    num = int(sid.rsplit('.', 1)[1])
    return f'{lang}/lesson/{lesson}/s{num:06d}-{code(sid, text, voice, 6)}.mp3'


def word_file(lang, atom_id, text, voice):
    pos = atom_id.split(':')[1]
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', pos):
        raise SystemExit(f'詞類無法用作檔名：{atom_id}')
    return f'{lang}/word/{pos}-{code(atom_id, text, voice, 10)}.mp3'


def is_word(atom_id, text):
    """詞綴、單獨字母語尾（沒有完整韓文音節，或以 ㄹ、ㅂ 這類單獨字母開頭，如 ㄹ세라、ㅂ니다）不做單字音檔：
    單獨念不成字，模型會念成「리을 세라」；從例句聽。2026-12-20 負責人核准。"""
    pos = atom_id.split(':')[1]
    t = nfc(text).lstrip()
    return (pos != 'affix' and not atom_id.split(':', 2)[2].startswith('-') and bool(SYL.search(t))
            and not JAMO_HEAD.match(t))


def word_spoken(text):
    """單字朗讀稿：單一音節的字（如 탁、뱀）後面加句號。不加時模型常念不出聲音或拖到 47 秒；
    2026-12-20 第一檔 110 個沒過的單音節字加句號重錄：拖長、截尾、沒聲音全部消失。畫面顯示的字不變。"""
    t = nfc(text).strip()
    return t + '.' if len(t) == 1 and SYL.fullmatch(t) else t


def load_lesson(content, lesson):
    return json.loads((Path(content) / 'lessons' / f'{lesson}.json').read_text())


def check_source(content, lesson, core):
    packed = load_lesson(content, lesson)
    canonical = json.loads((core / 'sentences.json').read_text())['index']['shared_bank']['sentences']
    texts = {s['id']: s['surface'] for s in canonical}
    packed_texts = {sid: s['surface'] for sid, s in packed['sentences'].items()}
    changed = sorted(sid for sid in texts.keys() | packed_texts.keys() if texts.get(sid) != packed_texts.get(sid))
    if changed:
        raise SystemExit(f'課程匯出與內容庫的句子不同：{", ".join(changed)}')

    def turns(blocks):
        return [(b['sentence_id'], b['speaker']) for b in blocks if b['block_type'] == 'turn']

    core_lesson = json.loads((core / 'lesson.json').read_text())
    if turns(core_lesson['blocks']) != turns(packed['blocks']):
        raise SystemExit('課程匯出與內容庫的角色台詞不同')


def plan(content, lang, lesson):
    """回傳 (句子項目, 單字項目)。每項：id、text（畫面與檔名用）、spoken（送引擎的念稿）、voice、file、role(句子才有)。"""
    d = load_lesson(content, lesson)
    voice_config = json.loads((ROOT / 'voices.json').read_text())
    voice_ids = voice_config.get('roles', {})
    roles = {}
    for b in d['blocks']:
        if b.get('block_type') == 'turn':
            roles.setdefault(b['sentence_id'], set()).add(b['speaker'])
        for sid in b.get('examples', []):
            roles.setdefault(sid, set()).add('narrator')
    for sid in roles:
        if sid not in d['sentences']:
            raise SystemExit(f'課文找不到句子：{sid}')
    sents = []
    spoken = []
    for sid, s in d['sentences'].items():
        t = s['surface']
        if '＿＿' in t or '／' in t:
            if sid in roles:
                raise SystemExit(f'課文或教學例句含題目片段：{sid} {t}')
            continue
        spoken.append(s)
        for role in sorted(roles.get(sid, {'narrator'})):
            voice = voice_ids.get(role, role)
            if voice not in voice_config['voices']:
                raise SystemExit(f'角色缺少課程影片的聲音設定：{role}')
            sents.append({'id': sid, 'text': t, 'spoken': t, 'voice': voice, 'role': role,
                          'file': sentence_file(lang, lesson, sid, t, voice)})
    dic = {e['atomId']: e for e in json.loads((Path(content) / 'dictionary.json').read_text())['entries']}
    words = {}
    for s in spoken:
        for a in s['atoms']:
            for part in a['id'].split('+'):
                entry = dic.get(part)
                text = entry['lemma'] if entry else part.split(':', 2)[2]
                if is_word(part, text) and part not in words:
                    link = a.get('dictionary_link', {}).get('part_status', {}).get(part)
                    if entry is None and link != 'named_entity':
                        raise SystemExit(f'字典缺少課內詞條：{part}')
                    voice = voice_ids.get('narrator', 'narrator')
                    words[part] = {'id': part, 'text': text, 'spoken': word_spoken(text), 'voice': voice,
                                   'file': word_file(lang, part, text, voice)}
    return sents, sorted(words.values(), key=lambda w: w['id'])


def check_collisions(items):
    seen = {}
    for it in items:
        identity = tuple(nfc(it[key]) for key in ('id', 'text', 'voice'))
        if it['file'] in seen and seen[it['file']] != identity:
            raise SystemExit(f'撞號：{it["file"]} 同時是 {seen[it["file"]]} 和 {it["id"]}')
        seen[it['file']] = identity
    return len(seen)


def audio_json_paths(lang, lesson):
    return ROOT / lang / 'lesson' / lesson / 'audio.json', ROOT / lang / 'word' / 'audio.json'


def item_key(item):
    role = item.get('role', item['voice']) if item['id'].startswith('ex.') else None
    return item['id'], role


def load_items(path):
    items = json.loads(path.read_text())['items'] if path.exists() else []
    by_key = {item_key(i): i for i in items}
    if len(by_key) != len(items):
        raise SystemExit(f'清單有重複的音檔項目：{path}')
    return by_key


def manually_accepted(record):
    approval = record.get('manual_acceptance')
    if not isinstance(approval, dict) or not approval.get('by') or not approval.get('date'):
        return False
    return approval.get('sha256') == hashlib.sha256((ROOT / record['file']).read_bytes()).hexdigest()


def status(item, old):
    """ok｜缺音檔｜過期（字、聲音或檔名變了）。"""
    o = old.get(item_key(item))
    if o is None:
        return '缺音檔'
    if o['text'] != item['text'] or o['voice'] != item['voice'] or o['file'] != item['file']:
        return '過期'
    if not (ROOT / item['file']).is_file() or not (ROOT / item['file']).stat().st_size:
        return '缺音檔'
    if o.get('verified') is not True and not manually_accepted(o):
        return 'Whisper 未通過'
    return 'ok'


def report(content, lang, lesson):
    sents, words = plan(content, lang, lesson)
    n = check_collisions(sents + words)
    lp, wp = audio_json_paths(lang, lesson)
    check_collisions(sents + words + list(load_items(lp).values()) + list(load_items(wp).values()))
    todo = []
    for kind, items, path in (('句子', sents, lp), ('單字', words, wp)):
        old = load_items(path)
        for it in items:
            st = status(it, old)
            if st != 'ok':
                todo.append((kind, it, st))
        print(f'{kind}：{len(items)} 筆')
    print(f'檔名都不同（無撞號）：{n} 個檔')
    for kind, it, st in todo:
        print(f'  {st}  {kind}  {it["id"]}  {it["text"]}  → {it["file"]}')
    print(f'要做：{len(todo)} 筆' if todo else '全部齊全，沒有要做的')
    return sents, words, todo


def merge_audio_json(path, item):
    cur = load_items(path)
    key = item_key(item)
    old = cur.get(key)
    cur[key] = item
    replaced = None
    if old and old['file'] != item['file'] and not any(i['file'] == old['file'] for i in cur.values()):
        replaced = ROOT / old['file']
        if replaced.parent != path.parent or replaced.suffix != '.mp3':
            raise SystemExit(f'舊音檔路徑不在本清單的音檔目錄：{old["file"]}')
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {'schema': 1, 'model': json.loads((ROOT / 'voices.json').read_text())['model'],
           'items': sorted(cur.values(), key=item_key)}
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write('\n')
    Path(f.name).replace(path)
    if replaced:
        replaced.unlink(missing_ok=True)


# ---- 產生（只在本機＋甲機做）----

def make(content, lang, lesson, voice_dir, tmp, limit=0, seed=100, only=None):
    sentences, words, todo = report(content, lang, lesson)
    if only:
        selected = set(only)
        unknown = selected - {item['id'] for item in sentences + words}
        if unknown:
            raise SystemExit(f'本課沒有這些音檔編號：{", ".join(sorted(unknown))}')
        todo = [row for row in todo if row[1]['id'] in selected]
    if limit:
        todo = todo[:limit]
    if not todo:
        print('選定的項目已齊全，完成 0 筆。')
        return
    import numpy as np, soundfile as sf, mlx_whisper, ormsgpack, urllib.request
    from scipy.signal import resample_poly
    from kotext import same
    vc = json.loads((ROOT / 'voices.json').read_text())['voices']
    by_path = {'句子': audio_json_paths(lang, lesson)[0], '單字': audio_json_paths(lang, lesson)[1]}
    log = []
    wav = tmp / 'x.wav'
    encoded = tmp / 'clip.mp3'
    logs = ROOT / 'logs'
    logs.mkdir(exist_ok=True)
    log_path = logs / f'{lesson}-{time.time_ns()}.jsonl'
    for kind, it, st in todo:
        v = vc[it['voice']]
        ref = (Path(voice_dir) / v['ref']).read_bytes()
        t0 = time.time()
        ok, heard = False, ''
        for t in range(TRIES):
            body = ormsgpack.packb({'text': it['spoken'], 'references': [{'audio': ref, 'text': v['text']}],
                                    'format': 'wav', 'seed': seed + t, 'normalize': False})
            req = urllib.request.Request(URL, data=body, headers={'content-type': 'application/msgpack'})
            a, sr = sf.read(io.BytesIO(urllib.request.urlopen(req, timeout=600).read()))
            if a.ndim > 1:
                a = a.mean(1)
            if sr != SR:
                a = resample_poly(a, SR, sr)
            idx = np.where(np.abs(a) > 0.01)[0]
            if len(idx):
                a = a[max(0, idx[0] - int(0.08 * SR)): idx[-1] + int(0.08 * SR)]
            sf.write(wav, a, SR)
            loudnorm_mp3(wav, encoded)
            heard = mlx_whisper.transcribe(str(encoded), path_or_hf_repo=WHISPER, language='ko')['text'].strip()
            ok = same(heard, it['text'])
            print(it['id'], t, 'OK' if ok else 'DIFF', heard, flush=True)
            if ok:
                break
        gen_s = time.time() - t0
        out = ROOT / it['file']
        out.parent.mkdir(parents=True, exist_ok=True)
        dur = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                             '-of', 'csv=p=0', str(encoded)]).decode())
        rec = {**it, 'duration': round(dur, 2), 'bytes': encoded.stat().st_size, 'verified': ok,
               'heard': heard, 'verification_model': WHISPER}
        encoded.replace(out)
        merge_audio_json(by_path[kind], rec)
        log.append({'id': it['id'], 'voice': it['voice'], 'kind': kind, 'seconds': round(gen_s, 1),
                    'tries': t + 1, 'bytes': rec['bytes'], 'duration': rec['duration'], 'verified': ok, 'heard': heard})
        with log_path.open('a', encoding='utf-8') as f:
            f.write(json.dumps(log[-1], ensure_ascii=False) + '\n')
    bad = [r['id'] for r in log if not r['verified']]
    print(f'完成 {len(log)} 筆；Whisper 沒對上 {len(bad)} 筆：{bad}')
    if bad:
        raise SystemExit(1)


def loudnorm_mp3(wav, out):
    """兩段式 loudnorm 統一到 -16 LUFS（短音檔單段不準），輸出 mono mp3。"""
    f = f'loudnorm=I={LUFS}:TP=-1.5:LRA=11'
    p = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', str(wav), '-af', f + ':print_format=json', '-f', 'null', '-'],
                       capture_output=True, text=True, check=True)
    m = json.loads(re.findall(r'\{[^{}]*\}', p.stderr)[-1])
    af = (f'{f}:measured_I={m["input_i"]}:measured_TP={m["input_tp"]}:measured_LRA={m["input_lra"]}'
          f':measured_thresh={m["input_thresh"]}:offset={m["target_offset"]}:linear=true')
    subprocess.run(['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', '-i', str(wav), '-af', af, '-ac', '1',
                    '-ar', '24000', '-c:a', 'libmp3lame', '-b:a', '64k', str(out)], check=True)


# ---- 試聽頁 ----

def page(content, lang, lesson):
    lp, wp = audio_json_paths(lang, lesson)
    planned_sents, planned_words = plan(content, lang, lesson)
    names = {'sora': '韓素拉', 'ijwin': '陳怡君', 'yuki': '佐藤由紀', 'narrator': '旁白'}

    def current(planned, path):
        saved = load_items(path)
        rows = []
        for item in planned:
            if status(item, saved) not in ('ok', 'Whisper 未通過'):
                raise SystemExit(f'試聽頁缺少目前版本音檔：{item["id"]} {item["voice"]}')
            rows.append(saved[item_key(item)])
        return rows

    sents = current(planned_sents, lp)
    lesson_words = current(planned_words, wp)

    def row(i, label):
        note = '' if i.get('verified') is True else (' 人工驗收通過' if manually_accepted(i) else ' ⚠未通過回聽')
        return (f'<li><button data-src="../{html.escape(i["file"], quote=True)}" aria-label="播放 {html.escape(i["text"], quote=True)}">▶</button> <b>{html.escape(label)}</b> '
                f'<span class="t" lang="ko">{html.escape(i["text"])}</span> <small>{i["duration"]}s'
                f'{note}</small></li>')
    s_rows = ''.join(row(i, names.get(i.get('role', i['voice']), i['voice'])) for i in sents)
    w_rows = ''.join(row(i, i['id'].split(':')[1]) for i in sorted(lesson_words, key=lambda x: x['id']))
    doc = f'''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{lesson} 試聽</title><style>body{{font:18px/1.6 sans-serif;margin:12px;max-width:640px}}li{{list-style:none;margin:8px 0;border-bottom:1px solid #eee}}
button{{font-size:22px;width:52px;height:44px}}.t{{font-size:20px}}small{{color:#666}}ul{{padding:0}}</style>
<h2>{lesson} 句子（{len(sents)}）</h2><ul>{s_rows}</ul><h2>單字（{len(lesson_words)}）</h2><ul>{w_rows}</ul>
<p id="feedback" role="status"></p><script>
const feedback=document.getElementById('feedback');
let a;document.querySelectorAll('button').forEach(b=>b.onclick=()=>{{
  if(a)a.pause();const clip=new Audio(b.dataset.src);a=clip;
  feedback.textContent='';clip.play().catch(()=>{{if(a===clip)feedback.textContent='音檔無法播放，請再試一次。'}});
}});
</script></html>'''
    out = ROOT / 'listen' / f'{lesson}.html'
    out.parent.mkdir(exist_ok=True)
    out.write_text(doc)
    print(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['plan', 'make', 'page'])
    ap.add_argument('lesson')
    ap.add_argument('--lang', default='ko', choices=['ko'])
    ap.add_argument('--content', required=True, help='已核對版本的韓文課程匯出目錄')
    ap.add_argument('--core', type=Path, required=True, help='韓文內容庫該課的 core 目錄')
    ap.add_argument('--voice-dir', default=os.environ.get('VOICE_DIR') or str(ROOT / 'work/voices'))
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--seed', type=int, default=100)
    ap.add_argument('--only', action='append', help='只處理指定的內容編號，可重複使用')
    a = ap.parse_args()
    if not re.fullmatch(r'ko-[a-z][0-9]-l[0-9]{3}', a.lesson):
        ap.error('課程編號須使用 ko-a1-l001 格式')
    check_source(a.content, a.lesson, a.core)
    if a.cmd == 'plan':
        report(a.content, a.lang, a.lesson)
    elif a.cmd == 'make':
        work = ROOT / '.tmp-work'
        work.mkdir(exist_ok=True)
        with (work / 'make.lock').open('a') as lock, tempfile.TemporaryDirectory(dir=work) as tmp:
            fcntl.flock(lock, fcntl.LOCK_EX)
            make(a.content, a.lang, a.lesson, a.voice_dir, Path(tmp), a.limit, a.seed, a.only)
    else:
        page(a.content, a.lang, a.lesson)


if __name__ == '__main__':
    main()
