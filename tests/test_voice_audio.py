import sys, unicodedata
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import voice_audio as v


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


def test_collision_detected():
    import pytest
    a = {'id': 'a', 'text': 't', 'voice': 'v', 'file': 'f.mp3'}
    b = {'id': 'b', 'text': 't', 'voice': 'v', 'file': 'f.mp3'}
    with pytest.raises(SystemExit):
        v.check_collisions([a, b])
