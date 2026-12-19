"""韓文比對用：把 Whisper 寫成阿拉伯數字和單位符號的地方換回韓文念法，再比字。"""
import re
import unicodedata

SINO = '영일이삼사오육칠팔구'
NATIVE = {1: '한', 2: '두', 3: '세', 4: '네', 5: '다섯', 6: '여섯', 7: '일곱', 8: '여덟', 9: '아홉', 10: '열', 20: '스물', 30: '서른', 40: '마흔', 50: '쉰'}
UNITS = {'kg': '킬로', 'g': '그램', 'L': '엘', 'cm': '센티'}
NATIVE_UNITS = ('시간', '시', '살', '개', '명', '잔', '마리', '권', '장', '번째', '병', '벌', '켤레', '그릇', '사람')


def sino(n):
    if n == 0: return '영'
    out = ''
    for v, u in ((10000, '만'), (1000, '천'), (100, '백'), (10, '십')):
        q, n = divmod(n, v)
        if q: out += ('' if q == 1 else sino(q)) + u
    return out + (SINO[n] if n else '')


def native(n):
    if n in NATIVE: return NATIVE[n]
    t, o = divmod(n, 10)
    return NATIVE.get(t * 10, '') + NATIVE.get(o, '') if n < 60 else sino(n)


def readings(text):
    """數字可能的念法都試：遇到固有數詞單位（시、살…）用固有數詞，其他用漢字詞；電話號碼一位一位念。"""
    def rep(m):
        num, after = m.group(1).replace(',', ''), text[m.end():m.end() + 2]
        if len(num) >= 3 and num.startswith('0'):
            return ''.join('공' if c == '0' else SINO[int(c)] for c in num)
        n = int(num)
        return native(n) if any(after.startswith(u) for u in NATIVE_UNITS) else sino(n)
    text = re.sub(r'(\d[\d,]*)', rep, text)
    for u, k in UNITS.items():
        text = re.sub(rf'(?<=[가-힣]){u}(?![A-Za-z])', k, text)
    return text


# 收音（單一）接到 ㅇ 開頭的下一字會移過去念：폭우→[포구]、음악→[으막]；ㅎ 收音在 ㅇ 前不發音：좋아→[조아]。
LIAISON = {1: 0, 2: 1, 4: 2, 7: 3, 8: 5, 16: 6, 17: 7, 19: 9, 20: 10, 22: 12, 23: 14, 24: 15, 25: 16, 26: 17}


def liaison(text):
    """Whisper 對短詞常照讀音寫（폭우 寫成 포구）；兩邊都套連音後再比，雙收音和其他音變不處理。"""
    cs = list(text)
    for i in range(len(cs) - 1):
        a, b = ord(cs[i]) - 0xAC00, ord(cs[i + 1]) - 0xAC00
        if not (0 <= a < 11172 and 0 <= b < 11172) or b // 588 != 11:
            continue
        t = a % 28
        if t == 27:
            cs[i] = chr(0xAC00 + a - t)
        elif t in LIAISON:
            cs[i], cs[i + 1] = chr(0xAC00 + a - t), chr(0xAC00 + LIAISON[t] * 588 + b % 588)
    return ''.join(cs)


def same(heard, surface):
    """只對齊空白、標點、數字與單位、連音，保留名字和其他韓文字差異。"""
    def spoken(text):
        return ''.join(c for c in readings(unicodedata.normalize('NFC', text)) if c.isalnum())

    expected = spoken(surface)
    return bool(expected) and (spoken(heard) == expected or liaison(spoken(heard)) == liaison(expected))
