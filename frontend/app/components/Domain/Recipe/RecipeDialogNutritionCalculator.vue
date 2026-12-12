<template>
  <BaseDialog
    v-model="dialog"
    :icon="$globals.icons.foods"
    :title="$t('recipe.nutrition-calc-title')"
    width="900"
    :loading="loading"
    can-submit
    :submit-text="$t('recipe.nutrition-calc-apply')"
    :submit-icon="$globals.icons.check"
    :submit-disabled="!result || loading"
    @submit="apply"
  >
    <v-card-text class="pt-2">
      <p class="text-body-2 mb-2">
        {{ $t("recipe.nutrition-calc-description") }}
      </p>

      <v-progress-linear
        v-if="loading"
        indeterminate
        class="mb-2"
      />

      <template v-if="result">
        <div class="d-flex flex-wrap ga-2 mb-1">
          <v-chip
            v-for="item in summary"
            :key="item.key"
            size="small"
            label
          >
            {{ item.label }}: {{ item.value }} {{ item.suffix }}
          </v-chip>
        </div>
        <div class="text-caption mb-3">
          {{ $t("recipe.nutrition-calc-servings", { servings: result.servings }) }}
          <span v-if="notCounted > 0">
            · {{ $t("recipe.nutrition-calc-not-counted", { count: notCounted }) }}
          </span>
        </div>

        <v-table density="compact">
          <tbody>
            <tr
              v-for="(row, index) in result.ingredients"
              :key="row.referenceId || index"
            >
              <td style="width: 30%">
                {{ ingredientText(index, row) }}
              </td>
              <td>
                <div v-if="row.fdcDescription">
                  {{ row.fdcDescription }}
                </div>
                <div
                  v-if="row.note"
                  class="text-caption text-medium-emphasis"
                >
                  {{ row.note }}
                </div>
              </td>
              <td class="text-right text-no-wrap">
                <template v-if="row.grams !== null">
                  {{ row.grams }} g
                </template>
                <template v-if="row.calories !== null">
                  <br>
                  <span class="text-caption">{{ row.calories }} kcal</span>
                </template>
              </td>
              <td class="text-no-wrap">
                <v-chip
                  size="x-small"
                  :color="statusColor(row.status)"
                  label
                >
                  {{ $t(`recipe.nutrition-calc-status-${row.status}`) }}
                </v-chip>
              </td>
              <td class="text-right">
                <v-btn
                  v-if="row.foodId"
                  :icon="$globals.icons.edit"
                  :title="$t('recipe.nutrition-calc-change-match')"
                  size="small"
                  variant="text"
                  @click="openMatcher(row)"
                />
              </td>
            </tr>
          </tbody>
        </v-table>
        <p class="text-caption mt-2">
          {{ $t("recipe.nutrition-calc-unsaved-note") }}
        </p>
      </template>
    </v-card-text>

    <template #custom-card-action>
      <BaseButton
        :disabled="loading"
        @click="calculate"
      >
        <template #icon>
          {{ $globals.icons.refresh }}
        </template>
        {{ $t("recipe.nutrition-calc-recalculate") }}
      </BaseButton>
    </template>
  </BaseDialog>

  <!-- Choose a USDA match for one food -->
  <BaseDialog
    v-model="matcher.open"
    :icon="$globals.icons.search"
    :title="`${$t('recipe.nutrition-calc-choose-match')}: ${matcher.foodName}`"
    width="700"
    :loading="matcher.loading"
  >
    <v-card-text>
      <v-text-field
        v-model="matcher.query"
        :label="$t('recipe.nutrition-calc-search-usda')"
        :prepend-inner-icon="$globals.icons.search"
        variant="outlined"
        density="compact"
        hide-details
        autofocus
        @keydown.enter.prevent="search"
      />
      <v-list
        density="compact"
        max-height="400"
        class="overflow-y-auto mt-2"
      >
        <v-list-item
          v-for="option in matcher.results"
          :key="option.fdcId"
          :active="option.fdcId === matcher.currentFdcId"
          @click="choose(option.fdcId)"
        >
          <v-list-item-title class="text-wrap">
            {{ option.description }}
          </v-list-item-title>
          <v-list-item-subtitle>
            {{ [option.dataType, option.brand].filter(Boolean).join(" · ") }}
            <template v-if="option.caloriesPer100g !== null">
              · {{ $t("recipe.nutrition-calc-per-100g", { calories: Math.round(option.caloriesPer100g) }) }}
            </template>
          </v-list-item-subtitle>
        </v-list-item>
        <v-list-item v-if="matcher.searched && !matcher.results.length && !matcher.loading">
          <v-list-item-title>{{ $t("recipe.nutrition-calc-no-results") }}</v-list-item-title>
        </v-list-item>
      </v-list>
    </v-card-text>
    <template #custom-card-action>
      <BaseButton
        color="warning"
        :disabled="matcher.loading"
        @click="ignore"
      >
        <template #icon>
          {{ $globals.icons.close }}
        </template>
        {{ $t("recipe.nutrition-calc-dont-count") }}
      </BaseButton>
      <BaseButton
        class="ml-2"
        :disabled="matcher.loading"
        @click="resetMatch"
      >
        <template #icon>
          {{ $globals.icons.refresh }}
        </template>
        {{ $t("recipe.nutrition-calc-reset-match") }}
      </BaseButton>
    </template>
  </BaseDialog>
</template>

<script setup lang="ts">
import { useUserApi } from "~/composables/api";
import { alert } from "~/composables/use-toast";
import { useNutritionLabels } from "~/composables/recipes";
import type {
  FdcSearchResult,
  FoodNutritionMatchUpdate,
  IngredientNutritionBreakdown,
  IngredientNutritionStatus,
  Nutrition,
  RecipeIngredient,
  RecipeNutritionCalculation,
} from "~/lib/api/types/recipe";

interface Props {
  ingredients: RecipeIngredient[];
  servings: number;
}
const props = defineProps<Props>();
const dialog = defineModel<boolean>({ default: false });
const emit = defineEmits<{ (e: "apply", value: Nutrition): void }>();

const i18n = useI18n();
const api = useUserApi();
const { labels } = useNutritionLabels();

const loading = ref(false);
const result = ref<RecipeNutritionCalculation | null>(null);

function errorMessage(error: any): string {
  return error?.response?.data?.detail?.message || i18n.t("recipe.nutrition-calc-failed");
}

async function calculate() {
  loading.value = true;
  const { data, error } = await api.recipes.calculateNutrition({
    recipeIngredient: props.ingredients,
    recipeServings: props.servings,
  });
  loading.value = false;

  if (error || !data) {
    alert.error(errorMessage(error));
    return;
  }
  result.value = data;
}

watch(dialog, (open) => {
  if (open) {
    calculate();
  }
});

const summary = computed(() => {
  if (!result.value) return [];
  const nutrition = result.value.nutrition as Record<string, string | null>;
  return Object.entries(labels)
    .filter(([key]) => nutrition[key] !== null && nutrition[key] !== undefined)
    .map(([key, label]) => ({ key, label: label.label, suffix: label.suffix, value: nutrition[key] }));
});

const notCounted = computed(() => {
  if (!result.value) return 0;
  return result.value.ingredients.filter(i => i.grams === null && i.status !== "no_quantity" && i.status !== "ignored").length;
});

function ingredientText(index: number, row: IngredientNutritionBreakdown) {
  return row.display || props.ingredients[index]?.note || row.foodName || "";
}

function statusColor(status: IngredientNutritionStatus) {
  switch (status) {
    case "ok":
      return "success";
    case "estimated":
      return "info";
    case "ignored":
    case "no_quantity":
      return undefined;
    default:
      return "warning";
  }
}

function apply() {
  if (result.value) {
    emit("apply", result.value.nutrition);
  }
}

// ==========================================================
// Match fixing

const matcher = reactive({
  open: false,
  loading: false,
  searched: false,
  foodId: "",
  foodName: "",
  query: "",
  currentFdcId: null as number | null,
  results: [] as FdcSearchResult[],
});

async function search() {
  if (!matcher.query.trim()) return;
  matcher.loading = true;
  const { data, error } = await api.foods.searchNutrition(matcher.query.trim());
  matcher.loading = false;
  matcher.searched = true;
  if (error) {
    alert.error(errorMessage(error));
    return;
  }
  matcher.results = data || [];
}

function openMatcher(row: IngredientNutritionBreakdown) {
  if (!row.foodId) return;
  matcher.foodId = row.foodId;
  matcher.foodName = row.foodName || "";
  matcher.query = row.foodName || "";
  matcher.currentFdcId = row.fdcId;
  matcher.results = [];
  matcher.searched = false;
  matcher.open = true;
  search();
}

async function saveMatch(update: FoodNutritionMatchUpdate) {
  matcher.loading = true;
  const { error } = await api.foods.setNutritionMatch(matcher.foodId, update);
  matcher.loading = false;
  if (error) {
    alert.error(errorMessage(error));
    return;
  }
  matcher.open = false;
  await calculate();
}

function choose(fdcId: number) {
  return saveMatch({ fdcId, ignore: false });
}

function ignore() {
  return saveMatch({ fdcId: null, ignore: true });
}

function resetMatch() {
  return saveMatch({ fdcId: null, ignore: false });
}
</script>
