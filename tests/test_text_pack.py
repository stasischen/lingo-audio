import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'tools'))
import text_pack as tp  # noqa: E402


def test_code_matches_website():
    # 同一組答案也寫在 lingo-web-lite tests/voice-clips.test.tsx
    assert [tp.code(t) for t in ('가깝다', '안녕하세요.', ' 탁 ', '𝄞a')] == ['ej89so7qb6', '15hlmuqui8s', '1i7rtyqsds1', 'wkn790you']


def test_same_text_with_two_recordings_is_left_out(tmp_path):
    rel = tmp_path / 'r1'
    rel.mkdir()
    for n in 'abc':
        (rel / f'{n}.mp3').write_text(n)
    items = [('가', 'a'), ('가', 'a'), ('나', 'b'), ('나', 'c')]
    (rel / 'index.json').write_text(json.dumps({'items': [{'text': t, 'sha256': n, 'file': f'{n}.mp3'} for t, n in items]}))
    tp.pack(rel, tmp_path / 'out')
    assert json.loads((tmp_path / 'out/index.json').read_text())['codes'] == tp.code('가')
    assert (tmp_path / 'out' / f'{tp.code("가")}.mp3').read_text() == 'a'
    with pytest.raises(SystemExit):
        tp.pack(rel, tmp_path / 'out')


def test_missing_source_leaves_nothing_and_rerun_works(tmp_path):
    rel = tmp_path / 'r1'
    rel.mkdir()
    (rel / 'a.mp3').write_text('a')
    (rel / 'index.json').write_text(json.dumps({'items': [
        {'text': '가', 'sha256': 'a', 'file': 'a.mp3'}, {'text': '나', 'sha256': 'b', 'file': 'b.mp3'}]}))
    out = tmp_path / 'out'
    with pytest.raises(FileNotFoundError):
        tp.pack(rel, out)
    assert not out.exists() and list(tmp_path.iterdir()) == [rel]
    (rel / 'b.mp3').write_text('b')
    tp.pack(rel, out)
    assert sorted(p.name for p in out.iterdir()) == sorted([f'{tp.code("가")}.mp3', f'{tp.code("나")}.mp3', 'index.json'])
    assert len(list(tmp_path.iterdir())) == 2
