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


# ---- 同音異字：Whisper 把同一個發音寫成別的字（쌓다→싸타、대개→대게） ----

_L, _V = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ', 'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ'
_T = ['', *'ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ']
_PAIR = {'ㄳ': 'ㄱㅅ', 'ㄵ': 'ㄴㅈ', 'ㄺ': 'ㄹㄱ', 'ㄻ': 'ㄹㅁ', 'ㄼ': 'ㄹㅂ', 'ㄽ': 'ㄹㅅ', 'ㄾ': 'ㄹㅌ', 'ㄿ': 'ㄹㅍ', 'ㅄ': 'ㅂㅅ', 'ㄶ': 'ㄴㅎ', 'ㅀ': 'ㄹㅎ'}
_CODA = {'ㄲ': 'ㄱ', 'ㅋ': 'ㄱ', 'ㄳ': 'ㄱ', 'ㅅ': 'ㄷ', 'ㅆ': 'ㄷ', 'ㅈ': 'ㄷ', 'ㅊ': 'ㄷ', 'ㅌ': 'ㄷ', 'ㅎ': '', 'ㅍ': 'ㅂ', 'ㅄ': 'ㅂ',
         'ㄶ': 'ㄴ'}
_ASPIRATE = {'ㄱ': 'ㅋ', 'ㄷ': 'ㅌ', 'ㅂ': 'ㅍ', 'ㅈ': 'ㅊ'}
_TENSE = {'ㄱ': 'ㄲ', 'ㄷ': 'ㄸ', 'ㅂ': 'ㅃ', 'ㅅ': 'ㅆ', 'ㅈ': 'ㅉ'}
_VOWEL = {'ㅐ': 'ㅔ', 'ㅒ': 'ㅖ', 'ㅙ': 'ㅞ', 'ㅚ': 'ㅞ'}


def _word_sound(word):
    """一個詞（沒有空白）照標準發音規則轉成音。只收有把握的規則（ㅐ/ㅔ、ㅚ/ㅙ/ㅞ 依現代口語視為同音）；
    平音／緊音／送氣音的差別保留。碰到讀法要看詞才知道的組合，整個詞原樣留著，只有寫法完全相同才算同音：
    - 複合尾音後接子音或在詞尾（밟다[밥따]、맑게[말께]、앉다[안따]；ㄳ、ㅄ、ㄶ 除外）
    - 可能先變代表音再連音（맛없다[마덥따]、값어치[가버치]），或中間加 ㄴ（꽃잎[꼰닙]、색연필[생년필]）"""
    ss = []
    for ch in word:
        o = ord(ch) - 0xAC00
        ss.append([_L[o // 588], _V[o % 588 // 28], _T[o % 28]])
    for i, (cur, nxt) in enumerate(zip(ss, ss[1:])):
        coda = cur[2]
        rest, last = _PAIR.get(coda, ('', coda))
        if last == 'ㅎ' and nxt[0] in _ASPIRATE:                  # 쌓다→싸타、싫다→실타
            cur[2], nxt[0] = rest, _ASPIRATE[nxt[0]]
        elif last == 'ㅎ' and nxt[0] == 'ㅅ':                     # 좋소→조쏘
            cur[2], nxt[0] = rest, 'ㅆ'
        elif last == 'ㅎ' and nxt[0] == 'ㅇ':                     # 좋아→조아、싫어→시러
            cur[2], nxt[0] = '', rest or 'ㅇ'
        elif nxt[0] == 'ㅎ' and (stop := 'ㅈ' if last == 'ㅈ' else _CODA.get(last, last)) in _ASPIRATE:   # 입학→이팍、닫히다→다치다
            nxt[0] = 'ㅊ' if last in 'ㄷㅌ' and nxt[1] in 'ㅣㅕ' else _ASPIRATE[stop]
            cur[2] = rest
        elif nxt[0] == 'ㅇ' and coda not in ('', 'ㅇ'):           # 連音：안에→아네、있어→이써
            if nxt[1] in 'ㅣㅑㅕㅛㅠㅒㅖ' or (coda in 'ㄷㅅㅈㅊㅋㅌㅍㄳㄺㄼㄽㄾㄿㅄ' and nxt[1] in 'ㅏㅐㅓㅔㅗㅜㅚㅟ'):
                return f'<{word}>'
            cur[2], nxt[0] = rest, last
    for i, x in enumerate(ss):
        nxt = ss[i + 1] if i + 1 < len(ss) else None
        if x[2] in _PAIR and x[2] not in 'ㄳㅄㄶ':
            return f'<{word}>'
        nasal = nxt and nxt[0] in 'ㄴㅁ'
        x[2] = 'ㄴ' if x[2] == 'ㅎ' and nasal else _CODA.get(x[2], x[2])
        if nasal:
            x[2] = {'ㄱ': 'ㅇ', 'ㄷ': 'ㄴ', 'ㅂ': 'ㅁ'}.get(x[2], x[2])   # 앞문→암문
        if nxt and x[2] in ('ㄱ', 'ㄷ', 'ㅂ'):
            nxt[0] = _TENSE.get(nxt[0], nxt[0])                   # 학교→학꾜
        x[1] = 'ㅣ' if x[1] == 'ㅢ' and (i or x[0] != 'ㅇ') else _VOWEL.get(x[1], x[1])
        if x[0] in 'ㅈㅉㅊ':
            x[1] = {'ㅕ': 'ㅓ', 'ㅖ': 'ㅔ', 'ㅑ': 'ㅏ', 'ㅛ': 'ㅗ', 'ㅠ': 'ㅜ'}.get(x[1], x[1])   # 쳐→처
        elif x[0] not in 'ㅇㄹㅅ' and x[1] == 'ㅖ':
            x[1] = 'ㅔ'                                           # 계→게
    return ''.join(a + b + c for a, b, c in ss)


def sounds_same(heard, surface):
    """字不同但有把握同音才回 True；沒把握的（見 _word_sound）一律 False。規則不跨空白；有剩下的外文或數字就不判（False），留給人看。"""
    def sound(text):
        words = re.sub(r'[^\w\s]', '', readings(unicodedata.normalize('NFC', text))).split()
        if not words or not all(re.fullmatch('[가-힣]+', w) for w in words):
            return None
        return ''.join(map(_word_sound, words))

    expected = sound(surface)
    return expected is not None and sound(heard) == expected
