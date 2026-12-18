"""Make a reply easy for the Hindi text-to-speech voice to read.

Bug found in testing: Munim ji went silent for about half a second in the middle of
a reply, then carried on in a lower, different-sounding voice. Replies mix scripts,
e.g. "लिख दिया। Raju bhaiya का अब कुल ₹240 बाकी है।", because customer names are saved
in English letters. When Chrome's Hindi voice reaches English letters it switches to
another way of speaking for those words, which causes the gap and the change of voice.

Fix: before speaking with the Hindi voice, write every English-letter word in Devanagari.
Common words come from a small dictionary; any other name is spelled out by simple
Hinglish rules ("Pooja" -> "पूजा", "Gupta" -> "गुप्ता"). Only the spoken text changes:
the screen, the chat history and the logs keep the original spelling.
"""
import re

# Words the rules would get wrong, or that are English and need their Hindi pronunciation.
WORDS = {
    "ji": "जी", "jee": "जी", "aunty": "आंटी", "auntie": "आंटी", "uncle": "अंकल",
    "bhaiya": "भैया", "bhaiyya": "भैया", "bhaiyaa": "भैया", "bhai": "भाई",
    "didi": "दीदी", "bhabhi": "भाभी", "chacha": "चाचा", "chachi": "चाची",
    "dada": "दादा", "dadi": "दादी", "nana": "नाना", "nani": "नानी", "beta": "बेटा",
    "sir": "सर", "madam": "मैडम", "mr": "मिस्टर", "mrs": "मिसेज़", "dr": "डॉक्टर",
    "sharma": "शर्मा", "verma": "वर्मा", "gupta": "गुप्ता", "raju": "राजू",
    "singh": "सिंह", "kumar": "कुमार", "lal": "लाल", "ram": "राम", "shyam": "श्याम",
    "whatsapp": "व्हाट्सऐप", "reminder": "रिमाइंडर", "total": "टोटल",
    "payment": "पेमेंट", "upi": "यूपीआई", "paytm": "पेटीएम", "ok": "ओके", "okay": "ओके",
    "sms": "एसएमएस", "screen": "स्क्रीन", "button": "बटन", "list": "लिस्ट",
    "customer": "कस्टमर", "cash": "कैश", "online": "ऑनलाइन", "entry": "एंट्री",
    "store": "स्टोर", "shop": "शॉप", "general": "जनरल", "kirana": "किराना",
    "munim": "मुनीम", "khata": "खाता", "udhaar": "उधार", "udhar": "उधार",
}

# Longest spellings first, so "chh" wins over "ch" and "ch" over "c".
CONSONANTS = [
    ("chh", "छ"), ("ksh", "क्ष"), ("sh", "श"), ("ch", "च"), ("kh", "ख"), ("gh", "घ"),
    ("jh", "झ"), ("th", "थ"), ("dh", "ध"), ("ph", "फ"), ("bh", "भ"),
    ("k", "क"), ("g", "ग"), ("c", "क"), ("j", "ज"), ("t", "त"), ("d", "द"), ("n", "न"),
    ("p", "प"), ("b", "ब"), ("m", "म"), ("y", "य"), ("r", "र"), ("l", "ल"), ("v", "व"),
    ("w", "व"), ("s", "स"), ("h", "ह"), ("f", "फ"), ("z", "ज़"), ("q", "क"), ("x", "क्स"),
]
# (spelling, letter used on its own, sign used after a consonant)
VOWELS = [
    ("aa", "आ", "ा"), ("ai", "ऐ", "ै"), ("au", "औ", "ौ"), ("ee", "ई", "ी"), ("ii", "ई", "ी"),
    ("oo", "ऊ", "ू"), ("uu", "ऊ", "ू"), ("a", "अ", ""), ("i", "इ", "ि"), ("u", "उ", "ु"),
    ("e", "ए", "े"), ("o", "ओ", "ो"),
]
VIRAMA = "्"  # joins two consonants, as in र्म


def _match(word, i, table):
    for entry in table:
        if word.startswith(entry[0], i):
            return entry
    return None


def spell_in_devanagari(word: str) -> str:
    """Spell one Hinglish word in Devanagari with simple rules."""
    w = word.lower()
    out, i, after_consonant = [], 0, False
    while i < len(w):
        vowel = _match(w, i, VOWELS)
        if vowel:
            spelling, alone, sign = vowel
            end = i + len(spelling) == len(w)
            if after_consonant:
                # Hindi names usually end in a long vowel: Sharma, Raju, Pinki.
                if end and spelling == "a":
                    sign = "ा"
                elif end and spelling == "i":
                    sign = "ी"
                elif end and spelling == "u":
                    sign = "ू"
                out.append(sign)
            else:
                out.append(alone)
            i += len(spelling)
            after_consonant = False
            continue
        consonant = _match(w, i, CONSONANTS)
        if not consonant:          # not a letter we know: keep it as it is
            out.append(w[i])
            i += 1
            after_consonant = False
            continue
        if after_consonant:        # two consonants in a row: join them
            out.append(VIRAMA)
        out.append(consonant[1])
        i += len(consonant[0])
        after_consonant = True
    return "".join(out)


def for_hindi_voice(text: str) -> str:
    """Rewrite every English-letter word in Devanagari, leaving the rest unchanged."""
    def convert(m):
        word = m.group(0)
        return WORDS.get(word.lower()) or spell_in_devanagari(word)
    return re.sub(r"[A-Za-z]+", convert, text)
