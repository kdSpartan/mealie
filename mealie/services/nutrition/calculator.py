"""
Pure functions that turn recipe ingredients + USDA food data into nutrition facts.

Nothing here touches the database or the network, so it is easy to test.
"""

import re
from dataclasses import dataclass, field

from mealie.schema.recipe.recipe_ingredient import IngredientUnitCreate
from mealie.schema.recipe.recipe_nutrition import Nutrition
from mealie.schema.recipe.recipe_nutrition_calculation import FdcFoodData, FdcPortion, IngredientNutritionStatus

MASS_GRAMS: dict[str, float] = {
    "g": 1,
    "gram": 1,
    "grams": 1,
    "gr": 1,
    "kg": 1000,
    "kilogram": 1000,
    "kilograms": 1000,
    "mg": 0.001,
    "milligram": 0.001,
    "oz": 28.3495,
    "ounce": 28.3495,
    "ounces": 28.3495,
    "lb": 453.592,
    "lbs": 453.592,
    "pound": 453.592,
    "pounds": 453.592,
}

VOLUME_ML: dict[str, float] = {
    "ml": 1,
    "milliliter": 1,
    "milliliters": 1,
    "millilitre": 1,
    "cl": 10,
    "dl": 100,
    "l": 1000,
    "liter": 1000,
    "liters": 1000,
    "litre": 1000,
    "tsp": 4.92892,
    "teaspoon": 4.92892,
    "teaspoons": 4.92892,
    "tbsp": 14.7868,
    "tbs": 14.7868,
    "tablespoon": 14.7868,
    "tablespoons": 14.7868,
    "cup": 236.588,
    "cups": 236.588,
    "c": 236.588,
    "fl oz": 29.5735,
    "fl. oz": 29.5735,
    "fluid ounce": 29.5735,
    "fluid ounces": 29.5735,
    "fluid_ounce": 29.5735,
    "pint": 473.176,
    "pints": 473.176,
    "pt": 473.176,
    "quart": 946.353,
    "quarts": 946.353,
    "qt": 946.353,
    "gallon": 3785.41,
    "gallons": 3785.41,
    "gal": 3785.41,
    "pinch": 0.31,
    "dash": 0.62,
}

COUNT_PREFERENCE = ["medium", "large", "whole", "small", "each", "piece", "item"]
"""When an ingredient has no unit ("2 eggs"), the USDA portions to try first"""

WATER_DENSITY = 1.0

_NON_WORD = re.compile(r"[^a-z0-9. ]+")


def _norm(text: str | None) -> str:
    return _NON_WORD.sub(" ", (text or "").lower().replace("_", " ")).strip()


def _lookup(table: dict[str, float], text: str) -> float | None:
    text = _norm(text)
    if text in table:
        return table[text]
    return table.get(text.rstrip("."))


def _portion_measure(portion: FdcPortion) -> tuple[str | None, float | None]:
    """
    Works out whether a portion's name starts with a mass or volume unit.

    Returns ("mass", grams per one of that unit), ("volume", ml per one), or (None, None).
    """
    words = _norm(portion.name).split()
    for length in (2, 1):
        if len(words) < length:
            continue
        head = " ".join(words[:length])
        if (ml := _lookup(VOLUME_ML, head)) is not None:
            return "volume", ml
        if (grams := _lookup(MASS_GRAMS, head)) is not None:
            return "mass", grams
    return None, None


def _unit_names(unit: IngredientUnitCreate) -> list[str]:
    names = [unit.name, unit.plural_name, unit.abbreviation, unit.plural_abbreviation]
    names += [alias.name for alias in unit.aliases]
    return [n for n in (_norm(name) for name in names if name) if n]


def _standard_amount(quantity: float, unit: IngredientUnitCreate) -> tuple[str | None, float | None]:
    """Uses a unit's standardization (e.g. "stick" = 0.5 cup) to get grams or ml"""

    if not (unit.standard_unit and unit.standard_quantity):
        return None, None
    amount = quantity * unit.standard_quantity
    standard = _norm(unit.standard_unit)
    if (grams := _lookup(MASS_GRAMS, standard)) is not None:
        return "mass", amount * grams
    if (ml := _lookup(VOLUME_ML, standard)) is not None:
        return "volume", amount * ml
    return None, None


_UNICODE_FRACTIONS = {
    "½": 0.5,
    "⅓": 1 / 3,
    "⅔": 2 / 3,
    "¼": 0.25,
    "¾": 0.75,
    "⅛": 0.125,
    "⅜": 0.375,
    "⅝": 0.625,
    "⅞": 0.875,
}
_EACH = re.compile(r"^\s*(each|apiece|per\b|a piece)", re.IGNORECASE)
_MASS_IN_TEXT = re.compile(
    r"(?P<num>\d+(?:[.,]\d+)?(?:\s*[½⅓⅔¼¾⅛⅜⅝⅞])?|\d+\s+\d+/\d+|\d+/\d+|[½⅓⅔¼¾⅛⅜⅝⅞])\s*"
    r"(?:-\s*)?(?P<unit>kilograms?|kg|grams?|g|ounces?|oz|pounds?|lbs?|lb)\b",
    re.IGNORECASE,
)


def _parse_number(text: str) -> float | None:
    text = text.strip().replace(",", ".")
    total = 0.0
    for part in text.split():
        if part in _UNICODE_FRACTIONS:
            total += _UNICODE_FRACTIONS[part]
            continue
        if part[-1] in _UNICODE_FRACTIONS:
            total += _UNICODE_FRACTIONS[part[-1]]
            part = part[:-1]
            if not part:
                continue
        if "/" in part:
            num, _, den = part.partition("/")
            try:
                total += float(num) / float(den)
            except ValueError, ZeroDivisionError:
                return None
            continue
        try:
            total += float(part)
        except ValueError:
            return None
    return total or None


def weight_in_text(text: str | None, quantity: float | None = None) -> float | None:
    """
    Finds a weight written in an ingredient's text, in grams: "about 1 ½ pounds" or "(680 g)" is the
    total, and "(6 oz each)" is multiplied by the quantity.
    """

    if not text:
        return None
    for match in _MASS_IN_TEXT.finditer(text):
        amount = _parse_number(match.group("num"))
        grams_per = _lookup(MASS_GRAMS, match.group("unit"))
        if not (amount and grams_per):
            continue
        grams = amount * grams_per
        if _EACH.match(text[match.end() :]):
            grams *= quantity or 1
        return grams
    return None


@dataclass
class GramsResult:
    grams: float | None
    status: IngredientNutritionStatus
    note: str | None = None


def _fmt(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _density(food: FdcFoodData) -> tuple[float, FdcPortion] | None:
    for portion in food.portions:
        kind, ml = _portion_measure(portion)
        if kind == "volume" and ml and portion.amount:
            return portion.grams / (portion.amount * ml), portion
    return None


def _grams_from_custom(
    quantity: float, unit: IngredientUnitCreate | None, custom: list[FdcPortion]
) -> GramsResult | None:
    """The user's own weights: matched by unit name, or for no unit, one named "each" (or the only one)"""

    def result(portion: FdcPortion) -> GramsResult:
        grams = quantity * portion.grams / (portion.amount or 1)
        note = f"Your weight: {_fmt(portion.amount)} {portion.name} = {_fmt(portion.grams)} g"
        return GramsResult(grams, IngredientNutritionStatus.ok, note)

    if unit:
        names = _unit_names(unit)
        for portion in custom:
            if _norm(portion.name) in names or any(_word_match(n, _norm(portion.name)) for n in names):
                return result(portion)
        return None

    for portion in custom:
        if _norm(portion.name) in ("each", "item", "whole", "piece", ""):
            return result(portion)
    countable = [p for p in custom if _portion_measure(p)[0] is None]
    if len(countable) == 1:
        return result(countable[0])
    return None


def _word_match(needle: str, haystack: str) -> bool:
    needle = needle.rstrip("s")
    return any(word.rstrip("s") == needle for word in haystack.split()) or (" " in needle and needle in haystack)


MAX_ITEM_COUNT = 24
"""Above this, an amount without a unit is read as grams rather than a count of whole items"""


def ingredient_grams(
    quantity: float | None,
    unit: IngredientUnitCreate | None,
    food: FdcFoodData,
    custom_portions: list[FdcPortion] | None = None,
    note: str | None = None,
) -> GramsResult:
    """
    Converts an ingredient amount to grams.

    In order: a mass unit; a weight written in the note ("7 thighs, about 1 ½ pounds"); the user's own
    weights for this food; then the USDA food's portions.
    """

    if unit:
        kind, _ = _standard_amount(quantity or 1, unit)
        is_mass = kind == "mass" or any(_lookup(MASS_GRAMS, n) is not None for n in _unit_names(unit))
    else:
        is_mass = False

    if not is_mass and (noted := weight_in_text(note, quantity)):
        return GramsResult(noted, IngredientNutritionStatus.ok, f"Using the weight in the note ({_fmt(noted)} g)")

    if not quantity:
        return GramsResult(None, IngredientNutritionStatus.no_quantity, "No amount, not counted")

    if not unit and quantity > MAX_ITEM_COUNT:
        # "200 canned corn" means 200 g that lost its unit, not 200 cans
        return GramsResult(
            quantity,
            IngredientNutritionStatus.estimated,
            f"No unit, and {_fmt(quantity)} is too many to count, so assumed {_fmt(quantity)} g",
        )

    custom = custom_portions or []
    if custom:
        result = _grams_from_custom(quantity, unit, custom)
        if result:
            return result

    if unit:
        kind, amount = _standard_amount(quantity, unit)
        if kind is None:
            for name in _unit_names(unit):
                if (grams := _lookup(MASS_GRAMS, name)) is not None:
                    kind, amount = "mass", quantity * grams
                    break
                if (ml := _lookup(VOLUME_ML, name)) is not None:
                    kind, amount = "volume", quantity * ml
                    break

        if kind == "mass" and amount is not None:
            return GramsResult(amount, IngredientNutritionStatus.ok)

        if kind == "volume" and amount is not None:
            density = _density(food)
            if density:
                grams_per_ml, portion = density
                return GramsResult(
                    amount * grams_per_ml,
                    IngredientNutritionStatus.ok,
                    f"Using {_fmt(portion.amount)} {portion.name} = {_fmt(portion.grams)} g",
                )
            return GramsResult(
                amount * WATER_DENSITY,
                IngredientNutritionStatus.estimated,
                "USDA has no volume measure for this food, so assumed 1 ml = 1 g",
            )

        # a descriptive unit such as "clove", "slice", "can" or "large". Portions that are themselves
        # a volume or mass ("cup (4.86 large eggs)") would match on the wrong word, so skip those.
        countable = [p for p in food.portions if _portion_measure(p)[0] is None]
        for name in _unit_names(unit):
            ranked = sorted(
                (p for p in countable if _word_match(name, _norm(p.name))),
                key=lambda p: (_norm(p.name) != name, not _norm(p.name).startswith(name)),
            )
            if ranked:
                portion = ranked[0]
                return GramsResult(
                    quantity * portion.grams / (portion.amount or 1),
                    IngredientNutritionStatus.ok,
                    f"Using {_fmt(portion.amount)} {portion.name} = {_fmt(portion.grams)} g",
                )

        return GramsResult(
            None,
            IngredientNutritionStatus.unknown_unit,
            f'Couldn\'t convert "{unit.name}" to grams. Add your own weight for it with the edit button',
        )

    # no unit, so it's a count of whole items ("2 eggs")
    countable = [p for p in food.portions if _portion_measure(p)[0] is None]
    for preferred in COUNT_PREFERENCE:
        for portion in countable:
            if _word_match(preferred, _norm(portion.name)):
                return GramsResult(
                    quantity * portion.grams / (portion.amount or 1),
                    IngredientNutritionStatus.estimated,
                    f"Assumed each is {portion.name} ({_fmt(portion.grams / (portion.amount or 1))} g)",
                )
    if countable:
        portion = countable[0]
        return GramsResult(
            quantity * portion.grams / (portion.amount or 1),
            IngredientNutritionStatus.estimated,
            f"Assumed each is {portion.name} ({_fmt(portion.grams / (portion.amount or 1))} g)",
        )

    return GramsResult(
        None,
        IngredientNutritionStatus.unknown_unit,
        "USDA has no per-item weight. Add your own (e.g. each = 150 g) with the edit button",
    )


NUTRITION_FIELDS = list(Nutrition.model_fields.keys())


@dataclass
class NutritionTotals:
    values: dict[str, float] = field(default_factory=dict)
    counted_fields: set[str] = field(default_factory=set)

    def add(self, food: FdcFoodData, grams: float) -> float | None:
        """Adds a food's nutrients for this many grams; returns the calories it added"""

        for key, per_100g in food.nutrients.items():
            if key not in NUTRITION_FIELDS:
                continue
            self.values[key] = self.values.get(key, 0) + per_100g * grams / 100
            self.counted_fields.add(key)

        if "calories" in food.nutrients:
            return food.nutrients["calories"] * grams / 100
        return None

    def per_serving(self, servings: float) -> Nutrition:
        servings = servings if servings and servings > 0 else 1
        out: dict[str, str | None] = {}
        for key in NUTRITION_FIELDS:
            if key not in self.counted_fields:
                out[key] = None
                continue
            value = self.values[key] / servings
            if key in ("calories", "sodium_content", "cholesterol_content"):
                out[key] = str(round(value))
            else:
                out[key] = _fmt(round(value, 1)) or "0"
        return Nutrition(**out)


PART_WORDS = {
    "skin",
    "giblet",
    "liver",
    "gizzard",
    "heart",
    "neck",
    "back",
    "feet",
    "fat",
    "bone",
    "broth",
    "stock",
    "juice",
    "peel",
    "powder",
    "dried",
    "dehydrated",
    "dry",
    "oil",
    "sauce",
    "seasoning",
    "flavored",
    "imitation",
    "substitute",
    "extract",
    "concentrate",
    "frozen",
    "canned",
    "babyfood",
    "infant",
    "formula",
    "restaurant",
    "cream",
    "mechanically",
    "variety",
}
"""Words that turn a food into a different product or cut when the query doesn't ask for them"""

NEGATIONS = ("no", "without", "free", "less")

MISSING_WORD_PENALTY = 4
"""Per query word a description lacks, on top of the lower coverage; "beef stock" isn't any beef"""


SYNONYMS = {"jasmine": "white", "basmati": "white", "stock": "broth"}
"""Words USDA doesn't use, mapped to the ones it does ("jasmine rice" is "Rice, white, long-grain")"""


def search_terms(name: str) -> str:
    """A food name in USDA's words, for searching"""
    return " ".join(SYNONYMS.get(w.lower(), w) for w in name.split())


def _words(text: str) -> list[str]:
    words = [w.rstrip("s") if len(w) > 3 else w for w in _norm(text).replace(".", " ").split() if w]
    return [SYNONYMS.get(w, w) for w in words]


def score_match(query: str, description: str, data_type: str | None = None) -> float:
    """
    Ranks a USDA search result for a Mealie food name; higher is better.

    USDA descriptions read like "Onions, raw" or "Chicken, broilers or fryers, thigh, meat and skin, raw".
    We favour results that contain every query word, lead with one of them and are raw/plain; and we
    penalise ones that negate a query word ("Chicken, canned, no broth" for "chicken broth"), or name a
    different part or product before the query is satisfied ("Chicken, skin (... thighs)" for "chicken thigh").
    """
    q_words = _words(query)
    d_words = _words(description)
    if not q_words or not d_words:
        return 0
    q_set = set(q_words)

    missing = sum(1 for w in q_set if w not in d_words)
    score = (1 - missing / len(q_set)) * 10 - missing * MISSING_WORD_PENALTY

    segments = [seg for seg in description.lower().split(",") if seg.strip()]
    first = _words(segments[0]) if segments else []
    if first and first[0] in q_set:
        score += 3
    if first and set(first) <= q_set:
        score += 2
    elif first and first[0] in q_set:
        # "Rice crackers" for "jasmine rice": the first part names a different product
        score -= len(set(first) - q_set) * 1.5
    if "raw" in d_words and "raw" not in q_set:
        score += 1.5
    score -= max(0, len(segments) - 2) * 0.4

    # where the last query word appears; part words before it describe what the food actually is
    matched_positions = [i for i, w in enumerate(d_words) if w in q_set]
    last_match = max(matched_positions) if matched_positions else -1
    for i, word in enumerate(d_words):
        if word in q_set:
            continue
        if word in NEGATIONS and i + 1 < len(d_words) and d_words[i + 1] in q_set:
            score -= 12
        elif word in PART_WORDS:
            score -= 4 if i < last_match or last_match < 0 else 1.5

    # SR Legacy has household weights ("1 clove", "1 thigh") that Foundation foods often lack
    if data_type == "SR Legacy":
        score += 1
    return score
