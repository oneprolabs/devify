<template>
  <AppLayout :padded="false">
    <div class="analysis-page">
      <div v-if="error || spaceError" class="ws-alert" role="alert">
        {{ error || spaceError }}
        <button v-if="error" type="button" class="ws-btn" @click="loadActive">
          重试
        </button>
      </div>

      <div class="analysis-body">
        <div class="analysis-main">
          <AskWorkspace
            v-if="route.query.panel === 'ask'"
            :space-id="spaceId"
            :initial-question="String(route.query.q || '')"
            @select-citation="openEvidence"
          />
          <EventWorkspace
            v-else-if="activeTab === 'events'"
            :space-id="spaceId"
            :events="items.events"
            :remote-filters="true"
            :remote-filter="eventFilter"
            :filtered-total="eventTotal"
            :personal-todo-supported="personalTodoSupported"
            :personal-action-pending="personalActionPending"
            :personal-action-error="personalActionError"
            @filter-change="setEventFilter"
            :selected="selected"
            :loading="loading"
            :list-failed="listFailed"
            :detail-loading="detailLoading"
            :has-more="eventsHaveMore"
            :loading-more="eventsLoadingMore"
            :can-edit="canManage"
            :can-create="canCreate"
            @select="selectItem"
            @refresh="loadActive"
            @show-notes="openNotes"
            @edit="openEditForm"
            @create="openCreateForm"
            @ask="askAboutEvent"
            @load-more="loadMoreEvents"
            @select-citation="openEvidence"
            @update-personal-action="updatePersonalAction"
          />
          <NoteWorkspace
            v-else-if="activeTab === 'notes'"
            :space-id="spaceId"
            :notes="items.notes"
            :selected="selected"
            :loading="loading"
            :detail-loading="detailLoading"
            :can-create="canCreate"
            :can-edit="canManage"
            @select="selectItem"
            @create="openCreateForm"
            @edit="openEditForm"
            @add-evidence="addEvidence"
            @open-event="openEventEvidence"
            @open-message="openEvidence"
            @back-events="backToEvents"
          />
          <ReportWorkspace
            v-else
            :space-id="spaceId"
            :reports="items.reports"
            :selected="selected"
            :loading="loading"
            :detail-loading="detailLoading"
            :can-create="canCreate"
            @select="selectItem"
            @refresh="loadActive"
            @create="openCreateForm"
            @open-citation="openEvidence"
          />
        </div>
        <EvidenceDrawer
          v-if="evidence"
          :space-id="spaceId"
          :target="evidence"
          @close="closeEvidence"
          @navigate="openEvidence"
          @open-detail="openEvidenceDetail"
        />
      </div>

      <div v-if="formOpen" class="ws-modal-backdrop" @click.self="closeForm">
        <form class="ws-modal" @submit.prevent="submitForm">
          <div class="ws-modal-head">
            <h2>{{ formTitle }}</h2>
            <button type="button" class="ws-btn ghost" @click="closeForm">
              {{ t('common.close') }}
            </button>
          </div>
          <label class="ws-field">
            <span>{{ t('spaces.titleField') }}</span>
            <input v-model="form.title" required maxlength="500" />
          </label>
          <label v-if="form.kind !== 'report'" class="ws-field">
            <span>{{ t('spaces.contentField') }}</span>
            <textarea v-model="form.content" required rows="5"></textarea>
          </label>
          <div class="ws-modal-actions">
            <button type="button" class="ws-btn" @click="closeForm">
              {{ t('common.cancel') }}
            </button>
            <button
              type="submit"
              class="ws-btn primary"
              :disabled="formSubmitting"
            >
              {{ formSubmitting ? t('common.saving') : t('common.save') }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </AppLayout>
</template>

<script setup>
import { computed, nextTick, onScopeDispose, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { usePageRequests } from '@/composables/usePageRequests'
import AppLayout from '@/components/layout/AppLayout.vue'
import AskWorkspace from '@/components/spaces/AskWorkspace.vue'
import EvidenceDrawer from '@/components/spaces/EvidenceDrawer.vue'
import EventWorkspace from '@/components/spaces/EventWorkspace.vue'
import NoteWorkspace from '@/components/spaces/NoteWorkspace.vue'
import ReportWorkspace from '@/components/spaces/ReportWorkspace.vue'
import { spacesApi } from '@/api/spaces'

const props = defineProps({
  spaceId: { type: [String, Number], required: true }
})
const { t } = useI18n()
const router = useRouter()
const route = useRoute()

const space = ref(null)
const spaceError = ref('')
const activeTab = ref('events')
const items = ref({ notes: [], events: [], reports: [] })
const selected = ref(null)
const eventsHaveMore = ref(false)
const eventTotal = ref(null)
const eventFilter = ref({})
const personalTodoSupported = ref(false)
const personalActionPending = ref(false)
const personalActionError = ref('')
const requests = usePageRequests()
const EVENT_PAGE_SIZE = 25
let eventPage = 1
let loadedSpace
let filterTimer
onScopeDispose(() => clearTimeout(filterTimer))

function setEventFilter(filter) {
  eventFilter.value = filter
  clearTimeout(filterTimer)
  requests.cancel('list')
  requests.cancel('more')
  requests.cancel('detail')
  detailLoading.value = false
  loading.value = true
  filterTimer = setTimeout(() => loadActive({ useRouteSelection: false }), 250)
}

const eventsLoadingMore = ref(false)
const loading = ref(false)
const detailLoading = ref(false)
const error = ref('')
const listFailed = ref(false)
const formOpen = ref(false)
const formSubmitting = ref(false)
const formMode = ref('create')
const form = reactive({ kind: 'note', title: '', key: '', content: '' })

const canCreate = computed(
  () =>
    !!space.value &&
    space.value.status === 'active' &&
    (space.value.is_global_admin
      ? space.value.admin_takeover_active
      : ['owner', 'maintainer', 'user'].includes(space.value.role))
)
const canManage = computed(
  () =>
    !!space.value &&
    space.value.status === 'active' &&
    (space.value.is_global_admin
      ? space.value.admin_takeover_active
      : ['owner', 'maintainer'].includes(space.value.role))
)
function resetUnsupportedPersonalFilter(data) {
  personalTodoSupported.value = data.personal_todo_supported === true
  if (personalTodoSupported.value || !eventFilter.value.viewer_relevance)
    return false

  // An older server may have ignored the personal status filter.
  const { q } = eventFilter.value
  eventFilter.value = q ? { q } : {}
  return true
}

function tabFromRoute() {
  if (route.query.tab === 'reports' || route.query.report) return 'reports'
  if (route.query.tab === 'notes' || route.query.note) return 'notes'
  return 'events'
}

let listRequestId = 0
let detailRequestId = 0
const loadActive = async ({ useRouteSelection = true, eventId } = {}) => {
  clearTimeout(filterTimer)
  const requestId = ++listRequestId
  ++detailRequestId
  requests.cancel('more')
  requests.cancel('detail')
  const signal = requests.start('list')
  const tab = activeTab.value
  const spaceId = props.spaceId
  if (loadedSpace !== spaceId) {
    items.value = { notes: [], events: [], reports: [] }
    selected.value = null
    eventFilter.value = {}
    personalTodoSupported.value = false
    loadedSpace = spaceId
  }
  const previous = selected.value
  error.value = ''
  personalActionError.value = ''
  listFailed.value = false
  const requestedId =
    eventId ??
    (useRouteSelection &&
      (tab === 'events'
        ? route.query.event
        : tab === 'notes'
          ? route.query.note
          : route.query.report))
  const pinned = tab === 'events' && /^\d+$/.test(String(requestedId || ''))
  if (pinned) void selectItem({ id: requestedId })
  else if (!useRouteSelection) selected.value = null
  detailLoading.value = pinned
  loading.value = true
  eventsLoadingMore.value = false
  try {
    const response =
      tab === 'notes'
        ? await spacesApi.getNotes(spaceId, { page_size: 100 }, signal)
        : tab === 'events'
          ? await spacesApi.getEvents(
              spaceId,
              { ...eventFilter.value, page_size: EVENT_PAGE_SIZE },
              signal
            )
          : await spacesApi.getReports(spaceId, { page_size: 100 }, signal)
    if (signal.aborted || requestId !== listRequestId) return
    const data = response.data.data || response.data
    if (tab === 'events' && resetUnsupportedPersonalFilter(data)) {
      return loadActive({ useRouteSelection, eventId })
    }
    items.value[tab] = data.list || []
    if (tab === 'events') {
      const { pagination } = data
      eventPage = pagination?.page || 1
      eventTotal.value = pagination?.total ?? items.value.events.length
      eventsHaveMore.value = Boolean(pagination?.next)
    }
    const target =
      items.value[tab].find(
        (item) => String(item.id) === String(requestedId || previous?.id)
      ) || items.value[tab][0]
    if (!pinned) {
      selected.value = target || null
      if (target) void selectItem(target)
    }
  } catch (requestError) {
    if (!signal.aborted && requestId === listRequestId) {
      listFailed.value = true
      error.value = requestError.response?.data?.detail || t('spaces.loadError')
    }
  } finally {
    if (!signal.aborted && requestId === listRequestId) loading.value = false
  }
}

const loadMoreEvents = async () => {
  if (loading.value || !eventsHaveMore.value || eventsLoadingMore.value) return
  const signal = requests.start('more')
  eventsLoadingMore.value = true
  try {
    const response = await spacesApi.getEvents(
      props.spaceId,
      {
        ...eventFilter.value,
        page: eventPage + 1,
        page_size: EVENT_PAGE_SIZE
      },
      signal
    )
    if (signal.aborted) return
    const data = response.data.data || response.data
    if (resetUnsupportedPersonalFilter(data)) {
      return loadActive({ eventId: selected.value?.id })
    }
    items.value.events = [...items.value.events, ...(data.list || [])]
    eventPage = data.pagination?.page ?? eventPage + 1
    eventsHaveMore.value = Boolean(data.pagination?.next)
  } catch (requestError) {
    if (!signal.aborted)
      error.value = requestError.response?.data?.detail || t('spaces.loadError')
  } finally {
    if (!signal.aborted) eventsLoadingMore.value = false
  }
}

const selectItem = async (item) => {
  const signal = requests.start('detail')
  const requestId = ++detailRequestId
  const tab = activeTab.value
  selected.value = item.title ? item : null
  personalActionError.value = ''
  detailLoading.value = true
  const current = () => !signal.aborted && requestId === detailRequestId
  try {
    const response =
      tab === 'notes'
        ? await spacesApi.getNote(item.id, signal)
        : tab === 'events'
          ? await spacesApi.getEvent(item.id, signal)
          : await spacesApi.getReport(item.id, signal)
    if (!current()) return
    const data = response.data.data || response.data
    if (tab === 'events' && String(data.space_id) !== String(props.spaceId)) {
      selected.value = null
      error.value = t('spaces.loadError')
      return
    }
    selected.value = data
  } catch (requestError) {
    if (current())
      error.value = requestError.response?.data?.detail || t('spaces.loadError')
  } finally {
    if (current()) detailLoading.value = false
  }
}

const updatePersonalAction = async (action) => {
  const event = selected.value
  if (
    !personalTodoSupported.value ||
    event?.can_update_personal_actions !== true ||
    personalActionPending.value ||
    loading.value ||
    detailLoading.value
  )
    return

  const spaceId = props.spaceId
  const signal = requests.start('personal-action')
  const isCurrentView = () =>
    !signal.aborted && props.spaceId === spaceId && activeTab.value === 'events'
  personalActionPending.value = true
  personalActionError.value = ''
  try {
    await spacesApi.updateEventPersonalAction(event.id, action)
    if (isCurrentView()) {
      // Keep the detail open even if it no longer matches the list filter.
      await loadActive({ eventId: selected.value?.id })
    }
  } catch (requestError) {
    if (isCurrentView() && selected.value?.id === event.id) {
      personalActionError.value =
        requestError.response?.data?.detail || '无法更新个人待办。'
    }
  } finally {
    personalActionPending.value = false
  }
}

const evidence = ref(null)
let evidenceTrigger = null
const openEvidence = (citation) => {
  if (!citation) return
  evidenceTrigger = document.activeElement
  evidence.value = { ...citation }
}
const closeEvidence = async () => {
  evidence.value = null
  await nextTick()
  evidenceTrigger?.focus?.()
  evidenceTrigger = null
}
const openEventEvidence = (eventId) => {
  openEvidence({ kind: 'event', id: eventId })
}
const openEvidenceDetail = async (citation) => {
  await closeEvidence()
  if (!citation) return
  if (citation.kind === 'event') {
    await router.push({
      path: `/spaces/${props.spaceId}/analysis`,
      query: { event: citation.id }
    })
  } else if (citation.kind === 'note') {
    await router.push({
      path: `/spaces/${props.spaceId}/analysis`,
      query: { note: citation.id }
    })
  } else {
    await router.push(
      `/spaces/${props.spaceId}/chats?conversation_id=${citation.conversation_id || ''}&message_id=${citation.id}`
    )
  }
}
const openNotes = () => {
  activeTab.value = 'notes'
  loadActive()
}
const backToEvents = () => {
  activeTab.value = 'events'
  if (route.query.note || route.query.tab === 'notes')
    router.replace({ path: route.path, query: {} })
  loadActive()
}
const askAboutEvent = async (question) => {
  await router.push({
    path: `/spaces/${props.spaceId}/analysis`,
    query: { panel: 'ask', q: question }
  })
}

const formTitle = computed(() =>
  formMode.value === 'edit'
    ? t('spaces.editItem')
    : form.kind === 'note'
      ? t('spaces.newNote')
      : form.kind === 'event'
        ? t('spaces.newEvent')
        : t('spaces.newReport')
)
const openCreateForm = () => {
  formMode.value = 'create'
  form.kind =
    activeTab.value === 'reports'
      ? 'report'
      : activeTab.value === 'events'
        ? 'event'
        : 'note'
  form.title = ''
  form.key = `${form.kind}-${Date.now()}`
  form.content = ''
  formOpen.value = true
}
const openEditForm = () => {
  if (
    !selected.value ||
    (activeTab.value !== 'notes' && activeTab.value !== 'events')
  )
    return
  formMode.value = 'edit'
  form.kind = activeTab.value === 'events' ? 'event' : 'note'
  form.title = selected.value.title
  form.key = selected.value.note_key || selected.value.event_key || ''
  form.content = selected.value.content || ''
  formOpen.value = true
}
const closeForm = () => {
  formOpen.value = false
}
const submitForm = async () => {
  formSubmitting.value = true
  try {
    let response
    if (formMode.value === 'edit') {
      response =
        form.kind === 'note'
          ? await spacesApi.updateNote(selected.value.id, {
              title: form.title,
              content: form.content
            })
          : await spacesApi.updateEvent(selected.value.id, {
              title: form.title,
              content: form.content
            })
    } else if (form.kind === 'note') {
      response = await spacesApi.createNote(props.spaceId, {
        note_key: form.key,
        title: form.title,
        content: form.content,
        origin: 'manual'
      })
    } else if (form.kind === 'event') {
      response = await spacesApi.createEvent(props.spaceId, {
        event_key: form.key,
        title: form.title,
        content: form.content,
        status: 'open'
      })
    } else {
      response = await spacesApi.createReport(props.spaceId, {
        request_key: form.key,
        title: form.title
      })
    }
    formOpen.value = false
    await loadActive()
    if (response?.data?.data) await selectItem(response.data.data)
  } catch (requestError) {
    error.value = requestError.response?.data?.detail || t('spaces.loadError')
  } finally {
    formSubmitting.value = false
  }
}
const addEvidence = async (messageId) => {
  if (!selected.value || !messageId) return
  try {
    await spacesApi.addNoteEvidence(selected.value.id, {
      message_id: messageId
    })
    await selectItem(selected.value)
  } catch (requestError) {
    error.value = requestError.response?.data?.detail || t('spaces.loadError')
  }
}

watch(
  () => props.spaceId,
  async (spaceId, _previous, onCleanup) => {
    let current = true
    onCleanup(() => {
      current = false
    })
    space.value = null
    spaceError.value = ''
    try {
      const response = await spacesApi.getSpaces()
      if (!current) return
      const data = response.data.data || response.data
      space.value =
        (Array.isArray(data) ? data : data.list || []).find(
          (item) => String(item.id) === String(spaceId)
        ) || null
    } catch (requestError) {
      if (current)
        spaceError.value =
          requestError.response?.data?.detail || t('spaces.loadError')
    }
  },
  { immediate: true }
)

watch(
  () => [
    props.spaceId,
    route.query.tab,
    route.query.panel,
    route.query.event,
    route.query.note,
    route.query.report
  ],
  () => {
    if (route.query.panel === 'ask') {
      clearTimeout(filterTimer)
      requests.cancelAll()
      loading.value = false
      detailLoading.value = false
      return
    }
    const tab = tabFromRoute()
    if (tab !== activeTab.value) selected.value = null
    activeTab.value = tab
    void loadActive()
  },
  { immediate: true }
)
</script>

<style scoped>
.analysis-page {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  background: rgb(var(--c-bg));
  color: rgb(var(--c-tx));
}
.analysis-body {
  display: flex;
  min-height: 0;
  flex: 1;
}
.analysis-main {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1;
  flex-direction: column;
}
</style>
