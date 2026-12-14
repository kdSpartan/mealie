from functools import cached_property

from fastapi import APIRouter, HTTPException, Path, status

from mealie.core import exceptions
from mealie.routes._base import controller
from mealie.routes._base.permissions import forbidden, not_found
from mealie.schema.recipe.recipe import RecipeDraft
from mealie.schema.recipe.recipe_nutrition_calculation import (
    RecipeNutritionCalculateRequest,
    RecipeNutritionCalculation,
)
from mealie.schema.response.responses import ErrorResponse
from mealie.services.nutrition.nutrition_service import FoodNutritionService, NutritionNotConfigured
from mealie.services.nutrition.usda_client import UsdaApiError

from ._base import BaseRecipeController

router = APIRouter(prefix="/recipes")


def nutrition_http_error(e: Exception) -> HTTPException:
    if isinstance(e, NutritionNotConfigured):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=ErrorResponse.respond(message=str(e)))
    return HTTPException(status.HTTP_502_BAD_GATEWAY, detail=ErrorResponse.respond(message=str(e)))


def recipe_http_error(e: Exception) -> Exception:
    if isinstance(e, exceptions.PermissionDenied):
        return forbidden("Permission Denied")
    if isinstance(e, exceptions.NoEntryFound):
        return not_found("No Entry Found")
    return e


@controller(router)
class RecipeNutritionController(BaseRecipeController):
    @cached_property
    def nutrition(self) -> FoodNutritionService:
        return FoodNutritionService(self.repos)

    @router.post("/nutrition/calculate", response_model=RecipeNutritionCalculation)
    async def calculate(self, data: RecipeNutritionCalculateRequest):
        """
        Calculates per-serving nutrition facts from a list of parsed ingredients, without saving anything
        except the USDA match cached on each food. The editor uses this so unsaved edits are included.
        """
        try:
            return await self.nutrition.calculate(data.recipe_ingredient, data.recipe_servings)
        except (NutritionNotConfigured, UsdaApiError) as e:
            raise nutrition_http_error(e) from e

    @router.post(
        "/{slug}/nutrition",
        response_model=RecipeNutritionCalculation,
    )
    async def calculate_for_recipe(
        self, slug: str = Path(..., description="A recipe's slug or id"), save: bool = False
    ):
        """Calculates a saved recipe's per-serving nutrition facts, and stores them on the recipe if `save` is true"""
        try:
            recipe = self.service.get_one(slug)
        except Exception as e:
            raise recipe_http_error(e) from e

        try:
            result = await self.nutrition.calculate(recipe.recipe_ingredient, recipe.recipe_servings)
        except (NutritionNotConfigured, UsdaApiError) as e:
            raise nutrition_http_error(e) from e

        if save:
            try:
                self.service.patch_one(recipe.slug, RecipeDraft(nutrition=result.nutrition))
            except Exception as e:
                self.handle_exceptions(e)
                raise
            result.saved = True

        return result
