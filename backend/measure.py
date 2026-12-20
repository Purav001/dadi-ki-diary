"""Deterministic quantity grounding.

The model's job is to say WHAT IT SEES (which utensil, which vessel).
This table converts that observation into a number. No LLM invents an amount.
"""

from fractions import Fraction

# Base amount per utensil, expressed as (value, unit)
UTENSIL_BASE = {
    "fingers_pinch":        (0.125, "tsp"),   # chutki between thumb + one finger
    "fingers_chutki":       (0.25, "tsp"),    # thumb + two fingers
    "fingers_three_finger": (0.5, "tsp"),
    "teaspoon":             (1.0, "tsp"),
    "tablespoon":           (3.0, "tsp"),
    "katori":               (150.0, "ml"),
    "small_katori":         (80.0, "ml"),
    "ladle":                (60.0, "ml"),
    "glass":                (200.0, "ml"),
    "handful":              (30.0, "g"),
    "cupped_palms":         (90.0, "g"),
}

# A "thoda sa" into a big pot is more than a "thoda sa" into a small pan.
VESSEL_FACTOR = {
    "small_pan": 0.6,
    "kadhai_2l": 1.0,
    "large_pot": 1.8,
    "unknown": 1.0,
}

# Vague phrases that need grounding at all. Anything else is already explicit.
VAGUE_PHRASES = {
    "thoda", "thoda sa", "thodi", "thodi si", "zara", "zara sa",
    "chutki", "chutki bhar", "ek chutki", "halka sa", "kam", "bas itna",
    "andaaz se", "swad anusar", "a little", "a bit", "some", "pinch",
}


def _pretty(value: float, unit: str) -> str:
    """Render 0.125 tsp as '1/8 tsp', 4.0 tsp as '1 tbsp + 1 tsp'."""
    if unit in ("ml", "g"):
        return f"~{int(round(value / 5.0) * 5)} {unit}"

    if value >= 3.0:
        tbsp = int(value // 3)
        rest = value - tbsp * 3
        out = f"{tbsp} tbsp"
        if rest >= 0.1:
            out += f" + {_pretty(rest, 'tsp')}"
        return out

    frac = Fraction(value).limit_denominator(8)
    if frac.denominator == 1:
        return f"{frac.numerator} tsp"
    whole, rem = divmod(frac.numerator, frac.denominator)
    txt = f"{rem}/{frac.denominator}"
    if whole:
        txt = f"{whole} {txt}"
    return f"{txt} tsp"


def ground(phrase: str, utensil: str, vessel: str):
    """Return (amount_text, explanation) or (None, reason) when ungroundable."""
    phrase = (phrase or "").strip().lower()
    if not phrase:
        return None, None

    base = UTENSIL_BASE.get(utensil)
    if base is None:
        return None, (
            "Dadi did not show a measure the camera could read here - "
            "start small and taste."
        )

    value, unit = base
    factor = VESSEL_FACTOR.get(vessel, 1.0)
    scaled = value * factor

    utensil_label = utensil.replace("_", " ")
    vessel_label = vessel.replace("_", " ")
    why = f"{utensil_label} over a {vessel_label}"

    return _pretty(scaled, unit), why


def is_vague(phrase: str) -> bool:
    p = (phrase or "").strip().lower()
    return bool(p) and any(v in p for v in VAGUE_PHRASES)
