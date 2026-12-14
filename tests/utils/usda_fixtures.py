"""Trimmed-down USDA FoodData Central responses, shaped like the real API's"""

from typing import Any


def _nutrients(values: dict[str, tuple[float, str]]) -> list[dict[str, Any]]:
    return [
        {"nutrient": {"number": number, "name": number, "unitName": unit}, "amount": amount}
        for number, (amount, unit) in values.items()
    ]


def _search_nutrients(values: dict[str, tuple[float, str]]) -> list[dict[str, Any]]:
    return [
        {"nutrientNumber": number, "unitName": unit.upper(), "value": amount}
        for number, (amount, unit) in values.items()
    ]


FLOUR_NUTRIENTS = {
    "208": (364.0, "kcal"),
    "268": (1523.0, "kJ"),
    "203": (10.33, "g"),
    "204": (0.98, "g"),
    "205": (76.31, "g"),
    "291": (2.7, "g"),
    "269": (0.27, "g"),
    "307": (2.0, "mg"),
    "601": (0.0, "mg"),
    "606": (0.155, "g"),
    "645": (0.087, "g"),
    "646": (0.413, "g"),
}

EGG_NUTRIENTS = {
    "208": (143.0, "kcal"),
    "203": (12.56, "g"),
    "204": (9.51, "g"),
    "205": (0.72, "g"),
    "307": (142.0, "mg"),
    "601": (372.0, "mg"),
    "606": (3.126, "g"),
}

BUTTER_NUTRIENTS = {
    "208": (717.0, "kcal"),
    "203": (0.85, "g"),
    "204": (81.11, "g"),
    "307": (643.0, "mg"),
}


def _portion(modifier: str, grams: float, amount: float = 1) -> dict[str, Any]:
    return {"amount": amount, "modifier": modifier, "measureUnit": {"name": "undetermined"}, "gramWeight": grams}


FOODS: dict[int, dict[str, Any]] = {
    169761: {
        "fdcId": 169761,
        "description": "Wheat flour, white, all-purpose, enriched, bleached",
        "dataType": "SR Legacy",
        "foodNutrients": _nutrients(FLOUR_NUTRIENTS),
        "foodPortions": [_portion("cup", 125)],
    },
    171287: {
        "fdcId": 171287,
        "description": "Egg, whole, raw, fresh",
        "dataType": "SR Legacy",
        "foodNutrients": _nutrients(EGG_NUTRIENTS),
        "foodPortions": [
            _portion("cup (4.86 large eggs)", 243),
            _portion("extra large", 56),
            _portion("large", 50),
            _portion("medium", 44),
        ],
    },
    173410: {
        "fdcId": 173410,
        "description": "Butter, salted",
        "dataType": "SR Legacy",
        "foodNutrients": _nutrients(BUTTER_NUTRIENTS),
        "foodPortions": [_portion('pat (1" sq, 1/3" high)', 5), _portion("tbsp", 14.2), _portion("stick", 113)],
    },
}

SEARCH: dict[str, list[int]] = {
    "flour": [169761],
    "egg": [171287],
    "butter": [173410],
}


def search_results(query: str) -> list[dict[str, Any]]:
    results = []
    for word, ids in SEARCH.items():
        if word in query.lower():
            for fdc_id in ids:
                food = FOODS[fdc_id]
                results.append(
                    {
                        "fdcId": fdc_id,
                        "description": food["description"],
                        "dataType": food["dataType"],
                        "foodNutrients": _search_nutrients(
                            {
                                n["nutrient"]["number"]: (n["amount"], n["nutrient"]["unitName"])
                                for n in food["foodNutrients"]
                            }
                        ),
                    }
                )
    # a decoy that should never win an automatic match
    results.append({"fdcId": 1, "description": "Babyfood, cereal, mixed, with bananas, dry", "dataType": "SR Legacy"})
    return results


class FakeUsda:
    """Stands in for UsdaFoodDataClient._get (see `install`) and records what was asked"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_search_types: list[str] = []

    async def get(self, path: str, params: dict[str, Any]) -> Any:
        self.calls.append((path, params))
        if path == "/foods/search":
            if self.fail_search_types and set(self.fail_search_types) & set(params.get("dataType") or []):
                from mealie.services.nutrition.usda_client import UsdaApiError

                raise UsdaApiError("USDA FoodData Central returned HTTP 400")
            return {"foods": search_results(params["query"])}
        fdc_id = int(path.rsplit("/", 1)[-1])
        return FOODS.get(fdc_id)

    def count(self, path_start: str) -> int:
        return sum(1 for path, _ in self.calls if path.startswith(path_start))

    def install(self, monkeypatch: Any, client_cls: Any) -> None:
        fake = self

        async def _request(_client: Any, method: str, path: str, params: dict[str, Any], json: Any = None) -> Any:
            return await fake.get(path, {**params, **(json or {})})

        monkeypatch.setattr(client_cls, "_request", _request)
