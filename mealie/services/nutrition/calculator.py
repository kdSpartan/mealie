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


def _word_match(needle: str, haystack: str) -> bool:
    needle = needle.rstrip("s")
    return any(word.rstrip("s") == needle for word in haystack.split()) or (" " in needle and needle in haystack)


def ingredient_grams(quantity: float | None, unit: IngredientUnitCreate | None, food: FdcFoodData) -> GramsResult:
    """Converts an ingredient amount to grams using the unit and the USDA food's portions"""

    if not quantity:
        return GramsResult(None, IngredientNutritionStatus.no_quantity, "No amount, not counted")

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
            f'Couldn\'t convert "{unit.name}" to grams for this food',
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

    return GramsResult(None, IngredientNutritionStatus.unknown_unit, "No unit, and USDA has no per-item weight")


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


def score_match(query: str, description: str) -> float:
    """
    Ranks a USDA search result for a Mealie food name; higher is better.

    USDA descriptions read like "Onions, raw" or "Chicken, broilers or fryers, breast, meat only, raw".
    We favour results whose leading words are the query and that are raw/plain, and penalise long ones.
    """
    q_words = [w.rstrip("s") for w in _norm(query).replace(".", " ").split() if w]
    desc = _norm(description).replace(".", " ")
    segments = [s.strip() for s in description.lower().split(",")]
    d_words = [w.rstrip("s") for w in desc.split()]
    if not q_words:
        return 0

    covered = sum(1 for w in q_words if w in d_words) / len(q_words)
    score = covered * 10

    first = [w.rstrip("s") for w in _norm(segments[0]).split()] if segments else []
    if first and first[0] in q_words:
        score += 3
    if set(first) <= set(q_words):
        score += 2
    if "raw" in d_words and "raw" not in q_words:
        score += 1.5
    for word in ("babyfood", "infant", "formula", "restaurant", "fast food", "dehydrated"):
        if word in desc and word not in " ".join(q_words):
            score -= 4
    score -= max(0, len(segments) - 2) * 0.6
    return score
