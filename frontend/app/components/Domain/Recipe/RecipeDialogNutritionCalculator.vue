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
        <div
          v-if="result.servingGrams"
          class="text-body-2 mb-1"
        >
          <strong>{{ $t("recipe.serving-weight-about", { grams: result.servingGrams }) }}</strong>
          {{ $t("recipe.nutrition-calc-weight-total", { grams: Math.round(result.totalGrams || 0) }) }}
          <span
            v-if="result.unweighedIngredients"
            class="text-warning"
          >
            · {{ $t("recipe.nutrition-calc-unweighed", { count: result.unweighedIngredients }) }}
          </span>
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
                <template v-if="row.protein !== null || row.fat !== null || row.carbohydrates !== null">
                  <br>
                  <span class="text-caption text-medium-emphasis">
                    {{ $t("recipe.nutrition-calc-macros", {
                      protein: macro(row.protein),
                      fat: macro(row.fat),
                      carbs: macro(row.carbohydrates),
                    }) }}
                  </span>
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

  <!-- Fix one food: pick its USDA match and/or give it your own weights -->
  <BaseDialog
    v-model="matcher.open"
    :icon="$globals.icons.search"
    :title="`${$t('recipe.nutrition-calc-choose-match')}: ${matcher.foodName}`"
    width="760"
    :loading="matcher.loading"
  >
    <v-card-text>
      <div class="text-subtitle-1 font-weight-medium mb-1">
        {{ $t("recipe.nutrition-calc-usda-match") }}
      </div>
      <div
        v-if="matcher.currentDescription"
        class="text-caption mb-2"
      >
        {{ $t("recipe.nutrition-calc-current-match", { description: matcher.currentDescription }) }}
      </div>
      <v-text-field
        v-model="matcher.query"
        :label="$t('recipe.nutrition-calc-search-usda')"
        :prepend-inner-icon="$globals.icons.search"
        :hint="$t('recipe.nutrition-calc-search-hint')"
        persistent-hint
        variant="outlined"
        density="compact"
        autofocus
        @keydown.enter.prevent.stop="search"
      />
      <v-alert
        v-if="matcher.searchError"
        type="warning"
        variant="tonal"
        density="compact"
        class="mt-2"
      >
        {{ matcher.searchError }}
      </v-alert>
      <v-list
        density="compact"
        max-height="300"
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
        <v-list-item v-if="matcher.searched && !matcher.results.length && !matcher.loading && !matcher.searchError">
          <v-list-item-title>{{ $t("recipe.nutrition-calc-no-results") }}</v-list-item-title>
        </v-list-item>
      </v-list>

      <v-divider class="my-3" />

      <div class="d-flex align-center">
        <div class="text-subtitle-1 font-weight-medium">
          {{ $t("recipe.nutrition-calc-own-label") }}
        </div>
        <v-spacer />
        <v-btn
          size="small"
          variant="text"
          @click="label.open = !label.open"
        >
          {{ label.open ? $t("general.close") : $t("recipe.nutrition-calc-own-label-enter") }}
        </v-btn>
      </div>
      <p class="text-caption mb-2">
        {{ $t("recipe.nutrition-calc-own-label-description") }}
      </p>
      <template v-if="label.open">
        <div class="d-flex flex-wrap ga-2 mb-2">
          <v-text-field
            v-model="label.description"
            :label="$t('recipe.nutrition-calc-own-label-name')"
            :placeholder="matcher.foodName"
            density="compact"
            variant="outlined"
            hide-details
            style="min-width: 220px"
          />
          <v-text-field
            v-model="label.servingName"
            :label="$t('recipe.nutrition-calc-own-label-serving')"
            :placeholder="$t('recipe.nutrition-calc-own-label-serving-placeholder')"
            density="compact"
            variant="outlined"
            hide-details
            style="max-width: 180px"
          />
          <v-number-input
            v-model="label.servingGrams"
            :label="$t('recipe.nutrition-calc-own-label-serving-grams')"
            :min="0"
            :precision="null"
            control-variant="hidden"
            density="compact"
            variant="outlined"
            hide-details
            style="max-width: 160px"
          />
        </div>
        <div class="d-flex flex-wrap ga-2">
          <v-number-input
            v-for="field in labelFields"
            :key="field.key"
            v-model="label.values[field.key]"
            :label="field.label"
            :suffix="field.suffix"
            :min="0"
            :precision="null"
            control-variant="hidden"
            density="compact"
            variant="outlined"
            hide-details
            style="max-width: 200px"
          />
        </div>
        <div class="d-flex mt-2">
          <BaseButton
            size="small"
            color="success"
            :disabled="matcher.loading || !(Number(label.servingGrams) > 0)"
            @click="saveLabel"
          >
            <template #icon>
              {{ $globals.icons.save }}
            </template>
            {{ $t("recipe.nutrition-calc-own-label-save") }}
          </BaseButton>
        </div>
      </template>

      <v-divider class="my-3" />

      <div class="text-subtitle-1 font-weight-medium">
        {{ $t("recipe.nutrition-calc-your-weights") }}
      </div>
      <p class="text-caption mb-2">
        {{ $t("recipe.nutrition-calc-your-weights-description") }}
      </p>
      <div
        v-for="(portion, i) in matcher.portions"
        :key="i"
        class="d-flex align-center ga-2 mb-1"
      >
        <v-text-field
          v-model="portion.name"
          :label="$t('recipe.nutrition-calc-weight-name')"
          density="compact"
          variant="outlined"
          hide-details
        />
        <v-number-input
          v-model="portion.grams"
          :label="$t('recipe.nutrition-calc-weight-grams')"
          :min="0"
          :precision="null"
          control-variant="hidden"
          density="compact"
          variant="outlined"
          hide-details
          style="max-width: 140px"
        />
        <v-btn
          :icon="$globals.icons.delete"
          size="small"
          variant="text"
          @click="matcher.portions.splice(i, 1)"
        />
      </div>
      <div class="d-flex ga-2 mt-2">
        <BaseButton
          size="small"
          @click="addPortion"
        >
          <template #icon>
            {{ $globals.icons.createAlt }}
          </template>
          {{ $t("recipe.nutrition-calc-add-weight") }}
        </BaseButton>
        <BaseButton
          size="small"
          color="success"
          :disabled="matcher.loading"
          @click="savePortions"
        >
          <template #icon>
            {{ $globals.icons.save }}
          </template>
          {{ $t("recipe.nutrition-calc-save-weights") }}
        </BaseButton>
      </div>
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
  FdcPortion,
  FdcSearchResult,
  FoodNutritionMatch,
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
const emit = defineEmits<{ (e: "apply", value: { nutrition: Nutrition; servingGrams: number | null }): void }>();

const i18n = useI18n();
const api = useUserApi();
const { labels } = useNutritionLabels();

const loading = ref(false);
const result = ref<RecipeNutritionCalculation | null>(null);

function errorMessage(error: any, fallback?: string): string {
  const detail = error?.response?.data?.detail;
  if (typeof detail?.message === "string") return detail.message;
  if (typeof detail === "string") return detail;
  const status = error?.response?.status;
  const base = fallback || i18n.t("recipe.nutrition-calc-failed");
  return status ? `${base} (HTTP ${status})` : base;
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

function macro(value: number | null | undefined) {
  if (value === null || value === undefined) {
    return "–";
  }
  return value >= 10 ? Math.round(value) : value;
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
    emit("apply", { nutrition: result.value.nutrition, servingGrams: result.value.servingGrams });
  }
}

// ==========================================================
// Match fixing

const matcher = reactive({
  open: false,
  loading: false,
  searched: false,
  searchError: "",
  foodId: "",
  foodName: "",
  unitName: "",
  query: "",
  currentFdcId: null as number | null,
  currentDescription: "",
  results: [] as FdcSearchResult[],
  portions: [] as FdcPortion[],
});

async function search() {
  if (!matcher.query.trim()) return;
  matcher.loading = true;
  matcher.searchError = "";
  const { data, error } = await api.foods.searchNutrition(matcher.query.trim());
  matcher.loading = false;
  matcher.searched = true;
  if (error) {
    matcher.results = [];
    matcher.searchError = i18n.t("recipe.nutrition-calc-search-failed", { message: errorMessage(error, "") || "?" });
    return;
  }
  matcher.results = data || [];
}

async function openMatcher(row: IngredientNutritionBreakdown) {
  if (!row.foodId) return;
  matcher.foodId = row.foodId;
  matcher.foodName = row.foodName || "";
  matcher.unitName = row.unitName || "";
  matcher.query = row.foodName || "";
  matcher.currentFdcId = row.fdcId;
  matcher.currentDescription = row.fdcDescription || "";
  matcher.results = [];
  matcher.portions = [];
  matcher.searched = false;
  matcher.searchError = "";
  matcher.open = true;

  resetLabel(null);
  const { data } = await api.foods.getNutritionMatch(row.foodId);
  resetLabel(data || null);
  matcher.portions = (data?.customPortions || []).map(p => ({ ...p }));
  if (!matcher.portions.length && (row.status === "unknown_unit" || row.status === "estimated")) {
    addPortion();
  }
  search();
}

function addPortion() {
  const used = new Set(matcher.portions.map(p => p.name));
  const name = matcher.unitName && !used.has(matcher.unitName) ? matcher.unitName : used.has("each") ? "" : "each";
  matcher.portions.push({ name, amount: 1, grams: 0 });
}

async function savePortions() {
  matcher.loading = true;
  const portions = matcher.portions
    .filter(p => p.name.trim() && Number(p.grams) > 0)
    .map(p => ({ name: p.name.trim(), amount: 1, grams: Number(p.grams) }));
  const { error } = await api.foods.setNutritionPortions(matcher.foodId, { portions });
  matcher.loading = false;
  if (error) {
    alert.error(errorMessage(error));
    return;
  }
  matcher.open = false;
  await calculate();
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

// ==========================================================
// Nutrition typed in from a label, for foods USDA doesn't have

// label order, as printed on a US nutrition facts label
const LABEL_KEYS = [
  "calories",
  "fatContent",
  "saturatedFatContent",
  "transFatContent",
  "unsaturatedFatContent",
  "cholesterolContent",
  "sodiumContent",
  "carbohydrateContent",
  "fiberContent",
  "sugarContent",
  "proteinContent",
] as const;
type LabelKey = typeof LABEL_KEYS[number];

const labelFields = computed(() =>
  LABEL_KEYS.map((key) => {
    const entry = (labels as Record<string, { label: string; suffix: string }>)[key];
    return { key, label: entry?.label || key, suffix: entry?.suffix || "" };
  }),
);

const label = reactive({
  open: false,
  description: "",
  servingName: "",
  servingGrams: null as number | null,
  values: {} as Partial<Record<LabelKey, number | null>>,
});

function snakeCase(key: string) {
  return key.replace(/[A-Z]/g, c => `_${c.toLowerCase()}`);
}

function resetLabel(match: FoodNutritionMatch | null) {
  label.open = false;
  label.description = "";
  label.servingName = "";
  label.servingGrams = null;
  label.values = {};

  const data = match?.foodData;
  if (match?.matchType !== "custom" || !data) return;

  // stored per 100 g; show it again as the label's serving
  const serving = data.portions?.[0];
  const grams = serving?.grams || 100;
  label.open = true;
  label.description = data.description;
  label.servingName = serving && serving.name !== "serving" ? `${serving.amount} ${serving.name}` : "";
  label.servingGrams = grams;
  for (const key of LABEL_KEYS) {
    const per100 = data.nutrients?.[snakeCase(key)];
    if (per100 !== undefined && per100 !== null) {
      label.values[key] = Math.round(per100 * grams) / 100;
    }
  }
}

function saveLabel() {
  const values = Object.fromEntries(
    LABEL_KEYS.map((key) => {
      const value = label.values[key];
      return [key, value === null || value === undefined || value === ("" as unknown) ? null : Number(value)];
    }),
  );
  return saveMatch({
    fdcId: null,
    ignore: false,
    custom: {
      description: label.description.trim(),
      servingName: label.servingName.trim(),
      servingGrams: Number(label.servingGrams),
      ...values,
    },
  });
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
