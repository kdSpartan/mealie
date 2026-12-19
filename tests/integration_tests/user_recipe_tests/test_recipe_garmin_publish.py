import json

import httpx
import pytest
from fastapi.testclient import TestClient

from mealie.core.config import get_app_settings
from mealie.services.nutrition.garmin_publisher import GarminPublisher, parse_amount
from tests.utils import api_routes
from tests.utils.factories import random_string
from tests.utils.fixture_schemas import TestUser


class FakeDashboard:
    """Stands in for the fitness dashboard's /api/recipes/garmin endpoints"""

    def __init__(self) -> None:
        self.foods: dict[str, dict] = {}
        self.requests: list[tuple[str, str, dict | None, str | None]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, body, request.headers.get("authorization")))
        if request.headers.get("authorization") != "Bearer dash-key":
            return httpx.Response(401, json={"detail": "Missing or wrong API key"})
        source_id = request.url.path.rsplit("/", 1)[-1]
        if request.method == "PUT":
            status = "updated" if source_id in self.foods else "created"
            self.foods[source_id] = {"garmin_food_id": f"food-{source_id[:4]}", "body": body}
            return httpx.Response(
                200, json={"status": status, "garmin_food_id": self.foods[source_id]["garmin_food_id"]}
            )
        if source_id not in self.foods:
            return httpx.Response(404, json={"detail": "This recipe has not been published to Garmin"})
        if request.method == "GET":
            food = self.foods[source_id]
            return httpx.Response(
                200,
                json={
                    "name": "x",
                    "garmin_food_id": food["garmin_food_id"],
                    "published_at": "2026-12-15T01:00:00+00:00",
                },
            )
        del self.foods[source_id]
        return httpx.Response(200, json={"status": "deleted"})


@pytest.fixture
def dashboard(monkeypatch: pytest.MonkeyPatch) -> FakeDashboard:
    fake = FakeDashboard()
    settings = get_app_settings()
    monkeypatch.setattr(settings, "GARMIN_PUBLISH_URL", "https://fitness.example.com/")
    monkeypatch.setattr(settings, "GARMIN_PUBLISH_API_KEY", "dash-key")
    monkeypatch.setattr(GarminPublisher, "default_transport", httpx.MockTransport(fake.handle))
    return fake


def create_recipe(api_client: TestClient, user: TestUser, nutrition: dict) -> tuple[str, dict]:
    slug = api_client.post(api_routes.recipes, json={"name": random_string()}, headers=user.token).json()
    recipe = api_client.get(api_routes.recipes_slug(slug), headers=user.token).json()
    recipe["nutrition"] = nutrition
    assert api_client.put(api_routes.recipes_slug(slug), json=recipe, headers=user.token).status_code == 200
    return slug, recipe


def test_publish_requires_settings(api_client: TestClient, unique_user: TestUser, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(get_app_settings(), "GARMIN_PUBLISH_URL", None)
    slug, _ = create_recipe(api_client, unique_user, {"calories": "300"})
    assert api_client.post(f"/api/recipes/{slug}/garmin", headers=unique_user.token).status_code == 409
    assert api_client.get("/api/app/about").json()["enableGarminPublish"] is False


def test_publish_update_status_and_remove(api_client: TestClient, unique_user: TestUser, dashboard: FakeDashboard):
    assert api_client.get("/api/app/about").json()["enableGarminPublish"] is True
    slug, recipe = create_recipe(
        api_client,
        unique_user,
        {"calories": "412", "proteinContent": "35.5", "carbohydrateContent": "30 g", "sodiumContent": "800,5"},
    )
    route = f"/api/recipes/{slug}/garmin"

    response = api_client.get(route, headers=unique_user.token)
    assert response.status_code == 200
    assert response.json()["published"] is False

    response = api_client.post(route, headers=unique_user.token)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "created"
    method, path, body, auth = dashboard.requests[-1]
    assert (method, path, auth) == ("PUT", f"/api/recipes/garmin/{recipe['id']}", "Bearer dash-key")
    assert body == {
        "source_id": recipe["id"],
        "name": recipe["name"],
        "nutrition": {"calories": 412, "protein_g": 35.5, "carbs_g": 30, "sodium_mg": 800.5},
    }

    assert api_client.post(route, headers=unique_user.token).json()["status"] == "updated"
    status = api_client.get(route, headers=unique_user.token).json()
    assert status["published"] is True and status["publishedAt"].startswith("2026-12-15")

    response = api_client.delete(route, headers=unique_user.token)
    assert response.status_code == 200
    assert response.json()["published"] is False
    assert dashboard.foods == {}


def test_publish_without_calories_or_with_bad_key(
    api_client: TestClient, unique_user: TestUser, dashboard: FakeDashboard, monkeypatch: pytest.MonkeyPatch
):
    slug, _ = create_recipe(api_client, unique_user, {"proteinContent": "10"})
    response = api_client.post(f"/api/recipes/{slug}/garmin", headers=unique_user.token)
    assert response.status_code == 400
    assert dashboard.requests == []

    slug, _ = create_recipe(api_client, unique_user, {"calories": "100"})
    monkeypatch.setattr(get_app_settings(), "GARMIN_PUBLISH_API_KEY", "wrong")
    response = api_client.post(f"/api/recipes/{slug}/garmin", headers=unique_user.token)
    assert response.status_code == 424
    assert "API key" in response.json()["detail"]["message"]

    assert api_client.post("/api/recipes/does-not-exist/garmin", headers=unique_user.token).status_code == 404


@pytest.mark.parametrize(
    ("value", "expected"),
    [("12", 12), ("12.5 g", 12.5), ("12,5", 12.5), ("about 300", 300), ("", None), (None, None), ("n/a", None)],
)
def test_parse_amount(value: str | None, expected: float | None):
    assert parse_amount(value) == expected


def test_publish_sends_serving_weight(api_client: TestClient, unique_user: TestUser, dashboard: FakeDashboard):
    slug, recipe = create_recipe(api_client, unique_user, {"calories": "300"})
    recipe["extras"] = {"serving_weight_g": "200"}
    assert api_client.put(api_routes.recipes_slug(slug), json=recipe, headers=unique_user.token).status_code == 200

    assert api_client.post(f"/api/recipes/{slug}/garmin", headers=unique_user.token).status_code == 200
    body = dashboard.requests[-1][2]
    assert body["serving_grams"] == 200
