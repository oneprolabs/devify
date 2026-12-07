<template>
  <main
    class="grid min-h-screen place-items-center bg-app px-4 py-10 text-ink-1"
  >
    <section
      aria-labelledby="authorize-title"
      class="w-full max-w-md overflow-hidden rounded-2xl border border-line bg-panel shadow-lg"
    >
      <header class="border-b border-line px-6 py-6 sm:px-8">
        <div class="mb-4 flex items-center gap-3">
          <img src="/favicon-32x32.png" alt="" class="h-8 w-8" />
          <span class="text-sm font-semibold">AIMyChats × Codex</span>
          <span
            class="ml-auto rounded-full bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent"
          >
            {{ t('agentAccess.readOnlyBadge') }}
          </span>
        </div>
        <h1 id="authorize-title" class="text-xl font-semibold">
          {{ t('agentAccess.consentTitle') }}
        </h1>
        <p class="mt-2 text-sm leading-relaxed text-ink-2">
          {{ t('agentAccess.consentDescription') }}
        </p>
      </header>

      <div class="space-y-5 px-6 py-6 sm:px-8">
        <p v-if="!consent && loading" role="status" class="text-sm text-ink-2">
          {{ t('common.loading') }}
        </p>
        <p v-if="error" role="alert" class="text-sm text-ink-2">{{ error }}</p>
        <p
          v-if="forwarding || (consent?.reuse && loading)"
          role="status"
          class="text-sm text-ink-2"
        >
          {{ t('agentAccess.returningToCodex') }}
        </p>
        <iframe
          v-if="callbackUrl"
          :src="callbackUrl"
          title="Codex"
          sandbox
          referrerpolicy="no-referrer"
          hidden
        />
        <a
          v-if="callbackUrl && showCallbackHelp"
          :href="callbackUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="text-sm font-medium text-accent underline"
          >{{ t('agentAccess.manualCallback') }}</a
        >
        <form
          v-if="!forwarding && consent && !consent.reuse"
          class="space-y-5"
          @submit.prevent="approve"
        >
          <template v-if="consent.space">
            <div class="rounded-xl border border-line bg-app-sub px-4 py-3">
              <p class="text-xs font-medium text-ink-2">
                {{ t('agentAccess.defaultSpace') }}
              </p>
              <p class="mt-1 break-words text-sm font-semibold">
                {{ consent.space.name }}
              </p>
            </div>
            <div>
              <h2 class="mb-2 text-xs font-medium text-ink-2">
                {{ t('agentAccess.permissions') }}
              </h2>
              <ul
                class="divide-y divide-line rounded-xl border border-line px-4"
              >
                <li
                  v-for="scope in consent.scopes"
                  :key="scope"
                  class="flex gap-3 py-2.5 text-sm"
                >
                  <span aria-hidden="true" class="font-semibold text-accent"
                    >✓</span
                  >
                  {{ t(`agentAccess.scopes.${scope}`) }}
                </li>
              </ul>
            </div>
            <p class="text-xs leading-relaxed text-ink-2">
              {{ t('agentAccess.accessBoundary') }}
            </p>
          </template>
          <p v-else role="alert" class="text-sm text-ink-2">
            {{ t('agentAccess.noPersonalSpace') }}
          </p>
          <div
            class="flex flex-wrap justify-end gap-2 border-t border-line pt-4"
          >
            <BaseButton
              variant="secondary"
              type="button"
              :disabled="loading"
              @click="decide({ allow: false })"
            >
              {{ t('common.cancel') }}
            </BaseButton>
            <BaseButton
              v-if="consent.space"
              variant="primary"
              type="submit"
              :loading="loading"
            >
              {{ t('agentAccess.allow') }}
            </BaseButton>
          </div>
        </form>
        <BaseButton
          v-else-if="error"
          variant="secondary"
          :disabled="loading"
          @click="load"
        >
          {{ t('agentAccess.retry') }}
        </BaseButton>
      </div>
    </section>
  </main>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import BaseButton from '@/components/ui/BaseButton.vue'
import { agentAccess } from '@/api/agentAccess'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const request =
  typeof route.query.request === 'string' ? route.query.request : ''
const consent = ref(null)
const loading = ref(true)
const forwarding = ref(false)
const error = ref('')
const callbackUrl = ref('')
const showCallbackHelp = ref(false)
let timer
let active = true

async function checkCompletion(receipt, startedAt = Date.now()) {
  try {
    const completed = await agentAccess.completion(receipt)
    if (!active) return
    if (completed) {
      callbackUrl.value = ''
      await router.replace({
        name: 'SpaceSettings',
        params: { spaceId: consent.value.space.id }
      })
      return
    }
    const elapsed = Date.now() - startedAt
    showCallbackHelp.value = elapsed >= 2500
    if (elapsed < 55000) {
      timer = setTimeout(() => checkCompletion(receipt, startedAt), 1000)
      return
    }
  } catch {
    if (!active) return
  }
  callbackUrl.value = ''
  forwarding.value = false
  if (consent.value) consent.value.reuse = false
  error.value = t('agentAccess.consentError')
}

async function decide(decision) {
  loading.value = true
  error.value = ''
  try {
    const { redirect_url, completion } = await agentAccess.decide(
      request,
      decision
    )
    if (!active) return
    forwarding.value = true
    if (!completion) {
      window.location.replace(redirect_url)
      return
    }
    showCallbackHelp.value = false
    callbackUrl.value = redirect_url
    await checkCompletion(completion)
  } catch (err) {
    forwarding.value = false
    if (err.response?.status === 409 && consent.value)
      consent.value.reuse = false
    error.value = t('agentAccess.consentError')
  } finally {
    loading.value = false
  }
}

function approve() {
  if (!loading.value && consent.value?.space) {
    return decide({ allow: true, space_id: consent.value.space.id })
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    if (!request) throw new Error('Missing request')
    consent.value = await agentAccess.consent(request)
    if (consent.value.reuse) await decide({ allow: true })
  } catch {
    error.value = t('agentAccess.consentError')
  } finally {
    loading.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => {
  active = false
  clearTimeout(timer)
})
</script>
