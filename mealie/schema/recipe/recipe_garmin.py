from datetime import datetime

from mealie.schema._mealie.mealie_model import MealieOutModel


class RecipeGarminPublication(MealieOutModel):
    """Whether a recipe is published to Garmin Connect as a custom food (through the fitness dashboard)"""

    published: bool = False
    garmin_food_id: str | None = None
    published_at: datetime | None = None
    status: str | None = None
    """After a publish: "created" or "updated" """
