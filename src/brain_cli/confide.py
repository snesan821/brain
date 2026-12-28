"""Leave secrets out of a chat before any of it is written: passwords, codes, card numbers, keys and what was told in confidence.

redact.py knows the shapes of keys and hides them in notes. A chat needs more: people say "the garage opens with 5520" or
"between you and me". So here a whole sentence goes when it seems to hold a secret, a whole message (and its reply) when it
was told in confidence, and what a secret sentence said is taken out of the rest of the chat too. The rules rather leave out
a harmless sentence than keep a secret one. They know English, and they know wordings, not meanings: a secret that nothing in the words
gives away stays.
"""

import re
import unicodedata
from functools import lru_cache

from .redact import redact_shapes, redact_text, secrets

seen_before = lru_cache(maxsize=1 << 17)  # when a session goes on, its first messages are read again

LEFT_OUT = "[left out]"
HIDDEN = "\u00ad\u200b\u200c\u200d\u2060\ufeff"  # characters that nobody sees, such as a soft hyphen
LONG = 1000  # characters from which only the paragraph with a confidence is left out, and not the whole message
SENTENCES = re.compile(r"(?<=[.!?…])(?=\s)|(?<=[.!?…][\"'”’)])(?=\s)|(?=\n)")
DIGIT_WORDS = {word: str(number) for number, word in enumerate("zero one two three four five six seven eight nine".split())} | {"oh": "0", "double": ""}
SPELLED = re.compile(r"\b(?:(?:" + "|".join(DIGIT_WORDS) + r")\b[\s,-]*){3,}", re.I)
# Digits that belong together: 5520, 664 183 7, 31-07-22, 2-8-8-1
GROUP = re.compile(r"(?<![\w.,:/€$£-])\d(?:[ .,/#*-]{0,3}\d)*(?![\w])")
UNIT = re.compile(r"\s?(?:[€$£%°]|(?:mm|cm|m|km|kg|g|l|ml|inch|inches|feet|ft|miles?|euros?|dollars?|bucks?|pounds?|usd|eur|gbp|percent|years?|months?|weeks?|days?|hours?|"
                  r"minutes?|mins?|seconds?|am|pm|a\.m|p\.m|o'clock|people|lines?|times|pieces?|boxes|pages|watts?|volts?|degrees|items|users|files|tests|digits|characters|chars|letters)\b)", re.I)
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
CLOCK_OR_DAY = re.compile(rf"\b\d{{1,2}}[:.]\d\d\b(?![.-]?\d)|\b(?:19|20)\d\d-\d\d-\d\d\b|\b\d{{1,2}}(?:st|nd|rd|th)?\.? {MONTH}\b(?: \d{{4}})?|\b{MONTH}\.? \d{{1,2}}(?:st|nd|rd|th)?\b(?:,? \d{{4}})?", re.I)
QUOTED = re.compile(r"[\"“'‘`]([^\"”“`\n]{3,80})[\"”'’`]")
# A word that mixes letters with digits or signs, as passwords and tokens do; no address, no web page, no file
MIXED = re.compile(r"(?<![\w@./-])(?=[^\s]*[A-Za-z])(?=[^\s]*[\d!#$%^&*+=?~])(?![^\s]*(?:://|@\w+\.))[A-Za-z0-9!#$%^&*+=?~_@-]{5,}(?<![!?])")
CAPITAL = re.compile(r"\b[A-Z][a-zäöüß]{4,}_?\d{2,4}\b[!?$#%&*]?")  # Sunflower77: hardly ever anything but a password
SINGLY = re.compile(r"(?<![\d.,:/-])\d(?:(?:[ -]|, ?)\d){3,}(?![\d.,:/-]*\d)")  # 7 4 4 2: digits spelled out one by one
RANDOM = re.compile(r"(?<![\w/.-])(?=[\w-]*[a-z])(?=[\w-]*[A-Z])(?=[\w-]*\d)[A-Za-z0-9_-]{24,}(?![\w/.-])")

PAPERS = re.compile(r"\b(?:order|invoice|reference|ref|receipt|ticket|booking|policy|serial|batch|part|item)s?\s*(?:(?:number|no\.?|nr\.?)\s*,?\s*)?(?:(?:is|was)\s+|[:=]\s*)?#?\d[\d -]*", re.I)  # "order number 60417"
NUMBERED = re.compile(r"\b(?:order|invoice|reference|ref|receipt|ticket|booking|policy|serial|batch|part|item|model)s?\s*(?:(?:number|no\.?|nr\.?|id|code)\s*,?\s*)?(?:(?:is|was)\s+|[:=]\s*)?#?[A-Z][a-z]{4,}_?\d{2,4}\b", re.I)  # "order number is Tulip42"
PASSWORD = re.compile(r"\b(?:pass ?-?(?:word|phrase|code|key)s?|passwd|pwd|pw|(?:wi-?fi|wlan|network) key)\b", re.I)
IDLE = re.compile(r"\b(?:password manager|forgot|forget|lost|reset|how|policy|strong(?:er)?|expired?|recover)\b", re.I)  # about passwords in general
OTHER_CODES = re.compile(r"\b(?:zip|post(?:al|code)?|area|country|dress|source|error|status|exit|colou?r|product|discount|promo(?:tion)?|voucher|coupon|bar|qr|sort|item|article|project|"
                         r"cost|tax|booking|reservation|confirmation|tracking|airport|morse|genetic|building|swift|reference|ref|hex|order|ticket|invoice|department|dial(?:l)?ing|region|currency|language|"
                         r"(?<!one[ -])time|course|class|style|fabric|paint)[ -]?codes?\b|\bcodes? (?:of|review|base|path|block|snippet|example|line)s?\b", re.I)
CODE = re.compile(r"\b(?:codes?|(?:pick-?up|collection|access|entry|security|verification|login) (?:number|no)|pins?|pincodes?|combinations?|combo|cv[cv]2?|tans?|otp)\b", re.I)
PIN = re.compile(r"\bPIN\b|\b(?:pin|tan) ?(?:is|was|:|=|code|number|for)|\b(?:pin|tan)'s\b|\b(?:my|the|your|our|his|her|bank|card|phone|sim) (?:\w+ )?(?:pin|tan)\b", re.I)
CODE_WORD = re.compile(r"\b(?:code|safe|secret|magic) ?-?words?\b", re.I)
STRONG = re.compile(r"\b(?:key ?pad|pad ?lock|safe|alarm|vault|strongbox|lock ?box|disarm\w*|unlock\w*|turnstile|intercom)s?\b", re.I)
LOCK = re.compile(r"\b(?:key ?pad|pad ?lock|lock|safe|alarm|gate|locker|vault|door|garage|voice ?mail|intercom|sim|phone|laptop|tablet|screen|ipad|strongbox|lock ?box|badge|entry|buzzer|barrier|shed|cellar|turnstile)s?\b", re.I)
# a number that the sentence joins to the lock: "is 5520", "opens with 0815", "2-8-8-1 on the keypad"
JOINED = re.compile(r"(?:\b(?:is|was|to|with|by|enter|types?|punch|press|dial|use|takes?|access|on)|['’]s|[:=])\W*(?:now |still |just |set to |access )?\d|\d\W*(?:on the|as (?:a |the )?code|opens?|unlocks?|to (?:open|unlock|get in)|gets? you in|at the)\b", re.I)
OPENS = re.compile(r"\b(?:is|was|to|with|opens?|unlocks?|access|enter|types?|punch|press|dial|use|by|on the)\b|['’]s\b|[:=]", re.I)
CARD = re.compile(r"\b(?:cards?|visa|master ?card|amex|american express|maestro|credit|debit|discover)\b", re.I)
CARD_BACK = re.compile(r"\b(?:cv[cv]2?|security (?:code|number)|digits on the back|valid (?:until|thru|through|to)|expir\w*)\b", re.I)
LONG_NUMBER = re.compile(r"(?<![\d])\d(?:[ .-]?\d){12,18}(?![\d])")
KEY = re.compile(r"\b(?:(?:api|access|secret|licen[cs]e|activation|private|product|recovery|backup|encryption|wallet|ssh|master|webhook|account)[ -]?(?:key|token|secret|code)s?|tokens?|bearer|client[ _-]?secret|2fa|keys?|secrets?|licen[cs]e (?:number|no))\b|\bapi\s*[:=]", re.I)
# What only a key looks like: ABCDE-FGHIJ-KLMNO, abc123.def456.ghi789, or letters in jumbled case
KEY_SHAPE = re.compile(r"(?<![\w-])(?:[A-Z\d]{4,}(?:-[A-Z\d]{4,}){2,}|(?=\S*\d)\w{6,}(?:\.\w{6,}){2,}|(?=\w{14})(?:[a-z]{0,2}[A-Z]{1,3}){4,}[a-z]{0,2})(?![\w-])")
# A long number or a long word right behind its label: "Token 8834719920456", "API key violetmeadowlane", but not "API key management"
BEHIND_KEY = re.compile(r"\b(?:key|token|secret)\b\W{1,4}(?:(?:is|was)\s+)?(\d{8,})(?!\w)|\b(?:api|access|secret|private|client|auth) ?-?(?:key|token|secret)\W{1,4}"
                        r"(?![a-z]+(?:tion|ment|ing|ed|ity|ness|[ae]nce|[sy]|er|or|age|al|[ai]ble|ure|ware|ful|ward|where|[ai]nt|ic|ive)\W*$)([a-z]{12,})\W*$", re.I)
SEED = re.compile(r"\b(?:seed|recovery|mnemonic|backup) (?:phrase|words)\b", re.I)
LOGIN = re.compile(r"\b(?:log-?ins?|log in|sign-?in|credentials?|user ?names?|accounts?(?! (?:n|manager|ref))|online ?banking|access data)\b", re.I)
IT = re.compile(r"\s*(?:and |but |so |now |ok,? |well,? )?(?:it|that|this|they|these|those|the (?:new|old|other) one|new|old|now|for |before|again|first|then)\b|\s*\W?\d", re.I)
AFTER_NAME = re.compile(r"(?:\b(?:is|was|to|becomes?|now|with|from|use)\b|['’]s\b|[:=])\s+(?:now |still |just |set to |changed to |called )?[\"'“‘*_`]*([^\s\"'“”‘’*`,.;!?]{4,})", re.I)
PLAIN = frozenset("""still that this same your very changed written stored saved under something wrong known again going from with have been there here what when where which
 will would could should about after before because then than they them their just only really quite also into over some more most much many good fine okay back done easy hard long
 short gone lost never always ours mine yours keep keeps kept tell told open opens door gate safe alarm code card phone number called needed required needs stay stays make makes
 pretty terrible please thanks thank know knows think want wants like likes need today tomorrow tonight monday tuesday wednesday thursday friday saturday sunday week month year
 anyone anybody nobody someone somebody everyone people thing things time work home might must does doesn didn isn wasn aren don won can't cannot between yourself secret private
 confidence quiet mention help good-bye hello take give gave look looks left right first last next other another even ever little maybe sure let's lets come comes came went being
 were each both such those these while until since through anything everything nothing step big sorry hear heard sound sounds feel feels says said tomorrow's""".split())

CONFIDENCE = re.compile(r"""
    (?<!distance\ )(?<!difference\ )(?<!differences\ )(?<!space\ )(?<!meeting\ )(?<!split\ )(?<!agreement\ )\bbetween\ (?:you\ and\ me|us(?!\ (?:and|two\ and)\b)|ourselves|the\ two\ of\ us)\b
  | \b(?:do\ not|don['’]?t|never|not\ to|shouldn['’]?t|mustn['’]?t|can['’]?t(?!\ (?:say|share|speak|talk)\b)|cannot(?!\ (?:say|share|speak|talk)\b)|must\ not|may\ not|without|(?:trust|hope|sure|know|promise)\ (?:that\ )?you\ (?:won['’]?t|will\ not))\ (?:ever\ |please\ |you\ )?(?:tell(?:ing)?(?!\ me\b)|mention(?:ing)?|repeat|spread|pass|share|breathe|say|talk|speak)\b
        [^.!?\n]{0,40}\b(?:any(?:one|body)|some(?:one|body)|a\ (?:soul|word)|this|that|it|him|her|them|my|others|outside|around|about)\b
  | \b(?:keep|keeping|kept|treat|leave|stays?|staying|remains?)\ (?:this\ |it\ |that\ |all\ this\ |all\ that\ |the\ \w+\ |my\ \w+\ )?(?:just\ |strictly\ |only\ |here\ |a\ )*
        (?:to\ yourself|to\ ourselves|between|quiet|private|secret|confidential|under\ wraps|in\ this\ room|with\ you|with\ us|among\ us|that\ way)\b
  | \bwouldn['’]?t\ (?:tell|say|admit)\ (?:this|that|it)\ to\b | \bmortified\b | \bif\ (?:this|that|it)\ (?:ever\ )?(?:came|comes|got|gets)\ out\b
  | \b(?:nobody|no[ -]one)\ (?:else\ )?(?:should|must|may|can|needs?\ to|is\ to|has\ to|ought\ to)\ (?:ever\ )?(?:learn|know|hear|see|find|read|be\ told)\b
  | \bin\ (?:the\ )?(?:strict\w*\ |total\ |full\ |complete\ |absolute\ )?confidence\b(?!\ (?:and|in|that)\b) | \bin\ private\b | \bconfidential(?:ly)?\b | \boff\ the\ record\b | \bhush\b | \bunder\ wraps\b | \bfor\ your\ (?:ears|eyes)\ only\b
  | \b(?:nobody|no[ -]one|not\ even|none\ of\ (?:them|my\ \w+)|hardly\ anyone)\b[^.!?\n]{0,40}\b(?:knows?|suspects|heard|find\ out|told|aware)\b
  | \b(?:haven['’]?t|have\ not|hasn['’]?t|has\ not|never)\ (?:yet\ |even\ |dared\ to\ )?(?:told|tell)\ (?:any|some|my|him|her|them|our|a\ soul)
  | \b(?:doesn['’]?t|don['’]?t|does\ not|do\ not|mustn['’]?t|must\ not|can['’]?t|shouldn['’]?t|should\ not|may\ not)\ (?:know|suspect|find\ out|hear|learn)\b(?!\ (?:how|if|what|which|why|where|whether|when|much|the)\b)[^.!?\n]{0,20}(?:\ yet|\ about|\ any\ of|\ of\ it|\ this|\ that|\ it\b|[.!,;]|$)
  | \b(?:am|are|is|was|were|['’]m|['’]re|['’]s)\ not\ supposed\ to\ (?:tell|say|know|talk|mention)
  | \b(?:it|this|that)(?:['’]s|\ is|\ has\ to\ be|\ must\ be|\ should\ stay)\ (?:\w+\ )?(?:a\ |our\ |my\ |her\ |his\ |still\ |strictly\ )?(?:big\ |little\ )?(?:secret|private)\b(?!\ (?:school|garden|room|car|ingredient|recipe|weapon|company|lesson|house|property|road))
  | \b(?:shouldn['’]?t|should\ not)\ (?:really\ |actually\ |even\ )?(?:be\ )?(?:tell(?:ing)?|say(?:ing)?)\b | \bnot\ for\ your\ (?:notes|memory|records)\b
  | \bneed\ to\ (?:tell|confide)\ (?:some|any)(?:one|body)\b | \bconfid(?:e|ed|ing)\ in\b | \bonly\ you\ know\b | \byou(?:['’]re|\ are)\ the\ (?:only|first)\ (?:one|person)[^.!?\n]{0,30}\b(?:tell|told|know)
  | \b(?:nobody|no[ -]one|husband|wife|partner|boss|parents|mother|father|mum|mom|dad|brother|sister|son|daughter|kids|children|colleagues?|team|friends?|family|neighbou?rs?|he|she|they)\ (?:has|have|had|has\ got)\ (?:no|not\ the\ faintest|not\ the\ slightest)\ (?:idea|clue)\b
  | \b(?:is|are|was|['’]s)(?:\ not|n['’]?t)\ (?:meant\ )?for\ (?:any(?:one|body)|others|other\ (?:ears|eyes|people)|everybody|everyone|the\ others)\b | \bnot\ for\ (?:others|other\ (?:ears|eyes|people))\b
  | \b(?:leave|keep)\ (?:this|that|it|my\ name|me)\ out\ of\b | \bcan\ (?:i|you)\ (?:trust|confide|keep\ (?:a\ secret|something|this))\b | \btrust(?:ing)?\ you\ with\b | \b(?:only|just)\ telling\ you\b
  | \b(?:rather|prefer(?:\ that)?|hope|sure|want|make\ sure)\ (?:that\ )?(?:nobody|no[ -]one)\b | \b(?:not|n['’]t)\ (?:really\ )?want\ (?:any(?:one|body)|him|her|them|my\ \w+|the\ \w+|people|others)\ to\ (?:know|find\ out|hear|see|learn)
  | \bdiscreet(?:ly)?\b | \bnot\ a\ word\b | \b(?:goes?|go|going)\ no\ further\b | \bbehind\ (?:his|her|their|my\ \w+['’]s)\ backs?\b | \bwithout\ (?:him|her|them|my\ \w+|anyone)\ knowing\b
  | \bhid(?:e|ing|den)\ (?:this|that|it)\ from\b | (?:^|[.!?\n]\s*)(?:a\ |our\ |my\ |big\ |here['’]?s\ a\ )?secret\s*[:–—-]
  | \b(?:tell|told)\ (?:me|you|us)\ (?:this\ |that\ |it\ )?(?:as\ a\ secret|privately|secretly) | \bsecretly\b | \bmy\ lips\ are\b | \bswear\ (?:me\ )?to\ secrecy\b
""", re.I | re.X)
# "Don't store them", "no need to save those", "I'd rather you didn't keep it", "keep that out of your memory". What follows such words
# decides: "don't store them in the fridge" says where a thing belongs, "don't store them in your notes" is a wish about the notes.
NOTES = r"(?:your\s+(?:\w+\s+)?\w+|(?:the|any)\s+(?:memory|notes?|records?|chat|history)|memory|writing|paper|print|file|record|there|here)\b"
ELSEWHERE = rf"""(?!(?:\s+down)?\s+(?:(?:in|into|on|onto|to|at|by|with|for|from|as)\b(?!\s+(?:{NOTES}|me\b|now\b|all\b|any\s+(?:way|form|case)\b|(?:my|our)\s+name\b|later\b|next\s+time\b))
    | (?:yet|near|next|under|inside|outside|over|above|below|beside|behind|without|until|till|past|too|so|longer|together|apart|separately|open|closed|waiting|going|running|wet|dry|damp
    | hot|warm|cold|raw|loose|flat|upright|upside|indoors|outdoors|upstairs|downstairs|twice|overnight|unattended|unlocked|uncovered|full|empty|off|out|up|away|back|all|a|an|another
    | file|page|draft|version|document|branch|photo|picture|image)\b))"""
THEM = r"(?:any\s+of\s+|either\s+of\s+)?(?:this|that|it|them|these|those|both)\b(?:\s+(?:ones?|two|parts?|bits?|numbers?|codes?|names?|details?)\b)?"
KEEP = r"(?:stor(?:e|ing)|sav(?:e|ing)|not(?:e|ing)|writ(?:e|ing)|(?:keep|retain|record|remember|log|hold\s+on\s+to|hang\s+on\s+to)(?:ing)?|memori[sz](?:e|ing))"
KEPT = r"(?:stored|saved|noted|recorded|kept|retained|remembered|logged|written\s+down|memori[sz]ed)"
YOURS = r"(?:your\s+(?:\w+\s+)?(?:memory|notes?|records?|files?|logs?|history)|(?:the|any)\s+(?:memory|notes|records?))\b"
NOT_KEPT = re.compile(rf"""
    (?:(?<!\bi\ )(?<!\bwe\ )(?<!\bthey\ )\b(?:do\s+not|don['’]?t|never)|\b(?:(?:ask|asking|want|like|need|prefer|tell|telling|trust|beg)\s+you\s+not\s+to|(?:try|best|better|prefer|please)\s+not(?:\s+to)?
      | refrain\s+from|avoid|needn['’]?t|need\s+not|no\s+need\s+to|must\s+not|mustn['’]?t|should\s+not|shouldn['’]?t|(?:can|could|will|would)\s+you\s+(?:please\s+)?not
      | (?:rather|sooner|prefer(?:\s+it)?(?:\s+if)?|wish|(?:appreciate\s+it|glad|happy|grateful|better|best|good)\s+if)\s+(?:that\s+)?you\s+(?:did\s+not|didn['’]?t|do\s+not|don['’]?t|would\s+not|wouldn['’]?t|not)))\s+
      (?:ever\s+|please\s+|you\s+|be\s+|go\s+|actually\s+|just\s+)*(?:{KEEP}\s+(?:down\b|{THEM}{ELSEWHERE})|put\s+{THEM}\s+(?:down\b|(?:in|into|on|to)\s+{NOTES}))
  | \b(?:this|that|it|they|these|those)\s+(?:is|are|should|must|may|can|need)(?:\s+not|n['’]?t|not)\s+(?:to\s+)?(?:be\s+)?{KEPT}{ELSEWHERE}
  | \b(?:not|nothing)\s+(?:something\s+|one\s+|a\s+thing\s+|anything\s+)?(?:to\s+(?:store|save|keep|record|note|remember|write\s+down)\b(?=\s*(?:[.,;!?)]|$|please\b))|for\s+{YOURS})
  | \b(?:keep|leave)\s+(?:{THEM}|(?:my|the)\s+\w+)\s+(?:out\s+of|off)\s+{YOURS} | \b(?:stays?|staying)\s+(?:out\s+of|off)\s+{YOURS}
  | \b(?:skip|omit|drop|leave\s+out)\s+{THEM}\s+(?:in|from)\s+{YOURS} | \b(?:delete|erase|forget)\s+{THEM}\s+(?:right\s+|straight\s+|directly\s+)?(?:after\s+(?:this|the|our)\s+(?:chat|conversation|session|talk)\b|after(?:wards?)?\s*(?=[.,;!?)]|$)
      | (?:when|once)\s+(?:we|you)(?:['’]re|\s+are|['’]ve|\s+have)\s+(?:done|finished))
  | \bno\s+(?:record|notes?|trace)\s+of\s+{THEM}
  | \b(?:none|nothing)\s+of\s+(?:this|that|it|them|these|those)\s+(?:goes|belongs|should\s+(?:go|be|stand)|is\s+(?:to\s+go|for)|gets?)\s+(?:in|into|on|to)?\s*{YOURS}
""", re.I | re.X)
# The assistant agreed: "I won't save those." Then the message before it goes, however the wish was worded.
AGREED = re.compile(rf"^(?!.*(?:\b(?:yet|if|unless|until|till|before|without)\b|\?\s*$)).*\b(?:i\s+won['’]?t|i\s+will\s+not|i['’]ll\s+not|i\s+shan['’]?t)\s+(?:be\s+)?(?:{KEEP}|{KEPT})\s+(?:down\b|{THEM}{ELSEWHERE}(?=\s*(?:[.!)]|$|either\b|anywhere\s*[.!]|(?:in|to)\s+{YOURS})))", re.I | re.X | re.S)
# "Forget what I said about X", "please delete everything I told you", "erase that from your memory"; not "remove the function I mentioned"
SAID = r"(?:said|told|mentioned|wrote|tell|say)"
FORGET = re.compile(rf"\bforget\b (?:(?:about |please |again )?(?:what|everything|anything|all|that|whatever|the \w+(?: \w+)?)\b[^.!?,;\n]{{0,40}}\b(?:{SAID}|about|know|with)\b|(?:that )?i (?:ever |just )?{SAID}\b)[^.!?,;\n]*"
                    rf"|\b(?:forget|delete|erase|remove|scrub|wipe|strike) (?:(?:about |please |again )?(?:what|everything|anything|all|that|those|whatever|the (?:things?|parts?|bits?|messages?|names?|numbers?))\b[^.!?,;\n]{{0,60}}\bi (?:ever |just )?{SAID}\b|[^.!?,;\n]{{0,60}}\bfrom your (?:memory|notes|records)\b)[^.!?,;\n]*"
                    rf"|\b(?:forget|delete|erase|remove|strike) my (?:last|previous) message\b(?=\W*(?:(?:please|now|thanks|thank you|ok|okay)\W*)*$)"
                    rf"|(?<!\bi )(?<!\bwe )(?<!\bthey )(?<!\byou )(?:don['’]?t|do not|never) (?:store|save|note|write|keep|record|log) (?:down )?(?:what|anything|everything) i (?:ever |just )?{SAID}\b[^.!?,;\n]*", re.I)
# With these words before it the request is one: "please", "no, sorry", "can you", or one word and a comma. Behind any others it may be a report or a condition.
ASKED = re.compile(r"\W*(?:[^\W\d_]+,\W+)?(?:(?:please|kindly|just|no|yes|ok|okay|oh|hey|well|hmm|actually|sorry|wait|and|but|so|then|now|also|again|claude|never ?mind|go ahead and|let['’]?s|you (?:can|should|may)|(?:can|could|would) you"
                   r"|i(?:['’]?d| would)? (?:want|like|need|prefer) you to)\W+)*", re.I)
QUESTION = re.compile(r"^\W*(?:\w+\W+){0,3}?(?:can|could|would|will) (?:you|we)\b|\b(?:ok|okay|please|alright|right|(?:will|would|could|can) you)\W*$", re.I)  # that asks for something
QUOTES = re.compile(r"\"[^\"\n]*\"|[“„][^“”\n]*[“”]|«[^»\n]*»|`[^`\n]*`|(?<!\w)['‘](?:[^'’\n]|['’](?=\w))+['’](?!\w)|^[ \t]*>.*$", re.M)
# "Don't delete what I said", "it's not confidential", "I never said don't store that"
DENIED = re.compile(r"(?:\b\w+n['’]t|\b(?:dont|cannot|not|never|no need|without|instead of))\s+(?:(?!and\b|but\b|please\b|just\b)\w+\s+){0,5}?(?:forget|delet(?:e|ing)|eras(?:e|ing)|remov(?:e|ing)|scrub|wipe|strike)\b[^.!?;\n]*"
                    r"|(?:n['’]t|\b(?:not|never|no|dont))\s+(?:(?:really|at|all|an?|any|that|such|just|only|exactly|meant|to|be|stay|kept|strictly|big|have|need|needs|longer|it|them|these|keep(?:\s+this)?|supposed|super|very)\s+){0,5}"
                    r"(?:secret|confidential(?:ly)?|private|in confidence|off the record|between (?:us|you and me)|to yourself|quiet|under wraps)\b"
                    r"|\b(?:did(?:\s+not|n['’]?t)\s+(?:say|mean|ask)|never\s+(?:said|meant|asked)|not\s+(?:saying|asking))\s+(?:(?:that|you|to|for)\s+)*(?:not|do|don['’]?t|never|keep|it)\b[^.!?;\n]*", re.I)
# "She told me not to save it", "the server must not store that"
REPORTED = re.compile(r"\b(?:said|says?|saying|told|tells|asked|asks|wrote|writes|meant|means|replied)\b|^\W*(?!please\b)[^\W\d]+:|\bif i\b|^\W*(?:so )?you do(?: not|n['’]?t)\b|\b(?:we|he|she|they|the (?:\w+ )?\w+) (?:should|must|need|do|does)(?: not|n['’]?t)\b", re.I)
KEEP_IT = re.compile(r"(?:^|[,;:–—-]\s*|\b(?:no|mind|actually|thought|but|rather|please|just|can)\s+)(?:keep (?:it|that|this|them|everything|my (?:last )?message)|leave (?:it|that|this|them) (?:in|there))"
                     r"(?: (?:in|there|after all|please|anyway|then|now))*\W*$", re.I)
# "Forget that." can also mean "never mind"
PERHAPS = re.compile(r"\W*(?:(?:please|just|ok|okay|no|actually|and|oh|sorry)\W+)*(?:forget|delete|erase|strike|scratch|take|ignore) (?:about )?(?:that|this|it|everything|all of (?:that|this|it)|(?:this|our) (?:chat|conversation)|my (?:last|previous) message)"
                     r"(?: back)?(?:\W+(?:please|again|now))*\W*", re.I)
WISHING = frozenset("""forget delete erase remove scrub wipe strike please again just ever said told mentioned wrote tell say about from your the memory notes records
 i you me my our we and or what that this it everything anything all whatever have had ve to of on a an
 last previous message sentence thing things don t do not never store storing save saving note noting write writing keep keeping record remember log down""".split())  # every other word names what is meant
# "Can you keep a secret?", "Nobody knows why.": about what comes next, or no wish at all, so they say nothing sure about the message before
NOT_BACK = re.compile(r"\bcan (?:i|you) (?:trust|confide|keep (?:a secret|something))|\b(?:need|want|have) to (?:tell|confide)|\b(?:now|next|following|going to|about to|tell(?:ing)? you)\b|(?::|\.\.\.|…)\s*$"
                      r"|^\W*(?:off the record|in (?:strict )?confidence|confidential(?:ly)?|secretly|in private)\W*$|\b(?:knows|suspects|heard|aware|idea|clue)\b"
                      r"|\b(?:does|do|has|have)(?:n['’]?t| not) (?:know|suspect|told|heard|learn)", re.I)
HUSHED_REPLY = re.compile(r"\b(?:your secret stays|secret is safe|stays? between us|keep (?:it|this|that) between us)\b|(?:^\W*|[.!,]\s*|\bi )(?:won['’]?t|will not) (?:tell|mention|repeat|share) (?:it|this|that|any)\b", re.I)


CALLING = re.compile(r"phone|call|ring|text|reach|whatsapp|fax|message", re.I)
IS, NOUN = re.compile(r"\b(?:is|was)\b|[:=]|['’]s\b", re.I), re.compile(r"(?:\b(?:the|an?|this|that|my|your|our|his|her|their|for|each|every)|['’]s)\s+$", re.I)
SECRET_WORD = re.compile(rf"{PASSWORD.pattern}|{CODE.pattern}|{CODE_WORD.pattern}|{CARD.pattern}|{KEY.pattern}|\b(?:social security|ssn|opens?|unlock\w*|lock|key ?pad|enter|type|punch|press)\b", re.I)
TELEPHONE = re.compile(r"\b(?P<call>phones?|telephone|tel|mobile|cell(?:phone)?|handy|land ?line|hot ?line|extension|number|line|call|ring|text|reach|whatsapp|fax|message|(?:is|are)\s+on)\b"
                       r"(?P<between>[^\d;\n]{0,60}?)(?P<number>(?<!\w)\+?\(?\d(?:[ ()./-]{0,2}\d){6,14})(?!\w)", re.I)


def unquoted(text):
    """The text without quotes that hold a wish and nothing else, and without the wishes that it denies."""
    def quote(found):
        rest = found.group()
        for wish in (CONFIDENCE, NOT_KEPT, FORGET, AGREED):
            rest = wish.sub(" ", rest)
        return " " if rest != found.group() and set(plain_words(rest)) <= WISHING else found.group()

    return DENIED.sub(" ", QUOTES.sub(quote, text))


@seen_before
def wished(text):
    """What of a text can ask to take something back: no question that only asks, no other people's wishes, and nothing if it ends with "keep it"."""
    parts = sentences(unquoted(text))
    if any(map(KEEP_IT.search, parts)):
        return ""
    return "".join(part for part in parts if (not part.endswith("?") or QUESTION.search(part)) and (FORGET.search(part) or not (REPORTED.search(part) and NOT_KEPT.search(part))))


@seen_before
def private(text):
    """Whether the person says that something is not for others, or not to be kept."""
    return CONFIDENCE.search(unquoted(text)) or NOT_KEPT.search(wished(text))


def sentences(text):
    return [part for part in SENTENCES.split(text) if part]


def spoken_digits(text):
    """The text with digits for runs of three or more digit words: "four seven one one" is 4 7 1 1, and so is "4, then 7, then 1, then 1"."""
    text = re.sub(r"(?<=\d),? (?:and )?then (?=\d\b)", " ", text, flags=re.I)
    return SPELLED.sub(lambda run: " ".join(DIGIT_WORDS[word.lower()] for word in re.findall(r"[a-z]+", run.group(), re.I)) + " ", text)


def numbers(text, least=3):
    """Runs of digits that can be a code: not a clock time, a day, an amount or a measure."""
    text = CLOCK_OR_DAY.sub(" ~ ", spoken_digits(text))
    out = []
    for found in GROUP.finditer(text):
        digits = re.sub(r"\D", "", found.group())
        if len(digits) >= least and not UNIT.match(text, found.end()):
            out.append(digits)
    return out


def without_telephones(text):
    """The text without telephone numbers: seven digits or more behind "phone", "call", "mobile" and the like, unless the words before
    them speak of a code. "Her phone is 555-0187" goes; "the code for her phone is 555-0187" and "her phone opens with 2580" stay."""
    def number(found):
        before = text[max(0, text.rfind("\n", 0, found.start()), text.rfind(";", 0, found.start())):found.start()][-300:]
        calls = CALLING.fullmatch(found["call"]) and not IS.search(found["between"]) and not NOUN.search(before)
        # "for the gate code call 555-0187" names whom to call, "the code for the call is 884 201 553" a code
        if SECRET_WORD.search(found["between"]) or not calls and SECRET_WORD.search(before):
            return found.group()
        return f"{found['call']}{found['between']}~"

    return TELEPHONE.sub(number, text)


def turns_of_a_lock(text):
    """"18 right, 42 left, 9 right" or "18-42-9"."""
    found = re.findall(r"\b\d{1,2}\b(?=\s*(?:to the )?(?:right|left|clockwise|anti|counter))", text, re.I)
    return ["".join(found)] if len(found) > 1 else []


def luhn(digits):
    doubled = [int(digit) * (2 if place % 2 else 1) for place, digit in enumerate(reversed(digits))]
    return sum(value - 9 if value > 9 else value for value in doubled) % 10 == 0


def mixed(text):
    return [word for word in MIXED.findall(text) if re.search(r"\d|\w[!#$%^&*+=?~@]\w", word) and not CLOCK_OR_DAY.search(word)]


# "API key = X", "my access token is X", "| password | X |": a value that only its label gives away. After a plain "is" it has to look like a value.
LABEL = re.compile(r"(?<![A-Za-z0-9])(?P<owner>(?:my|our|your|his|her|their|the)\s+(?:\w+\s+){0,2}?)?(?P<name>pass ?-?(?:word|phrase|code)s?|passwd|pwd|pw|pins?|otp|cv[cv]2?|seed(?: phrase)?"
                   r"|(?P<kind>(?:api|access|secret|private|auth\w*|bearer|refresh|session|deploy|webhook|encryption|signing|recovery|backup|licen[cs]e|activation|account|client|bot|personal)[ _-]*)+(?:key|token|secret|code)s?|tokens?|secrets?)"
                   r"(?![A-Za-z0-9])[\"'`*_)]{0,3}(?:\s+(?:for|of|to|on|at|from|in|you|we|i|they)\s+(?:[^\s:=|]+\s+){1,4}?)?\s*"
                   r"(?:(?P<sign>(?:(?:is|was)\s*)?(?:=>|->|→|:=|[:=|]))|(?P<is>(?:is|was|becomes?|became|changed\s+to|set\s+to|reset\s+to)(?:\s+(?:now|still|just|currently|set\s+to|changed\s+to))?)(?=\s)|['’]s(?=\s))[*_]{0,3}\s*"
                   r"[\"'`*_“‘(<]{0,3}(?P<value>[^\s\"'`“”‘’]+)", re.I)
# What stands there and is none: a state, a type, a call, a variable, a placeholder
NO_VALUE = re.compile(r"(?:\w+(?:ed|ing|able|ible|ful|less)|wrong|right|correct|incorrect|valid|invalid|broken|missing|empty|blank|bad|weak|strong|safe|unsafe|old|new|ready|free|public|private|local|active|dead|fine|okay|ok|unset|unknown|optional"
                      r"|string|str|int|bool\w*|number|none|null|nil|true|false|undefined|any|object|bytes|text|varchar|char|a|an|in|on|at|to|of|for|by|as|if|or|and|the|my|your|his|her|our|it|its|not|no|yes|only|too|also|due|per|via|up|out|off"
                      r"|x{3,}|\*+|\.{2,}|-+|\[.*|\{.*|<.*|\$.*|%.*|.*\(.*|.*\benv\b.*|(?:os|self|config|settings|process|args|req|request|response|data|user)\..*)", re.I)

STATE = re.compile(r"(?:stor|sav|expir|revok|disabl|enabl|rotat|requir)ed|missing|string", re.I)

AWAITS = re.compile(r"\b(?:pass ?-?(?:word|phrase|code)|passwd|pwd|pin|otp|(?:api|access|secret|private|recovery|licen[cs]e|activation|auth\w*|client)[ _-]?(?:key|token|secret|code)|token|seed(?: phrase)?)s?"
                    r"(?:\s+(?:for|of|to|on|at|from)\s+[^:=?!.]{1,40})?[\"'`*_)]{0,3}\s*(?:[:=]|\b(?:is|was)\b\s*[:=]?)[\"'`*_]{0,3}\s*$", re.I)  # the value stands on the next line


def labelled(sentence):
    """The values that follow a label such as "API key" in a sentence."""
    out = []
    for found in LABEL.finditer(sentence):
        value = found["value"].rstrip(".,;:!?)]}>*_|\\")
        digits, name = re.sub(r"\D", "", value), found["name"].lower()
        if re.fullmatch(r"pins?|otp|cv[cv]2?", name):  # a pin can also be a needle, or a leg of a chip
            most = re.match(r"\d[\d -]*", sentence[found.start("value"):])
            digits = re.sub(r"\D", "", most[0]) if most else digits
            if len(digits) > 1 and (found["owner"] or found["name"].isupper() or len(digits) > 3) and not UNIT.match(sentence, found.start("value") + len(most[0].rstrip() if most else value)):
                out.append(digits)
            elif found["sign"] and re.search(r"\d", value) and len(value) > 3:
                out.append(value)
            continue
        # "My API key is spring.", "Token: red", 'my key is "short"': alone behind its label, or in quotes, an ordinary word is a value too.
        quoted = sentence[found.start("value") - 1] in "\"'`“‘"
        mine = found["sign"] or quoted or (found["owner"] or "").lower().startswith(("my ", "our "))
        if (found["kind"] or name == "token") and mine and re.fullmatch(r"[A-Za-z]{3,}", value) and not sentence[found.end("value"):].strip(" .!?'\"”’`"):
            if quoted or not STATE.fullmatch(value) and (not NO_VALUE.fullmatch(value) or value.lower().endswith(("ed", "ing"))):
                out.append(value)
                continue
        if len(value) < 4 or value.lower() in PLAIN or NO_VALUE.fullmatch(value):
            continue
        if not found["sign"] and re.fullmatch(r"tokens?|secrets?|seed", name) and not mixed(value):  # "the token is brass"
            continue
        rest = sentence[found.end("value"):]
        if not found["sign"] and not re.search(r"\d|[A-Z_]", value) and re.match(r"[ \t]+(?!and\b|but\b|for\b|or\b|on\b|now\b|so\b|since\b|today\b|yesterday\b|please\b|if\b|because\b)[a-z]", rest) and not PASSWORD.fullmatch(name):
            continue  # "the API key is probably somewhere"
        out.append(value)
    return out


@seen_before
def held(sentence, near=""):
    """What a sentence holds that nobody else should read, as a list of values; None when it holds nothing of the kind.

    near: "sentence" or "message" when the one before it spoke of a password or a code, "password", "value" or "key" when it was a label. An empty list says: a secret, but no value to look for.
    """
    sentence = re.sub(r"(?<=[A-Za-z])([:=#])(?=\d)", r"\1 ", sentence)  # "PIN:1234"
    sentence = re.sub(r"(?<!my )(?<!the )(?<!your )\bpin(?= (?:the|this|that|these|it|them|all|every|our) (?:[\w-]+ ){0,3}(?:to|at)\b)", "fix", sentence, flags=re.I)  # "pin the version to 1.4.2"
    if near == "password":  # whatever word stands on the line after "My password is:"
        value = sentence.split()[0].strip(".,;:!?\"'`*_“”‘’")
        return [value] if value.lower() not in PLAIN else []
    if near == "key":  # a key alone on the line after "Stripe key"; any other sentence there is read like the rest
        near, word = "", sentence.strip(" \t\n>-*`\"'“”.")
        if " " not in word and (KEY_SHAPE.fullmatch(word) or re.fullmatch("[0-9]{10,}", word) or any(len(part) >= 16 and len(re.findall(r"\d", part)) > 1 for part in mixed(word))):
            return [word]
        if IT.match(sentence) and (found := [part for part in mixed(sentence) if len(part) >= 8 and re.search(r"\d", part)] + KEY_SHAPE.findall(sentence)):
            return found
    if near == "value" and (found := re.fullmatch(r"[\s>]*[-*]?\s*[\"'`*_“‘]{0,3}(\S+(?: [a-z]+){0,7}?)[\"'`*_”’]{0,3}[.!]?\s*", sentence)) and re.search(r"\w{3}|\d\d", found[1]):
        value = found[1].rstrip(".,;!?")
        if value.lower() not in PLAIN and not NO_VALUE.fullmatch(value) and not (value.istitle() and value.lower()[-1:] == "s"):
            return [value]
    if found := labelled(sentence):
        return found
    sentence = without_telephones(sentence)
    values = [re.sub(r"\D", "", found.group()) for found in LONG_NUMBER.finditer(sentence)]
    cards = [digits for digits in values if CARD.search(sentence) or luhn(digits)]
    named = [word for word in AFTER_NAME.findall(sentence) if word.lower() not in PLAIN]
    codes = numbers(sentence) + turns_of_a_lock(sentence)
    quoted = [inside for inside in QUOTED.findall(sentence)]
    if cards or CARD_BACK.search(sentence) and (codes or re.search(r"\b\d\d ?/ ?\d\d\b", sentence)):
        return cards + codes
    if found := RANDOM.findall(sentence) + CAPITAL.findall(NUMBERED.sub(" ", sentence)):
        return found
    if found := [re.sub(r"\D", "", run) for run in SINGLY.findall(spoken_digits(sentence))]:
        return found
    if re.search(r"\b(?:security|secret) (?:question|answer)|\bmaiden name\b", sentence, re.I) and named:
        return named
    if re.search(r"\bsocial security\b|\bSSN\b", sentence) and codes:
        return codes
    if PASSWORD.search(sentence):
        if codes or quoted or mixed(sentence):
            return codes + quoted + mixed(sentence) + named
        if not IDLE.search(sentence) or re.search(r"\bpass\w* (?:is|was)\b|[:=]", sentence, re.I):
            return named
        return None
    if SEED.search(sentence):
        return named
    if CODE_WORD.search(sentence) and OPENS.search(sentence):
        return codes + quoted + named
    rest = OTHER_CODES.sub(" ", sentence)
    if (CODE.search(rest) if not re.search(r"\b(?:pin|tan)s?\b", rest, re.I) else PIN.search(rest)) or re.search(r"\bcodes?\b", rest, re.I):
        found = codes + quoted + mixed(rest)
        if found or LOCK.search(rest) and re.search(r"\b(?:is|was)\b|['’]s\b|[:=]", rest):
            return found + named * bool(LOCK.search(rest))
    if codes and re.search(r"\b(?:opens?|unlocks?|(?:get|gets|let|lets) (?:you |me |us |him |her |them )?in)\b[^.!?\d]{0,20}\b(?:with|by|using|on)\W*\d{3}", spoken_digits(sentence), re.I):
        return codes
    if (STRONG.search(sentence) or LOCK.search(sentence) and OPENS.search(sentence)) and rest == sentence:
        spoken = CLOCK_OR_DAY.sub(" ~ ", spoken_digits(sentence))
        inside = PAPERS.sub(" ", re.sub(r"\b(?:number|no\.?|nr\.?|room|gate|street|house|floor|unit|track|line|platform|model|article|costs?|for|at|extension|phone|call)\s*#?\d[\d ]*", " ", spoken, flags=re.I))
        found = numbers(inside)
        if found and (JOINED.search(inside) or STRONG.search(sentence)) and (STRONG.search(sentence) or re.search(r"\d[ #*-]+\d", inside) or any(len(digits) > 3 for digits in found)):
            return found
    if KEY.search(sentence):
        found = [word for word in mixed(sentence) if len(word) >= 8] + KEY_SHAPE.findall(sentence) + [one or other for one, other in BEHIND_KEY.findall(sentence)]
        found += re.findall(r"(?<![\w./-])(?=[\w.-]*[a-z])(?=[\w.-]*[A-Z])(?=[\w.-]*\d)[\w-]+(?:\.[\w-]+)+(?!\w)", sentence)
        if found:
            return found
    if found := re.search(r"\bbearer\s+([^\s\"'`]{12,})|\b(?:wi-?fi|wlan)\s*(?:\bis\b|[:=])\s*([^\s\"'`]*\d[^\s\"'`]*)", sentence, re.I):
        value = (found[1] or found[2]).rstrip(".,;!?")
        if len(value) > 5 and not NO_VALUE.fullmatch(value):
            return [value]
    if found := re.search(r"\bkey\s*[:=]\s*[\"'`]?([\w-]{12,})[\"'`]?[.!]?\s*$", sentence, re.I):  # "use this key: X"
        return [found[1]]
    if LOGIN.search(sentence):
        found = [word for word in mixed(sentence) if len(word) >= 6]
        if found:
            return found
    if near and len(sentence) < 160 and (codes or quoted or mixed(sentence)) and (IT.match(sentence) or near == "message" and len(sentence) < 40):
        return codes + quoted + mixed(sentence)
    return None


@seen_before
def speaks_of_one(sentence):
    """Whether it names a password, a code or a lock at all, so that the value may stand in the next sentence."""
    rest = OTHER_CODES.sub(" ", sentence)
    return bool(PASSWORD.search(rest) and not IDLE.search(rest) or CODE_WORD.search(rest) or PIN.search(rest) or re.search(r"\b(?:codes?|combination|combo|keypad|cv[cv]|token|api key|credentials)\b", rest, re.I))


@seen_before
def content(text):
    """Words of a text that say what it is about, shortened to their beginning."""
    return {word.lower()[:6] for word in re.findall(r"[^\W\d_]{4,}", text) if word.lower() not in PLAIN}


def says_again(sentence, values):
    """Whether a sentence repeats a secret: a number in whatever spacing, or a word."""
    text = spoken_digits(sentence)
    groups = [re.sub(r"\D", "", found.group()) for found in re.finditer(r"\d(?:[\s.,/#*-]{0,3}\d)*", text)]
    lower = sentence.lower()
    for value in values:
        digits = re.sub(r"\D", "", value) if not re.search(r"[A-Za-z]", value) else ""
        if len(digits) >= 2:
            if any(digits == group or len(digits) >= 4 and digits in group for group in groups):
                return True
        elif len(value) >= 4 and re.search(rf"(?<!\w){re.escape(value.lower())}(?!\w)", lower):
            return True
    return False


def bare(text, most=6):
    """Whether it is only a wish such as "Please don't tell anyone.", without the thing itself. most: how many other words are too many."""
    if not private(text) or any(not private(part) and len(content(part)) > 1 for part in sentences(text)) or numbers(text):
        return False
    return len(content(text)) < 6 and len(beside(text)) < most


def beside(text):
    """What a message is about besides its wish."""
    return content(NOT_KEPT.sub(" ", CONFIDENCE.sub(" ", text))) - {"down", "anywhe", "seriou", "kindly", "inform", "messag", "notes", "memory", "record", "histor", "actual"}


def plain_words(text, word=r"[^\W_]+"):
    text = re.sub(f"[{HIDDEN}]", "", unicodedata.normalize("NFC", text))
    return re.findall(word, text.lower())


def request(text):
    """What a text asks to forget: a match of FORGET, None if it asks for nothing of the kind, and False if that is not sure."""
    for part in sentences(wished(text)):
        if found := FORGET.search(part):
            return bool(ASKED.fullmatch(part[:found.start()])) and found
    return None


def named(text):
    """The words with which "forget what I said about X" names X, or None if the message is no such request."""
    if not (found := request(text)):
        return None
    asked = re.sub(r"\bfrom (?:your|the) (?:memory|notes|records)\b", " ", found.group(), flags=re.I)
    if about := re.search(rf"\babout\b(?!.*\b{SAID}\b)(.*)", asked, re.I | re.S):
        return set(plain_words(about[1])) - {"the", "my", "our", "a", "an", "that", "this", "it", "and", "or", "please", "again"}
    return set(plain_words(asked)) - WISHING


def takes_back(text, said):
    """Whether a message takes back the one before it: True, None for no, and False when it may mean another one.

    said: that message and its replies. "Don't store that" and "forget what I just said" mean it; "forget what I said about Ann" only if
    Ann is in it. What is meant otherwise is a guess, and a guess removes nothing.
    """
    wish = wished(text)
    if re.search(r":[ \t]*\n", text) and (request(text) or NOT_KEPT.search(wish)):  # "Her mail:", and what she wrote under it
        return False
    if bare(text) and NOT_BACK.search(text):
        return False
    if bare(wish):
        about = beside(wish)
        return True if about <= content(said) else False if len(about) < 3 else None  # more words are a thing of their own
    if (names := named(text)) is None:
        if NOT_KEPT.search(unquoted(text)) and not NOT_KEPT.search(wish):  # "She said don't store that": whose wish it is stays open
            return False
        first = next(iter(sentences(wish)), "")  # "Don't store that. How do I mend a tap?"
        return False if request(text) is False or NOT_KEPT.search(first) and not beside(first) or PERHAPS.fullmatch(wish) else None
    return names <= set(plain_words(said)) if names else not re.search(r"\b(?:everything|anything|all|whatever)\b", request(text).group(), re.I)


def clean(turns, tails=None):
    """The turns of a chat without what should not be kept, how many places were left out, and how many wishes were not clear.

    turns: [(who, text), ...]. In the answer a turn that was left out as a whole is None, so that places stay the same.
    tails: place -> (whether a long message is private, the parts of it that are not kept but can say what is a secret).
    """
    said, turns, tails = turns, [(who, redact_shapes(text)) for who, text in turns], tails or {}
    out, left, values, unclear = [text for _, text in turns], 0, [], 0
    for _, raw in said:  # what redact.py hides must not stand elsewhere, such as in the reply
        values += [raw[first:last] for first, last in secrets(raw) if last - first > 3 and re.search(r"\d|[^\w\s]", raw[first:last])]

    # First whole messages that were told in confidence or taken back, with the replies to them. A wish reaches the message before it, no further.
    gone, hushed, before = set(), set(), None

    def drop(index):
        gone.add(index)
        while index + 1 < len(turns) and turns[index + 1][0] != "user":  # a reply can be several messages
            index += 1
            gone.add(index)

    for place, (who, text) in enumerate(turns):
        if who != "user":
            if before is not None and any(HUSHED_REPLY.search(part) or AGREED.search(part) for part in sentences(unquoted(text))):
                drop(before)
            continue
        last, before = before, place
        back = None if last is None else takes_back(text, "\n".join(words for _, words in turns[last:place]))
        following = next((words for who, words in turns[place + 1:] if who == "user"), "") if back else ""
        if KEEP_IT.search(following) and content(KEEP_IT.sub(" ", following)) <= {"mind", "second", "though", "actual"}:
            continue  # "Don't store that." - "Never mind, keep it."
        unclear += back is False
        if back:
            drop(last)
            if names := named(text):  # the name stands further up too, and that stays
                unclear += any(names <= set(plain_words(words)) for index, (_, words) in enumerate(turns[:last]) if index not in gone)
            rest = "".join(part for part in sentences(text) if not FORGET.search(part) and not private(part)).strip()
            if "?" not in rest and len(content(rest)) < 3:
                drop(place)
            else:
                turns[place], out[place], left = (who, rest), rest, left + 1
            continue
        if place in tails and tails[place][0]:
            drop(place)
        elif not private(text):
            continue
        elif len(text) > LONG and not any(bare(part, 2) for part in re.split(r"\n\s*\n", text)):  # a page of text with one such line: the paragraph goes, not the page
            parts = re.split(r"(\n\s*\n|\n(?=\s*(?:[-*]|\d+[.)])\s))", text)
            told = [part for part in parts if private(part)]
            if sum(map(len, told)) < len(text) / 2:
                hushed |= set().union(*map(content, told))
                left += len(told)
                turns[place] = who, "".join(LEFT_OUT if part in told else part for part in parts)
                out[place] = turns[place][1]
                continue
            drop(place)
        else:
            drop(place)
        if CONFIDENCE.search(text):
            hushed |= content(text)
    hushed -= set().union(*(content(text) for place, (who, text) in enumerate(turns) if place not in gone and who == "user"), set())

    # Then sentences that hold a password, a code, a card or a key.
    marked, near = {}, ""
    for place, (who, text) in enumerate(turns):
        if place in gone:
            near = ""
            continue
        parts, bad = sentences(text), set()
        for number, part in enumerate(parts):
            if not re.search(r"\w", part):
                continue
            found = held(part, near)
            if found is not None:
                bad.add(number)
                values += found
            speaks = speaks_of_one(part) or found is not None and LOCK.search(part) is not None
            if speaks and found is None and number and re.match(r"\s*(?:that|this|it)(?:['’]s| is| was)\b", part, re.I):
                before = parts[number - 1]  # "It's 4471. That's the alarm code."
                if loose := numbers(before) + mixed(before):
                    bad.add(number - 1)
                    values += loose
            near = "sentence" if speaks or near and found is not None else ""
            if AWAITS.search(part):
                near = "password" if PASSWORD.search(part) else "value"
            elif KEY.search(part) and found is None and not PASSWORD.search(part):
                near = "key"
        if near not in ("value", "password", "key"):
            near = near and "message"
        marked[place] = parts, bad
    for _, tail in tails.values():
        for part in tail:
            for sentence, last in zip(sentences(part), ["", *sentences(part)]):
                values += held(sentence, "password" if AWAITS.search(last) and re.search(r"\w", sentence) else "") or []
    for place, (parts, bad) in marked.items():
        for number, part in enumerate(parts):
            if number not in bad and (says_again(part, values) or len(content(part) & hushed) > 1):
                bad.add(number)
        left += len(bad)
        if bad:
            kept = "".join(f" {LEFT_OUT}" if number in bad else part for number, part in enumerate(parts))
            kept = re.sub(rf"(?:\s*{re.escape(LEFT_OUT)})+", f" {LEFT_OUT}", kept).strip()
            out[place] = kept if kept != LEFT_OUT else None
    for place in gone:
        out[place] = None
    for place, text in enumerate(out):  # and what no rule above knows
        if text:
            out[place], more = redact_text(text)
            left += more
    return out, left + sum(1 for place in gone if turns[place][1]), unclear
