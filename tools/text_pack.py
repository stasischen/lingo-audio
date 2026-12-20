"""把一個發布版本（voice_catalog release）轉成網站用的「依文字找錄音」包：<代碼>.mp3 ＋ index.json。
用法：python3 tools/text_pack.py <release 目錄> <輸出目錄>
代碼＝文字（NFC、去頭尾空白）的 cyrb53，與 lingo-web-lite src/data/voiceClips.ts 的 voiceCode 同一算法。"""
import json, os, shutil, sys, tempfile, unicodedata
from collections import defaultdict
from pathlib import Path

M = 0xffffffff


def code(text):
    raw = unicodedata.normalize('NFC', text).strip().encode('utf-16-le')
    h1, h2 = 0xdeadbeef, 0x41c6ce57
    for i in range(0, len(raw), 2):
        ch = raw[i] | raw[i + 1] << 8
        h1, h2 = (h1 ^ ch) * 2654435761 & M, (h2 ^ ch) * 1597334677 & M
    h1 = ((h1 ^ h1 >> 16) * 2246822507 & M) ^ ((h2 ^ h2 >> 13) * 3266489909 & M)
    h2 = ((h2 ^ h2 >> 16) * 2246822507 & M) ^ ((h1 ^ h1 >> 13) * 3266489909 & M)
    n, out = 4294967296 * (2097151 & h2) + h1, ''
    while True:
        n, r = divmod(n, 36)
        out = '0123456789abcdefghijklmnopqrstuvwxyz'[r] + out
        if not n:
            return out


def pack(release, out):
    if out.exists():
        raise SystemExit(f'{out} 已存在，不覆寫')
    by_text, codes = defaultdict(dict), {}
    for item in json.loads((release / 'index.json').read_text())['items']:
        by_text[unicodedata.normalize('NFC', item['text']).strip()][item['sha256']] = item['file']
    # 同一段文字有兩種錄音就不知道該播哪個：不收，網站改用瀏覽器發音
    skipped = sorted(t for t, files in by_text.items() if len(files) > 1)
    # 先在同層暫存目錄寫完並核對，最後一次改名成正式輸出；中途出錯不留半包，原指令可直接重跑
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f'.{out.name}.', dir=out.parent))
    try:
        for text, files in by_text.items():
            if len(files) > 1:
                continue
            c = code(text)
            if codes.setdefault(c, text) != text:
                raise SystemExit(f'代碼相撞：{text} / {codes[c]}')
            shutil.copyfile(release / next(iter(files.values())), tmp / f'{c}.mp3')
        (tmp / 'index.json').write_text(json.dumps({'schema': 1, 'release': release.name, 'codes': ' '.join(sorted(codes))}) + '\n')
        if sorted(p.name for p in tmp.iterdir()) != sorted([f'{c}.mp3' for c in codes] + ['index.json']):
            raise SystemExit('暫存包內容和索引對不上')
        if out.exists():
            raise SystemExit(f'{out} 已存在，不覆寫')
        os.rename(tmp, out)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    print(f'{len(codes)} 段文字；同字多錄音不收 {len(skipped)}：{skipped}')


if __name__ == '__main__':
    pack(Path(sys.argv[1]), Path(sys.argv[2]))
