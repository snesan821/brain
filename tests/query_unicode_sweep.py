"""Fingerprint the match expressions for every scalar value and several contextual cases."""

from hashlib import sha256

from brain_cli.search import match_expression

CONTEXTS = ("cafe\u0301 CAFÉ", "AΣ Aς Aσ", "AΣʰ Aςʰ", "AΣʰA AσʰA", "İ i I", "ẞ ß SS",
            "A\u1c89B", "A\U00011f41\u0301", "\u1100\u1161\u11a8 각")


def main():
    digest = sha256()
    for code in range(0x110000):
        if not 0xD800 <= code <= 0xDFFF:
            digest.update(match_expression(chr(code)).encode())
            digest.update(b"\n")
    for query in CONTEXTS:
        digest.update(match_expression(query).encode())
        digest.update(b"\n")
    print(digest.hexdigest())


if __name__ == "__main__":
    main()
