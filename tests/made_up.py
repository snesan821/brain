"""Made-up secrets for the tests of redact.py. Nothing here was ever valid, and no line of this file looks like a key itself.

A case is one line; a ⏎ in it is a line end. «kind» stands for a value that MAKE invents, the same for each run. In a secret case each
such value must be hidden; in a harmless one nothing may change.
"""

import base64
import random
import re
import string

UPPER, LOWER, DIGITS = string.ascii_uppercase, string.ascii_lowercase, string.digits
ALNUM = UPPER + LOWER + DIGITS
HEX = "0123456789abcdef"
WORDS = "sunflower marmalade thunder velvet pelican harbour lantern walnut meadow copper falcon tundra saffron pebble orchid glacier".split()
SEED = "ribbon canoe velvet orbit lemon trumpet garlic anchor violin pepper ladder cactus meadow tunnel cabin rocket".split()


def run(rng, letters, size):
    """Random characters, with at least one digit and, where they are among the letters, both cases."""
    while True:
        text = "".join(rng.choices(letters, k=size))
        if all(not set(kind) & set(letters) or set(kind) & set(text) for kind in (UPPER, LOWER, DIGITS)):
            return text


def password(rng):
    word = rng.choice(WORDS)
    number = str(rng.randrange(100, 9999))
    return rng.choice([
        word.title() + number, word + number + "x", word[:5] + "-" + word.title()[:4] + number, run(rng, ALNUM, 10), run(rng, LOWER + DIGITS, 9),
        run(rng, ALNUM, 6) + rng.choice("!#$%&*+?") + run(rng, ALNUM, 4), word.title() + "!" + number, "$" + word[:4] + number + "Kq"])


def b64(data):
    return base64.b64encode(data if isinstance(data, bytes) else data.encode()).decode()


def block(kind, rng, lines=6, end=True):
    body = [run(rng, ALNUM + "+/", 64) for _ in range(lines)]
    return "\n".join(["-----" + "BEGIN " + kind + "-----", *body, *(["-----" + "END " + kind + "-----"] if end else [])])


def human(rng):
    """What people choose: BlueKiln42!, w4lnut_Meadow, copper88, 7Falcons7, Velvet.Orchid9"""
    one, two = rng.sample(WORDS, 2)
    small = str(rng.randrange(22, 99))
    return rng.choice([
        one.title() + two.title() + small, one.title() + two.title() + small + "!", one.replace("a", "4").replace("e", "3").replace("o", "0") + "_" + two.title(), one + small, small[0] + one.title() + small,
        one.title() + "." + two.title() + small[0], one.title() + "@" + small, one.upper() + small + two, one + two + small + "$"])


MAKE = {
    "human": human,
    "pw": password,
    # Tulip77: without signs, for places where a sign ends a value. Never with a year: Autumn2026 is the name of too many other things.
    "simple": lambda r: r.choice(WORDS).title() + str(r.choice([r.randrange(100, 1900), r.randrange(2100, 9999)])),
    "seedword": lambda r: r.choice(SEED),
    "sign": lambda r: run(r, ALNUM, 4) + "!" + run(r, ALNUM, 3) + "&" + run(r, ALNUM, 2) + "#" + run(r, ALNUM, 2),
    "word": lambda r: r.choice(WORDS),
    "phrase": lambda r: " ".join(r.sample(WORDS, 5)),
    "seed": lambda r: " ".join(r.choices(SEED, k=12)),
    "n2": lambda r: str(r.randrange(11, 60)),
    "pin": lambda r: str(r.randrange(1100, 9999)).replace("20", "31"),
    "pin6": lambda r: str(r.randrange(310000, 999999)),
    "aws": lambda r: "AK" + "IA" + run(r, UPPER + "234567", 16),
    "aws2": lambda r: run(r, ALNUM + "/+", 40),
    "ghp": lambda r: "gh" + "p_" + run(r, ALNUM, 36),
    "gho": lambda r: "gh" + "o_" + run(r, ALNUM, 36),
    "ghpat": lambda r: "github" + "_pat_" + run(r, ALNUM, 22) + "_" + run(r, ALNUM, 59),
    "glpat": lambda r: "gl" + "pat-" + run(r, ALNUM, 20),
    "xoxb": lambda r: "xo" + "xb-" + run(r, DIGITS, 12) + "-" + run(r, DIGITS, 13) + "-" + run(r, ALNUM, 24),
    "xapp": lambda r: "xa" + "pp-1-A" + run(r, UPPER + DIGITS, 10) + "-" + run(r, DIGITS, 13) + "-" + run(r, HEX, 64),
    "slackhook": lambda r: run(r, ALNUM, 24),
    "stripe": lambda r: "sk" + "_live_" + run(r, ALNUM, 24),
    "whsec": lambda r: "wh" + "sec_" + run(r, ALNUM, 32),
    "openai": lambda r: "sk" + "-proj-" + run(r, ALNUM + "_-", 48).replace("-", "x"),
    "anthropic": lambda r: "sk" + "-ant-api03-" + run(r, ALNUM, 60) + "-" + run(r, ALNUM, 30) + "AA",
    "google": lambda r: "AI" + "za" + run(r, ALNUM + "_", 35),
    "gocspx": lambda r: "GOC" + "SPX-" + run(r, ALNUM, 28),
    "ya29": lambda r: "ya" + "29." + run(r, ALNUM + "_", 80),
    "npm": lambda r: "np" + "m_" + run(r, ALNUM, 36),
    "pypi": lambda r: "py" + "pi-AgEIcHlwaS5vcmc" + run(r, ALNUM, 80),
    "hf": lambda r: "h" + "f_" + run(r, ALNUM, 34),
    "twilio": lambda r: "S" + "K" + run(r, HEX, 32),
    "sendgrid": lambda r: "S" + "G." + run(r, ALNUM, 22) + "." + run(r, ALNUM, 43),
    "mailgun": lambda r: "ke" + "y-" + run(r, HEX, 32),
    "discord": lambda r: "MT" + run(r, ALNUM, 24) + "." + run(r, ALNUM, 6) + "." + run(r, ALNUM, 38),
    "telegram": lambda r: str(r.randrange(10 ** 9, 9 * 10 ** 9)) + ":AA" + run(r, ALNUM, 33),
    "jwt": lambda r: "ey" + "J" + b64('hbGciOiJIUzI1NiJ9')[:17] + ".ey" + "J" + run(r, ALNUM, 40) + "." + run(r, ALNUM, 43),
    "dop": lambda r: "do" + "p_v1_" + run(r, HEX, 64),
    "shpat": lambda r: "sh" + "pat_" + run(r, HEX, 32),
    "sq0": lambda r: "sq" + "0csp-" + run(r, ALNUM, 43),
    "dapi": lambda r: "da" + "pi" + run(r, HEX, 32),
    "linear": lambda r: "li" + "n_api_" + run(r, ALNUM, 40),
    "notion": lambda r: "nt" + "n_" + run(r, ALNUM, 46),
    "hvs": lambda r: "hv" + "s." + run(r, ALNUM, 90),
    "doppler": lambda r: "dp" + ".pt." + run(r, ALNUM, 43),
    "age": lambda r: "AGE-SECRET" + "-KEY-1" + run(r, UPPER + DIGITS, 58),
    "tskey": lambda r: "ts" + "key-auth-" + run(r, ALNUM, 12) + "-" + run(r, ALNUM, 32),
    "dckr": lambda r: "dck" + "r_pat_" + run(r, ALNUM, 27),
    "atlassian": lambda r: "AT" + "ATT3xFfGF0" + run(r, ALNUM + "_", 170),
    "airtable": lambda r: "pat" + run(r, ALNUM, 14) + "." + run(r, HEX, 64),
    "figma": lambda r: "fi" + "gd_" + run(r, ALNUM, 40),
    "nrak": lambda r: "NR" + "AK-" + run(r, UPPER + DIGITS, 27),
    "pmak": lambda r: "PM" + "AK-" + run(r, HEX, 24) + "-" + run(r, HEX, 34),
    "sentry": lambda r: "sn" + "trys_" + run(r, ALNUM, 80),
    "glsa": lambda r: "gl" + "sa_" + run(r, ALNUM, 32) + "_" + run(r, HEX, 8),
    "sbp": lambda r: "sb" + "p_" + run(r, HEX, 40),
    "gsk": lambda r: "gs" + "k_" + run(r, ALNUM, 52),
    "replicate": lambda r: "r" + "8_" + run(r, ALNUM, 37),
    "pplx": lambda r: "pp" + "lx-" + run(r, ALNUM, 48),
    "rubygems": lambda r: "ruby" + "gems_" + run(r, HEX, 48),
    "pulumi": lambda r: "pu" + "l-" + run(r, HEX, 40),
    "nsec": lambda r: "ns" + "ec1" + run(r, "023456789acdefghjklmnpqrstuvwxyz", 58),
    "hex32": lambda r: run(r, HEX, 32),
    "hex40": lambda r: run(r, HEX, 40),
    "hex24": lambda r: run(r, HEX, 24),
    "hex48": lambda r: run(r, HEX, 48),
    "kubeadm": lambda r: run(r, LOWER + DIGITS, 6) + "." + run(r, LOWER + DIGITS, 16),
    "k8x": lambda r: run(r, ALNUM, 8),
    "k22": lambda r: run(r, ALNUM, 22),
    "hex64": lambda r: run(r, HEX, 64),
    "k16": lambda r: run(r, ALNUM, 16),
    "k20": lambda r: run(r, ALNUM, 20),
    "k24": lambda r: run(r, ALNUM, 24),
    "k32": lambda r: run(r, ALNUM, 32),
    "k40": lambda r: run(r, ALNUM + "_", 40),
    "k64": lambda r: run(r, ALNUM, 64),
    "low24": lambda r: run(r, LOWER + DIGITS, 24),
    "b44": lambda r: b64(r.randbytes(32)),
    "b88": lambda r: b64(r.randbytes(64)),
    "uuid": lambda r: "-".join(run(r, HEX, size) for size in (8, 4, 4, 4, 12)),
    "totp": lambda r: run(r, UPPER + "234567", 32),
    "licence": lambda r: "-".join(run(r, UPPER + DIGITS, 5) for _ in range(5)),
    "card": lambda r: "4111 1111 1111 1111",
    "amex": lambda r: "378282246310005",
    "card_": lambda r: "4111-1111-1111-1111",
    "card16": lambda r: "4111111111111111",
    "cvv": lambda r: str(r.randrange(301, 998)),
    "ssn": lambda r: "219-09-" + str(r.randrange(3100, 9999)),
    "turns": lambda r: f"{r.randrange(11, 60)}-{r.randrange(11, 60)}-{r.randrange(11, 60)}",
    "recovery": lambda r: run(r, HEX, 4) + "-" + run(r, HEX, 4),
    "bcrypt": lambda r: "$2b$12$" + run(r, ALNUM + "./", 53),
    "sha512crypt": lambda r: "$6$" + run(r, ALNUM, 16) + "$" + run(r, ALNUM + "./", 86),
    "rsa": lambda r: block("RSA PRI" + "VATE KEY", r),
    "openssh": lambda r: block("OPENSSH PRI" + "VATE KEY", r),
    "pkcs8": lambda r: block("PRI" + "VATE KEY", r, 4),
    "rsa_cut": lambda r: block("RSA PRI" + "VATE KEY", r, 3, end=False),
    "putty": lambda r: "\n".join(["Private-Lines: 3", *[run(r, ALNUM + "+/", 64) for _ in range(3)], "Private-MAC: " + run(r, HEX, 40)]),
    # base64 of something that is a secret itself
    "b64env": lambda r: b64(f"DB_PASSWORD={password(r)}\nMODE=live\n"),
    "b64basic": lambda r: b64(f"admin:{password(r)}"),
    "b64json": lambda r: b64('{"user":"kiln","password":"%s"}' % MAKE["simple"](r)),
    "b64token": lambda r: b64("gh" + "p_" + run(r, ALNUM, 36)),
    "b64pem": lambda r: b64(block("PRI" + "VATE KEY", r, 4)),
    "b64pem76": lambda r: "\n".join(re.findall(".{1,76}", b64(block("PRI" + "VATE KEY", r, 4)))),
    "b64pw": lambda r: b64(password(r)),
    "hexenv": lambda r: f"password={password(r)}".encode().hex(),
    # harmless on their own
    "at": lambda r: "@",
    # nothing by themselves: they part an address or a path, so that no file of the repository seems to hold a real one
    "dot": lambda r: ".",
    "m": lambda r: "m",
    "e": lambda r: "e",
    "day": lambda r: f"2026-{r.randrange(1, 13):02}-{r.randrange(1, 29):02}",
    "sha1": lambda r: run(r, HEX, 40),
    "sha7": lambda r: run(r, HEX, 7),
    "md5": lambda r: run(r, HEX, 32),
    "sha256": lambda r: run(r, HEX, 64),
    "integrity": lambda r: "sha512-" + b64(r.randbytes(64)),
    "integrity256": lambda r: "sha256-" + b64(r.randbytes(32)),
    "video": lambda r: run(r, ALNUM + "_-", 11),
    "drive": lambda r: "1" + run(r, ALNUM + "_-", 43),
    "pubkey": lambda r: "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI" + run(r, ALNUM + "+/", 43),
    "certificate": lambda r: block("CERTIFICATE", r),
    "public": lambda r: block("PUBLIC KEY", r, 2),
    "png": lambda r: "iVBORw0KGgo" + b64(r.randbytes(90)),
    "b64text": lambda r: b64("The kiln is warm today and the glaze is dry, so we open it at noon."),
    "eth": lambda r: "0x" + run(r, HEX, 40),
    "isbn": lambda r: "978-3-16-148410-0",
}
SHOWN = re.compile("«([a-z0-9_]+)»")


def fill(case, seed=0):
    """The text of a case and the values that were put into it."""
    rng, values = random.Random(f"{seed} {case}"), []

    def value(found):
        made = MAKE[found[1]](rng)
        if len(made) > 1:
            values.append(made)
        return made

    return SHOWN.sub(value, case.replace("⏎", "\n")), values


def cases(text):
    return [line for line in text.strip().split("\n") if line and not line.startswith("## ")]


def pieces(value):
    """What of a secret must not be readable any more: every line of it, and every run of six characters of a longer one."""
    out = set()
    for part in value.split("\n"):
        if "-----" in part or part.startswith("Private-Lines"):
            continue
        out |= {part[at:at + 6] for at in range(max(1, len(part) - 5))} if len(part) > 7 else {part}
    return out


def leaks(clean, text, values):
    """The pieces of the secrets that the cleaned text still shows and that the words around them do not hold themselves."""
    around = text
    for value in values:
        around = around.replace(value, "\0")
    return sorted(piece for value in values for piece in pieces(value) if piece in clean and piece not in around)


def lost(clean, text, values):
    """Words around the secrets that the cleaned text does not have any more."""
    around = text
    for value in values:
        around = around.replace(value, " ")
    return [word for word in re.findall(r"[^\W_]{3,}", around) if word not in clean]
