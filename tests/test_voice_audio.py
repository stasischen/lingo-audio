import json
import sys
import unicodedata
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import voice_audio as v
from kotext import same


def test_nfc_nfd_same_code():
    t = '안녕하세요'
    assert v.code('x', t, 'a', 6) == v.code('x', unicodedata.normalize('NFD', t), 'a', 6)


def test_names_ascii_and_changes():
    f = v.sentence_file('ko', 'ko-a1-l001', 'ex.ko.s.ko-a1-l001.000002', '안녕하세요', 'minsu')
    assert f.startswith('ko/lesson/ko-a1-l001/s000002-') and f.isascii() and f.endswith('.mp3')
    assert f != v.sentence_file('ko', 'ko-a1-l001', 'ex.ko.s.ko-a1-l001.000002', '안녕', 'minsu')
    assert f != v.sentence_file('ko', 'ko-a1-l001', 'ex.ko.s.ko-a1-l001.000002', '안녕하세요', 'yuna')
    w = v.word_file('ko', 'ko:n:이름', '이름', 'narrator')
    assert w.startswith('ko/word/n-') and len(w.split('-')[1]) == 10 + 4


def test_skip_affix_and_jamo():
    assert not v.is_word('ko:affix:-님', '-님')
    assert not v.is_word('ko:e:ㄴ', 'ㄴ')
    assert v.is_word('ko:n:이름', '이름')
    for e in ('ㄹ세라', 'ㅂ니다', 'ㄹ 수 있', 'ㄴ데요'):   # 單獨字母開頭的語尾
        assert not v.is_word(f'ko:e:{e}', e)
    assert v.is_word('ko:n:값', '값')


def test_collision_detected():
    a = {'id': 'a', 'text': 't', 'voice': 'v', 'file': 'f.mp3'}
    b = {'id': 'b', 'text': 't', 'voice': 'v', 'file': 'f.mp3'}
    with pytest.raises(SystemExit):
        v.check_collisions([a, b])


def test_status_distinguishes_changed_text_and_unverified_clip(tmp_path, monkeypatch):
    monkeypatch.setattr(v, 'ROOT', tmp_path)
    item = {'id': 'ko:count:씨', 'text': '씨', 'voice': 'narrator', 'file': 'clip.mp3'}
    old = {v.item_key(item): {**item, 'text': '이름'}}
    assert v.status(item, old) == '過期'
    old[v.item_key(item)] = {**item, 'verified': False}
    assert v.status(item, old) == '缺音檔'
    (tmp_path / 'clip.mp3').write_bytes(b'clip')
    assert v.status(item, old) == 'Whisper 未通過'


def test_shared_sentence_preserves_each_role(tmp_path):
    lessons = tmp_path / 'lessons'
    lessons.mkdir()
    sid = 'ex.ko.s.ko-a1-l001.000001'
    (lessons / 'ko-a1-l001.json').write_text(json.dumps({
        'blocks': [
            {'block_type': 'turn', 'sentence_id': sid, 'speaker': 'sora'},
            {'block_type': 'turn', 'sentence_id': sid, 'speaker': 'ijwin'},
            {'block_type': 'teaching', 'examples': [sid]},
        ],
        'sentences': {sid: {'surface': '안녕하세요.', 'atoms': []}},
    }))
    (tmp_path / 'dictionary.json').write_text('{"entries":[]}')
    sentences, _ = v.plan(tmp_path, 'ko', 'ko-a1-l001')
    assert {i['role'] for i in sentences} == {'sora', 'ijwin', 'narrator'}
    assert len({v.item_key(i) for i in sentences}) == v.check_collisions(sentences) == 3


def test_source_check_rejects_stale_export(tmp_path):
    lessons = tmp_path / 'lessons'
    lessons.mkdir()
    sid = 'ex.ko.s.ko-a1-l001.000001'
    packed = {'blocks': [], 'sentences': {sid: {'surface': '안녕하세요.'}}}
    (lessons / 'ko-a1-l001.json').write_text(json.dumps(packed))
    (tmp_path / 'lesson.json').write_text('{"blocks":[]}')
    core = {'index': {'shared_bank': {'sentences': [{'id': sid, 'surface': '반가워요.'}]}}}
    (tmp_path / 'sentences.json').write_text(json.dumps(core))
    with pytest.raises(SystemExit, match=sid):
        v.check_source(tmp_path, 'ko-a1-l001', tmp_path)


def test_whisper_comparison_preserves_korean_differences():
    assert same('안녕 하세요!', '안녕하세요.')
    assert not same('처음에요.', '처음 해요.')
    assert not same('천희진 씨예요?', '천이쥔 씨예요?')
    assert not same('C', '씨')
    assert not same('안녕하세요 OK', '안녕하세요.')


def test_whisper_comparison_accepts_only_verified_exceptions():
    assert same('포구', '폭우')
    assert same('내일 포구가 와요.', '내일 폭우가 와요.')
    assert not same('포고', '폭우')
    assert not same('보구', '폭우')
    assert not same('도로 포구선 확인하세요', '도로 폭, 우선 확인하세요')
    assert not same('포구', '폭 우')
    assert not same('처음에요.', '처음 해요.')
    # 非標準讀法不可放行：標準是 [꼬뒤]、[가치]
    assert not same('꼬취', '꽃 위')
    assert not same('가티', '같이')
    # 未核實的連音仍走人工
    assert not same('으막', '음악')


def test_acceptance_only_covers_reviewed_bytes(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.setattr(v, 'ROOT', tmp_path)
    item = {'id': 'ko:count:씨', 'text': '씨', 'voice': 'narrator', 'file': 'a.mp3'}
    clip = tmp_path / item['file']
    clip.write_bytes(b'one')
    approval = {'by': 'owner', 'date': '2026-12-16', 'sha256': hashlib.sha256(b'one').hexdigest()}
    old = {v.item_key(item): {**item, 'verified': False, 'manual_acceptance': approval}}
    assert v.status(item, old) == 'ok'
    assert v.status({**item, 'text': 'changed'}, old) == '過期'
    clip.write_bytes(b'two')
    assert v.status(item, old) == 'Whisper 未通過'


def test_single_syllable_word_gets_period():
    assert v.word_spoken('탁') == '탁.'
    assert v.word_spoken(' 뱀 ') == '뱀.'
    assert v.word_spoken('가방') == '가방'
    assert v.word_spoken('-님') == '-님'


def single_syllable_lesson(tmp_path):
    """一課：一句（含單音節字 탁 和雙音節字 가방），內容庫與匯出一致。"""
    lessons = tmp_path / 'lessons'
    lessons.mkdir(parents=True)
    sid = 'ex.ko.s.ko-a1-l001.000001'
    atoms = [{'id': 'ko:n:탁'}, {'id': 'ko:n:가방'}]
    (lessons / 'ko-a1-l001.json').write_text(json.dumps({
        'blocks': [{'block_type': 'teaching', 'examples': [sid]}],
        'sentences': {sid: {'surface': '탁 가방.', 'atoms': atoms}}}, ensure_ascii=False))
    (tmp_path / 'dictionary.json').write_text(json.dumps({'entries': [
        {'atomId': 'ko:n:탁', 'lemma': '탁'}, {'atomId': 'ko:n:가방', 'lemma': '가방'}]}, ensure_ascii=False))
    (tmp_path / 'lesson.json').write_text('{"blocks":[]}')
    (tmp_path / 'sentences.json').write_text(json.dumps(
        {'index': {'shared_bank': {'sentences': [{'id': sid, 'surface': '탁 가방.'}]}}}, ensure_ascii=False))
    return tmp_path


def test_plan_single_syllable_word_spoken_has_period_text_and_file_unchanged(tmp_path):
    sents, words = v.plan(single_syllable_lesson(tmp_path), 'ko', 'ko-a1-l001')
    w = {i['id']: i for i in words}
    assert w['ko:n:탁']['text'] == '탁' and w['ko:n:탁']['spoken'] == '탁.'
    assert w['ko:n:탁']['file'] == v.word_file('ko', 'ko:n:탁', '탁', w['ko:n:탁']['voice'])
    assert w['ko:n:가방']['spoken'] == '가방'
    assert all(s['spoken'] == s['text'] == '탁 가방.' for s in sents)


def test_make_sends_spoken_with_period_to_engine(tmp_path, monkeypatch):
    """課程錄音入口：送進引擎的是念稿（탁.），不是畫面原文。"""
    import types
    content = single_syllable_lesson(tmp_path / 'c')
    sent = []

    class Stop(Exception):
        pass

    def packb(payload):
        sent.append(payload['text'])
        raise Stop
    fakes = {'numpy': types.ModuleType('numpy'), 'soundfile': types.ModuleType('soundfile'),
             'mlx_whisper': types.ModuleType('mlx_whisper'), 'ormsgpack': types.SimpleNamespace(packb=packb),
             'scipy': types.ModuleType('scipy'), 'scipy.signal': types.SimpleNamespace(resample_poly=None)}
    for name, mod in fakes.items():
        monkeypatch.setitem(sys.modules, name, mod)
    voices = tmp_path / 'voices'
    voices.mkdir()
    (voices / 'sora-long.wav').write_bytes(b'ref')
    with pytest.raises(Stop):
        v.make(content, 'ko', 'ko-a1-l001', voices, tmp_path, only=['ko:n:탁'])
    assert sent == ['탁.']
