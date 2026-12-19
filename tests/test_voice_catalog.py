import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import voice_catalog as vc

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
