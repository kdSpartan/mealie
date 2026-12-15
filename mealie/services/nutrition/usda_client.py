"""
Thin client for the USDA FoodData Central API (https://fdc.nal.usda.gov/api-guide).

FoodData Central data is public domain (CC0). An API key is free from https://api.data.gov/signup/.
"""

import re
from typing import Any

import httpx

from mealie.schema.recipe.recipe_nutrition_calculation import FdcFoodData, FdcPortion, FdcSearchResult

DATA_TYPES_GENERIC = ["Foundation", "SR Legacy"]
"""Generic ingredients with good portion data; used for automatic matching"""
DATA_TYPES_ALL = ["Foundation", "SR Legacy", "Survey (FNDDS)", "Branded"]

REQUEST_TIMEOUT = 20

# FoodData Central nutrient numbers -> Mealie Nutrition fields, in order of preference.
# Mealie stores calories in kcal, sodium and cholesterol in mg, everything else in g.
NUTRIENT_NUMBERS: dict[str, list[str]] = {
    "calories": ["208", "958", "957"],
    "protein_content": ["203"],
    "fat_content": ["204", "298"],
    "carbohydrate_content": ["205", "205.2"],
    "fiber_content": ["291"],
    "sugar_content": ["269", "269.3"],
    "sodium_content": ["307"],
    "cholesterol_content": ["601"],
    "saturated_fat_content": ["606"],
    "trans_fat_content": ["605"],
    "_monounsaturated_fat": ["645"],
    "_polyunsaturated_fat": ["646"],
}

EXPECTED_UNITS: dict[str, str] = {
    "calories": "kcal",
    "sodium_content": "mg",
    "cholesterol_content": "mg",
}


class UsdaApiError(Exception):
    pass


def _to_grams(amount: float, unit: str) -> float | None:
    unit = unit.lower()
    if unit in ("g", "gram", "grams"):
        return amount
    if unit in ("mg", "milligram"):
        return amount / 1000
    if unit in ("ug", "µg", "mcg"):
        return amount / 1_000_000
    return None


def _convert_unit(amount: float, unit: str, expected: str) -> float | None:
    unit = unit.lower()
    if unit == expected:
        return amount
    if expected == "kcal":
        return amount / 4.184 if unit == "kj" else None
    grams = _to_grams(amount, unit)
    if grams is None:
        return None
    return grams * 1000 if expected == "mg" else grams


def parse_nutrients(food_nutrients: list[dict[str, Any]]) -> dict[str, float]:
    """Pulls the nutrients Mealie tracks out of a FoodData Central `foodNutrients` list (per 100 g)"""

    by_number: dict[str, tuple[float, str]] = {}
    for item in food_nutrients:
        nutrient = item.get("nutrient") or {}
        number = str(nutrient.get("number") or item.get("nutrientNumber") or "")
        unit = str(nutrient.get("unitName") or item.get("unitName") or "")
        amount = item.get("amount", item.get("value"))
        if not number or amount is None or number in by_number:
            continue
        # energy is reported in both kcal and kJ under different numbers, but some datasets reuse one
        if number in ("208", "957", "958") and unit.lower() != "kcal":
            continue
        by_number[number] = (float(amount), unit)

    out: dict[str, float] = {}
    for field, numbers in NUTRIENT_NUMBERS.items():
        for number in numbers:
            if number not in by_number:
                continue
            amount, unit = by_number[number]
            converted = _convert_unit(amount, unit, EXPECTED_UNITS.get(field, "g"))
            if converted is not None:
                out[field] = converted
                break

    mono = out.pop("_monounsaturated_fat", None)
    poly = out.pop("_polyunsaturated_fat", None)
    if mono is not None or poly is not None:
        out["unsaturated_fat_content"] = (mono or 0) + (poly or 0)

    return check_calories(out)


CALORIE_MISMATCH = 0.35
"""How far a food's listed calories may be from what its protein, carbs and fat add up to"""


def check_calories(nutrients: dict[str, float]) -> dict[str, float]:
    """
    Replaces listed calories that don't fit the food's own macros.

    Some FoodData Central entries (mostly branded label data) list calories that are far off from their
    protein, carbs and fat, e.g. 62 kcal per 100 g for 93/7 ground beef. The 4/4/9 estimate is close
    enough for real foods, so a big mismatch means the listed number is the wrong one.
    """

    protein = nutrients.get("protein_content")
    fat = nutrients.get("fat_content")
    if protein is None or fat is None:
        return nutrients

    estimate = 4 * protein + 4 * nutrients.get("carbohydrate_content", 0) + 9 * fat
    if estimate < 40:
        # too little to judge; small rounding on a vegetable's label swings this a lot
        return nutrients

    listed = nutrients.get("calories")
    # only a number that's too low is fixed: alcohol and sugar alcohols legitimately push it the other way
    if listed is not None and listed >= (1 - CALORIE_MISMATCH) * estimate:
        return nutrients
    return {**nutrients, "calories": round(estimate, 1)}


_LEADING_NUMBER = re.compile(r"^\s*(\d+(?:\.\d+)?(?:/\d+)?)\s*(.*)$")


def _parse_amount(text: str) -> tuple[float, str]:
    """Splits "1/2 cup, diced" into (0.5, "cup, diced")"""

    match = _LEADING_NUMBER.match(text)
    if not match:
        return 1.0, text.strip()
    number, rest = match.groups()
    if "/" in number:
        num, den = number.split("/")
        value = float(num) / float(den) if float(den) else 1.0
    else:
        value = float(number)
    return value or 1.0, rest.strip()


def parse_portions(food: dict[str, Any]) -> list[FdcPortion]:
    portions: list[FdcPortion] = []

    for portion in food.get("foodPortions") or []:
        grams = portion.get("gramWeight")
        if not grams:
            continue

        amount = float(portion.get("amount") or 1)
        measure = ((portion.get("measureUnit") or {}).get("name") or "").strip()
        if measure.lower() in ("undetermined", "unknown"):
            measure = ""
        modifier = str(portion.get("modifier") or "").strip()
        # SR Legacy sometimes puts a numeric code in modifier
        if modifier.isdigit():
            modifier = ""
        name = " ".join(part for part in (measure, modifier) if part).strip()

        if not name and portion.get("portionDescription"):
            # Survey (FNDDS) only fills in a description like "1 cup" or "1 medium (7" to 7-7/8" long)"
            amount, name = _parse_amount(str(portion["portionDescription"]))
        if not name or name.lower().startswith("quantity not specified"):
            continue

        portions.append(FdcPortion(name=name, amount=amount, grams=float(grams)))

    # Branded foods describe one serving instead of a list of portions
    serving_size = food.get("servingSize")
    serving_unit = str(food.get("servingSizeUnit") or "").lower()
    household = str(food.get("householdServingFullText") or "").strip()
    if serving_size and serving_unit in ("g", "grm", "ml", "mlt") and household:
        amount, name = _parse_amount(household)
        portions.append(FdcPortion(name=name or household, amount=amount, grams=float(serving_size)))

    return portions


def parse_food(food: dict[str, Any]) -> FdcFoodData:
    return FdcFoodData(
        fdc_id=int(food["fdcId"]),
        description=str(food.get("description") or ""),
        data_type=food.get("dataType"),
        nutrients=parse_nutrients(food.get("foodNutrients") or []),
        portions=parse_portions(food),
    )


def parse_search_result(food: dict[str, Any]) -> FdcSearchResult:
    nutrients = parse_nutrients(food.get("foodNutrients") or [])
    return FdcSearchResult(
        fdc_id=int(food["fdcId"]),
        description=str(food.get("description") or ""),
        data_type=food.get("dataType"),
        brand=food.get("brandOwner") or food.get("brandName"),
        calories_per_100g=nutrients.get("calories"),
    )


class UsdaFoodDataClient:
    def __init__(self, api_key: str, base_url: str = "https://api.nal.usda.gov/fdc/v1") -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def _request(self, method: str, path: str, params: dict[str, Any], json: Any = None) -> Any:
        params = {**params, "api_key": self.api_key}
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
                response = await client.request(method, f"{self.base_url}{path}", params=params, json=json)
        except httpx.HTTPError as e:
            raise UsdaApiError(f"Could not reach USDA FoodData Central: {e.__class__.__name__}") from e

        if response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            raise UsdaApiError("USDA FoodData Central rejected the API key (check USDA_FDC_API_KEY)")
        if response.status_code == 429:
            raise UsdaApiError("USDA FoodData Central rate limit reached, try again later")
        if response.status_code >= 400:
            raise UsdaApiError(f"USDA FoodData Central returned HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as e:
            raise UsdaApiError("USDA FoodData Central returned an unreadable response") from e

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        return await self._request("GET", path, params)

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        return await self._request("POST", path, {}, json=body)

    async def search(
        self, query: str, data_types: list[str] | None = None, page_size: int = 25
    ) -> list[dict[str, Any]]:
        # POST takes the data types as a JSON list, which avoids any trouble with commas or
        # parentheses ("Survey (FNDDS)") in a query string
        data = await self._post(
            "/foods/search",
            {"query": query, "dataType": data_types or DATA_TYPES_ALL, "pageSize": page_size},
        )
        return [food for food in (data or {}).get("foods") or [] if food.get("fdcId")]

    async def get_food(self, fdc_id: int) -> FdcFoodData | None:
        data = await self._get(f"/food/{int(fdc_id)}", {})
        return parse_food(data) if data else None
