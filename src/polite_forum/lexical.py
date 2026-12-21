"""The cheap stage: string rules that run before (and often instead of) an LLM call.

Three jobs:
1. Undo mechanical obfuscation (zero-width characters, homoglyphs, leetspeak,
   s p a c e d letters, zalgo) and report what was undone, as evidence of filter evasion.
2. Resolve the easy cases outright: emoji-only comments, stock phrases ("+1", "great post"),
   near-verbatim copies of existing comments, blatant spam.
3. Retrieve the few existing comments most similar to a new one, so the LLM only has
   to compare against those, however long the thread is.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from polite_forum.models import REACTION_PALETTE

# ---------------------------------------------------------------- deobfuscation

ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad\u180e"), None)

# Cyrillic and Greek letters that render like Latin ones.
HOMOGLYPHS = str.maketrans(
    "асеорхуіјѕԁһкмтвнАВЕКМНОРСТХУІЈЅαεορτυνικΑΒΕΗΙΚΜΝΟΡΤΥΧΖ",
    "aceopxyijsdhkmtbhABEKMHOPCTXYIJSaeoptuvikABEHIKMNOPTYXZ",
)
LEET = str.maketrans("013457@$!|", "oieastasil")

# Words whose disguised appearance is evidence of evasion. Deliberately short: the LLM does
# the real judging, this list only decides whether a decoded token is worth reporting.
# (Slurs are left to the LLM rather than spelled out here.)
WATCH_WORDS = {
    "idiot", "idiots", "moron", "morons", "stupid", "dumb", "loser", "losers", "clown",
    "pathetic", "trash", "garbage", "stfu", "fuck", "fucking", "shit", "ass", "asshole",
    "bitch", "die", "kys", "telegram", "whatsapp", "crypto", "bitcoin", "btc", "usdt",
    "forex", "onlyfans", "casino", "betting", "giveaway", "followers", "promo", "discount",
    "invest", "profit", "signal", "signals", "dm",
}

SPACED_LETTERS = re.compile(r"\b(?:[A-Za-z][\s.\-_*]{1,2}){3,}[A-Za-z]\b")
LETTER = re.compile(r"[^\W\d_]")


def _script(ch: str) -> str:
    name = unicodedata.name(ch, "")
    return name.split(" ")[0] if name else ""


@dataclass
class Deobfuscated:
    text: str
    notes: list[str] = field(default_factory=list)  # what was undone, in words

    @property
    def watch_hits(self) -> list[str]:
        return [n for n in self.notes if n.startswith("disguised word")]


def deobfuscate(raw: str) -> Deobfuscated:
    notes: list[str] = []

    text = raw.translate(ZERO_WIDTH)
    if text != raw:
        if re.search(r"\w[\u200b\u200c\u200d\u2060\ufeff\u00ad\u180e]+\w", raw):
            notes.append("invisible zero-width characters inside words")

    nfkc = unicodedata.normalize("NFKC", text)
    if nfkc != text and any(unicodedata.category(c).startswith("L") for c in set(text) - set(nfkc)):
        notes.append("decorative Unicode letters (e.g. 𝐛𝐨𝐥𝐝 or ｆｕｌｌｗｉｄｔｈ)")
    text = nfkc

    def fix_spaced(m: re.Match) -> str:
        joined = re.sub(r"[\s.\-_*]", "", m.group(0))
        if joined.lower() in WATCH_WORDS:
            notes.append(f"disguised word '{joined.lower()}' (letters spaced apart)")
        return joined

    text = SPACED_LETTERS.sub(fix_spaced, text)

    out_tokens = []
    for token in re.split(r"(\s+)", text):
        new = token
        letters = LETTER.findall(token)
        # Mixed-script words: Latin with Cyrillic/Greek lookalikes.
        scripts = {_script(c) for c in letters}
        if "LATIN" in scripts and scripts & {"CYRILLIC", "GREEK"}:
            new = new.translate(HOMOGLYPHS)
            notes.append(f"lookalike letters from another alphabet in '{new}'")
        # Zalgo: piles of combining marks.
        marks = sum(unicodedata.category(c) == "Mn" for c in unicodedata.normalize("NFD", new))
        if marks >= 3 and marks > len(letters):
            new = "".join(c for c in unicodedata.normalize("NFD", new) if unicodedata.category(c) != "Mn")
            notes.append(f"stacked accent marks on '{new}'")
        # Leetspeak: only counts when decoding reveals a watched word.
        core = re.sub(r"^\W+|[.,;:?)]+$", "", new)
        if letters and re.search(r"[013457@$!|]", core) and not core.isdigit():
            decoded = core.lower().translate(LEET)
            if decoded in WATCH_WORDS and core.lower() != decoded:
                notes.append(f"disguised word '{decoded}' (written as '{core}')")
                new = new.replace(core, decoded)
        out_tokens.append(new)
    text = "".join(out_tokens)

    for word in re.findall(r"[a-z]+", text.lower()):
        if word in WATCH_WORDS and word not in raw.lower() and not any(word in n for n in notes):
            notes.append(f"disguised word '{word}'")
    return Deobfuscated(text=text, notes=notes)


# ---------------------------------------------------------------- normalization, language

ENGLISH_STOPWORDS = set(
    "the a an and or but of to in on at for with is are was were be been it this that these those "
    "i you he she we they my your his her our their me him us them not no do does did have has had "
    "what which who why how if so just very can could would should will about from by as".split()
)


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.lower())


def normalize(text: str) -> str:
    """Lowercase, drop punctuation, squash repeated letters ('soooo' -> 'soo')."""
    text = re.sub(r"(.)\1{2,}", r"\1\1", text.lower())
    return " ".join(words(text))


# Function words common in other Latin-script languages and rare in English. Two or more of them
# means the comment is at least partly not English (it may be mixed), so it gets an English pivot.
FOREIGN_FUNCTION_WORDS = set(
    "el los las del que y por para con una es lo se pero muy también "  # es
    "le les des du et est pas une dans avec qui sont cette mais aussi "  # fr
    "der die das und ist nicht ein eine mit für auf auch sehr "  # de
    "os um uma não com para é também muito "  # pt
    "il della che sono gli anche molto".split()  # it
)


def looks_english(text: str) -> bool:
    """Cheap guess at 'entirely English'. False negatives cost one translation call; false positives
    are caught because the classifier sees the original text and reports the languages itself."""
    if any(ord(c) > 0x24F and LETTER.match(c) for c in text):
        return False
    ws = words(text)
    if sum(w in FOREIGN_FUNCTION_WORDS for w in ws) >= 2:
        return False
    if len(ws) <= 3:
        return True
    return sum(w in ENGLISH_STOPWORDS for w in ws) / len(ws) >= 0.2


# ---------------------------------------------------------------- reactions

EMOJI_ALIASES = {"👍🏻": "👍", "👍🏼": "👍", "👍🏽": "👍", "👍🏾": "👍", "👍🏿": "👍", "♥️": "❤️", "❤": "❤️",
                 "🤣": "😂", "😆": "😂", "😭": "😢", "💯": "🔥", "👏": "👍", "🙌": "🎉", "💀": "😂",
                 "😍": "❤️", "😠": "😡", "🤬": "😡", "😤": "😡", "💔": "😢", "🥰": "❤️", "😲": "😮", "🤯": "😮", "🧐": "🤔", "👆": "👍", "☝️": "👍"}

# Comments whose whole content is a reaction. Matched against normalize()d English text.
STOCK_PHRASES = {
    "+1": "👍", "1": "👍", "this": "👍", "same": "👍", "agreed": "👍", "agree": "👍", "i agree": "👍",
    "so true": "👍", "true": "👍", "exactly": "👍", "yes": "👍", "yep": "👍", "based": "👍",
    "came here to say this": "👍", "this is the way": "👍", "well said": "👍", "underrated": "👍",
    "great post": "❤️", "great article": "❤️", "nice post": "❤️", "love this": "❤️", "awesome": "❤️",
    "amazing": "❤️", "beautiful": "❤️", "great read": "❤️", "nice": "👍", "cool": "👍",
    "thanks": "🙏", "thank you": "🙏", "thanks for sharing": "🙏", "thank you for sharing": "🙏",
    "thx": "🙏", "ty": "🙏",
    "lol": "😂", "lmao": "😂", "haha": "😂", "hahaha": "😂", "rofl": "😂", "lmfao": "😂",
    "wow": "😮", "whoa": "😮", "omg": "😮", "big if true": "😮", "mind blown": "😮",
    "congrats": "🎉", "congratulations": "🎉",
    "sad": "😢", "rip": "😢", "ugh": "😡", "infuriating": "😡", "fire": "🔥", "goated": "🔥",
    "hmm": "🤔", "interesting": "🤔",
    "no": "👎", "nope": "👎", "disagree": "👎",
}
# Contentless and not even a reaction: these are just dropped.
NOISE_PHRASES = {"first", "first!", "bump", "following", "commenting for reach", "up", "^", "^^"}

EMOJI_CHAR = re.compile(
    "[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\U0001F1E6-\U0001F1FF\uFE0F\u200d\U0001F3FB-\U0001F3FF]"
)


def emoji_only(text: str) -> list[str] | None:
    """The emoji in a comment made of nothing but emoji (and punctuation), else None."""
    stripped = re.sub(r"[\s.!?,:;\-]", "", text)
    if not stripped or EMOJI_CHAR.sub("", stripped):
        return None
    return re.findall(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF][\uFE0F\U0001F3FB-\U0001F3FF]?", stripped)


def reaction_for(found: list[str]) -> str | None:
    """Most common palette emoji among those found, None if none map into the palette."""
    mapped = [EMOJI_ALIASES.get(e, e) for e in found]
    mapped = [e if e in REACTION_PALETTE else EMOJI_ALIASES.get(e.rstrip("\ufe0f")) for e in mapped]
    mapped = [e for e in mapped if e in REACTION_PALETTE]
    return max(mapped, key=mapped.count) if mapped else None


# ---------------------------------------------------------------- spam

SPAM_PATTERNS = [
    r"\bdm me\b", r"\bmessage me\b", r"\bcheck (?:out )?my (?:profile|bio|page|channel|blog|store|shop)\b",
    r"\blink in (?:my )?bio\b", r"\btelegram\b", r"\bwhatsapp\b", r"\bpromo code\b", r"\buse code\b",
    r"\b\d+% off\b", r"\blimited (?:time|offer)\b", r"\bfree (?:followers|money|crypto|gift)\b",
    r"\bearn \$?\d", r"\bwork from home\b", r"\bpassive income\b", r"\bguaranteed (?:returns|profit)\b",
    r"\b(?:crypto|bitcoin|btc|usdt|forex) (?:signals?|trading|investment)\b", r"\bclick (?:here|the link)\b",
    r"\bfollow (?:me|for more)\b", r"\blike (?:and|&) (?:share|subscribe)\b", r"\bsmash that\b",
    r"\bwho(?:'s| is) (?:here|watching|reading) in 20\d\d\b", r"\bonlyfans\b", r"\bcasino\b",
]
URL = re.compile(r"https?://\S+|\bwww\.\S+|\b\w+\.(?:com|net|io|xyz|shop|biz|ly|me)/?\S*", re.I)


def spam_signals(text: str) -> list[str]:
    low = text.lower()
    hits = [p for p in SPAM_PATTERNS if re.search(p, low)]
    hits += [f"link: {u}" for u in URL.findall(text)]
    return hits


# ---------------------------------------------------------------- similarity

def shingles(text: str, n: int = 5) -> set[str]:
    t = normalize(text)
    return {t[i : i + n] for i in range(max(1, len(t) - n + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def content_words(text: str) -> set[str]:
    return {w for w in words(normalize(text)) if w not in ENGLISH_STOPWORDS and len(w) > 2}


def near_copy(text: str, others: dict[str, str], threshold: float = 0.8) -> str | None:
    """Id of an existing comment this one copies nearly verbatim (character shingles)."""
    s = shingles(text)
    best = max(others, key=lambda k: jaccard(s, shingles(others[k])), default=None)
    return best if best is not None and jaccard(s, shingles(others[best])) >= threshold else None


def similar(text: str, others: dict[str, str], k: int = 5) -> list[str]:
    """Ids of the k existing comments sharing the most content words with this one."""
    cw = content_words(text)
    scored = [(len(cw & content_words(t)) / (len(cw) or 1), cid) for cid, t in others.items()]
    return [cid for score, cid in sorted(scored, reverse=True)[:k] if score > 0]
