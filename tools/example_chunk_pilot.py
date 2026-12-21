"""Thirty-example pilot against the existing buddy recordings and source atoms."""
import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

from text_pack import code


def core(text):
    return ''.join(re.findall('[가-힣]', text))


def source_spans(sentence, chunks):
    """Offsets match JavaScript UTF-16 string positions."""
    cursor = 0
    spans = []
    for chunk in chunks:
        at = sentence.index(chunk, cursor)
        cursor = at + len(chunk)
        spans.append({'startChar': len(sentence[:at].encode('utf-16-le')) // 2,
                      'endChar': len(sentence[:cursor].encode('utf-16-le')) // 2})
    return spans


def read_verified_audio(path, expected_sha):
    """Hash and decode the same bytes, even if the original file is replaced."""
    import numpy as np
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError(f'recording changed: {path.name}')
    # A seekable copy preserves MP3 gapless decoding, including the original end trim.
    with tempfile.NamedTemporaryFile(suffix=path.suffix) as recording:
        recording.write(raw)
        recording.flush()
        decoded = subprocess.run(
            ['ffmpeg', '-nostdin', '-threads', '0', '-v', 'error', '-i', recording.name,
             '-f', 's16le', '-ac', '1', '-acodec', 'pcm_s16le', '-ar', '16000', '-'],
            capture_output=True, check=True,
        ).stdout
    return np.frombuffer(decoded, np.int16).astype(np.float32) / 32768.0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('bank', type=Path)
    parser.add_argument('release', type=Path)
    parser.add_argument('voice_dir', type=Path)
    parser.add_argument('model', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    import torch
    from whisperx.alignment import align, load_align_model
    torch.set_num_threads(4)
    started = time.monotonic()
    bank = json.loads(args.bank.read_text())['index']['shared_bank']['sentences']
    items = {item['id']: item for item in json.loads((args.release / 'index.json').read_text())['items'] if item['kind'] == 'sentence'}
    eligible = []
    for row in bank:
        item = items.get(row['id'])
        chunks = [atom['text'] for atom in row['atoms']]
        if not item or item['text'] != row['surface'] or not 2 <= len(chunks) <= 12:
            continue
        if any(not core(chunk) or re.search('[A-Za-z0-9]', chunk) for chunk in chunks) or core(''.join(chunks)) != core(row['surface']):
            continue
        try:
            spans = source_spans(row['surface'], chunks)
        except ValueError:
            continue
        path = args.voice_dir / (code(row['surface']) + '.mp3')
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == item['sha256']:
            eligible.append((row, item, chunks, path, spans))
    eligible.sort(key=lambda entry: (len(core(entry[0]['surface'])), entry[0]['id']))
    selected = [eligible[round(i * (len(eligible) - 1) / 29)] for i in range(30)]
    model, metadata = load_align_model('ko', 'cpu', model_name=str(args.model), model_cache_only=True)
    model.eval()
    results = []
    for row, item, chunks, path, spans in selected:
        audio = read_verified_audio(path, item['sha256'])
        duration = len(audio) / 16000
        # Keep original chunk boundaries. Spaces are used solely by the aligner.
        result = align([{'start': 0, 'end': duration, 'text': ' '.join(core(chunk) for chunk in chunks)}], model, metadata, audio, 'cpu', return_char_alignments=True)
        words = result['word_segments']
        ranges = []
        if len(words) == len(chunks) and all(core(w['word']) == core(c) for w,c in zip(words,chunks)):
            for index, (word, chunk) in enumerate(zip(words, chunks)):
                start, end = word.get('start'), word.get('end')
                if start is None or end is None or end <= start or word.get('score', 0) < .5:
                    ranges.append({'text': chunk, 'status': 'unaligned'})
                    continue
                # Include outer sentence silence, never extend into adjacent aligned words.
                start = 0 if index == 0 else start
                end = duration if index == len(chunks)-1 else end
                ranges.append({'text': chunk, 'startMs': round(start*1000), 'endMs': round(end*1000), 'score': word.get('score'), 'status': 'candidate'})
        else:
            ranges = [{'text': chunk, 'status': 'unaligned'} for chunk in chunks]
        for chunk, span in zip(ranges, spans):
            chunk.update(span)
        results.append({'id': row['id'], 'text': row['surface'], 'clip': path.name, 'sha256': item['sha256'], 'durationMs': round(duration*1000), 'chunks': ranges})
        print(row['id'], row['surface'], sum(r['status']=='candidate' for r in ranges), '/', len(chunks), flush=True)
    args.output.write_text(json.dumps({'schema': 1, 'release': args.release.name, 'seconds': round(time.monotonic()-started, 2), 'examples': results}, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
