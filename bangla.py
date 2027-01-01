"""Bangla (বাংলা) and Banglish (romanized Bangla) search helpers.

Standard library only. The browser copy of these helpers lives in
static-search.js and must stay in sync.

Pieces:
- normalize_bangla(): NFC, unify nukta letters (য়/য়, ড়/ড়, ঢ়/ঢ়), drop ZWJ/ZWNJ
  and Bangla punctuation such as the danda (।).
- banglish_phonetic(): fold common Banglish spellings (bh/ভ -> v, ph -> f,
  sh -> s, chh -> c, oo/ou -> u, ee/ei -> i, repeated letters) to one form, so
  bhalobasha, valobasa and bhalobasa share the key valobasa.
- transliterate_bangla(): lightweight Bangla -> Banglish converter. Consonants
  take an inherent "o" unless a kar or hasanta follows; common juktakkhor forms
  (ক্ষ, জ্ঞ, ত্র, ন্ত, ...) and all kars are handled.

Index and query code call token_keys() for every word: Bangla words get a
normalized Bangla key plus a phonetic Banglish key; Latin words get their
porter stem plus a phonetic key when it differs.
"""
from __future__ import annotations

import re
import unicodedata

BANGLA_RE = re.compile(r"[\u0980-\u09FF]")
BANGLA_ANY_RE = re.compile(r"[\u0980-\u09FF\u200c\u200d]")
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff"), None)
BANGLA_PUNCT = {ord(char): " " for char in "\u0964\u0965\u09f3"}

# Visually identical nukta letters. NFC keeps these as consonant + nukta
# (the precomposed forms are composition exclusions), so map the precomposed
# forms to that one NFC spelling: য়/য় -> য+়, ড়/ড় -> ড+়, ঢ়/ঢ় -> ঢ+়.
NUKTA_FORMS = {
    "\u09df": "\u09af\u09bc",
    "\u09dc": "\u09a1\u09bc",
    "\u09dd": "\u09a2\u09bc",
}
NUKTA_LETTERS = {"\u09af": "y", "\u09a1": "r", "\u09a2": "rh"}

BANGLA_STOP_WORDS = {
    "ও", "এবং", "কিন্তু", "এর", "থেকে", "জন্য", "একটি", "একটা", "এই", "সেই",
    "কি", "কী", "কে", "কেন", "কখন", "কোথায়", "কীভাবে", "কত", "আমি", "আমার",
    "আমরা", "তুমি", "তোমার", "আপনি", "আপনার", "সে", "তারা", "তা", "তে", "এ",
    "বা", "কিংবা", "অথবা", "না", "নেই", "নয়", "হয়", "হয়েছে", "ছিল", "আছে",
    "সব", "প্রতি", "মধ্যে", "উপর", "নিচে", "সাথে", "দিয়ে", "করে", "হতে", "থাকে",
    "যে", "যা", "যার", "যদি", "তাহলে", "তবে", "মতো", "অনেক", "খুব", "আর", "ই",
    "তো",
}

# Romanization tables. Output looks like common Banglish, then the phonetic
# normalizer folds spelling differences.
CONSONANTS = {
    "ক": "k", "খ": "kh", "গ": "g", "ঘ": "gh", "ঙ": "ng",
    "চ": "ch", "ছ": "chh", "জ": "j", "ঝ": "jh", "ঞ": "n",
    "ট": "t", "ঠ": "th", "ড": "d", "ঢ": "dh", "ণ": "n",
    "ত": "t", "থ": "th", "দ": "d", "ধ": "dh", "ন": "n",
    "প": "p", "ফ": "ph", "ব": "b", "ভ": "bh", "ম": "m",
    "য": "j", "র": "r", "ল": "l", "শ": "sh", "ষ": "sh", "স": "s", "হ": "h",
    "ৎ": "t", "ং": "ng", "ঃ": "h", "ঁ": "",
}
INHERENT_CONSONANTS = set(CONSONANTS) - {"ং", "ঃ", "ঁ", "ৎ"}
INDEPENDENT_VOWELS = {
    "অ": "o", "আ": "a", "ই": "i", "ঈ": "i", "উ": "u", "ঊ": "u", "ঋ": "ri",
    "এ": "e", "ঐ": "oi", "ও": "o", "ঔ": "ou",
}
VOWEL_SIGNS = {
    "া": "a", "ি": "i", "ী": "i", "ু": "u", "ূ": "u", "ৃ": "ri",
    "ে": "e", "ৈ": "oi", "ো": "o", "ৌ": "ou",
}
DIGITS = {chr(ord("০") + index): str(index) for index in range(10)}
VOWEL_SIGNS_SET = set(VOWEL_SIGNS)
VIRAMA = "\u09cd"

# Common conjuncts (first consonant, second consonant across a hasanta).
CONJUNCTS = {
    ("ক", "ষ"): "kkh", ("জ", "ঞ"): "gy", ("ঞ", "চ"): "nc", ("ঞ", "জ"): "nj",
    ("ন", "ত"): "nt", ("ন", "ধ"): "ndh", ("ন", "ন"): "nn",
    ("ম", "প"): "mp", ("ম", "ব"): "mb", ("ম", "ম"): "mm",
    ("স", "ত"): "st", ("স", "থ"): "sth",
    ("ত", "র"): "tr", ("প", "র"): "pr", ("ব", "র"): "br",
    ("ক", "র"): "kr", ("গ", "র"): "gr", ("দ", "র"): "dr",
    ("ভ", "র"): "bhr", ("শ", "র"): "shr", ("স", "র"): "sr",
    ("হ", "ম"): "hm", ("হ", "ন"): "hn",
    ("ট", "র"): "tr", ("ড", "র"): "dr", ("ফ", "র"): "phr",
}

PHONETIC_RULES = (
    ("chh", "c"), ("bh", "v"), ("ph", "f"), ("sh", "s"),
    ("oo", "u"), ("ou", "u"), ("ee", "i"), ("ei", "i"), ("aa", "a"),
)
REPEAT_RE = re.compile(r"(.)\1+")


def contains_bangla(text: str) -> bool:
    return bool(BANGLA_RE.search(text or ""))


def normalize_bangla(text: str) -> str:
    """Normalize Bangla text: NFC, unify nukta letters, drop ZWJ/ZWNJ and punctuation."""
    if not text:
        return ""
    value = unicodedata.normalize("NFC", str(text))
    for old, new in NUKTA_FORMS.items():
        value = value.replace(old, new)
    return value.translate(ZERO_WIDTH).translate(BANGLA_PUNCT)


def transliterate_bangla(text: str) -> str:
    """Romanize Bangla text into a Banglish-like spelling."""
    if not text:
        return ""
    chars = list(normalize_bangla(text))
    out = []
    index = 0
    total = len(chars)
    while index < total:
        char = chars[index]
        if index + 2 < total and chars[index + 1] == VIRAMA:
            pair = CONJUNCTS.get((char, chars[index + 2]))
            if pair is not None:
                out.append(pair)
                index += 3
                continue
        if index + 1 < total and chars[index + 1] == "\u09bc" and char in NUKTA_LETTERS:
            out.append(NUKTA_LETTERS[char])
            index += 2
            continue
        if char == VIRAMA:
            index += 1
            continue
        if char in VOWEL_SIGNS:
            out.append(VOWEL_SIGNS[char])
        elif char in INDEPENDENT_VOWELS:
            out.append(INDEPENDENT_VOWELS[char])
        elif char in CONSONANTS:
            out.append(CONSONANTS[char])
            # Inherent vowel: add "o" when the next letter is a real consonant
            # (not a kar, hasanta, chandrabindu, anusvara or the word end).
            if char in INHERENT_CONSONANTS and index + 1 < total:
                following = chars[index + 1]
                if following in INHERENT_CONSONANTS or following in INDEPENDENT_VOWELS:
                    out.append("o")
        elif char in DIGITS:
            out.append(DIGITS[char])
        elif BANGLA_RE.match(char):
            # Unknown Bangla sign (for example chandrabindu): skip it.
            pass
        else:
            out.append(char)
        index += 1
    return "".join(out)


def banglish_phonetic(token: str) -> str:
    """Fold Banglish spelling differences into one phonetic form."""
    text = (token or "").lower()
    for old, new in PHONETIC_RULES:
        text = text.replace(old, new)
    return REPEAT_RE.sub(r"\1", text)


def token_keys(token: str, stem) -> tuple[str, list[str]]:
    """Return (primary_key, extra_keys) for one lowercase raw token.

    `stem` is the caller's English stemmer. Bangla tokens get a normalized
    Bangla key and a phonetic Banglish key. Latin tokens get their stem and,
    when different, a phonetic Banglish key.
    """
    if contains_bangla(token):
        primary = normalize_bangla(token)
        phonetic = banglish_phonetic(transliterate_bangla(primary))
        return primary, ([phonetic] if phonetic and phonetic != primary else [])
    primary = stem(token)
    if not re.fullmatch(r"[a-z]+", token):
        return primary, []
    phonetic = banglish_phonetic(token)
    return primary, ([phonetic] if phonetic and phonetic != primary else [])
