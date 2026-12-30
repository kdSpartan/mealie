from enum import StrEnum

from pydantic import UUID4, Field

from mealie.schema._mealie import MealieModel
from mealie.schema._mealie.mealie_model import MealieOutModel

from .recipe_ingredient import RecipeIngredient
from .recipe_nutrition import Nutrition


class FdcPortion(MealieModel):
    """A household measure for a USDA food, e.g. "1 cup, chopped" weighs 160 g"""

    name: str
    amount: float = 1
    grams: float


class FdcFoodData(MealieModel):
    """The parts of a USDA FoodData Central food that the calculator needs, cached on the Mealie food"""

    fdc_id: int
    description: str
    data_type: str | None = None
    nutrients: dict[str, float] = {}
    """Nutrient amounts per 100 g, keyed by Nutrition field name (snake case)"""
    portions: list[FdcPortion] = []


class FdcSearchResult(MealieOutModel):
    fdc_id: int
    description: str
    data_type: str | None = None
    brand: str | None = None
    calories_per_100g: float | None = None


class FoodNutritionMatchType(StrEnum):
    auto = "auto"
    """Matched automatically by searching USDA for the food's name"""
    manual = "manual"
    """Chosen by a user"""
    ignored = "ignored"
    """A user marked this food as having no nutrition worth counting (e.g. water)"""
    custom = "custom"
    """A user typed in the food's nutrition from a label, for foods USDA doesn't have"""


class FoodNutritionMatch(MealieOutModel):
    food_id: UUID4
    food_name: str
    match_type: FoodNutritionMatchType | None = None
    food_data: FdcFoodData | None = None
    custom_portions: list[FdcPortion] = []
    """The household's own weights for this food (e.g. "each" = 150 g), used before USDA's"""


class FoodNutritionPortionsUpdate(MealieModel):
    portions: list[FdcPortion] = []


CUSTOM_FDC_ID = 0
"""fdc_id of a food whose nutrition a user typed in; USDA ids start at 1"""


class FoodNutritionCustom(MealieModel):
    """A nutrition label, as printed: the values are for one serving of serving_grams"""

    description: str = ""
    serving_name: str = ""
    """E.g. "1 packet" or "2 tbsp"; lets "1 packet taco seasoning" be weighed by this serving"""
    serving_grams: float = Field(gt=0)
    calories: float | None = Field(default=None, ge=0)
    fat_content: float | None = Field(default=None, ge=0)
    saturated_fat_content: float | None = Field(default=None, ge=0)
    trans_fat_content: float | None = Field(default=None, ge=0)
    unsaturated_fat_content: float | None = Field(default=None, ge=0)
    cholesterol_content: float | None = Field(default=None, ge=0)
    sodium_content: float | None = Field(default=None, ge=0)
    carbohydrate_content: float | None = Field(default=None, ge=0)
    fiber_content: float | None = Field(default=None, ge=0)
    sugar_content: float | None = Field(default=None, ge=0)
    protein_content: float | None = Field(default=None, ge=0)


class FoodNutritionMatchUpdate(MealieModel):
    fdc_id: int | None = None
    """The USDA food to use. Leave empty with ignore false to clear the match and allow auto-matching again."""
    ignore: bool = False
    custom: FoodNutritionCustom | None = None
    """Nutrition typed in from a label, used instead of a USDA food"""


class IngredientNutritionStatus(StrEnum):
    ok = "ok"
    estimated = "estimated"
    """Counted, but the weight is a guess (e.g. no exact portion for the unit)"""
    no_food = "no_food"
    """The ingredient has no linked food, usually because it hasn't been parsed"""
    no_match = "no_match"
    """No USDA food could be found for the food"""
    unknown_unit = "unknown_unit"
    """The amount couldn't be converted to grams"""
    no_quantity = "no_quantity"
    ignored = "ignored"
    recipe_reference = "recipe_reference"
    error = "error"


class IngredientNutritionBreakdown(MealieOutModel):
    reference_id: UUID4 | None = None
    display: str = ""
    food_id: UUID4 | None = None
    food_name: str | None = None
    unit_name: str | None = None
    match_type: FoodNutritionMatchType | None = None
    fdc_id: int | None = None
    fdc_description: str | None = None
    grams: float | None = None
    calories: float | None = None
    protein: float | None = None
    fat: float | None = None
    carbohydrates: float | None = None
    """Grams of each in this ingredient's whole amount, like calories"""
    status: IngredientNutritionStatus
    note: str | None = None


class RecipeNutritionCalculation(MealieOutModel):
    nutrition: Nutrition
    """Per serving"""
    servings: float
    ingredients: list[IngredientNutritionBreakdown] = []
    total_grams: float | None = None
    """Raw weight of the weighed ingredients; cooking changes it, so it's an estimate"""
    serving_grams: float | None = None
    """total_grams / servings, rounded to whole grams"""
    unweighed_ingredients: int = 0
    """Ingredients with an amount that couldn't be weighed, so serving_grams is low by their weight"""
    saved: bool = False


class RecipeNutritionCalculateRequest(MealieModel):
    recipe_ingredient: list[RecipeIngredient] = []
    recipe_servings: float = 0
