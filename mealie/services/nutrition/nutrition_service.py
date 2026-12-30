"""
Calculates a recipe's nutrition facts from its parsed ingredients using USDA FoodData Central.

Each Mealie food is linked to one USDA food. The link and the USDA data it needs are cached in the
food's extras, so a food is only looked up once and a fix made on one recipe applies to every recipe.
"""

import json

from pydantic import UUID4, ValidationError

from mealie.repos.repository_factory import AllRepositories
from mealie.schema.recipe.recipe_ingredient import IngredientFoodOut, IngredientFoodSave, RecipeIngredient
from mealie.schema.recipe.recipe_nutrition_calculation import (
    CUSTOM_FDC_ID,
    FdcFoodData,
    FdcPortion,
    FdcSearchResult,
    FoodNutritionCustom,
    FoodNutritionMatch,
    FoodNutritionMatchType,
    FoodNutritionMatchUpdate,
    IngredientNutritionBreakdown,
    IngredientNutritionStatus,
    RecipeNutritionCalculation,
)
from mealie.services._base_service import BaseService

from .calculator import NutritionTotals, _words, ingredient_grams, score_match, search_terms
from .usda_client import (
    DATA_TYPES_ALL,
    DATA_TYPES_GENERIC,
    UsdaApiError,
    UsdaFoodDataClient,
    _parse_amount,
    check_calories,
    parse_search_result,
)

EXTRA_MATCH = "fdc_match"
EXTRA_ID = "fdc_id"
EXTRA_DESCRIPTION = "fdc_description"
EXTRA_DATA = "fdc_data"
EXTRA_KEYS = (EXTRA_MATCH, EXTRA_ID, EXTRA_DESCRIPTION, EXTRA_DATA)
EXTRA_PORTIONS = "nutrition_portions"
"""The household's own weights for a food; kept when the USDA match changes"""

SERVING_WEIGHT_EXTRA = "serving_weight_g"
"""Recipe extra holding the weight of one serving in grams (calculated or entered by hand)"""

MIN_AUTO_MATCH_SCORE = 6.0
"""Below this, an automatic match is more likely wrong than right, so we leave the food unmatched"""


class NutritionNotConfigured(Exception):
    pass


MATCHED_TYPES = (FoodNutritionMatchType.auto, FoodNutritionMatchType.manual, FoodNutritionMatchType.custom)


def custom_food_data(label: FoodNutritionCustom, food_name: str) -> FdcFoodData:
    """Turns a label's per-serving numbers into the per-100 g data USDA foods are cached as"""

    scale = 100 / label.serving_grams
    nutrients = {
        field: value * scale
        for field, value in label.model_dump(exclude={"description", "serving_name", "serving_grams"}).items()
        if value is not None
    }
    serving = label.serving_name.strip()
    amount, name = _parse_amount(serving) if serving else (1.0, "serving")
    return FdcFoodData(
        fdc_id=CUSTOM_FDC_ID,
        description=label.description.strip() or food_name,
        data_type="Custom",
        nutrients=nutrients,
        portions=[FdcPortion(name=name or "serving", amount=amount, grams=label.serving_grams)],
    )


class FoodNutritionService(BaseService):
    def __init__(self, repos: AllRepositories, client: UsdaFoodDataClient | None = None) -> None:
        super().__init__()
        self.repos = repos
        if client is None and self.settings.USDA_FDC_API_KEY:
            client = UsdaFoodDataClient(self.settings.USDA_FDC_API_KEY, self.settings.USDA_FDC_BASE_URL)
        self._client = client

    @property
    def client(self) -> UsdaFoodDataClient:
        if self._client is None:
            raise NutritionNotConfigured(
                "Nutrition calculation needs a USDA FoodData Central API key in the USDA_FDC_API_KEY setting"
            )
        return self._client

    # ==================================================================================================
    # Food <-> USDA links

    @staticmethod
    def read_match(food: IngredientFoodOut) -> tuple[FoodNutritionMatchType | None, FdcFoodData | None]:
        extras = food.extras or {}
        raw_match = str(extras.get(EXTRA_MATCH) or "")
        match_type: FoodNutritionMatchType | None = None
        if raw_match in FoodNutritionMatchType.__members__.values():
            match_type = FoodNutritionMatchType(raw_match)

        data = None
        if raw := extras.get(EXTRA_DATA):
            try:
                data = FdcFoodData.model_validate(json.loads(raw))
                if match_type != FoodNutritionMatchType.custom:
                    # foods matched before the calorie check existed are cached with the listed number;
                    # a user's own label is taken as typed
                    data.nutrients = check_calories(data.nutrients)
            except ValueError, ValidationError:
                data = None

        if match_type in MATCHED_TYPES and data is None:
            # the cache is unreadable; treat it as unmatched so it gets looked up again
            match_type = None
        return match_type, data

    @staticmethod
    def read_custom_portions(food: IngredientFoodOut) -> list[FdcPortion]:
        raw = (food.extras or {}).get(EXTRA_PORTIONS)
        if not raw:
            return []
        try:
            return [FdcPortion.model_validate(p) for p in json.loads(raw)]
        except ValueError, ValidationError, TypeError:
            return []

    def _save_extras(self, food: IngredientFoodOut, extras: dict) -> IngredientFoodOut:
        # mirror the foods PUT route: a full save model, so relations like aliases are kept as they are
        save_data = IngredientFoodSave.model_validate(
            {**food.model_dump(), "extras": extras, "group_id": self.repos.ingredient_foods.group_id}
        )
        updated = self.repos.ingredient_foods.update(food.id, save_data)
        food.extras = updated.extras
        return updated

    def set_custom_portions(self, food_id: UUID4, portions: list[FdcPortion]) -> FoodNutritionMatch:
        food = self.repos.ingredient_foods.get_one(food_id)
        if food is None:
            raise LookupError("Food not found")

        extras = {k: v for k, v in (food.extras or {}).items() if k != EXTRA_PORTIONS}
        cleaned = [p for p in portions if p.grams > 0 and (p.amount or 0) > 0]
        if cleaned:
            extras[EXTRA_PORTIONS] = json.dumps([p.model_dump() for p in cleaned])
        return self.food_match(self._save_extras(food, extras))

    def _save_match(
        self, food: IngredientFoodOut, match_type: FoodNutritionMatchType | None, data: FdcFoodData | None
    ) -> IngredientFoodOut:
        extras = {k: v for k, v in (food.extras or {}).items() if k not in EXTRA_KEYS}
        if match_type:
            extras[EXTRA_MATCH] = match_type.value
        if data:
            extras[EXTRA_ID] = str(data.fdc_id)
            extras[EXTRA_DESCRIPTION] = data.description
            extras[EXTRA_DATA] = data.model_dump_json()

        return self._save_extras(food, extras)

    def food_match(self, food: IngredientFoodOut) -> FoodNutritionMatch:
        match_type, data = self.read_match(food)
        return FoodNutritionMatch(
            food_id=food.id,
            food_name=food.name,
            match_type=match_type,
            food_data=data,
            custom_portions=self.read_custom_portions(food),
        )

    async def search(self, query: str, generic_only: bool = False) -> list[FdcSearchResult]:
        query = search_terms(query)
        if generic_only:
            foods = await self.client.search(query, DATA_TYPES_GENERIC)
        else:
            try:
                foods = await self.client.search(query, DATA_TYPES_ALL)
            except UsdaApiError as e:
                # branded/survey data is a bonus; don't let a problem with it hide the generic foods
                self.logger.warning(f"USDA search across all data types failed, retrying generic foods only: {e}")
                foods = await self.client.search(query, DATA_TYPES_GENERIC)

        results = [parse_search_result(food) for food in foods]
        # put the generic, best-scoring foods first; USDA ranks long branded names surprisingly high
        ranked = sorted(
            enumerate(results),
            key=lambda pair: (-score_match(query, pair[1].description, pair[1].data_type), pair[0]),
        )
        return [result for _, result in ranked]

    async def auto_match(self, food: IngredientFoodOut) -> FdcFoodData | None:
        """Searches USDA for the food's name and links the best generic result, if it's good enough"""

        def pick(results: list[dict]) -> tuple[float, dict] | None:
            best: tuple[float, dict] | None = None
            for rank, result in enumerate(results):
                # USDA's own ranking is a decent tie-breaker, so earlier results get a small bonus
                description = str(result.get("description") or "")
                score = score_match(food.name, description, result.get("dataType")) - rank * 0.05
                if best is None or score > best[0]:
                    best = (score, result)
            return best

        query = search_terms(food.name)
        results = await self.client.search(query, DATA_TYPES_GENERIC)
        best = pick(results)

        # A word USDA never uses ("extra" in "extra lean ground beef") can leave the plain food out of the
        # results. Search again without the words no result had, still scoring against the full name.
        found = {w for r in results for w in _words(str(r.get("description") or ""))}
        kept = [w for w in query.split() if any(part in found for part in _words(w))]
        if kept and len(kept) < len(query.split()):
            retry = pick(await self.client.search(" ".join(kept), DATA_TYPES_GENERIC))
            if retry and (best is None or retry[0] > best[0]):
                best = retry

        if best is None or best[0] < MIN_AUTO_MATCH_SCORE:
            return None

        data = await self.client.get_food(int(best[1]["fdcId"]))
        if data:
            self._save_match(food, FoodNutritionMatchType.auto, data)
        return data

    async def set_match(self, food_id: UUID4, update: FoodNutritionMatchUpdate) -> FoodNutritionMatch:
        food = self.repos.ingredient_foods.get_one(food_id)
        if food is None:
            raise LookupError("Food not found")

        if update.ignore:
            food = self._save_match(food, FoodNutritionMatchType.ignored, None)
        elif update.custom is not None:
            food = self._save_match(food, FoodNutritionMatchType.custom, custom_food_data(update.custom, food.name))
        elif update.fdc_id is None:
            food = self._save_match(food, None, None)
        else:
            data = await self.client.get_food(update.fdc_id)
            if data is None:
                raise LookupError(f"USDA food {update.fdc_id} not found")
            food = self._save_match(food, FoodNutritionMatchType.manual, data)

        return self.food_match(food)

    # ==================================================================================================
    # Recipe calculation

    async def _ingredient_breakdown(
        self, ingredient: RecipeIngredient, totals: NutritionTotals, looked_up: dict[UUID4, IngredientFoodOut]
    ) -> IngredientNutritionBreakdown:
        breakdown = IngredientNutritionBreakdown(
            reference_id=ingredient.reference_id,
            display=ingredient.display,
            status=IngredientNutritionStatus.ok,
        )

        if ingredient.referenced_recipe:
            breakdown.status = IngredientNutritionStatus.recipe_reference
            breakdown.note = "Linked recipes aren't counted yet"
            return breakdown

        if not ingredient.food or not getattr(ingredient.food, "id", None):
            breakdown.status = IngredientNutritionStatus.no_food
            breakdown.note = "Parse this ingredient so it's linked to a food"
            return breakdown

        food_id = ingredient.food.id
        if food_id is None:
            breakdown.status = IngredientNutritionStatus.no_food
            return breakdown
        if food_id in looked_up:
            food = looked_up[food_id]
        else:
            loaded = self.repos.ingredient_foods.get_one(food_id)
            if loaded is None:
                breakdown.status = IngredientNutritionStatus.no_food
                return breakdown
            food = loaded

        breakdown.food_id = food.id
        breakdown.food_name = food.name
        breakdown.unit_name = ingredient.unit.name if ingredient.unit else None

        match_type, data = self.read_match(food)
        if match_type is None and food_id not in looked_up:
            data = await self.auto_match(food)
            match_type = FoodNutritionMatchType.auto if data else None
        looked_up[food_id] = food

        breakdown.match_type = match_type
        # only the note: original_text is the line as first imported and isn't updated when the note is
        # edited, so a weight deleted from the note would keep being used
        text = ingredient.note or ""

        if match_type == FoodNutritionMatchType.ignored or data is None:
            if match_type == FoodNutritionMatchType.ignored:
                breakdown.status = IngredientNutritionStatus.ignored
                breakdown.note = "Marked as not counted"
            else:
                breakdown.status = IngredientNutritionStatus.no_match
                breakdown.note = "No USDA match found, choose one"
            # still weigh it when the amount allows (e.g. "1 cup water"), for the serving weight
            weighed = ingredient_grams(
                ingredient.quantity,
                ingredient.unit,  # type: ignore[arg-type]
                FdcFoodData(fdc_id=0, description=food.name),
                custom_portions=self.read_custom_portions(food),
                note=text,
            )
            if weighed.grams is not None:
                breakdown.grams = round(weighed.grams, 1)
            return breakdown

        breakdown.fdc_id = data.fdc_id
        breakdown.fdc_description = data.description

        grams = ingredient_grams(
            ingredient.quantity,
            ingredient.unit,  # type: ignore[arg-type]
            data,
            custom_portions=self.read_custom_portions(food),
            note=text,
        )
        breakdown.status = grams.status
        breakdown.note = grams.note
        if grams.grams is not None:
            breakdown.grams = round(grams.grams, 1)
            calories = totals.add(data, grams.grams)
            breakdown.calories = round(calories) if calories is not None else None
            breakdown.protein = self._grams_of(data, "protein_content", grams.grams)
            breakdown.fat = self._grams_of(data, "fat_content", grams.grams)
            breakdown.carbohydrates = self._grams_of(data, "carbohydrate_content", grams.grams)
        return breakdown

    @staticmethod
    def _grams_of(data: FdcFoodData, nutrient: str, grams: float) -> float | None:
        per_100g = data.nutrients.get(nutrient)
        return round(per_100g * grams / 100, 1) if per_100g is not None else None

    async def calculate(self, ingredients: list[RecipeIngredient], servings: float) -> RecipeNutritionCalculation:
        # fail fast with a clear message rather than a breakdown full of "no match"
        _ = self.client

        totals = NutritionTotals()
        looked_up: dict[UUID4, IngredientFoodOut] = {}
        breakdown: list[IngredientNutritionBreakdown] = []

        for ingredient in ingredients:
            try:
                breakdown.append(await self._ingredient_breakdown(ingredient, totals, looked_up))
            except UsdaApiError:
                raise
            except Exception as e:
                self.logger.exception(e)
                breakdown.append(
                    IngredientNutritionBreakdown(
                        reference_id=ingredient.reference_id,
                        display=ingredient.display,
                        status=IngredientNutritionStatus.error,
                        note="Something went wrong with this ingredient",
                    )
                )

        servings = servings if servings and servings > 0 else 1
        total_grams = sum(row.grams for row in breakdown if row.grams is not None)
        unweighed = sum(
            1
            for ingredient, row in zip(ingredients, breakdown, strict=True)
            if row.grams is None and ingredient.quantity and row.status != IngredientNutritionStatus.recipe_reference
        )
        return RecipeNutritionCalculation(
            nutrition=totals.per_serving(servings),
            servings=servings,
            ingredients=breakdown,
            total_grams=round(total_grams, 1) if total_grams else None,
            serving_grams=round(total_grams / servings) if total_grams else None,
            unweighed_ingredients=unweighed,
        )
