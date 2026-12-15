<template>
  <div v-if="valueNotNull || edit">
    <v-card class="mt-2">
      <v-card-title class="pt-2 pb-0">
        {{ $t("recipe.nutrition") }}
      </v-card-title>
      <v-card-subtitle class="pb-1">
        {{ $t("recipe.per-serving") }}
        <template v-if="servingGramsNumber">
          · {{ $t("recipe.serving-weight-about", { grams: servingGramsNumber }) }}
        </template>
      </v-card-subtitle>
      <v-divider class="mx-2 my-1" />
      <v-card-text v-if="edit">
        <template v-if="ingredients">
          <BaseButton
            class="mb-3"
            size="small"
            @click="calculatorOpen = true"
          >
            <template #icon>
              {{ $globals.icons.foods }}
            </template>
            {{ $t("recipe.nutrition-calc-button") }}
          </BaseButton>
          <RecipeDialogNutritionCalculator
            v-model="calculatorOpen"
            :ingredients="ingredients"
            :servings="servings"
            @apply="applyCalculation"
          />
        </template>
        <v-number-input
          v-if="servingGrams !== undefined"
          :model-value="servingGramsNumber"
          :label="$t('recipe.serving-weight')"
          :hint="$t('recipe.serving-weight-hint')"
          persistent-hint
          suffix="g"
          density="compact"
          autocomplete="off"
          variant="underlined"
          inset
          :precision="0"
          :min="0"
          class="mb-3"
          @update:model-value="servingGrams = $event ? String(Math.round($event)) : null"
        />
        <div
          v-for="(item, key, index) in modelValue"
          :key="index"
        >
          <v-number-input
            :model-value="parseNutritionValue(modelValue[key])"
            :label="labels[key].label"
            :suffix="labels[key].suffix"
            density="compact"
            autocomplete="off"
            variant="underlined"
            inset
            :precision="null"
            :min="0"
            @update:model-value="updateValue(key, $event)"
          />
        </div>
      </v-card-text>
      <v-list
        v-if="showViewer"
        density="compact"
        class="mt-0 pt-0"
      >
        <v-list-item
          v-for="(item, key, index) in renderedList"
          :key="index"
          style="min-height: 25px"
        >
          <v-list-item-title class="pl-2 d-flex">
            <div>{{ item.label }}</div>
            <div class="ml-auto mr-1">
              {{ item.value }}
            </div>
            <div>{{ item.suffix }}</div>
          </v-list-item-title>
        </v-list-item>
      </v-list>
      <RecipeGarminPublish
        v-if="showGarmin"
        :slug="slug"
      />
    </v-card>
  </div>
</template>

<script setup lang="ts">
import { parseNutritionValue, useNutritionLabels } from "~/composables/recipes";
import type { Nutrition, RecipeIngredient } from "~/lib/api/types/recipe";
import RecipeDialogNutritionCalculator from "~/components/Domain/Recipe/RecipeDialogNutritionCalculator.vue";
import RecipeGarminPublish from "~/components/Domain/Recipe/RecipeGarminPublish.vue";
import type { NutritionLabelType } from "~/composables/recipes/use-recipe-nutrition";

interface Props {
  edit?: boolean;
  /** When given (in edit mode), offers to calculate the values from these ingredients */
  ingredients?: RecipeIngredient[] | null;
  servings?: number;
  /** The saved recipe's slug; in view mode, offers to publish it to Garmin Connect when the server allows it */
  slug?: string;
}
const props = withDefaults(defineProps<Props>(), {
  edit: true,
  ingredients: null,
  servings: 1,
  slug: "",
});

const { $appInfo } = useNuxtApp();

const calculatorOpen = ref(false);

const modelValue = defineModel<Nutrition>({ required: true });
/** Weight of one serving in grams, as a string (kept in the recipe's extras). Undefined hides the field. */
const servingGrams = defineModel<string | null | undefined>("servingGrams", { default: undefined });

const servingGramsNumber = computed(() => parseNutritionValue(servingGrams.value ?? null));

function applyCalculation(event: { nutrition: Nutrition; servingGrams: number | null }) {
  modelValue.value = { ...modelValue.value, ...event.nutrition };
  if (event.servingGrams && servingGrams.value !== undefined) {
    servingGrams.value = String(Math.round(event.servingGrams));
  }
}

const { labels } = useNutritionLabels();
const valueNotNull = computed(() => {
  let key: keyof Nutrition;
  for (key in modelValue.value) {
    if (modelValue.value[key] !== null) {
      return true;
    }
  }
  return false;
});

const showViewer = computed(() => !props.edit && valueNotNull.value);
const showGarmin = computed(() => showViewer.value && !!props.slug && !!$appInfo?.enableGarminPublish);

function updateValue(key: number | string, value: number | null) {
  modelValue.value = { ...modelValue.value, [key]: value?.toString() ?? null };
}

// Build a new list that only contains nutritional information that has a value
const renderedList = computed(() => {
  return Object.entries(labels).reduce((item: NutritionLabelType, [key, label]) => {
    if (modelValue.value[key]?.trim()) {
      item[key] = {
        ...label,
        value: modelValue.value[key],
      };
    }
    return item;
  }, {});
});
</script>

<style lang="scss" scoped></style>
