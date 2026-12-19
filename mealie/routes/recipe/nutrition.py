from functools import cached_property

from fastapi import APIRouter, HTTPException, Path, status

from mealie.core import exceptions
from mealie.routes._base import controller
from mealie.routes._base.permissions import forbidden, not_found
from mealie.schema.recipe.recipe import RecipeDraft, RecipeOut
from mealie.schema.recipe.recipe_garmin import RecipeGarminPublication
from mealie.schema.recipe.recipe_nutrition_calculation import (
    RecipeNutritionCalculateRequest,
    RecipeNutritionCalculation,
)
from mealie.schema.response.responses import ErrorResponse
from mealie.services.nutrition.garmin_publisher import (
    GarminPublisher,
    GarminPublishError,
    GarminPublishNotConfigured,
)
from mealie.services.nutrition.nutrition_service import (
    SERVING_WEIGHT_EXTRA,
    FoodNutritionService,
    NutritionNotConfigured,
)
from mealie.services.nutrition.usda_client import UsdaApiError

from ._base import BaseRecipeController

router = APIRouter(prefix="/recipes")


def nutrition_http_error(e: Exception) -> HTTPException:
    if isinstance(e, NutritionNotConfigured):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=ErrorResponse.respond(message=str(e)))
    return HTTPException(status.HTTP_502_BAD_GATEWAY, detail=ErrorResponse.respond(message=str(e)))


def garmin_http_error(e: Exception) -> HTTPException:
    # No 5xx status: a proxy such as Cloudflare replaces a 5xx answer with its own error page,
    # and the user then does not see the message.
    if isinstance(e, GarminPublishNotConfigured):
        return HTTPException(status.HTTP_409_CONFLICT, detail=ErrorResponse.respond(message=str(e)))
    if isinstance(e, ValueError):
        return HTTPException(status.HTTP_400_BAD_REQUEST, detail=ErrorResponse.respond(message=str(e)))
    return HTTPException(status.HTTP_424_FAILED_DEPENDENCY, detail=ErrorResponse.respond(message=str(e)))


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
                extras = dict(recipe.extras or {})
                if result.serving_grams:
                    extras[SERVING_WEIGHT_EXTRA] = str(int(result.serving_grams))
                self.service.patch_one(recipe.slug, RecipeDraft(nutrition=result.nutrition, extras=extras))
            except Exception as e:
                raise recipe_http_error(e) from e
            result.saved = True

        return result

    def _recipe_for_garmin(self, slug: str) -> tuple[RecipeOut, GarminPublisher]:
        try:
            recipe = self.service.get_one(slug)
        except Exception as e:
            raise recipe_http_error(e) from e
        try:
            return recipe, GarminPublisher(self.settings)
        except GarminPublishNotConfigured as e:
            raise garmin_http_error(e) from e

    @router.get("/{slug}/garmin", response_model=RecipeGarminPublication)
    async def get_garmin_publication(self, slug: str = Path(..., description="A recipe's slug or id")):
        """Whether the recipe is published to Garmin Connect as a custom food"""
        recipe, publisher = self._recipe_for_garmin(slug)
        try:
            return await publisher.status(recipe.id)
        except GarminPublishError as e:
            raise garmin_http_error(e) from e

    @router.post("/{slug}/garmin", response_model=RecipeGarminPublication)
    async def publish_to_garmin(self, slug: str = Path(..., description="A recipe's slug or id")):
        """
        Publishes the saved recipe to Garmin Connect as a custom food with its per-serving nutrition,
        through the fitness dashboard. Publishing again updates the same food.
        """
        recipe, publisher = self._recipe_for_garmin(slug)
        try:
            return await publisher.publish(recipe)
        except (GarminPublishError, ValueError) as e:
            raise garmin_http_error(e) from e

    @router.delete("/{slug}/garmin", response_model=RecipeGarminPublication)
    async def unpublish_from_garmin(self, slug: str = Path(..., description="A recipe's slug or id")):
        """Deletes the recipe's custom food from Garmin Connect"""
        recipe, publisher = self._recipe_for_garmin(slug)
        try:
            return await publisher.unpublish(recipe.id)
        except GarminPublishError as e:
            raise garmin_http_error(e) from e
