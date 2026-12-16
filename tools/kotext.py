"""韓文比對用：把 Whisper 寫成阿拉伯數字和單位符號的地方換回韓文念法，再比字。"""
import re

hangul = lambda s: re.sub(r'[^가-힣]', '', s)
SINO = '영일이삼사오육칠팔구'
NATIVE = {1: '한', 2: '두', 3: '세', 4: '네', 5: '다섯', 6: '여섯', 7: '일곱', 8: '여덟', 9: '아홉', 10: '열', 20: '스물', 30: '서른', 40: '마흔', 50: '쉰'}
UNITS = {'kg': '킬로', 'g': '그램', 'L': '엘', 'cm': '센티'}
NATIVE_UNITS = ('시간', '시', '살', '개', '명', '잔', '마리', '권', '장', '번째', '병', '벌', '켤레', '그릇', '사람')
SAME = [('천희진', '천이쥔'), ('천희준', '천이쥔'), ('처니쥔', '천이쥔'), ('도연', '도현'), ('에요', '예요')]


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


def same(heard, surface):
    """Whisper 聽到的和課文念法一樣嗎（數字、單位、人名辨識寫法不同都算一樣）。"""
    return norm(readings(heard)) == norm(readings(surface))


def norm(s):
    s = hangul(s)
    for a, b in SAME: s = s.replace(a, b)
    return s
