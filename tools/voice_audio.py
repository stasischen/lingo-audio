"""全語音：產生計畫、檢查缺漏／過期、（Mac 經 18080 轉到 ASUS 的 Drama 3）產生音檔、做試聽頁。

  plan  <課>   列出這課該有的音檔（句子＋單字），查撞號、缺檔、過期；不產生任何東西
  make  <課>   只做缺的／過期的；已有且和清單一樣的不重做（第二次執行什麼都不做）
  page  <課>   產生 listen/<課>.html（相對路徑，部署在 Pages 後手機可開）
  命名規則與設計見 docs/NAMING_AND_DESIGN.md

用法：python3 tools/voice_audio.py plan ko-a1-l001 --content <lingo-web-lite 的 public/content/ko>
make 要用 voice-stack 的 python（有 mlx_whisper、ormsgpack、soundfile、scipy），且 drama3-up 已開：
  HF_HOME=~/Dev/ops/voice-stack/models ~/Dev/ops/voice-stack/.venv/bin/python tools/voice_audio.py make ko-a1-l001 --content …
"""
import argparse, hashlib, html, io, json, os, re, subprocess, sys, time, unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
URL = 'http://127.0.0.1:18080/v1/tts'
WHISPER = 'mlx-community/whisper-large-v3-turbo'
TRIES = 6
SR = 24000
LUFS = -16.0
BASE_URL = 'https://stasischen.github.io/lingo-audio/'
SYL = re.compile(r'[가-힣]')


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
    return f'{lang}/word/{pos}-{code(atom_id, text, voice, 10)}.mp3'


def is_word(atom_id, text):
    """詞綴、單獨字母語尾（沒有完整韓文音節）不做單字音檔。"""
    pos = atom_id.split(':')[1]
    return pos != 'affix' and not atom_id.split(':', 2)[2].startswith('-') and bool(SYL.search(text))


def load_lesson(content, lesson):
    return json.loads((Path(content) / 'lessons' / f'{lesson}.json').read_text())


def plan(content, lang, lesson):
    """回傳 (句子項目, 單字項目)。每項：id、text、voice、file、role(句子才有)。"""
    d = load_lesson(content, lesson)
    speaker = {}
    for b in d['blocks']:
        if b.get('block_type') == 'turn':
            speaker.setdefault(b['sentence_id'], b['speaker'])
    sents = []
    for sid, s in d['sentences'].items():
        voice = speaker.get(sid, 'narrator')
        t = s['surface']
        sents.append({'id': sid, 'text': t, 'voice': voice, 'role': speaker.get(sid) or '旁白',
                      'file': sentence_file(lang, lesson, sid, t, voice)})
    dic = {e['atomId']: e for e in json.loads((Path(content) / 'dictionary.json').read_text())['entries']}
    words = {}
    for s in d['sentences'].values():
        for a in s['atoms']:
            for part in a['id'].split('+'):
                text = dic[part]['lemma'] if part in dic else part.split(':', 2)[2]
                if is_word(part, text) and part not in words:
                    words[part] = {'id': part, 'text': text, 'voice': 'narrator',
                                   'file': word_file(lang, part, text, 'narrator')}
    return sents, sorted(words.values(), key=lambda w: w['id'])


def check_collisions(items):
    seen = {}
    for it in items:
        if it['file'] in seen and seen[it['file']] != (it['id'], it['text'], it['voice']):
            raise SystemExit(f'撞號：{it["file"]} 同時是 {seen[it["file"]]} 和 {it["id"]}')
        seen[it['file']] = (it['id'], it['text'], it['voice'])
    return len(seen)


def audio_json_paths(lang, lesson):
    return ROOT / lang / 'lesson' / lesson / 'audio.json', ROOT / lang / 'word' / 'audio.json'


def load_items(path):
    return {i['id']: i for i in json.loads(path.read_text())['items']} if path.exists() else {}


def status(item, old):
    """ok｜缺音檔｜過期（字、聲音或檔名變了）。"""
    o = old.get(item['id'])
    if o is None or not (ROOT / item['file']).exists():
        return '缺音檔'
    if o['text'] != item['text'] or o['voice'] != item['voice'] or o['file'] != item['file']:
        return '過期'
    return 'ok'


def report(content, lang, lesson):
    sents, words = plan(content, lang, lesson)
    n = check_collisions(sents + words)
    lp, wp = audio_json_paths(lang, lesson)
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


def merge_audio_json(path, new_items, old_files_to_drop=()):
    cur = load_items(path)
    for it in new_items:
        old = cur.get(it['id'])
        if old and old['file'] != it['file']:
            old_files_to_drop = list(old_files_to_drop) + [old['file']]   # 重錄後刪舊檔
        cur[it['id']] = it
    for f in set(old_files_to_drop):
        if not any(i['file'] == f for i in cur.values()) and (ROOT / f).exists():
            (ROOT / f).unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {'schema': 1, 'model': json.loads((ROOT / 'voices.json').read_text())['model'],
           'items': sorted(cur.values(), key=lambda i: i['id'])}
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n')


# ---- 產生（只在 Mac＋ASUS 做）----

def make(content, lang, lesson, voice_dir, limit=0):
    import numpy as np, soundfile as sf, mlx_whisper, ormsgpack, urllib.request
    from scipy.signal import resample_poly
    from kotext import same
    sents, words, todo = report(content, lang, lesson)
    vc = json.loads((ROOT / 'voices.json').read_text())['voices']
    if limit:
        todo = todo[:limit]
    by_path = {'句子': audio_json_paths(lang, lesson)[0], '單字': audio_json_paths(lang, lesson)[1]}
    done = {'句子': [], '單字': []}
    log = []
    tmp = ROOT / '.tmp-work'
    tmp.mkdir(exist_ok=True)
    wav = tmp / 'x.wav'
    for kind, it, st in todo:
        v = vc[it['voice']]
        ref = (Path(voice_dir) / v['ref']).read_bytes()
        t0 = time.time()
        ok, heard = False, ''
        for t in range(TRIES):
            body = ormsgpack.packb({'text': it['text'], 'references': [{'audio': ref, 'text': v['text']}],
                                    'format': 'wav', 'seed': 100 + t, 'normalize': False})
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
            heard = mlx_whisper.transcribe(str(wav), path_or_hf_repo=WHISPER, language='ko')['text'].strip()
            ok = same(heard, it['text'])
            print(it['id'], t, 'OK' if ok else 'DIFF', heard, flush=True)
            if ok:
                break
        gen_s = time.time() - t0
        out = ROOT / it['file']
        out.parent.mkdir(parents=True, exist_ok=True)
        loudnorm_mp3(wav, out)
        dur = float(subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                             '-of', 'csv=p=0', str(out)]).decode())
        rec = {'id': it['id'], 'text': it['text'], 'file': it['file'], 'voice': it['voice'],
               'duration': round(dur, 2), 'bytes': out.stat().st_size, 'verified': ok}
        if not ok:
            rec['heard'] = heard
        done[kind].append(rec)
        log.append({'id': it['id'], 'kind': kind, 'seconds': round(gen_s, 1), 'tries': t + 1, 'bytes': rec['bytes'],
                    'duration': rec['duration'], 'verified': ok})
        merge_audio_json(by_path[kind], [rec])   # 每做一個就寫，中斷不會丟進度
    wav.unlink(missing_ok=True)
    if log:
        lf = ROOT / 'logs' / f'{lesson}-{int(time.time())}.json'
        lf.parent.mkdir(exist_ok=True)
        lf.write_text(json.dumps(log, ensure_ascii=False, indent=1) + '\n')
    bad = [r['id'] for k in done for r in done[k] if not r['verified']]
    print(f'完成 {len(log)} 筆；Whisper 沒對上 {len(bad)} 筆：{bad}')


def loudnorm_mp3(wav, out):
    """兩段式 loudnorm 統一到 -16 LUFS（短音檔單段不準），輸出 mono mp3。"""
    f = f'loudnorm=I={LUFS}:TP=-1.5:LRA=11'
    p = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', str(wav), '-af', f + ':print_format=json', '-f', 'null', '-'],
                       capture_output=True, text=True)
    m = json.loads(re.findall(r'\{[^{}]*\}', p.stderr)[-1])
    af = (f'{f}:measured_I={m["input_i"]}:measured_TP={m["input_tp"]}:measured_LRA={m["input_lra"]}'
          f':measured_thresh={m["input_thresh"]}:offset={m["target_offset"]}:linear=true')
    subprocess.run(['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error', '-i', str(wav), '-af', af, '-ac', '1',
                    '-ar', '24000', '-c:a', 'libmp3lame', '-b:a', '64k', str(out)], check=True)


# ---- 試聽頁 ----

def page(lang, lesson):
    lp, wp = audio_json_paths(lang, lesson)
    sents = json.loads(lp.read_text())['items']
    words = {i['id']: i for i in json.loads(wp.read_text())['items']} if wp.exists() else {}
    want_words = {i['id'] for i in json.loads(wp.read_text())['items']}
    # 單字只列這課用到的（word/audio.json 是全課共用）
    lesson_words = [w for w in words.values() if w['id'] in LESSON_WORDS.get(lesson, want_words)]
    names = {'yuna': '유나（Yuna）', 'minsu': '민수（Minsu）', 'narrator': '旁白'}

    def row(i, label):
        return (f'<li><button onclick="p(this,\'/{i["file"]}\')">▶</button> <b>{html.escape(label)}</b> '
                f'<span class=t>{html.escape(i["text"])}</span> <small>{i["duration"]}s'
                f'{"" if i.get("verified", True) else " ⚠未通過回聽"}</small></li>')
    s_rows = ''.join(row(i, names.get(i['voice'], i['voice'])) for i in sents)
    w_rows = ''.join(row(i, i['id'].split(':')[1]) for i in sorted(lesson_words, key=lambda x: x['id']))
    doc = f'''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{lesson} 試聽</title><style>body{{font:18px/1.6 sans-serif;margin:12px;max-width:640px}}li{{list-style:none;margin:8px 0;border-bottom:1px solid #eee}}
button{{font-size:22px;width:52px;height:44px}}.t{{font-size:20px}}small{{color:#888}}ul{{padding:0}}</style>
<h2>{lesson} 句子（{len(sents)}）</h2><ul>{s_rows}</ul><h2>單字（{len(lesson_words)}）</h2><ul>{w_rows}</ul>
<script>let a;function p(b,u){{if(a)a.pause();a=new Audio(location.pathname.replace(/listen\\/[^/]*$/,'')+u.slice(1));a.play()}}</script></html>'''
    out = ROOT / 'listen' / f'{lesson}.html'
    out.parent.mkdir(exist_ok=True)
    out.write_text(doc)
    print(out)


LESSON_WORDS = {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['plan', 'make', 'page'])
    ap.add_argument('lesson')
    ap.add_argument('--lang', default='ko')
    ap.add_argument('--content', default=str(Path.home() / 'Dev/lingo/lingo-web-lite/public/content/ko'))
    ap.add_argument('--voice-dir', default=str(Path.home() / 'Dev/ops/video-input/lingourmet-v2/voices'))
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    if a.cmd == 'plan':
        report(a.content, a.lang, a.lesson)
    elif a.cmd == 'make':
        make(a.content, a.lang, a.lesson, a.voice_dir, a.limit)
    else:
        _, words = plan(a.content, a.lang, a.lesson)
        LESSON_WORDS[a.lesson] = {w['id'] for w in words}
        page(a.lang, a.lesson)


if __name__ == '__main__':
    main()
