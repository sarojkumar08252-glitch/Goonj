"""Roman (Hinglish) -> Devanagari for names and everyday words.

Rule based, no model and no network. Roman spelling does not say where the short/long 'a' is, so the
rules are a best guess; COMMON (below) holds known names / words spelled correctly and wins over the rules.
Only runs of Latin letters are changed: digits, punctuation, Devanagari and [tags] / (style) markup stay as they are.
"""
import re

_CONS = [  # longest first
    ("chh", "छ"), ("ksh", "क्ष"), ("shh", "ष"), ("kh", "ख"), ("gh", "घ"), ("ch", "च"), ("jh", "झ"), ("th", "थ"),
    ("dh", "ध"), ("ph", "फ"), ("bh", "भ"), ("sh", "श"), ("gy", "ज्ञ"), ("ny", "न्य"),
    ("k", "क"), ("g", "ग"), ("c", "क"), ("j", "ज"), ("t", "त"), ("d", "द"), ("n", "न"), ("p", "प"), ("b", "ब"),
    ("m", "म"), ("y", "य"), ("r", "र"), ("l", "ल"), ("v", "व"), ("w", "व"), ("s", "स"), ("h", "ह"), ("f", "फ"),
    ("z", "ज़"), ("q", "क"), ("x", "क्स"),
]
_VOW = [  # (roman, independent, matra)
    ("aa", "आ", "ा"), ("ai", "ऐ", "ै"), ("au", "औ", "ौ"), ("ee", "ई", "ी"), ("ii", "ई", "ी"), ("oo", "ऊ", "ू"),
    ("uu", "ऊ", "ू"), ("ou", "औ", "ौ"), ("ea", "ी", "ी"),
    ("a", "अ", ""), ("i", "इ", "ि"), ("u", "उ", "ु"), ("e", "ए", "े"), ("o", "ओ", "ो"),
]
_HAL = "्"

COMMON = {
    "namaste": "नमस्ते", "ji": "जी", "hai": "है", "hain": "हैं", "mein": "में", "main": "मैं", "aap": "आप", "aur": "और",
    "ka": "का", "ki": "की", "ke": "के", "ko": "को", "se": "से", "par": "पर", "ho": "हो", "hum": "हम", "kya": "क्या",
    "abhinav": "अभिनव", "rohan": "रोहन", "aman": "अमन", "karan": "करण", "vikram": "विक्रम", "sahil": "साहिल", "neha": "नेहा",
    "pooja": "पूजा", "puja": "पूजा", "riya": "रिया", "kavya": "काव्या", "arjun": "अर्जुन", "ishaan": "ईशान", "ishan": "ईशान",
    "tanya": "तान्या", "mohit": "मोहित", "deepak": "दीपक", "sneha": "स्नेहा", "varun": "वरुण", "nikhil": "निखिल",
    "anjali": "अंजलि", "pranav": "प्रणव", "rahul": "राहुल", "simran": "सिमरन", "gaurav": "गौरव", "divya": "दिव्या",
    "harsh": "हर्ष", "meera": "मीरा", "yash": "यश", "kabir": "कबीर", "shreya": "श्रेया", "aditya": "आदित्य",
    "ananya": "अनन्या", "siddharth": "सिद्धार्थ", "prerna": "प्रेरणा", "vivek": "विवेक", "mansi": "मानसी", "ayush": "आयुष",
    "kritika": "कृतिका", "rajat": "रजत", "swati": "स्वाति", "naman": "नमन",
    "amit": "अमित", "sumit": "सुमित", "rohit": "रोहित", "sandeep": "संदीप", "priya": "प्रिया", "kavita": "कविता",
    "ankit": "अंकित", "ajay": "अजय", "vijay": "विजय", "sanjay": "संजय", "manoj": "मनोज", "suresh": "सुरेश", "ramesh": "रमेश",
    "mahesh": "महेश", "rakesh": "राकेश", "rajesh": "राजेश", "dinesh": "दिनेश", "nitesh": "नितेश", "mukesh": "मुकेश",
    "ravi": "रवि", "anil": "अनिल", "sunil": "सुनील", "ashok": "अशोक", "vinod": "विनोद", "pankaj": "पंकज", "pradeep": "प्रदीप",
    "deepika": "दीपिका", "sonam": "सोनम", "anita": "अनीता", "sunita": "सुनीता", "geeta": "गीता", "seema": "सीमा",
    "ritu": "ऋतु", "nisha": "निशा", "komal": "कोमल", "sakshi": "साक्षी", "shweta": "श्वेता", "pallavi": "पल्लवी",
    "aarav": "आरव", "arnav": "अर्नव", "dev": "देव", "krishna": "कृष्ण", "shiv": "शिव", "ram": "राम", "sita": "सीता",
    "saroj": "सरोज", "kumar": "कुमार", "singh": "सिंह", "sharma": "शर्मा", "verma": "वर्मा", "gupta": "गुप्ता",
    "yadav": "यादव", "patel": "पटेल", "mishra": "मिश्रा", "pandey": "पांडे", "tiwari": "तिवारी", "jain": "जैन",
}


def _word(w: str) -> str:
    low = w.lower()
    if low in COMMON:
        return COMMON[low]
    out: list[str] = []
    i, n = 0, len(low)
    after_cons = False   # the previous symbol is a consonant that has not got a vowel yet
    while i < n:
        for r, dev in _CONS:
            if low.startswith(r, i):
                if after_cons:
                    out.append(_HAL)   # consonant + consonant with no vowel in between: a conjunct (rj, ny, pr ...)
                out.append(dev)
                i += len(r)
                after_cons = True
                break
        else:
            for r, ind, mat in _VOW:
                if low.startswith(r, i):
                    last = i + len(r) >= n
                    if after_cons:
                        # word-final single 'a' after a consonant is the long aa (Priya, Neha); elsewhere the consonant's own 'a'
                        out.append("ा" if (r == "a" and last) else mat)
                    else:
                        out.append(ind)
                    i += len(r)
                    after_cons = False
                    break
            else:
                out.append(low[i])
                i += 1
                after_cons = False
    return "".join(out)


_LATIN = re.compile(r"[A-Za-z]+")
_MARKUP = re.compile(r"(\[[^\]]*\]|\([^)]*\)|\{[^}]*\})")


def to_devanagari(text: str) -> str:
    """Roman words -> Devanagari; script markup ([pause 0.5], (Excited)) is left untouched."""
    parts = _MARKUP.split(text)
    return "".join(p if i % 2 else _LATIN.sub(lambda m: _word(m.group(0)), p) for i, p in enumerate(parts))


def frame_name(text: str) -> str:
    """A bare short name sounds far better inside a sentence: 'Abhinav' -> 'नमस्ते Abhinav जी।'.
    Only for short inputs (up to 3 words, no sentence punctuation); everything else is returned unchanged."""
    t = text.strip()
    if not t or len(t) > 40 or len(t.split()) > 3 or re.search(r"[.!?।\[\](){}]", t):
        return text
    return f"नमस्ते {t} जी।"
