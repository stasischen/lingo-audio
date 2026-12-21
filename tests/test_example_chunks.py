import copy
import hashlib
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / 'tools'))
from check_example_chunks import check


def test_changed_recording_cannot_inherit_pass(tmp_path):
    pytest.importorskip('numpy')
    path = tmp_path / 'recording.wav'

    def write_audio(sample):
        with wave.open(str(path), 'wb') as wav:
            wav.setparams((1, 2, 16000, 1600, 'NONE', 'not compressed'))
            wav.writeframes(sample.to_bytes(2, 'little', signed=True) * 1600)

    write_audio(100)
    original = path.read_bytes()
    data = {'examples': [{'id': 'ex.1', 'clip': path.name,
                         'sha256': hashlib.sha256(original).hexdigest(), 'chunks': [
                             {'text': '가', 'startMs': 0, 'endMs': 50, 'status': 'candidate'},
                             {'text': '나', 'status': 'unaligned'},
                         ]}]}
    calls = []

    class Model:
        def transcribe(self, audio, **kwargs):
            calls.append(audio.copy())
            return [SimpleNamespace(text='가')], None

    changed = copy.deepcopy(data)
    write_audio(200)
    with pytest.raises(ValueError, match='recording changed'):
        check(changed, tmp_path, Model())
    path.write_bytes(original)
    assert changed == data and calls == []
    check(data, tmp_path, Model())
    assert len(calls) == 1
    assert len(calls[0]) == 800 and calls[0][0] == 100 / 32768
    assert data['examples'][0]['chunks'][0]['status'] == 'machine-pass'
    assert data['examples'][0]['chunks'][1]['status'] == 'unaligned'


def test_source_positions_distinguish_repeated_words_and_utf16():
    from example_chunk_pilot import source_spans
    assert source_spans('😀가가 가', ['가가', '가']) == [
        {'startChar': 2, 'endChar': 4}, {'startChar': 5, 'endChar': 6},
    ]
