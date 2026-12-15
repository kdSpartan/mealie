<template>
  <div class="px-4 pb-3">
    <div class="d-flex flex-wrap align-center ga-2">
      <BaseButton
        size="small"
        :loading="busy"
        :disabled="busy"
        @click="publish"
      >
        <template #icon>
          {{ $globals.icons.upload }}
        </template>
        {{ publication?.published ? $t("recipe.garmin-update-button") : $t("recipe.garmin-publish-button") }}
      </BaseButton>
      <BaseButton
        v-if="publication?.published"
        size="small"
        color="error"
        :disabled="busy"
        @click="unpublish"
      >
        <template #icon>
          {{ $globals.icons.delete }}
        </template>
        {{ $t("recipe.garmin-remove-button") }}
      </BaseButton>
    </div>
    <div class="text-caption mt-2">
      <template v-if="publication?.published && publishedAt">
        {{ $t("recipe.garmin-published-on", { date: publishedAt }) }}
      </template>
      <template v-else>
        {{ $t("recipe.garmin-publish-description") }}
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useUserApi } from "~/composables/api";
import { alert } from "~/composables/use-toast";
import type { RecipeGarminPublication } from "~/lib/api/types/recipe";

interface Props {
  slug: string;
}
const props = defineProps<Props>();

const i18n = useI18n();
const api = useUserApi();

const busy = ref(false);
const publication = ref<RecipeGarminPublication | null>(null);

const publishedAt = computed(() => {
  const value = publication.value?.publishedAt;
  return value ? new Date(value).toLocaleString() : "";
});

function errorMessage(error: any): string {
  const detail = error?.response?.data?.detail;
  if (typeof detail?.message === "string") return detail.message;
  if (typeof detail === "string") return detail;
  const status = error?.response?.status;
  const base = i18n.t("recipe.garmin-publish-failed");
  return status ? `${base} (HTTP ${status})` : base;
}

async function load() {
  const { data } = await api.recipes.getGarminPublication(props.slug);
  publication.value = data ?? null;
}

async function publish() {
  busy.value = true;
  const { data, error } = await api.recipes.publishToGarmin(props.slug);
  busy.value = false;
  if (error || !data) {
    alert.error(errorMessage(error));
    return;
  }
  publication.value = data;
  alert.success(
    data.status === "updated" ? i18n.t("recipe.garmin-updated") : i18n.t("recipe.garmin-published"),
  );
}

async function unpublish() {
  busy.value = true;
  const { data, error } = await api.recipes.unpublishFromGarmin(props.slug);
  busy.value = false;
  if (error || !data) {
    alert.error(errorMessage(error));
    return;
  }
  publication.value = data;
  alert.success(i18n.t("recipe.garmin-removed"));
}

onMounted(load);
watch(() => props.slug, load);
</script>
