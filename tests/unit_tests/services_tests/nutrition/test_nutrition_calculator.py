import pytest

from mealie.schema.recipe.recipe_ingredient import IngredientUnitCreate
from mealie.schema.recipe.recipe_nutrition_calculation import FdcFoodData, FdcPortion, IngredientNutritionStatus
from mealie.services.nutrition.calculator import NutritionTotals, ingredient_grams, score_match
from mealie.services.nutrition.usda_client import check_calories, parse_food, parse_nutrients, parse_portions
from tests.utils.usda_fixtures import FOODS


@pytest.fixture
def flour() -> FdcFoodData:
    return parse_food(FOODS[169761])


@pytest.fixture
def egg() -> FdcFoodData:
    return parse_food(FOODS[171287])


@pytest.fixture
def butter() -> FdcFoodData:
    return parse_food(FOODS[173410])


def unit(name: str, **kwargs) -> IngredientUnitCreate:
    return IngredientUnitCreate(name=name, **kwargs)


def test_parse_nutrients_uses_kcal_and_sums_unsaturated_fat(flour: FdcFoodData):
    assert flour.nutrients["calories"] == 364
    assert flour.nutrients["sodium_content"] == 2
    assert flour.nutrients["unsaturated_fat_content"] == pytest.approx(0.5)
    assert "_monounsaturated_fat" not in flour.nutrients


def test_parse_nutrients_converts_units():
    nutrients = parse_nutrients(
        [
            {"nutrient": {"number": "307", "unitName": "g"}, "amount": 0.5},
            {"nutrient": {"number": "208", "unitName": "kJ"}, "amount": 418.4},
        ]
    )
    assert nutrients["sodium_content"] == 500
    assert "calories" not in nutrients  # kJ under 208 is skipped rather than mislabeled


@pytest.mark.parametrize(
    "query, better, worse",
    [
        (
            "beef stock",
            "Soup, stock, beef, home-prepared",
            "Beef, variety meats and by-products, mechanically separated beef, raw",
        ),
        ("jasmine rice", "Rice, white, long-grain, regular, raw, unenriched", "Rice crackers"),
        ("jasmine rice", "Rice, white, long-grain, regular, raw, unenriched", "Rice, brown, long-grain, raw"),
        (
            "canned corn",
            "Corn, sweet, yellow, canned, whole kernel, drained solids",
            "Corn, sweet, white, canned, cream style, no salt added",
        ),
    ],
)
def test_score_match_needs_every_word(query: str, better: str, worse: str):
    assert score_match(query, better, "SR Legacy") > score_match(query, worse, "SR Legacy")


def test_rice_crackers_are_not_good_enough_for_rice():
    assert score_match("jasmine rice", "Rice crackers", "SR Legacy") < 6


def test_large_count_without_unit_is_grams():
    corn = FdcFoodData(fdc_id=1, description="Corn", portions=[FdcPortion(name="can", amount=1, grams=482)])
    result = ingredient_grams(200, None, corn)
    assert result.grams == 200 and result.status == IngredientNutritionStatus.estimated
    assert ingredient_grams(2, None, corn).grams == 964


def test_check_calories_fixes_listed_calories_that_are_too_low():
    # a branded 93/7 ground beef listing 62 kcal per 100 g with ~152 kcal worth of macros
    beef = check_calories({"calories": 62, "protein_content": 20.5, "fat_content": 7, "carbohydrate_content": 0})
    assert beef["calories"] == pytest.approx(145)

    missing = check_calories({"protein_content": 20.5, "fat_content": 7})
    assert missing["calories"] == pytest.approx(145)


@pytest.mark.parametrize(
    "nutrients",
    [
        {"calories": 152, "protein_content": 20.5, "fat_content": 7},  # close enough
        {"calories": 230, "protein_content": 0, "fat_content": 0, "carbohydrate_content": 30},  # alcohol adds more
        {"calories": 5, "protein_content": 1, "fat_content": 0.2, "carbohydrate_content": 3},  # too small to judge
        {"calories": 0},  # no macros
    ],
)
def test_check_calories_leaves_plausible_values(nutrients: dict[str, float]):
    assert check_calories(nutrients) == nutrients


def test_parse_portions_for_survey_and_branded_foods():
    survey = parse_portions({"foodPortions": [{"portionDescription": "1/2 cup", "gramWeight": 60}]})
    assert survey[0].name == "cup" and survey[0].amount == 0.5 and survey[0].grams == 60

    branded = parse_portions({"servingSize": 30, "servingSizeUnit": "g", "householdServingFullText": "2 Tbsp"})
    assert branded[0].name == "Tbsp" and branded[0].amount == 2 and branded[0].grams == 30


def test_mass_units(flour: FdcFoodData):
    result = ingredient_grams(250, unit("gram", abbreviation="g"), flour)
    assert result.grams == 250 and result.status == IngredientNutritionStatus.ok

    result = ingredient_grams(1, unit("pound", abbreviation="lb"), flour)
    assert result.grams == pytest.approx(453.6, abs=0.1)


def test_volume_uses_usda_portion_density(flour: FdcFoodData):
    result = ingredient_grams(2, unit("cup"), flour)
    assert result.grams == pytest.approx(250)
    assert result.status == IngredientNutritionStatus.ok

    result = ingredient_grams(1, unit("tablespoon", abbreviation="tbsp"), flour)
    assert result.grams == pytest.approx(125 / 16, rel=0.01)


def test_standardized_unit(butter: FdcFoodData):
    # a "half cup" unit standardized as 0.5 cup should use butter's cup density from its tbsp portion
    result = ingredient_grams(1, unit("half cup", standard_quantity=0.5, standard_unit="cup"), butter)
    assert result.grams == pytest.approx(14.2 * 8, rel=0.01)


def test_descriptive_unit_matches_portion(butter: FdcFoodData):
    result = ingredient_grams(2, unit("stick", plural_name="sticks"), butter)
    assert result.grams == 226
    assert result.status == IngredientNutritionStatus.ok


def test_count_without_unit_prefers_medium(egg: FdcFoodData):
    result = ingredient_grams(2, None, egg)
    assert result.grams == 88
    assert result.status == IngredientNutritionStatus.estimated
    assert "medium" in (result.note or "")


def test_unit_size_word_matches_portion(egg: FdcFoodData):
    result = ingredient_grams(3, unit("large"), egg)
    assert result.grams == 150


def test_volume_without_density_falls_back_to_water(egg: FdcFoodData):
    food = FdcFoodData(fdc_id=1, description="Vanilla extract", nutrients={"calories": 288})
    result = ingredient_grams(1, unit("teaspoon", abbreviation="tsp"), food)
    assert result.grams == pytest.approx(4.93, abs=0.01)
    assert result.status == IngredientNutritionStatus.estimated


def test_unknown_unit_and_missing_quantity(flour: FdcFoodData):
    assert ingredient_grams(1, unit("handful"), flour).status == IngredientNutritionStatus.unknown_unit
    assert ingredient_grams(0, unit("cup"), flour).status == IngredientNutritionStatus.no_quantity
    assert ingredient_grams(None, None, flour).status == IngredientNutritionStatus.no_quantity


def test_totals_per_serving(flour: FdcFoodData, egg: FdcFoodData):
    totals = NutritionTotals()
    assert totals.add(flour, 250) == pytest.approx(910)
    totals.add(egg, 100)
    nutrition = totals.per_serving(4)

    assert nutrition.calories == str(round((910 + 143) / 4))
    assert nutrition.protein_content == str(round((10.33 * 2.5 + 12.56) / 4, 1))
    assert nutrition.cholesterol_content == "93"
    assert nutrition.trans_fat_content is None  # neither food reports it, so leave it blank rather than 0


def test_score_match_prefers_plain_ingredient():
    good = score_match("egg", "Egg, whole, raw, fresh")
    assert good > score_match("egg", "Egg substitute, powder, with added flavors, fortified")
    assert good > score_match("egg", "Babyfood, cereal, egg yolks and bacon")
    assert score_match("all-purpose flour", "Wheat flour, white, all-purpose, enriched, bleached") >= 6
    assert score_match("flour", "Babyfood, cereal, mixed, with bananas, dry") < 6


@pytest.mark.parametrize(
    "query, better, worse",
    [
        (
            "chicken thigh",
            "Chicken, broilers or fryers, thigh, meat and skin, raw",
            "Chicken, skin (drumsticks and thighs), raw",
        ),
        ("chicken broth", "Soup, chicken broth, ready-to-serve", "Chicken, canned, no broth"),
        ("garlic", "Garlic, raw", "Garlic powder"),
        ("lemon juice", "Lemon juice, raw", "Lemons, raw, without peel"),
    ],
)
def test_score_match_real_world_cases(query: str, better: str, worse: str):
    assert score_match(query, better) > score_match(query, worse)


def test_score_match_prefers_sr_legacy_for_household_weights():
    assert score_match("garlic", "Garlic, raw", "SR Legacy") > score_match("garlic", "Garlic, raw", "Foundation")


@pytest.mark.parametrize(
    "text, quantity, grams",
    [
        ("about 1 ½ pounds, *", 7, 680.4),
        ("about 1½ lbs", 7, 680.4),
        ("(680 g) boneless", 1, 680),
        ("6 oz each", 4, 680.4),
        ("1/2 lb", 1, 226.8),
        ("finely chopped", 1, None),
        ("cut into 2 inch pieces", 1, None),
    ],
)
def test_weight_in_text(text: str, quantity: float, grams: float | None):
    from mealie.services.nutrition.calculator import weight_in_text

    result = weight_in_text(text, quantity)
    if grams is None:
        assert result is None
    else:
        assert result == pytest.approx(grams, abs=0.1)


def test_note_weight_beats_count_but_not_a_mass_unit(egg: FdcFoodData):
    result = ingredient_grams(7, None, egg, note="about 1 ½ pounds")
    assert result.grams == pytest.approx(680.4, abs=0.1)
    assert result.status == IngredientNutritionStatus.ok

    # the unit already says how much; the note's weight is ignored
    result = ingredient_grams(100, unit("gram", abbreviation="g"), egg, note="about 1 pound")
    assert result.grams == 100


def test_custom_portions(egg: FdcFoodData):
    from mealie.schema.recipe.recipe_nutrition_calculation import FdcPortion

    custom = [FdcPortion(name="each", grams=60), FdcPortion(name="jumbo", grams=70)]
    result = ingredient_grams(2, None, egg, custom_portions=custom)
    assert result.grams == 120 and result.status == IngredientNutritionStatus.ok

    result = ingredient_grams(2, unit("jumbo"), egg, custom_portions=custom)
    assert result.grams == 140

    # a food with no USDA per-item weight at all
    shallot = FdcFoodData(fdc_id=2, description="Shallots, raw", nutrients={"calories": 72})
    assert ingredient_grams(1, None, shallot).status == IngredientNutritionStatus.unknown_unit
    result = ingredient_grams(1, None, shallot, custom_portions=[FdcPortion(name="small", grams=25)])
    assert result.grams == 25
