"""Independent clip recognition; candidates that fail are silent in the website."""
import argparse
import json
import re
import time
from pathlib import Path
from example_chunk_pilot import core, read_verified_audio


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('input', type=Path)
    parser.add_argument('voice_dir', type=Path)
    parser.add_argument('model', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    data = json.loads(args.input.read_text())
    started = time.monotonic()
    from faster_whisper import WhisperModel
    model = WhisperModel(str(args.model), device='cpu', compute_type='int8', cpu_threads=6, local_files_only=True)
    check(data, args.voice_dir, model)
    data['checkSeconds'] = round(time.monotonic()-started, 2)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')


def check(data, voice_dir, model):
    for row in data['examples']:
        audio = read_verified_audio(voice_dir / row['clip'], row['sha256'])
        for chunk in row['chunks']:
            if chunk['status'] != 'candidate':
                continue
            start, end = chunk['startMs'] * 16, chunk['endMs'] * 16
            segments, _ = model.transcribe(audio[start:end], language='ko', beam_size=1, condition_on_previous_text=False, vad_filter=False)
            heard = ''.join(segment.text for segment in segments).strip()
            chunk['heard'] = heard
            chunk['status'] = 'machine-pass' if re.sub(r'[\W_]', '', heard) == core(chunk['text']) else 'rejected'
            print(row['id'], chunk['text'], repr(heard), chunk['status'], flush=True)


if __name__ == '__main__':
    main()
