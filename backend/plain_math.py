"""Formula code (LaTeX) as text people can read, for the Excel export and the titles of clauses; and the order of values
inside Arabic text, for the Excel export. The web page does both in frontend/src/lib/format.js."""
from __future__ import annotations

import re

_SYMBOLS = {"leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "approx": "≈", "pm": "±", "times": "×", "cdot": "·",
            "circ": "°", "sum": "Σ", "infty": "∞", "mu": "μ", "Omega": "Ω", "theta": "θ", "eta": "η", "phi": "φ", "varphi": "φ",
            "lambda": "λ", "sigma": "σ", "Delta": "Δ", "rho": "ρ", "nu": "ν", "pi": "π", "alpha": "α", "beta": "β", "tau": "τ",
            "quad": " ", "left": "", "right": "", "displaystyle": ""}
_SUBSCRIPT = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_SUPERSCRIPT = str.maketrans("0123456789+-−abcdefghijklmnoprstuvwxyz", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ")


def plain_math(text: str) -> str:
    """Formula code as plain text: "$P \\leq 700$" -> "P ≤ 700" (the page does the same in frontend/src/lib/format.js:
    change both together)."""
    def part(t: str) -> str:
        t = t.strip()
        return f"({t})" if re.search(r"[\s+−-]", t) else t

    def lower(m) -> str:
        t = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
        return t.translate(_SUBSCRIPT) if re.fullmatch(r"[0-9]+", t) else t

    def upper(m) -> str:
        t = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
        if re.fullmatch(r"[+−-]?[0-9]+", t):
            return t.translate(_SUPERSCRIPT)
        return f"^{t}" if re.fullmatch(r"[A-Za-z0-9_]+|\(.*\)", t) else f"^({t})"  # "A^(1/2)": "A^1/2" would be half of A

    def symbol(m) -> str:
        name = m.group(1)
        if re.fullmatch(r"mu(?:[A-Z]|m)", name):
            return "μ" + name[2]
        return _SYMBOLS.get(name, name if name in ("lg", "ln", "log", "sin", "cos", "tan", "max", "min") else m.group(0))

    def fraction(m) -> str:
        whole = f"{part(m.group(1))} / {part(m.group(2))}"
        return f"({whole})" if re.match(r"\s*[(A-Za-z0-9]", m.string[m.end():]) else whole

    def formula(t: str, prose: bool = False) -> str:
        t, before = t.replace("\\{", "\x01").replace("\\}", "\x02"), None
        while before != t:  # from the inside out: a fraction may stand inside another one
            before = t
            t = re.sub(r"\s*\^\s*(?:\{\s*\\circ\s*\}|\\circ(?![A-Za-z]))\s*", "°", t)
            t = re.sub(r"\\(?:text|mathrm|mathbf|mathit|operatorname|textsuperscript|textsubscript|bar|overline|hat|vec)\s*\{([^{}]*)\}", r"\1", t)
            t = re.sub(r"\s*\\tag\s*\{([^{}]*)\}", r"  (\1)", t)
            t = re.sub(r"\\hspace\*?\s*\{[^{}]*\}", " ", t)
            t = re.sub(r"\\sum\s*_\s*\{([^{}]*)\}\s*\^\s*(?:\{([^{}]*)\}|([A-Za-z0-9_]))",
                       lambda m: f"Σ({m.group(1).strip()}…{(m.group(2) if m.group(2) is not None else m.group(3)).strip()}) ", t)
            t = re.sub(r"\\([A-Za-z]+)", symbol, t)
            t = re.sub(r"\\[,;:! ]", " ", t)
            t = re.sub(r"_\{([^{}]*)\}|(?:(?<=(?<![A-Za-z\\])[A-Za-zθηλσφτρ]))_([A-Za-z0-9]{1,3})(?![A-Za-z0-9_])" if prose
                       else r"_(?:\{([^{}]*)\}|([A-Za-z0-9]))", lower, t)
            t = re.sub(r"\^\{([^{}]*)\}|(?<=[A-Za-z)])\^([0-9])(?![0-9])" if prose else r"\^(?:\{([^{}]*)\}|([A-Za-z0-9]))", upper, t)
            t = re.sub(r"\\sqrt\s*\{([^{}]*)\}", r"√(\1)", t)
            t = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", fraction, t)
        t = t.replace("\x01", "{").replace("\x02", "}")
        return re.sub(r"(?<=\S) {2,}", " ", re.sub(r"Δ\s+(?=[A-Za-z])", "Δ", t))

    text = re.sub(r"\$\$([^$]{1,400})\$\$", lambda m: formula(m.group(1)).strip(), text or "")
    text = re.sub(r"\$([^$\n]{1,200})\$", lambda m: formula(m.group(1)).strip(), text)
    text = re.sub(r"\\[(\[]([^\n]{1,200}?)\\[)\]]", lambda m: formula(m.group(1)).strip(), text)
    # Code written without its $ signs: an underscore or ^ of ordinary text ("file_name") stays as it is.
    text = re.sub(r"[^\n]*(?:\\[A-Za-z,]|[_^]\{|(?<![A-Za-z\\])[A-Za-zθη]_[A-Za-z0-9]|[A-Za-z)]\^[0-9])[^\n]*",
                  lambda m: formula(m.group(0), True), text)
    text = re.sub(r"<sup>(.{0,60}?)</sup>", lambda m: m.group(1).translate(_SUPERSCRIPT), text)
    return re.sub(r"\s*<br\s*/?>\s*", "; ", re.sub(r"</?sub>", "", text))


_ARABIC = re.compile(r"[\u0600-\u06ff]")
# Invisible marks: "from left to right" (the second one keeps a sign in front: "\u2264 5 mA"), its end, "right to left here".
# Excel prints the newer U+2066 and U+2069 as boxes.
_LTR, _END, _RTL_MARK = "\u202a\u200e", "\u202c", "\u200f"


def is_arabic(text: str) -> bool:
    letters = re.findall(r"[A-Za-z\u0621-\u064a]", text or "")
    arabic = sum(c > "z" for c in letters)
    return bool(arabic) and (letters[0] > "z" or 3 * arabic >= len(letters))


def _keep_piece(m: "re.Match") -> str:
    """A value, formula or English term between Arabic words, marked so that it is shown exactly as it is printed."""
    piece = m.group()
    if piece.startswith("["):
        return _LTR + piece + _END
    core = piece
    while True:  # marks that belong to the Arabic sentence stay outside
        opened, shut, before = core.count("("), core.count(")"), core
        core = re.sub(r"^(?:[\s.,:;!?\u2026/\u2022]|[-\u2013\u2014=+\u00d7](?=\s))+", "", core)
        if opened > shut and core.startswith("(") or shut > opened and core.startswith(")") or core.count('"') % 2 and core.startswith('"'):
            core = core[1:]
        if core == before:
            core = re.sub(r"(?:[\s.,:;!?\u2026]|(?<=\s)[-\u2013\u2014=+\u00d7/])+$", "", core)
            if shut > opened and core.endswith(")") or opened > shut and core.endswith("(") or core.count('"') % 2 and core.endswith('"'):
                core = core[:-1]
        if core == before:
            break
    if not re.search(r"[A-Za-z\u0370-\u03ff\u00b0%\u00b1\u00d7\u2264\u2265\u2248\u221a^=<>]|\d\s?[\u2013\u2212/+-]\s?\d", core):
        return piece
    at = piece.index(core)
    return piece[:at] + _LTR + core + _END + piece[at + len(core):]


def arabic_order(text: str) -> str:
    """Arabic text for a spreadsheet cell. Without the marks "(93 \u00b1 3) %" would be shown as "% (3 \u00b1 93)"."""
    if not is_arabic(text):
        return text
    out = []
    for line in text.split("\n"):
        line = line.replace(" | ", f" {_RTL_MARK}|{_RTL_MARK} ")
        if _ARABIC.search(line) or "|" in line:
            line = re.sub(rf"\[[^\]|]*\]|[^\[|\u0600-\u06ff{_RTL_MARK}]+", _keep_piece, line)
        elif re.search(r"[A-Za-z]", line):  # an English line keeps its full stop at its end
            start = re.match(r"\s*(?:\u2022\s*)?", line).end()
            line = line[:start] + _LTR + line[start:] + _END
        out.append(line)
    return "\n".join(out)
