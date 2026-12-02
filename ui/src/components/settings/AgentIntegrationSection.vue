<template>
  <section v-if="!otherSpace" class="ws-sect">
    <h2 class="ws-sectt">{{ t('agentAccess.title') }}</h2>
    <div class="ws-listcard">
      <div class="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        <header class="min-w-0">
          <h3 class="text-sm font-medium text-ink">
            {{ t('agentAccess.skillName') }}
          </h3>
          <p class="mt-1 text-xs leading-relaxed text-ink-3">
            {{ t('agentAccess.description') }}
          </p>
        </header>
        <form
          v-if="details?.enabled && details.personal_space"
          class="flex flex-wrap items-center gap-x-3 gap-y-2"
          @submit.prevent="generate"
        >
          <label class="flex items-center gap-2 text-xs">
            {{ t('agentAccess.validity') }}
            <select
              v-model.number="days"
              :disabled="generating"
              class="rounded-md border border-line bg-panel px-2 py-1 text-sm"
            >
              <option v-for="value in [7, 30, 90]" :key="value" :value="value">
                {{ t('agentAccess.validDays', { count: value }) }}
              </option>
            </select>
          </label>
          <BaseButton type="submit" size="sm" :loading="generating">
            {{ t('agentAccess.generate') }}
          </BaseButton>
        </form>
      </div>
      <p v-if="loading" role="status" class="px-4 pb-3 text-xs text-ink-3">
        {{ t('common.loading') }}
      </p>
      <p v-if="error" role="alert" class="px-4 pb-3 text-sm">{{ error }}</p>
      <p
        v-if="details && !details.enabled"
        class="px-4 pb-3 text-xs text-ink-3"
      >
        {{ t('agentAccess.unavailable') }}
      </p>
      <p
        v-else-if="details && !details.personal_space"
        class="px-4 pb-3 text-xs text-ink-3"
      >
        {{ t('agentAccess.noPersonalSpace') }}
      </p>
      <div
        v-if="prompt"
        class="mx-4 mb-3 space-y-2 rounded-lg border border-line p-3 text-xs text-ink-2"
      >
        <p class="leading-relaxed">{{ t('agentAccess.installHelp') }}</p>
        <p>
          {{
            t('agentAccess.codeExpiry', { date: date(issued.code_expires_at) })
          }}
        </p>
        <textarea
          readonly
          :value="prompt"
          :aria-label="t('agentAccess.copy')"
          rows="6"
          class="w-full rounded-lg border border-line bg-panel p-3 text-sm"
        />
        <BaseButton variant="secondary" size="sm" @click="copyPrompt">{{
          t('agentAccess.copy')
        }}</BaseButton>
        <span v-if="copied" role="status" class="ml-2 text-xs">{{
          t('agentAccess.copied')
        }}</span>
      </div>
      <section v-if="details?.enabled" class="border-t border-line">
        <div
          class="flex flex-wrap items-center justify-between gap-2 px-4 py-2"
        >
          <h3 v-if="connections.length">
            <button
              type="button"
              class="flex flex-wrap items-center gap-x-2 gap-y-1 rounded text-sm font-medium text-ink hover:text-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
              :aria-expanded="connectionsExpanded"
              aria-controls="agent-access-connections"
              @click="connectionsExpanded = !connectionsExpanded"
            >
              <span
                class="inline-block transition-transform motion-reduce:transition-none"
                :class="{ '-rotate-90': !connectionsExpanded }"
                aria-hidden="true"
                >▾</span
              >
              {{ t('agentAccess.manage') }}
              <span class="text-xs font-normal text-ink-3">
                {{ t('agentAccess.connectionCount', connections.length) }}
              </span>
            </button>
          </h3>
          <div v-else class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h3 class="text-sm font-medium text-ink">
              {{ t('agentAccess.manage') }}
            </h3>
            <p class="text-xs text-ink-3">
              {{ t('agentAccess.noGrant') }}
            </p>
          </div>
          <BaseButton variant="secondary" size="sm" @click="load">
            {{ t('agentAccess.refreshConnections') }}
          </BaseButton>
        </div>
        <div
          v-if="connections.length"
          v-show="connectionsExpanded"
          id="agent-access-connections"
        >
          <article
            v-for="connection in connections"
            :key="connection.id"
            class="mx-4 mb-3 space-y-2 rounded-lg border border-line p-3 text-xs text-ink-2"
          >
            <p class="text-sm font-medium text-ink">
              {{ connection.client_name }} ·
              {{ t(`agentAccess.connectionStates.${connection.state}`) }}
            </p>
            <p>
              {{ t('agentAccess.spaces') }}:
              {{
                connection.spaces.map((space) => space.name).join(', ') || '—'
              }}
            </p>
            <p>
              {{ t('agentAccess.permissions') }}:
              {{
                connection.scopes
                  .map((scope) => t(`agentAccess.scopes.${scope}`))
                  .join(', ')
              }}
            </p>
            <p v-if="connection.expires_at">
              {{ t('agentAccess.credentialExpiry') }}:
              {{ date(connection.expires_at) }}
            </p>
            <BaseButton
              variant="secondary"
              size="sm"
              :disabled="revoking !== null"
              @click="revoke(connection.id)"
              >{{ t('agentAccess.revoke') }}</BaseButton
            >
          </article>
        </div>
      </section>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { agentAccess } from '@/api/agentAccess'
import BaseButton from '@/components/ui/BaseButton.vue'

const props = defineProps({
  spaceId: { type: [String, Number], required: true }
})

const { t, locale } = useI18n()
const scopes = ['todos:read', 'reports:read', 'email:read', 'events:read']
const days = ref(30)
const details = ref(null)
const issued = ref(null)
const loading = ref(true)
const generating = ref(false)
const revoking = ref(null)
const connectionsExpanded = ref(false)
const copied = ref(false)
const error = ref('')
const otherSpace = computed(
  () =>
    details.value?.personal_space &&
    String(details.value.personal_space.id) !== String(props.spaceId)
)
const connections = computed(() => [
  ...(details.value?.connections ?? []),
  ...(details.value?.grant ? [{ ...details.value.grant, state: 'oauth' }] : [])
])
const prompt = computed(() =>
  issued.value?.code
    ? t('agentAccess.installPrompt', {
        skillUrl: details.value.setup_skill_url,
        setupUrl: details.value.setup_url,
        mcpUrl: details.value.mcp_url,
        exchangeUrl: details.value.exchange_url,
        code: issued.value.code
      })
    : ''
)
const date = (value) => new Date(value).toLocaleString(locale.value)

function clearPrompt() {
  issued.value = null
  copied.value = false
}
watch(days, clearPrompt)
onUnmounted(clearPrompt)

watch(issued, (connection, _, onCleanup) => {
  if (!connection) return
  const expiresAt = Date.parse(connection.code_expires_at)
  let timer
  async function refresh() {
    await load()
    if (issued.value !== connection) return
    const state = connections.value.find(
      (row) => row.id === connection.id
    )?.state
    if (
      state === 'connected' ||
      state === 'unverified' ||
      Date.now() >= expiresAt
    ) {
      clearPrompt()
      return
    }
    timer = setTimeout(refresh, 4000)
  }
  timer = setTimeout(refresh, 4000)
  onCleanup(() => clearTimeout(timer))
})

async function load() {
  error.value = ''
  try {
    details.value = await agentAccess.integration()
  } catch {
    error.value = t('agentAccess.loadError')
  } finally {
    loading.value = false
  }
}

async function generate() {
  if (!details.value?.personal_space || otherSpace.value || generating.value)
    return
  clearPrompt()
  generating.value = true
  error.value = ''
  try {
    issued.value = await agentAccess.issue({
      space_id: details.value.personal_space.id,
      scopes,
      days: days.value,
      client: 'native'
    })
    await load()
  } catch {
    error.value = t('agentAccess.generateError')
  } finally {
    generating.value = false
  }
}

async function copyPrompt() {
  try {
    await navigator.clipboard.writeText(prompt.value)
    copied.value = true
  } catch {
    error.value = t('agentAccess.copyError')
  }
}

async function revoke(id) {
  if (revoking.value !== null) return
  revoking.value = id
  error.value = ''
  try {
    await agentAccess.revoke(id)
    if (issued.value?.id === id) clearPrompt()
    await load()
  } catch {
    error.value = t('agentAccess.revokeError')
  } finally {
    revoking.value = null
  }
}

onMounted(load)
</script>
