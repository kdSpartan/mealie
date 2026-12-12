from fastapi import APIRouter

from . import food_nutrition, foods, units

router = APIRouter()

router.include_router(food_nutrition.router)
router.include_router(foods.router)
router.include_router(units.router)
