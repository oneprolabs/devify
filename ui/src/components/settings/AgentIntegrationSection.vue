<template>
  <section class="space-y-6 rounded-xl border border-line bg-panel p-6">
    <header>
      <h2 class="text-sm font-medium text-ink">
        {{ t('agentAccess.skillName') }}
      </h2>
      <p class="mt-1 text-xs leading-relaxed text-ink-3">
        {{ t('agentAccess.description') }}
      </p>
    </header>
    <p v-if="loading" role="status">{{ t('common.loading') }}</p>
    <p v-if="error" role="alert" class="text-sm">{{ error }}</p>
    <p v-if="details && !details.enabled" class="text-sm text-ink-3">
      {{ t('agentAccess.unavailable') }}
    </p>
    <template v-if="details?.enabled">
      <form
        v-if="details.personal_space"
        class="space-y-4"
        @submit.prevent="generate()"
      >
        <p class="text-sm">
          <span class="font-medium text-ink"
            >{{ t('agentAccess.defaultSpace') }}:</span
          >
          {{ details.personal_space.name }}
        </p>
        <fieldset :disabled="generating" class="space-y-2">
          <legend class="mb-2 text-sm font-medium text-ink">
            {{ t('agentAccess.permissions') }}
          </legend>
          <div class="flex flex-wrap gap-x-5 gap-y-2">
            <label
              v-for="scope in choices"
              :key="scope"
              class="flex items-center gap-2 text-sm"
            >
              <input
                v-model="scopes"
                type="checkbox"
                :value="scope"
                class="rounded border-line text-accent focus:ring-accent"
              />
              {{ t(`agentAccess.scopes.${scope}`) }}
            </label>
          </div>
          <label class="flex flex-wrap items-center gap-3 text-sm">
            {{ t('agentAccess.validity') }}
            <select
              v-model.number="days"
              class="rounded-md border border-line bg-panel px-2 py-1"
            >
              <option v-for="value in [7, 30, 90]" :key="value" :value="value">
                {{ t('agentAccess.validDays', { count: value }) }}
              </option>
            </select>
          </label>
        </fieldset>
        <div class="flex flex-wrap items-center gap-3">
          <BaseButton
            type="submit"
            :loading="generating"
            :disabled="!scopes.length"
            >{{ t('agentAccess.generate') }}</BaseButton
          >
          <BaseButton
            v-if="details.workbuddy_url"
            type="button"
            variant="secondary"
            :disabled="generating || !scopes.length"
            @click="generate('workbuddy')"
            >{{ t('agentAccess.workbuddyGenerate') }}</BaseButton
          >
        </div>
      </form>
      <p v-else class="text-xs text-ink-3">
        {{ t('agentAccess.noPersonalSpace') }}
      </p>
      <div
        v-if="prompt"
        class="space-y-2 rounded-lg border border-line p-3 text-xs text-ink-2"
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
        <BaseButton
          variant="secondary"
          size="sm"
          @click="copy(prompt, 'prompt')"
          >{{ t('agentAccess.copy') }}</BaseButton
        >
        <span v-if="copied === 'prompt'" role="status" class="ml-2 text-xs">{{
          t('agentAccess.copied')
        }}</span>
      </div>
      <div
        v-if="issued?.client === 'workbuddy' && issued.access_token"
        class="space-y-2 rounded-lg border border-line p-3 text-xs text-ink-2"
      >
        <p>{{ t('agentAccess.workbuddyHelp') }}</p>
        <p>
          {{ t('agentAccess.credentialExpiry') }}: {{ date(issued.expires_at) }}
        </p>
        <div class="flex flex-wrap items-center gap-3">
          <a :href="details.workbuddy_url" class="text-accent underline">
            {{ t('agentAccess.workbuddyDownload') }}
          </a>
          <BaseButton
            variant="secondary"
            size="sm"
            @click="copy(issued.access_token, 'credential')"
          >
            {{ t('agentAccess.copyCredential') }}
          </BaseButton>
          <span v-if="copied === 'credential'" role="status">{{
            t('agentAccess.copied')
          }}</span>
        </div>
      </div>
      <section class="space-y-3 border-t border-line pt-5">
        <div class="flex items-center justify-between gap-2">
          <h3 class="text-sm font-medium text-ink">
            {{ t('agentAccess.manage') }}
          </h3>
          <BaseButton variant="secondary" size="sm" @click="load">{{
            t('agentAccess.refreshConnections')
          }}</BaseButton>
        </div>
        <p v-if="!connections.length" class="text-sm text-ink-3">
          {{ t('agentAccess.noGrant') }}
        </p>
        <article
          v-for="connection in connections"
          :key="connection.id"
          class="space-y-2 rounded-lg border border-line p-3 text-xs text-ink-2"
        >
          <p class="text-sm font-medium text-ink">
            {{ connection.client_name }} ·
            {{ t(`agentAccess.connectionStates.${connection.state}`) }}
          </p>
          <p>
            {{ t('agentAccess.spaces') }}:
            {{ connection.spaces.map((space) => space.name).join(', ') || '—' }}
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
      </section>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { agentAccess } from '@/api/agentAccess'
import BaseButton from '@/components/ui/BaseButton.vue'

const { t, locale } = useI18n()
const choices = ['todos:read', 'reports:read', 'email:read', 'events:read']
const scopes = ref(choices.slice(0, 3))
const days = ref(30)
const details = ref(null)
const issued = ref(null)
const loading = ref(true)
const generating = ref(false)
const revoking = ref(null)
const copied = ref(null)
const error = ref('')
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
  copied.value = null
}
watch([scopes, days], clearPrompt)
onUnmounted(clearPrompt)

watch(issued, (connection, _, onCleanup) => {
  if (!connection) return
  const expiresAt = Date.parse(
    connection.code_expires_at || connection.expires_at
  )
  let timer
  async function refresh() {
    await load()
    if (issued.value !== connection) return
    const state = connections.value.find(
      (row) => row.id === connection.id
    )?.state
    if (
      state === 'connected' ||
      (connection.code && state === 'unverified') ||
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

async function generate(client = 'native') {
  if (!scopes.value.length || generating.value) return
  clearPrompt()
  generating.value = true
  error.value = ''
  try {
    const connection = await agentAccess.issue({
      space_id: details.value.personal_space.id,
      scopes: scopes.value,
      days: days.value,
      client
    })
    issued.value = { ...connection, client }
    await load()
  } catch {
    error.value = t('agentAccess.generateError')
  } finally {
    generating.value = false
  }
}

async function copy(value, kind) {
  try {
    await navigator.clipboard.writeText(value)
    copied.value = kind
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
