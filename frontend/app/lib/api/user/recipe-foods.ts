import { BaseCRUDAPI } from "../base/base-clients";
import type {
  FdcSearchResult,
  FoodNutritionMatch,
  FoodNutritionMatchUpdate,
  FoodNutritionPortionsUpdate,
  IngredientFoodCreate,
  IngredientFoodOut,
} from "~/lib/api/types/recipe";

const prefix = "/api";

const routes = {
  food: `${prefix}/foods`,
  foodsFood: (tag: string) => `${prefix}/foods/${tag}`,
  foodsEmpty: `${prefix}/foods/empty`,
  merge: `${prefix}/foods/merge`,
  nutritionSearch: `${prefix}/foods/nutrition/search`,
  foodsFoodNutrition: (id: string) => `${prefix}/foods/${id}/nutrition`,
  foodsFoodNutritionPortions: (id: string) => `${prefix}/foods/${id}/nutrition/portions`,
};

export class FoodAPI extends BaseCRUDAPI<IngredientFoodCreate, IngredientFoodOut> {
  baseRoute: string = routes.food;
  itemRoute = routes.foodsFood;

  async getEmpty() {
    return await this.requests.get<IngredientFoodOut[]>(routes.foodsEmpty);
  }

  merge(fromId: string, toId: string) {
    return this.requests.put<IngredientFoodOut>(routes.merge, { fromFood: fromId, toFood: toId });
  }

  searchNutrition(query: string, genericOnly = false) {
    return this.requests.get<FdcSearchResult[]>(routes.nutritionSearch, { query, genericOnly });
  }

  getNutritionMatch(foodId: string) {
    return this.requests.get<FoodNutritionMatch>(routes.foodsFoodNutrition(foodId));
  }

  setNutritionMatch(foodId: string, data: FoodNutritionMatchUpdate) {
    return this.requests.put<FoodNutritionMatch, FoodNutritionMatchUpdate>(routes.foodsFoodNutrition(foodId), data);
  }

  setNutritionPortions(foodId: string, data: FoodNutritionPortionsUpdate) {
    return this.requests.put<FoodNutritionMatch, FoodNutritionPortionsUpdate>(
      routes.foodsFoodNutritionPortions(foodId),
      data,
    );
  }
}
