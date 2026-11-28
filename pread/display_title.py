from functools import lru_cache
import html
from html.entities import html5
import re
import unicodedata


MATH_SPAN = re.compile(r"(?<![\\$])\$(?!\$|\d[\d,.]*(?:\s+\w|\s+--|[,;:]\s))([^$\n]+?)(?<!\\)\$|\\\((.+?)\\\)")
COMMAND = re.compile(r"\\([a-zA-Z]+|.)")
ENTITY = re.compile(r"&(?:[A-Za-z][A-Za-z0-9]+|#(?:\d+|[xX][0-9a-fA-F]+));")
CONTINUATION = r"[\x80-\xbf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]"
MOJIBAKE = re.compile(rf"[ÃÂ]{CONTINUATION}|â{CONTINUATION}{{2}}|ð{CONTINUATION}{{3}}")
SUPERSCRIPT = dict(zip("0123456789+-=()in", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁱⁿ", strict=True))
SUBSCRIPT = dict(zip("0123456789+-=()aeoxhklmnpst",
                     "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₒₓₕₖₗₘₙₚₛₜ", strict=True))
DOUBLE_STRUCK = dict(zip("NQRZC", "ℕℚℝℤℂ", strict=True))
SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "eta": "η", "theta": "θ", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν",
    "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "varphi": "φ",
    "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Omega": "Ω", "infty": "∞", "circ": "°",
    "times": "×", "cdot": "·", "ast": "∗", "pm": "±", "approx": "≈", "neq": "≠",
    "leq": "≤", "geq": "≥", "to": "→", "rightarrow": "→", "ell": "ℓ",
    "%": "%", "#": "#", "&": "&", "$": "$", "_": "_", "{": "{", "}": "}", ",": " ",
    " ": " ",
}


def argument(tex, start):
    while start < len(tex) and tex[start].isspace():
        start += 1
    if start == len(tex):
        raise ValueError("Missing argument")
    if tex[start] == "{":
        depth = 1
        for pos in range(start + 1, len(tex)):
            if tex[pos] == "{" and tex[pos - 1] != "\\":
                depth += 1
            elif tex[pos] == "}" and tex[pos - 1] != "\\":
                depth -= 1
                if not depth:
                    return tex[start + 1:pos], pos + 1
        raise ValueError("Unclosed group")
    command = COMMAND.match(tex, start)
    end = command.end() if command else start + 1
    return tex[start:end], end


def script(text, superscript):
    alphabet = SUPERSCRIPT if superscript else SUBSCRIPT
    if text == "°" and superscript:
        return text
    if superscript and "/" in text:
        alphabet = alphabet | {"/": "⁄"}
    if all(char in alphabet for char in text):
        return "".join(alphabet[char] for char in text)
    return ("^" if superscript else "_") + (f"({text})" if len(text) > 1 else text)


def math_text(tex):
    output = []
    pos = 0
    while pos < len(tex):
        char = tex[pos]
        if char in "^_{":
            part, pos = argument(tex, pos + (char != "{"))
            value = math_text(part)
            output.append(value if char == "{" else script(value, char == "^"))
            continue
        if char == "}":
            raise ValueError("Unexpected group terminator")
        command = COMMAND.match(tex, pos)
        if command:
            name = command[1]
            pos = command.end()
            if name in SYMBOLS:
                output.append(SYMBOLS[name])
            elif name in {"sqrt", "frac", "text", "mathrm", "mathbf", "mathcal", "mathbb"}:
                part, pos = argument(tex, pos)
                value = math_text(part)
                if name == "sqrt":
                    value = f"√({value})" if len(value) > 1 else "√" + value
                elif name == "frac":
                    denominator, pos = argument(tex, pos)
                    bottom = math_text(denominator)
                    value = f"{value}⁄{bottom}" if len(value) == len(bottom) == 1 else f"({value})⁄({bottom})"
                elif name == "mathbb":
                    value = DOUBLE_STRUCK.get(value, value)
                elif name == "mathcal" and value == "O":
                    value = "𝒪"
                output.append(value)
            else:
                raise ValueError("Unsupported LaTeX command")
            continue
        output.append("−" if char == "-" else char)
        pos += 1
    return "".join(output)


def replace_math(match):
    tex = match[1] or match[2]
    try:
        return math_text(tex).strip()
    except (ValueError, RecursionError):
        return match[0]


def repair_encoding(match):
    for encoding in ("cp1252", "latin-1"):
        try:
            return match[0].encode(encoding).decode("utf-8")
        except UnicodeError:
            continue
    return match[0]


@lru_cache(maxsize=8192)
def display_title(raw):
    text = MOJIBAKE.sub(repair_encoding, raw)
    text = ENTITY.sub(lambda match: html.unescape(match[0])
                      if match[0].startswith("&#") or match[0][1:] in html5 else match[0], text)
    text = MATH_SPAN.sub(replace_math, text)
    text = re.sub(r"\\([%#&$_{}])", r"\1", text)
    text = text.replace("---", "—")
    text = re.sub(r"(?<=\S)--(?=\S)", "–", text)
    text = re.sub(r"(?<=\s)--(?=\s)", "—", text)
    return unicodedata.normalize("NFC", text.replace("\ufeff", "").replace("\u00ad", ""))
