"""
Publishes a recipe to Garmin Connect as a custom food with the recipe's per-serving nutrition.

Mealie doesn't talk to Garmin itself: the fitness dashboard (GARMIN_PUBLISH_URL) already holds the
Garmin Connect login and exposes PUT/GET/DELETE /api/recipes/garmin/{id}, authorized with
GARMIN_PUBLISH_API_KEY. Garmin has no official write API, so the dashboard uses unofficial requests
that can break when Garmin changes its private API.
"""

import re
from datetime import datetime
from typing import Any

import httpx
from pydantic import UUID4

from mealie.core.settings.settings import AppSettings
from mealie.schema.recipe.recipe import RecipeOut
from mealie.schema.recipe.recipe_garmin import RecipeGarminPublication
from mealie.services.nutrition.nutrition_service import SERVING_WEIGHT_EXTRA

REQUEST_TIMEOUT = 60  # the dashboard logs in to Garmin and makes a few requests

# Mealie Nutrition field -> dashboard field. Mealie stores sodium and cholesterol in mg, the rest in g.
FIELDS: dict[str, str] = {
    "protein_content": "protein_g",
    "carbohydrate_content": "carbs_g",
    "fat_content": "fat_g",
    "fiber_content": "fiber_g",
    "sugar_content": "sugar_g",
    "saturated_fat_content": "saturated_fat_g",
    "trans_fat_content": "trans_fat_g",
    "cholesterol_content": "cholesterol_mg",
    "sodium_content": "sodium_mg",
}

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


class GarminPublishNotConfigured(Exception):
    pass


class GarminPublishError(Exception):
    pass


def parse_amount(value: str | None) -> float | None:
    """The first number in a nutrition value such as "12.5", "12,5 g" or "about 300" """
    if value is None:
        return None
    match = _NUMBER.search(str(value))
    if not match:
        return None
    return float(match.group().replace(",", "."))


def build_payload(recipe: RecipeOut) -> dict[str, Any]:
    """The dashboard's request body for a recipe. Raises ValueError when there's nothing to publish."""
    nutrition = recipe.nutrition
    calories = parse_amount(nutrition.calories)
    if calories is None:
        raise ValueError("The recipe has no calories in its nutrition facts. Add them (or calculate them) first.")
    per_serving: dict[str, float] = {"calories": calories}
    for field, key in FIELDS.items():
        amount = parse_amount(getattr(nutrition, field))
        if amount is not None:
            per_serving[key] = amount
    payload: dict[str, Any] = {
        "source_id": str(recipe.id),
        "name": recipe.name[:100],
        "nutrition": per_serving,
    }
    # the weight of one serving lets Garmin show "1 serving = 200 g", so a weighed portion can be
    # logged as a fraction of a serving
    serving_grams = parse_amount((recipe.extras or {}).get(SERVING_WEIGHT_EXTRA))
    if serving_grams:
        payload["serving_grams"] = serving_grams
    return payload


class GarminPublisher:
    default_transport: httpx.AsyncBaseTransport | None = None
    """Tests set this to a mock transport"""

    def __init__(self, settings: AppSettings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not settings.GARMIN_PUBLISH_ENABLED:
            raise GarminPublishNotConfigured(
                "Publishing to Garmin needs the GARMIN_PUBLISH_URL and GARMIN_PUBLISH_API_KEY settings"
            )
        self.base_url = str(settings.GARMIN_PUBLISH_URL).rstrip("/")
        self.api_key = str(settings.GARMIN_PUBLISH_API_KEY)
        self.transport = transport or self.default_transport

    async def _request(self, method: str, recipe_id: UUID4, json: dict[str, Any] | None = None) -> httpx.Response:
        url = f"{self.base_url}/api/recipes/garmin/{recipe_id}"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT, transport=self.transport) as client:
                response = await client.request(method, url, headers=headers, json=json)
        except httpx.HTTPError as e:
            raise GarminPublishError(f"Could not reach the fitness dashboard: {e}") from e
        if response.status_code == 401:
            raise GarminPublishError("The fitness dashboard rejected the API key (check GARMIN_PUBLISH_API_KEY)")
        return response

    @staticmethod
    def _error(response: httpx.Response) -> GarminPublishError:
        try:
            detail = response.json().get("detail")
        except ValueError:
            detail = None
        return GarminPublishError(str(detail or f"The fitness dashboard answered {response.status_code}"))

    @staticmethod
    def _publication(data: dict[str, Any], status: str | None = None) -> RecipeGarminPublication:
        published_at = data.get("published_at")
        return RecipeGarminPublication(
            published=True,
            garmin_food_id=data.get("garmin_food_id"),
            published_at=datetime.fromisoformat(published_at) if published_at else None,
            status=status,
        )

    async def status(self, recipe_id: UUID4) -> RecipeGarminPublication:
        response = await self._request("GET", recipe_id)
        if response.status_code == 404:
            return RecipeGarminPublication(published=False)
        if response.is_error:
            raise self._error(response)
        return self._publication(response.json())

    async def publish(self, recipe: RecipeOut) -> RecipeGarminPublication:
        payload = build_payload(recipe)
        response = await self._request("PUT", recipe.id, json=payload)
        if response.is_error:
            raise self._error(response)
        data = response.json()
        return self._publication(data, status=data.get("status"))

    async def unpublish(self, recipe_id: UUID4) -> RecipeGarminPublication:
        response = await self._request("DELETE", recipe_id)
        if response.is_error and response.status_code != 404:
            raise self._error(response)
        return RecipeGarminPublication(published=False)
