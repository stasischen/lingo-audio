import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import voice_catalog as vc
from kotext import sounds_same

CLI = [sys.executable, str(ROOT / 'tools' / 'voice_catalog.py')]
ROWS = [
    {'kind': 'word', 'source_ns': 'dictionary', 'source_id': 'ko:n:가방', 'role': 'buddy', 'text': '가방', 'spoken': '가방', 'file': 'ko/word/n-1111111111.mp3'},
    {'kind': 'word', 'source_ns': 'dictionary', 'source_id': 'ko:n:책', 'role': 'buddy', 'text': '책', 'spoken': '책', 'file': 'ko/word/n-2222222222.mp3'},
    {'kind': 'sentence', 'source_ns': 'lesson:x', 'source_id': 'ex.ko.s.1', 'role': 'buddy', 'text': '학교에 가요.', 'spoken': '학교에 가요.', 'file': 'ko/lesson/x/s000001-333333.mp3'},
    {'kind': 'word', 'source_ns': 'dictionary', 'source_id': 'ko:affix:-님', 'role': 'buddy', 'text': '-님', 'spoken': '', 'exception': '詞綴，配完整活用例'},
]


def cli(work, *args, ok=True):
    p = subprocess.run(CLI + list(args) + ['--work', str(work)], capture_output=True, text=True)
    assert (p.returncode == 0) == ok, p.stdout + p.stderr
    return p.stdout


def manifest(tmp_path, rows=ROWS):
    f = tmp_path / 'm.jsonl'
    f.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows))
    return f


def make_work(tmp_path, accept=True):
    """加入需求、用假合成器錄完；測試用 worker 名稱不是 fake，才能核准。"""
    work = tmp_path / 'work'
    db = vc.connect(work)
    with db:
        db.execute('begin')
        for r in ROWS:
            vc.ensure_demand(db, 's1', r)
    n, bad = vc.run(db, work, 'test', 0, vc.synth_fake)
    assert (n, bad) == (3, 0)
    if accept:
        for r in db.execute('select render_key from job').fetchall():
            vc.mark(db, r[0], 1, True, 'tester', '聽過', False)
    return work, db


def test_second_add_and_run_do_nothing(tmp_path):
    work, db = make_work(tmp_path)
    with db:
        db.execute('begin')
        results = [vc.ensure_demand(db, 's1', r)[1] for r in ROWS]
    assert results == ['重用', '重用', '重用', '例外']
    assert vc.run(db, work, 'test', 0, vc.synth_fake) == (0, 0)
    # 換快照、改翻譯等不影響朗讀的變動：重用，不新增錄音
    with db:
        db.execute('begin')
        assert [vc.ensure_demand(db, 's2', r)[1] for r in ROWS[:3]] == ['重用'] * 3
    assert db.execute('select count(*) from take').fetchone()[0] == 3


def test_same_text_other_voice_or_reading_is_new_render(tmp_path):
    work, db = make_work(tmp_path)
    with db:
        db.execute('begin')
        assert vc.ensure_demand(db, 's1', {**ROWS[0], 'role': 'sora', 'source_id': 'ko:n:가방2'})[1] == '新增'
        assert vc.ensure_demand(db, 's1', {**ROWS[0], 'reading': '가방-b', 'source_id': 'ko:n:가방3'})[1] == '新增'


def test_same_key_different_text_is_refused(tmp_path):
    work, db = make_work(tmp_path)
    with pytest.raises(SystemExit, match='內容不同'):
        with db:
            db.execute('begin')
            vc.ensure_demand(db, 's1', {**ROWS[0], 'text': '가방 (다른 원문)'})


def test_kill_midway_then_resume(tmp_path):
    work = tmp_path / 'work'
    cli(work, 'add', str(manifest(tmp_path)), '--snapshot', 's1')
    p = subprocess.run(CLI + ['run', '--work', str(work), '--synth', 'fake', '--die-after', '1'], capture_output=True, text=True)
    assert p.returncode == 9
    db = vc.connect(work)
    assert db.execute("select count(*) from job where state='running'").fetchone()[0] == 1
    out = cli(work, 'run', '--synth', 'fake')
    assert '退回待錄' in out
    assert {r[0] for r in db.execute('select state from job')} == {'review'}
    assert db.execute('select count(*) from take').fetchone()[0] == 3     # 沒有重複錄
    assert cli(work, 'run', '--synth', 'fake').count('OK') == 0


def test_fake_takes_cannot_be_accepted_or_released(tmp_path):
    work = tmp_path / 'work'
    cli(work, 'add', str(manifest(tmp_path)), '--snapshot', 's1')
    cli(work, 'run', '--synth', 'fake')
    rk = vc.connect(work).execute('select render_key from job limit 1').fetchone()[0]
    cli(work, 'mark', rk[:10], '--take', '1', '--accept', '--by', 'x', '--reason', 'y', ok=False)
    cli(work, 'release', 'r1', '--snapshot', 's1', ok=False)


def test_rerecord_keeps_old_files_and_other_items(tmp_path):
    work, db = make_work(tmp_path)
    out = work / 'releases'
    vc.release(db, work, out, 'r1', 's1', False, True)
    before = {p.relative_to(out / 'r1'): hashlib.sha256(p.read_bytes()).hexdigest() for p in (out / 'r1').rglob('*') if p.is_file()}
    takes = {r['render_key']: (r['path'], r['file_sha']) for r in db.execute('select * from take')}
    target = db.execute("select render_key from rendering where spoken='책'").fetchone()[0]
    cli(work, 'rerecord', target[:12], '--reason', '語氣不對')
    vc.run(db, work, 'test', 0, vc.synth_fake)
    assert [r[0] for r in db.execute('select take_no from take where render_key=? order by 1', (target,))] == [1, 2]
    assert db.execute('select count(*) from take').fetchone()[0] == 4          # 只多一筆
    for rk, (path, sha) in takes.items():                                        # 舊檔原封不動
        assert hashlib.sha256((work / path).read_bytes()).hexdigest() == sha
    # 新錄音沒核准前，新版本仍用舊的已核准檔
    vc.release(db, work, out, 'r2', 's1', False, False)
    old = {i['id']: i['sha256'] for i in json.loads((out / 'r1/index.json').read_text())['items']}
    assert {i['id']: i['sha256'] for i in json.loads((out / 'r2/index.json').read_text())['items']} == old
    vc.mark(db, target, 2, True, 'tester', '新版較好', False)
    vc.release(db, work, out, 'r3', 's1', False, False)
    new = {i['id']: i['sha256'] for i in json.loads((out / 'r3/index.json').read_text())['items']}
    assert [k for k in old if old[k] != new[k]] == ['ko:n:책']
    assert before == {p.relative_to(out / 'r1'): hashlib.sha256(p.read_bytes()).hexdigest() for p in (out / 'r1').rglob('*') if p.is_file()}
    vc.activate_release(out, 'r3')
    vc.activate_release(out, 'r1')      # 回退
    assert json.loads((out / 'current.json').read_text())['release'] == 'r1'
    with pytest.raises(SystemExit, match='已存在'):
        vc.release(db, work, out, 'r1', 's1', False, False)


def test_release_only_approved_audio_and_index(tmp_path):
    work, db = make_work(tmp_path, accept=False)
    with pytest.raises(SystemExit, match='沒有核准錄音'):
        vc.release(db, work, work / 'releases', 'r1', 's1', False, False)
    vc.release(db, work, work / 'releases', 'r1', 's1', True, False)
    idx = json.loads((work / 'releases/r1/index.json').read_text())
    assert idx['items'] == [] and idx['complete'] is False and len(idx['missing']) == 3 and len(idx['exceptions']) == 1
    files = {p.name for p in (work / 'releases/r1').rglob('*') if p.is_file()}
    assert files == {'index.json', 'listen.html'}          # 沒有 sqlite、參考錄音、待聽錄音


def test_release_tamper_detected(tmp_path):
    work, db = make_work(tmp_path)
    vc.release(db, work, work / 'releases', 'r1', 's1', False, False)
    f = next((work / 'releases/r1/ko').rglob('*.mp3'))
    f.write_bytes(b'broken')
    with pytest.raises(SystemExit, match='摘要不符'):
        vc.verify(work / 'releases/r1')
    (work / 'releases/r1/extra.sqlite').write_bytes(b'x')


def test_auto_check_catches_bad_audio(tmp_path):
    work, db = make_work(tmp_path)
    good = work / db.execute('select path from take limit 1').fetchone()[0]
    spoken = db.execute('select spoken from rendering r join take t using(render_key) limit 1').fetchone()[0]
    ok, info = vc.auto_check(good, spoken, spoken)
    assert ok, info
    assert not vc.auto_check(good, spoken, '다른 말')[0]                                 # 轉錄不符
    bad = tmp_path / 'bad.mp3'
    bad.write_bytes(b'not audio')
    assert vc.auto_check(bad, spoken, spoken)[1]['problems'] == ['解碼失敗']
    silent = tmp_path / 'silent.mp3'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=24000:cl=mono', '-t', '1', str(silent)], check=True)
    assert '幾乎靜音' in vc.auto_check(silent, spoken, spoken)[1]['problems']
    loud = tmp_path / 'loud.mp3'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=300:d=1:r=24000', '-af', 'volume=0.9', str(loud)], check=True)
    problems = ' '.join(vc.auto_check(loud, spoken, spoken)[1]['problems'])
    assert '截尾' in problems and '音量異常' in problems                                   # 一路響到結尾、音量不對


def test_stops_after_same_failure_three_times(tmp_path):
    work = tmp_path / 'work'
    db = vc.connect(work)
    with db:
        db.execute('begin')
        for r in [{**ROWS[0], 'source_id': f'ko:n:{i}', 'text': f'가방{i}', 'spoken': f'가방{i}', 'file': f'ko/word/n-{i}.mp3'} for i in range(5)]:
            vc.ensure_demand(db, 's1', r)
    n, bad = vc.run(db, work, 'test', 0, lambda s, v, seed, out, tmp: (vc.synth_fake(s, v, seed, out, tmp), '完全不同')[1])
    assert (n, bad) == (3, 1)
    assert db.execute("select count(*) from job where state='failed'").fetchone()[0] == 3
    assert db.execute("select count(*) from job where state='pending'").fetchone()[0] == 2


def test_import_repo_lesson_is_idempotent_and_reuses_accepted(tmp_path):
    work = tmp_path / 'work'
    for audio in ('ko/lesson/ko-a1-l001/audio.json', 'ko/word/audio.json'):
        cli(work, 'import-audio', str(ROOT / audio), '--snapshot', 'l1')
    before = cli(work, 'status')
    for audio in ('ko/lesson/ko-a1-l001/audio.json', 'ko/word/audio.json'):
        assert '新增 0' in cli(work, 'import-audio', str(ROOT / audio), '--snapshot', 'l1')
    assert cli(work, 'status') == before
    assert cli(work, 'run', '--synth', 'fake').count('OK') == 0       # 已驗收的不重錄


def test_reimport_different_audio_keeps_approved_file_and_record(tmp_path):
    work, db = make_work(tmp_path)
    t = db.execute("select * from take where verdict='accepted' limit 1").fetchone()
    other = db.execute('select path from take where render_key<>? limit 1', (t['render_key'],)).fetchone()['path']
    with pytest.raises(SystemExit, match='內容不同'):
        with db:
            db.execute('begin')
            vc.add_take(db, work, t['render_key'], 1, work / other, seed=0, worker='legacy', heard=None, match=None)
    assert hashlib.sha256((work / t['path']).read_bytes()).hexdigest() == t['file_sha']
    after = db.execute('select * from take where render_key=? and take_no=1', (t['render_key'],)).fetchone()
    assert dict(after) == dict(t)
    # 同檔重匯入：不碰檔、不新增
    with db:
        db.execute('begin')
        assert vc.add_take(db, work, t['render_key'], 1, work / t['path'], seed=0, worker='legacy', heard=None, match=None) is False


def test_release_rename_failure_can_retry_same_version(tmp_path, monkeypatch):
    work, db = make_work(tmp_path)
    out = work / 'releases'
    real = vc.os.replace
    def boom(a, b):
        if Path(b) == out / 'r1':
            raise OSError('模擬更名失敗')
        return real(a, b)
    monkeypatch.setattr(vc.os, 'replace', boom)
    with pytest.raises(OSError):
        vc.release(db, work, out, 'r1', 's1', False, False)
    monkeypatch.setattr(vc.os, 'replace', real)
    assert not (out / 'r1').exists()
    assert db.execute('select count(*) from release').fetchone()[0] == 0
    vc.release(db, work, out, 'r1', 's1', False, True)        # 同版重試成功
    assert not list(out.glob('.build-*'))
    vc.verify(out / 'r1')


def test_shared_out_other_work_build_dir_is_untouched(tmp_path):
    """共用 --out、不同 --work：A 發布（成功或失敗）都不能刪 B 正在建的暫存。"""
    (tmp_path / 'a').mkdir()
    (tmp_path / 'b').mkdir()
    work_a, db_a = make_work(tmp_path / 'a')
    work_b, db_b = make_work(tmp_path / 'b')
    lock_a, lock_b = vc.Writer(work_a), vc.Writer(work_b)        # 兩個工作目錄各自持鎖，可同時進行
    out = tmp_path / 'shared-out'
    out.mkdir()
    other = out / '.build-other-work'                        # 模擬 B 建到一半的暫存
    (other / 'ko').mkdir(parents=True)
    (other / 'ko/half.mp3').write_bytes(b'b-in-progress')
    stale = out / '.build-unknown'                           # 來源不明的舊暫存，也留著
    stale.mkdir()
    vc.release(db_a, work_a, out, 'ra', 's1', False, True)
    assert (other / 'ko/half.mp3').read_bytes() == b'b-in-progress' and stale.is_dir()
    real = vc.os.replace
    def boom(a, b):
        if Path(b) == out / 'rb':
            raise OSError('模擬更名失敗')
        return real(a, b)
    vc.os.replace = boom
    try:
        with pytest.raises(OSError):
            vc.release(db_b, work_b, out, 'rb', 's1', False, False)
    finally:
        vc.os.replace = real
    assert sorted(p.name for p in out.glob('.build-*')) == ['.build-other-work', '.build-unknown']   # 只清掉自己失敗的那份
    assert (other / 'ko/half.mp3').read_bytes() == b'b-in-progress'
    assert not list(out.glob('.current-*'))
    del lock_a, lock_b


def test_release_interrupted_after_rename_is_completed(tmp_path):
    work, db = make_work(tmp_path)
    out = work / 'releases'
    vc.release(db, work, out, 'r1', 's1', False, False)
    with db:                                                  # 模擬：目錄已更名、資料庫沒記錄
        db.execute('begin')
        db.execute("delete from selection where release_id='r1'")
        db.execute("delete from release where release_id='r1'")
    vc.release(db, work, out, 'r1', 's1', False, False)
    assert db.execute("select count(*) from selection where release_id='r1'").fetchone()[0] == 3
    # 內容不符的同名目錄：不覆寫、不記錄
    (out / 'r2').mkdir()
    (out / 'r2/index.json').write_text('{}')
    with pytest.raises(SystemExit, match='人工判定'):
        vc.release(db, work, out, 'r2', 's1', False, False)
    assert db.execute("select count(*) from release where release_id='r2'").fetchone()[0] == 0


def test_resume_after_take_committed_before_job_update_does_not_rerecord(tmp_path):
    work, db = make_work(tmp_path, accept=False)
    rk = db.execute('select render_key from job order by render_key limit 1').fetchone()[0]
    with db:                                                  # 模擬舊情境：待審錄音已入庫，工作還停在 running
        db.execute('begin')
        db.execute("update job set state='running',lease_token='x',lease_until=1 where render_key=?", (rk,))
    assert vc.run(db, work, 'test', 0, vc.synth_fake) == (0, 0)
    assert db.execute('select state from job where render_key=?', (rk,)).fetchone()[0] == 'review'
    assert [r[0] for r in db.execute('select take_no from take where render_key=?', (rk,))] == [1]


def test_pending_take_and_job_state_commit_together(tmp_path):
    work, db = make_work(tmp_path, accept=False)
    # 每筆待審錄音都已對應 review 狀態，不會有「錄音入庫但工作仍 running」
    assert {r[0] for r in db.execute('select state from job')} == {'review'}
    assert db.execute("select count(*) from job where state='running'").fetchone()[0] == 0


def test_two_workers_share_queue(tmp_path):
    """兩台同時 run（各自的程序與鎖）：每筆只錄一次、全部做完；一台開跑不會把另一台手上的工作退回待錄。"""
    work = tmp_path / 'work'
    db = vc.connect(work)
    rows = [{'kind': 'word', 'source_ns': 'dictionary', 'source_id': f'ko:n:w{i}', 'role': 'buddy', 'text': w, 'spoken': w,
             'file': f'ko/word/n-{i:010d}.mp3'} for i, w in enumerate('가나다라마바사아자차카타파하거너더러머버')]
    with db:
        db.execute('begin')
        for r in rows:
            vc.ensure_demand(db, 's1', r)
    # 另一台手上正在做的一筆：開跑時不能被收走
    other = db.execute('select render_key from job order by render_key limit 1').fetchone()[0]
    db.execute("update job set state='running',worker='w2',tries=1,lease_token='x',lease_until=1 where render_key=?", (other,))
    procs = [subprocess.Popen(CLI + ['run', '--work', str(work), '--synth', 'fake', '--worker', w] + (['--desc'] if w == 'b' else []),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for w in ('a', 'b')]
    outs = [p.communicate(timeout=300)[0] for p in procs]
    assert all(p.returncode == 0 for p in procs), outs
    assert db.execute("select state from job where render_key=?", (other,)).fetchone()[0] == 'running'
    assert db.execute("select count(*) from job where state='review'").fetchone()[0] == len(rows) - 1
    dup = db.execute('select render_key from take group by render_key having count(*)>1').fetchall()
    assert not dup
    done = [sum(1 for l in o.splitlines() if l.endswith(' OK')) for o in outs]
    assert sum(done) == len(rows) - 1


def test_same_worker_cannot_run_twice(tmp_path):
    work = tmp_path / 'work'
    vc.connect(work)
    lock = vc.Writer(work, 'run-fake')
    cli(work, 'run', '--synth', 'fake', ok=False)
    del lock


def test_worker_scratch_cleanup_does_not_touch_similar_names(tmp_path):
    """w1-night 持有自己的鎖與暫存檔時開 w1：w1 只清 tmp-run/w1，不碰 w1-night 的。"""
    work = tmp_path / 'work'
    cli(work, 'add', str(manifest(tmp_path)), '--snapshot', 's1')
    lock = vc.Writer(work, 'run-w1-night')
    theirs = work / 'tmp-run' / 'w1-night' / 'tmpx' / 'clip.mp3'
    theirs.parent.mkdir(parents=True)
    theirs.write_bytes(b'in use')
    db = vc.connect(work)
    assert vc.run(db, work, 'w1', 0, vc.synth_fake) == (3, 0)
    assert theirs.read_bytes() == b'in use'
    del lock


def test_running_job_cannot_be_requeued_or_marked(tmp_path):
    work, db = make_work(tmp_path, accept=False)
    rk = db.execute('select render_key from job order by render_key limit 1').fetchone()[0]
    db.execute("update job set state='running',worker='w1',lease_token='x',lease_until=1 where render_key=?", (rk,))
    cli(work, 'rerecord', rk[:12], '--reason', '語氣', ok=False)
    for args in (['--reject', '--redo'], ['--reject'], ['--accept']):
        cli(work, 'mark', rk[:12], '--take', '1', *args, '--by', 'x', '--reason', 'y', ok=False)
    row = db.execute('select state,lease_token from job where render_key=?', (rk,)).fetchone()
    assert tuple(row) == ('running', 'x')
    assert db.execute('select verdict from take where render_key=?', (rk,)).fetchone()[0] == 'pending'


def test_old_worker_without_lease_cannot_write(tmp_path):
    """合成途中這筆被別台接手（lease 換人）：舊程序不寫錄音、不改工作狀態。"""
    work = tmp_path / 'work'
    db = vc.connect(work)
    with db:
        db.execute('begin')
        vc.ensure_demand(db, 's1', ROWS[0])
    rk = db.execute('select render_key from job').fetchone()[0]
    other = vc.connect(work)

    def synth(spoken, voice, seed, out, tmp):
        other.execute("update job set lease_token='new',worker='w2' where render_key=?", (rk,))
        return vc.synth_fake(spoken, voice, seed, out, tmp)

    assert vc.run(db, work, 'w1', 0, synth) == (0, 0)
    assert tuple(db.execute('select state,lease_token,worker from job').fetchone()) == ('running', 'new', 'w2')
    assert db.execute('select count(*) from take').fetchone()[0] == 0

    def boom(*a):
        other.execute("update job set lease_token='newer' where render_key=?", (rk,))
        raise SystemExit('合成引擎連不上')

    other.execute("update job set state='pending',lease_token=null,lease_until=null where render_key=?", (rk,))
    with pytest.raises(SystemExit):
        vc.run(db, work, 'w1', 0, boom)
    assert tuple(db.execute('select state,lease_token from job').fetchone()) == ('running', 'newer')


def test_engine_http_error_fails_only_that_item(tmp_path):
    """引擎回 500（模型沒產生聲音）只讓那一句失敗；連不上才整批停。"""
    import http.server, threading
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['content-length'])); self.send_response(500); self.end_headers()
            if self.path == '/v1/tts':   # 真引擎的「沒產生聲音」回覆（乙機實測「탁」）
                self.wfile.write(b'{"statusCode":500,"message":"No audio generated, please check the input text.","error":"Internal Server Error"}')
            else:                        # 其他原因的 500：不能確定是這句的問題
                self.wfile.write(b'{"statusCode":500,"message":"Failed to generate speech"}')
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(vc.EngineReplyError):
            vc.post_engine(f'http://127.0.0.1:{srv.server_port}/v1/tts', b'x')
        with pytest.raises(SystemExit):
            vc.post_engine(f'http://127.0.0.1:{srv.server_port}/other', b'x')
    finally:
        srv.shutdown(); srv.server_close()
    with pytest.raises(SystemExit):
        vc.post_engine(f'http://127.0.0.1:{srv.server_port}/v1/tts', b'x')   # 已關：連不上
    work = tmp_path / 'work'
    db = vc.connect(work)
    with db:
        db.execute('begin')
        for w in ['가다', '나다', '다다']:
            vc.ensure_demand(db, 's1', {**ROWS[0], 'source_id': f'ko:v:{w}', 'text': w, 'spoken': w, 'file': f'ko/word/v-{w}.mp3'})
    def synth(s, v, seed, out, tmp):
        if s == '나다':
            raise vc.EngineReplyError('引擎回 HTTP 500，這句沒合成出聲音')
        return vc.synth_fake(s, v, seed, out, tmp)
    n, bad = vc.run(db, work, 'test', 0, synth)
    states = dict(db.execute('select r.spoken, j.state from job j join rendering r using(render_key)').fetchall())
    assert bad == 0 and n == 3 and states['나다'] == 'failed'
    assert db.execute("select last_error from job j join rendering r using(render_key) where r.spoken='나다'").fetchone()[0].startswith('引擎回 HTTP 500')


def test_engine_503_stops_worker_and_resume_recovers(tmp_path):
    """引擎回 503（服務不可用）：整台停、手上這筆退回待錄、不標失敗；引擎恢復後正常續跑全部完成。"""
    import http.server, threading
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers['content-length'])); self.send_response(503); self.end_headers()
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{srv.server_port}/v1/tts'
    work = tmp_path / 'work'
    db = vc.connect(work)
    with db:
        db.execute('begin')
        for w in ['가다', '나다', '다다', '라다']:
            vc.ensure_demand(db, 's1', {**ROWS[0], 'source_id': f'ko:v:{w}', 'text': w, 'spoken': w, 'file': f'ko/word/v-{w}.mp3'})
    calls = []
    def down(s, v, seed, out, tmp):
        calls.append(s)
        vc.post_engine(url, b'x')
    try:
        with pytest.raises(SystemExit):
            vc.run(db, work, 'test', 0, down)
    finally:
        srv.shutdown(); srv.server_close()
    assert len(calls) == 1   # 第一次 503 就停，不換種子、不碰下一句
    assert {r[0] for r in db.execute('select state from job')} == {'pending'}
    assert db.execute('select count(*) from take').fetchone()[0] == 0
    n, bad = vc.run(db, work, 'test', 0, vc.synth_fake)   # 引擎恢復，正常續跑
    assert n == 4 and bad == 0
    assert {r[0] for r in db.execute('select state from job')} == {'review'}


@pytest.mark.parametrize('code', [503, 500])
def test_engine_error_body_read_timeout_stops_worker(tmp_path, monkeypatch, code):
    """收到 503／500 但錯誤本文讀取逾時：整台停、4 件都退回待錄不標失敗；恢復後全部補完。"""
    import urllib.error, urllib.request
    class SlowBody:
        def read(self, *a): raise TimeoutError('timed out')
        def close(self): pass
    reads = []
    def fake_urlopen(req, timeout=None):
        reads.append(1)
        raise urllib.error.HTTPError(req.full_url, code, 'err', {}, SlowBody())
    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    work = tmp_path / 'work'
    db = vc.connect(work)
    with db:
        db.execute('begin')
        for w in ['가다', '나다', '다다', '라다']:
            vc.ensure_demand(db, 's1', {**ROWS[0], 'source_id': f'ko:v:{w}', 'text': w, 'spoken': w, 'file': f'ko/word/v-{w}.mp3'})
    with pytest.raises(SystemExit):
        vc.run(db, work, 'test', 0, lambda s, v, seed, out, tmp: vc.post_engine('http://engine/v1/tts', b'x'))
    assert len(reads) == 1
    assert {r[0] for r in db.execute('select state from job')} == {'pending'}
    n, bad = vc.run(db, work, 'test', 0, vc.synth_fake)
    assert n == 4 and bad == 0
    assert {r[0] for r in db.execute('select state from job')} == {'review'}


def test_lesson_manifest_single_syllable_period_reaches_engine(tmp_path):
    """一般批次入口：lesson_manifest → 需求 → 錄音工作 → 引擎，單音節字念稿含句號；原文、檔名、句子不變。"""
    from test_voice_audio import single_syllable_lesson
    content = single_syllable_lesson(tmp_path / 'c')
    rows = list(vc.lesson_manifest(content, content, 'ko', 'ko-a1-l001'))
    work = tmp_path / 'work'
    db = vc.connect(work)
    with db:
        db.execute('begin')
        for r in rows:
            vc.ensure_demand(db, 's1', r)
    d = {r['source_id']: r for r in db.execute('select d.source_id,d.text,d.file,r.spoken from demand d join rendering r using(render_key)')}
    word = next(r for r in rows if r['source_id'] == 'ko:n:탁')
    assert (d['ko:n:탁']['text'], d['ko:n:탁']['spoken'], d['ko:n:탁']['file']) == ('탁', '탁.', word['file'])
    assert d['ko:n:가방']['spoken'] == '가방'
    sid = 'ex.ko.s.ko-a1-l001.000001'
    assert d[sid]['text'] == d[sid]['spoken'] == '탁 가방.'
    sent = []

    def synth(spoken, *a):
        sent.append(spoken)
        return vc.synth_fake(spoken, *a)
    vc.run(db, work, 'test', 0, synth)
    assert sorted(sent) == sorted(['탁.', '가방', '탁 가방.'])


def test_existing_plain_word_keeps_its_rendering_under_new_rule(tmp_path):
    """規則上線前已錄（含已核准）的單音節字：新快照沿用原念稿與核准錄音，不重錄、不作廢。"""
    work, db = make_work(tmp_path)                       # ROWS 的 책 以舊念稿「책」錄好並核准
    with db:
        db.execute('begin')
        rk, st = vc.ensure_demand(db, 's2', {**ROWS[1], 'spoken': '책.'})
    assert st == '重用'
    assert db.execute('select spoken from rendering where render_key=?', (rk,)).fetchone()[0] == '책'
    assert vc.run(db, work, 'test', 0, vc.synth_fake) == (0, 0)
    # 全新的單音節字照新規則
    with db:
        db.execute('begin')
        rk, st = vc.ensure_demand(db, 's2', {**ROWS[1], 'source_id': 'ko:n:빵', 'text': '빵', 'spoken': '빵.'})
    assert st == '新增'
    assert db.execute('select spoken from rendering where render_key=?', (rk,)).fetchone()[0] == '빵.'


def test_unapproved_plain_word_switches_to_period(tmp_path):
    """舊念稿沒有人核准（只錄過、沒過檢查或沒聲音）：新快照改用加句號念稿重錄——加句號就是為了修這些。"""
    work, db = make_work(tmp_path, accept=False)          # 책 以「책」錄過，待審、未核准
    with db:
        db.execute('begin')
        rk, st = vc.ensure_demand(db, 's2', {**ROWS[1], 'spoken': '책.'})
    assert st == '新增'
    assert db.execute('select spoken from rendering where render_key=?', (rk,)).fetchone()[0] == '책.'
    sent = []

    def synth(spoken, *a):
        sent.append(spoken)
        return vc.synth_fake(spoken, *a)
    vc.run(db, work, 'test', 0, synth)
    assert sent == ['책.']


def test_existing_word_explicit_reading_not_reverted(tmp_path):
    """舊工作已有原文念稿 AI，新快照明確指定念稿 에이아이：照新念稿送引擎，不沿用舊原文。"""
    work = tmp_path / 'work'
    db = vc.connect(work)
    row = {**ROWS[1], 'source_id': 'ko:n:AI', 'text': 'AI', 'spoken': 'AI'}
    with db:
        db.execute('begin')
        vc.ensure_demand(db, 's1', row)                  # 舊項目只有待錄，沒有音檔
    with db:
        db.execute('begin')
        rk, st = vc.ensure_demand(db, 's2', {**row, 'spoken': '에이아이'})
    assert db.execute('select spoken from rendering where render_key=?', (rk,)).fetchone()[0] == '에이아이'
    sent = []

    def synth(spoken, *a):
        sent.append(spoken)
        return vc.synth_fake(spoken, *a)
    vc.run(db, work, 'test', 0, synth)
    assert '에이아이' in sent


def test_auto_check_flags_overlong_short_word(tmp_path):
    """單音節字發聲約 1 秒（多念了音節）要抓出來；正常長度不誤判。"""
    ok_mp3, long_mp3 = tmp_path / 'ok.mp3', tmp_path / 'long.mp3'
    vc.synth_fake('통', 'buddy-ko-v1', 1, ok_mp3, tmp_path)
    vc.synth_fake('가나다라', 'buddy-ko-v1', 1, long_mp3, tmp_path)     # 1.3 秒的聲音
    assert vc.auto_check(ok_mp3, '통.', '통')[0]
    problems = vc.auto_check(long_mp3, '통.', '통')[1]['problems']
    assert any('發聲過長' in p for p in problems)


def test_auto_check_flags_edge_pops(tmp_path):
    """正式聲音前後隔一段安靜又冒出很短的一聲要抓；正常錄音、短停頓後的整個音節不誤判。"""
    def clip(name, *parts):   # parts: (是否有聲, 秒)
        f = tmp_path / name
        inputs = [x for on, d in parts for x in ('-f', 'lavfi', '-i', f'sine=f=300:d={d}:r=24000' if on else f'anullsrc=r=24000:cl=mono:d={d}')]
        subprocess.run(['ffmpeg', '-v', 'error', *inputs, '-filter_complex', f'concat=n={len(parts)}:v=0:a=1', str(f)], check=True)
        return vc.edge_pops(vc.decode_pcm(f))
    voice, pop = (1, 0.4), (1, 0.015)
    gap = (0, 0.3)
    assert clip('tail.wav', gap, voice, gap, pop, gap) == ['結尾']
    assert clip('head.wav', gap, pop, gap, voice, gap) == ['開頭']
    assert clip('clean.wav', gap, voice, gap) == []
    assert clip('two.wav', gap, voice, gap, voice, gap) == []
    assert clip('close.wav', gap, voice, (0, 0.03), pop, gap) == []     # 緊接著的收尾不算


def test_auto_check_accepts_homophone_spelling(tmp_path):
    mp3 = tmp_path / 'w.mp3'
    vc.synth_fake('닿다', 'buddy-ko-v1', 1, mp3, tmp_path)
    ok, info = vc.auto_check(mp3, '닿다', '다타')
    assert ok and info['homophone'] and not info['asr_match']
    assert not vc.auto_check(mp3, '닿다', '다다')[0]


@pytest.mark.parametrize('heard,spoken', [
    ('싸타', '쌓다'), ('시러', '싫어'), ('다치다', '닫히다'), ('발키다', '밝히다'), ('이써요', '있어요'), ('갑', '값'),
    ('암문', '앞문'), ('이팍', '입학'), ('대게', '대개'), ('처', '쳐'), ('안에', '아내'), ('세 개', '세계')])
def test_sounds_same(heard, spoken):
    assert sounds_same(heard, spoken)


@pytest.mark.parametrize('heard,spoken', [
    ('이다', '있다'), ('아가', '아까'), ('파', '바'), ('솔', '쏠'), ('화나다', '환하다'), ('도연', '도현'), ('마폭으로', '마포구로'),   # 不同音（含只是很接近）
    ('발다', '밟다'), ('밥다', '밟다'), ('막게', '맑게'), ('안다', '앉다'), ('담다', '닮다'),      # 複合尾音：看詞才知道，留給人
    ('마섭다', '맛없다'), ('가서치', '값어치'), ('꼬칩', '꽃잎'), ('새견필', '색연필'), ('이따', '있다'),
    ('오산', '옷 안'),                      # 規則不跨空白
    ('사이즈', 'L 사이즈'), ('', '밥'), ('D', '늘')])   # 外文、空白留給人看
def test_sounds_same_keeps_real_differences(heard, spoken):
    assert not sounds_same(heard, spoken)


def test_sounds_same_undecided_word_must_match_exactly():
    """句子裡有沒把握的詞：那個詞寫法相同就不影響，其他詞仍照規則比。"""
    assert sounds_same('꽃잎을 밟다가 안에', '꽃잎을 밟다가 아내')
    assert not sounds_same('꽃잎을 발다가 안에', '꽃잎을 밟다가 아내')


def test_rights_are_kept_per_voice_and_an_old_catalog_follows(tmp_path):
    db = vc.connect(tmp_path / 'work')
    rights = lambda v: db.execute('select rights_ref from voice where voice_id=?', (v,)).fetchone()[0]
    with db:
        db.execute('begin')
        vc.register_voice(db, 'buddy-ko-v1')
        vc.register_voice(db, 'sora')
        assert 'Built with Fish Audio' in rights('buddy-ko-v1')
        assert rights('sora') == 'local trial; release rights pending'   # 只核准了學伴
        db.execute("update voice set rights_ref='local trial; release rights pending'")
        vc.register_voice(db, 'buddy-ko-v1')
        assert 'approved' in rights('buddy-ko-v1')


@pytest.mark.parametrize('col', ['ref_sha', 'reference_text_sha', 'locale'])
def test_a_different_voice_under_the_same_name_does_not_get_the_rights(tmp_path, col):
    """舊列的參考錄音、文字或語言不同：拒絕，而且授權仍是待定（就算呼叫端接住錯誤後照樣 commit）。"""
    db = vc.connect(tmp_path / 'work')
    pending = 'local trial; release rights pending'
    vc.register_voice(db, 'buddy-ko-v1')
    db.execute(f"update voice set {col}='x', rights_ref=?", (pending,))
    with db:
        db.execute('begin')
        with pytest.raises(SystemExit):
            vc.register_voice(db, 'buddy-ko-v1')
    assert db.execute('select rights_ref from voice').fetchone()[0] == pending
