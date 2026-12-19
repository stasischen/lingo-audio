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


# 已實測核對過的短詞轉錄例外：Whisper 照讀音寫，且確是標準發音。只加核實過的，其他音變走人工確認。
# 폭우→포구：學伴 C 試錄（2026-12-19）三次都這樣寫，標準發音法第 13 項連音。
HEARD_AS = {'폭우': '포구'}


def same(heard, surface):
    """只對齊空白、標點、數字與單位、已核實的轉錄例外，保留名字和其他韓文字差異。"""
    def spoken(text):
        return ''.join(c for c in readings(unicodedata.normalize('NFC', text)) if c.isalnum())

    expected, got = spoken(surface), spoken(heard)
    if not expected:
        return False
    if got == expected:
        return True
    # 例外只套在原稿裡真的連在一起的詞（還保留空白和標點時找），不讓跨詞界的片段湊成例外詞。
    surface = unicodedata.normalize('NFC', surface)
    for word, sound in HEARD_AS.items():
        surface = surface.replace(word, sound)
    return got == spoken(surface)
