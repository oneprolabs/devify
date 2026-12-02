<template>
  <div class="min-h-screen bg-app-sub">
    <div
      v-if="failedNavigation"
      role="alert"
      :class="initialNavigation ? 'pt-24' : 'fixed inset-x-0 top-0 z-50'"
      class="flex flex-wrap items-center justify-center gap-3 bg-panel p-3 text-sm text-ink"
    >
      <span>{{ t('common.navigationError') }}</span>
      <button
        type="button"
        class="text-accent underline"
        @click="retryNavigation"
      >
        {{ t('common.retry') }}
      </button>
      <button type="button" class="text-accent underline" @click="reloadPage">
        {{ t('common.refresh') }}
      </button>
    </div>
    <BaseLoading
      v-else-if="initialNavigation || navigationLoading"
      role="status"
      :class="
        initialNavigation
          ? 'pt-24'
          : 'fixed right-3 top-3 z-50 rounded-lg bg-panel px-4 shadow'
      "
    />
    <ErrorBoundary>
      <router-view />
    </ErrorBoundary>
    <Toast />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import router, { failedNavigation, navigationLoading } from '@/router'
import BaseLoading from '@/components/ui/BaseLoading.vue'
import ErrorBoundary from '@/components/ui/ErrorBoundary.vue'
import Toast from '@/components/ui/Toast.vue'

const { t } = useI18n()
const initialNavigation = computed(
  () => router.currentRoute.value.matched.length === 0
)

function retryNavigation() {
  // The router's error hook displays a failed retry.
  void router.push(failedNavigation.value).catch(() => {})
}

function reloadPage() {
  window.location.reload()
}
</script>
