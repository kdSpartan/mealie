import pytest
from fastapi.testclient import TestClient

from mealie.core.config import get_app_settings
from mealie.services.nutrition.usda_client import UsdaFoodDataClient
from tests.utils import api_routes
from tests.utils.factories import random_string
from tests.utils.fixture_schemas import TestUser
from tests.utils.usda_fixtures import FakeUsda

CALCULATE = "/api/recipes/nutrition/calculate"


@pytest.fixture
def usda(monkeypatch: pytest.MonkeyPatch) -> FakeUsda:
    fake = FakeUsda()
    monkeypatch.setattr(get_app_settings(), "USDA_FDC_API_KEY", "test-key")
    fake.install(monkeypatch, UsdaFoodDataClient)
    return fake


def create_food(api_client: TestClient, user: TestUser, name: str) -> dict:
    response = api_client.post(api_routes.foods, json={"name": name}, headers=user.token)
    assert response.status_code == 201
    return response.json()


def create_unit(api_client: TestClient, user: TestUser, abbreviation: str) -> dict:
    payload = {"name": random_string(), "abbreviation": abbreviation}
    response = api_client.post(api_routes.units, json=payload, headers=user.token)
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def unique_user(unique_user_fn_scoped: TestUser) -> TestUser:
    """A fresh group per test, so each can create foods with plain names like flour"""
    return unique_user_fn_scoped


@pytest.fixture
def ingredients(api_client: TestClient, unique_user: TestUser) -> list[dict]:
    flour = create_food(api_client, unique_user, "all-purpose flour")
    egg = create_food(api_client, unique_user, "eggs")
    water = create_food(api_client, unique_user, "water")
    cup = create_unit(api_client, unique_user, "cup")

    return [
        {"quantity": 2, "unit": cup, "food": flour, "note": ""},
        {"quantity": 2, "unit": None, "food": egg, "note": ""},
        {"quantity": 1, "unit": cup, "food": water, "note": ""},
        {"quantity": 0, "unit": None, "food": None, "note": "salt to taste"},
    ]


def test_calculate_requires_api_key(api_client: TestClient, unique_user: TestUser, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_app_settings(), "USDA_FDC_API_KEY", None)
    response = api_client.post(CALCULATE, json={"recipeIngredient": [], "recipeServings": 1}, headers=unique_user.token)
    assert response.status_code == 503


def test_calculate_auto_matches_and_caches(
    api_client: TestClient, unique_user: TestUser, usda: FakeUsda, ingredients: list[dict]
):
    body = {"recipeIngredient": ingredients, "recipeServings": 4}
    response = api_client.post(CALCULATE, json=body, headers=unique_user.token)
    assert response.status_code == 200, response.text
    data = response.json()

    flour, egg, water, salt = data["ingredients"]
    assert flour["status"] == "ok" and flour["grams"] == 250 and flour["matchType"] == "auto"
    assert flour["fdcDescription"].startswith("Wheat flour")
    assert egg["status"] == "estimated" and egg["grams"] == 88
    assert water["status"] == "no_match"
    assert salt["status"] == "no_food"

    # each row shows its own macros for the whole amount, to find which ingredient drives a total
    assert flour["protein"] == pytest.approx(25.8, abs=0.1)
    assert flour["fat"] == pytest.approx(2.5, abs=0.1)
    assert flour["carbohydrates"] == pytest.approx(190.8, abs=0.1)
    assert water["protein"] is None

    expected_calories = round((364 * 2.5 + 143 * 0.88) / 4)
    assert data["nutrition"]["calories"] == str(expected_calories)
    assert data["servings"] == 4

    # water isn't matched, but "1 cup" still weighs about 237 g; salt has no amount
    assert water["grams"] == pytest.approx(236.6, abs=0.1)
    assert data["totalGrams"] == pytest.approx(250 + 88 + 236.6, abs=0.2)
    assert data["servingGrams"] == round((250 + 88 + 236.6) / 4)
    assert data["unweighedIngredients"] == 0

    # the match is cached on the food, so a second calculation doesn't search USDA again for it
    stored = api_client.get(api_routes.foods_item_id(ingredients[0]["food"]["id"]), headers=unique_user.token).json()
    assert stored["extras"]["fdc_id"] == "169761"
    assert stored["extras"]["fdc_match"] == "auto"

    searches_before = usda.count("/foods/search")
    response = api_client.post(CALCULATE, json=body, headers=unique_user.token)
    assert response.status_code == 200
    # only "water", which still has no match, is searched again
    assert usda.count("/foods/search") == searches_before + 1


def test_manual_match_ignore_and_clear(
    api_client: TestClient, unique_user: TestUser, usda: FakeUsda, ingredients: list[dict]
):
    water_id = ingredients[2]["food"]["id"]
    egg_id = ingredients[1]["food"]["id"]
    route = f"/api/foods/{water_id}/nutrition"

    response = api_client.put(route, json={"ignore": True}, headers=unique_user.token)
    assert response.status_code == 200, response.text
    assert response.json()["matchType"] == "ignored"

    # pick butter for the egg by hand
    response = api_client.put(f"/api/foods/{egg_id}/nutrition", json={"fdcId": 173410}, headers=unique_user.token)
    assert response.status_code == 200
    assert response.json()["foodData"]["description"] == "Butter, salted"

    body = {"recipeIngredient": ingredients, "recipeServings": 1}
    data = api_client.post(CALCULATE, json=body, headers=unique_user.token).json()
    assert data["ingredients"][2]["status"] == "ignored"
    assert data["ingredients"][1]["matchType"] == "manual"
    assert data["ingredients"][1]["fdcDescription"] == "Butter, salted"

    response = api_client.get(route, headers=unique_user.token)
    assert response.json()["matchType"] == "ignored"

    # clearing lets it be matched automatically again
    response = api_client.put(route, json={}, headers=unique_user.token)
    assert response.json()["matchType"] is None
    food = api_client.get(api_routes.foods_item_id(water_id), headers=unique_user.token).json()
    assert "fdc_match" not in food["extras"]

    response = api_client.put(f"/api/foods/{egg_id}/nutrition", json={"fdcId": 424242}, headers=unique_user.token)
    assert response.status_code == 404


def test_search(api_client: TestClient, unique_user: TestUser, usda: FakeUsda):
    response = api_client.get("/api/foods/nutrition/search", params={"query": "egg"}, headers=unique_user.token)
    assert response.status_code == 200
    results = response.json()
    assert results[0]["fdcId"] == 171287
    assert results[0]["caloriesPer100g"] == 143
    assert "Branded" in usda.calls[-1][1]["dataType"]


def test_calculate_and_save_for_recipe(
    api_client: TestClient, unique_user: TestUser, usda: FakeUsda, ingredients: list[dict]
):
    slug = api_client.post(api_routes.recipes, json={"name": random_string()}, headers=unique_user.token).json()
    recipe = api_client.get(api_routes.recipes_slug(slug), headers=unique_user.token).json()
    recipe["recipeIngredient"] = ingredients
    recipe["recipeServings"] = 2
    assert api_client.put(api_routes.recipes_slug(slug), json=recipe, headers=unique_user.token).status_code == 200

    response = api_client.post(f"/api/recipes/{slug}/nutrition", params={"save": True}, headers=unique_user.token)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["saved"] is True
    assert recipe_extras_serving(api_client, unique_user, slug) == str(int(data["servingGrams"]))

    recipe = api_client.get(api_routes.recipes_slug(slug), headers=unique_user.token).json()
    assert recipe["nutrition"]["calories"] == data["nutrition"]["calories"]
    assert recipe["nutrition"]["proteinContent"] == data["nutrition"]["proteinContent"]
    assert len(recipe["recipeIngredient"]) == 4  # saving nutrition must not touch anything else

    response = api_client.post("/api/recipes/does-not-exist/nutrition", headers=unique_user.token)
    assert response.status_code == 404


def test_custom_portions_are_used_and_survive_rematching(
    api_client: TestClient, unique_user: TestUser, usda: FakeUsda, ingredients: list[dict]
):
    egg_id = ingredients[1]["food"]["id"]
    route = f"/api/foods/{egg_id}/nutrition/portions"

    response = api_client.put(route, json={"portions": [{"name": "each", "grams": 60}]}, headers=unique_user.token)
    assert response.status_code == 200, response.text
    assert response.json()["customPortions"][0]["grams"] == 60

    body = {"recipeIngredient": ingredients, "recipeServings": 1}
    data = api_client.post(CALCULATE, json=body, headers=unique_user.token).json()
    assert data["ingredients"][1]["grams"] == 120
    assert data["ingredients"][1]["status"] == "ok"

    # changing the USDA match keeps the household's weights
    api_client.put(f"/api/foods/{egg_id}/nutrition", json={"fdcId": 171287}, headers=unique_user.token)
    match = api_client.get(f"/api/foods/{egg_id}/nutrition", headers=unique_user.token).json()
    assert match["matchType"] == "manual"
    assert match["customPortions"] == [{"name": "each", "amount": 1.0, "grams": 60.0}]

    # and they can be cleared
    response = api_client.put(route, json={"portions": []}, headers=unique_user.token)
    assert response.json()["customPortions"] == []


def test_note_weight_is_used(api_client: TestClient, unique_user: TestUser, usda: FakeUsda, ingredients: list[dict]):
    ingredients[1]["note"] = "about 1 ½ pounds"
    body = {"recipeIngredient": ingredients[1:2], "recipeServings": 1}
    data = api_client.post(CALCULATE, json=body, headers=unique_user.token).json()
    assert data["ingredients"][0]["grams"] == pytest.approx(680.4, abs=0.1)


def test_weight_only_in_original_text_is_ignored(
    api_client: TestClient, unique_user: TestUser, usda: FakeUsda, ingredients: list[dict]
):
    # the weight was deleted from the note, but the imported line still has it
    ingredients[1]["note"] = ""
    ingredients[1]["originalText"] = "7 chicken thighs, about 1 ½ pounds"
    body = {"recipeIngredient": ingredients[1:2], "recipeServings": 1}
    data = api_client.post(CALCULATE, json=body, headers=unique_user.token).json()
    assert data["ingredients"][0]["grams"] != pytest.approx(680.4, abs=0.1)


def test_custom_label_nutrition(api_client: TestClient, unique_user: TestUser, usda: FakeUsda):
    seasoning = create_food(api_client, unique_user, "taco seasoning")
    packet = create_unit(api_client, unique_user, "packet")
    label = {
        "description": "Store brand taco seasoning",
        "servingName": "1 packet",
        "servingGrams": 28,
        "calories": 84,
        "fatContent": 0.5,
        "sodiumContent": 1400,
        "carbohydrateContent": 16,
        "proteinContent": 2,
    }
    route = f"/api/foods/{seasoning['id']}/nutrition"
    response = api_client.put(route, json={"custom": label}, headers=unique_user.token)
    assert response.status_code == 200, response.text
    match = response.json()
    assert match["matchType"] == "custom"
    assert match["foodData"]["nutrients"]["calories"] == pytest.approx(300)  # per 100 g
    assert match["foodData"]["portions"] == [{"name": "packet", "amount": 1.0, "grams": 28.0}]

    # "2 packets" is weighed with the label's serving and counted without any USDA lookup
    searches = usda.count("/foods/search")
    body = {"recipeIngredient": [{"quantity": 2, "unit": packet, "food": seasoning, "note": ""}], "recipeServings": 2}
    data = api_client.post(CALCULATE, json=body, headers=unique_user.token).json()
    row = data["ingredients"][0]
    assert row["status"] == "ok" and row["grams"] == 56 and row["matchType"] == "custom"
    assert row["fdcDescription"] == "Store brand taco seasoning"
    assert data["nutrition"]["calories"] == "84"
    assert data["nutrition"]["sodiumContent"] == "1400"
    assert usda.count("/foods/search") == searches

    # a serving size is required
    bad = {"custom": {**label, "servingGrams": 0}}
    assert api_client.put(route, json=bad, headers=unique_user.token).status_code == 422


def test_search_falls_back_to_generic_foods(api_client: TestClient, unique_user: TestUser, usda: FakeUsda):
    usda.fail_search_types = ["Branded"]
    response = api_client.get("/api/foods/nutrition/search", params={"query": "egg"}, headers=unique_user.token)
    assert response.status_code == 200
    assert response.json()[0]["fdcId"] == 171287
    assert usda.calls[-1][1]["dataType"] == ["Foundation", "SR Legacy"]


def recipe_extras_serving(api_client: TestClient, user: TestUser, slug: str) -> str | None:
    return api_client.get(api_routes.recipes_slug(slug), headers=user.token).json()["extras"].get("serving_weight_g")
