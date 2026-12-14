from functools import cached_property

from fastapi import APIRouter, Query
from pydantic import UUID4

from mealie.routes._base.base_controllers import BaseUserController
from mealie.routes._base.controller import controller
from mealie.routes._base.permissions import Perm, not_found, require
from mealie.routes._base.routers import MealieCrudRoute
from mealie.routes.recipe.nutrition import nutrition_http_error
from mealie.schema.recipe.recipe_nutrition_calculation import (
    FdcSearchResult,
    FoodNutritionMatch,
    FoodNutritionMatchUpdate,
    FoodNutritionPortionsUpdate,
)
from mealie.services.nutrition.nutrition_service import FoodNutritionService, NutritionNotConfigured
from mealie.services.nutrition.usda_client import UsdaApiError

router = APIRouter(prefix="/foods", tags=["Recipes: Foods"], route_class=MealieCrudRoute)


@controller(router)
class FoodNutritionController(BaseUserController):
    @cached_property
    def nutrition(self) -> FoodNutritionService:
        return FoodNutritionService(self.repos)

    @router.get("/nutrition/search", response_model=list[FdcSearchResult])
    async def search_usda(self, query: str = Query(..., min_length=1), generic_only: bool = False):
        """Searches USDA FoodData Central, to pick the right match for a food"""
        try:
            return await self.nutrition.search(query, generic_only=generic_only)
        except (NutritionNotConfigured, UsdaApiError) as e:
            raise nutrition_http_error(e) from e

    @router.get("/{item_id}/nutrition", response_model=FoodNutritionMatch)
    def get_match(self, item_id: UUID4):
        food = self.repos.ingredient_foods.get_one(item_id)
        if food is None:
            raise not_found("Food not found")
        return self.nutrition.food_match(food)

    @router.put(
        "/{item_id}/nutrition",
        response_model=FoodNutritionMatch,
        dependencies=[require(Perm.GROUP_ORGANIZE)],
    )
    async def set_match(self, item_id: UUID4, data: FoodNutritionMatchUpdate):
        """
        Links a food to a USDA food (`fdcId`), marks it as not counted (`ignore`), or clears the link
        (neither) so it is matched automatically again. Applies to every recipe that uses the food.
        """
        try:
            return await self.nutrition.set_match(item_id, data)
        except LookupError as e:
            raise not_found(str(e)) from e
        except (NutritionNotConfigured, UsdaApiError) as e:
            raise nutrition_http_error(e) from e

    @router.put(
        "/{item_id}/nutrition/portions",
        response_model=FoodNutritionMatch,
        dependencies=[require(Perm.GROUP_ORGANIZE)],
    )
    def set_portions(self, item_id: UUID4, data: FoodNutritionPortionsUpdate):
        """
        Sets the household's own weights for a food, such as "each" = 150 g or "clove" = 5 g.
        They are used before USDA's portions, and are kept if the USDA match changes.
        """
        try:
            return self.nutrition.set_custom_portions(item_id, data.portions)
        except LookupError as e:
            raise not_found(str(e)) from e
