<template>
  <div class="ws-page">
    <div class="ws-split" :class="{ 'mobile-open': mobileDetail }">
      <aside class="ws-rail" aria-labelledby="event-rail-title">
        <div class="ws-rail-head">
          <div class="ws-rail-top">
            <div class="ws-rail-title">
              <h1 id="event-rail-title">事件</h1>
              <span>{{
                remoteFilters
                  ? `${filteredTotal ?? '—'} 个匹配事件`
                  : `${openCount} 个未完成 · 跨全部会话`
              }}</span>
            </div>
            <button
              v-if="canCreate"
              type="button"
              class="ws-rail-action"
              @click="$emit('create')"
            >
              ＋ 新建
            </button>
          </div>
          <label class="ws-rail-search">
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="6.5" />
              <path d="M16 16l4 4" stroke-linecap="round" />
            </svg>
            <input
              v-model.trim="search"
              maxlength="200"
              type="search"
              aria-label="搜索事件"
              placeholder="搜索事件"
            />
          </label>
          <div
            v-if="canFilterPersonal"
            class="ws-seg"
            role="group"
            aria-label="事件范围"
          >
            <button
              type="button"
              :class="{ on: !personalScope }"
              :aria-pressed="!personalScope"
              @click="setPersonalScope(false)"
            >
              全部事件
            </button>
            <button
              type="button"
              :class="{ on: personalScope }"
              :aria-pressed="personalScope"
              @click="setPersonalScope(true)"
            >
              我的待办
            </button>
          </div>
          <div class="ws-seg" role="group" aria-label="事件状态筛选">
            <button
              v-for="filter in filters"
              :key="filter.value"
              type="button"
              :class="{ on: activeFilter === filter.value }"
              :aria-pressed="activeFilter === filter.value"
              @click="activeFilter = filter.value"
            >
              {{ filter.label
              }}<span v-if="!remoteFilters">{{ filter.count }}</span>
            </button>
          </div>
        </div>
        <div class="ws-rail-body">
          <SkeletonRows
            v-if="loading && !filtered.length"
            class="motion-safe:animate-pulse"
            aria-label="正在读取事件"
            aria-busy="true"
          />
          <PageSpinner v-else-if="loading" label="正在加载" />
          <div
            v-if="!loading && !listFailed && !filtered.length"
            class="ws-rail-hint"
          >
            {{
              events.length || search || personalScope || activeFilter !== 'all'
                ? '没有符合条件的事件。'
                : '还没有持续事件。整理信息被识别成事件后会出现在这里。'
            }}
          </div>
          <button
            v-for="event in filtered"
            :key="event.id"
            type="button"
            class="ws-row"
            :class="{ on: selected?.id === event.id }"
            :aria-pressed="selected?.id === event.id"
            @click="choose(event)"
          >
            <span
              class="ws-ring"
              :class="
                ringClass(
                  personalScope ? event.viewer_todo_status : event.status
                )
              "
              style="margin-top: 3px"
            ></span>
            <span class="ws-row-main">
              <span class="ws-row-title">{{ event.title }}</span>
              <span class="ws-row-sub">{{ eventMeta(event) }}</span>
              <span
                v-if="personalScope && event.viewer_actions?.length"
                class="ws-row-sub break-words"
              >
                {{ actionLabel(event.viewer_actions[0]) }}
                <template v-if="event.viewer_actions.length > 1">
                  · {{ event.viewer_actions.length }} 项待处理
                </template>
              </span>
              <span
                v-else-if="
                  !personalScope &&
                  personalTodoSupported &&
                  personalStatusLabel(event)
                "
                class="ws-row-sub"
              >
                我的待办：{{ personalStatusLabel(event) }}
                <template v-if="event.viewer_actions?.length">
                  · {{ event.viewer_actions.length }} 项待处理
                </template>
              </span>
            </span>
          </button>
          <button
            v-if="hasMore"
            type="button"
            class="ws-more"
            :disabled="loadingMore"
            @click="$emit('load-more')"
          >
            {{ loadingMore ? '加载中…' : '加载更多事件' }}
          </button>
          <p v-else-if="events.length > 100" class="ws-rail-hint">
            已加载全部事件。
          </p>
        </div>
      </aside>

      <section class="ws-det" aria-live="polite">
        <header class="ws-det-head">
          <button
            type="button"
            class="ws-mobile-back"
            @click="mobileDetail = false"
          >
            ← 返回
          </button>
          <span class="ws-crumb">
            事件 / {{ selected ? sharedStatusLabel(selected) : '全部' }}
          </span>
          <div class="ws-det-actions">
            <router-link class="ws-btn ghost" :to="`/spaces/${spaceId}/chats`">
              查看原会话
            </router-link>
            <button
              v-if="canEdit && selected"
              type="button"
              class="ws-btn"
              @click="$emit('edit')"
            >
              编辑事件
            </button>
            <button
              v-if="canCreate"
              type="button"
              class="ws-btn primary"
              @click="$emit('create')"
            >
              新建事件
            </button>
          </div>
        </header>

        <div class="ws-det-body">
          <PageSpinner v-if="detailLoading" label="正在加载" />
          <div
            v-if="detailLoading && !selected"
            class="ws-state"
            aria-busy="true"
          >
            正在加载事件…
          </div>
          <div v-else-if="!selected" class="ws-state" role="status">
            <strong>选择一个事件</strong>
            <span>查看它当前的情况和变化记录。</span>
          </div>
          <div v-else class="ws-det-inner">
            <div class="ws-det-intro">
              <div class="ws-state-line">
                <span
                  class="ws-ring"
                  :class="ringClass(selected.status)"
                ></span>
                <span
                  >{{ personalTodoSupported ? '事件进度：' : ''
                  }}{{ sharedStatusLabel(selected) }}</span
                >
              </div>
              <h2 class="ws-display">{{ selected.title }}</h2>
              <div class="ws-meta-line">{{ metaLine(selected) }}</div>
            </div>

            <div class="ws-event-summary">
              <p class="ws-summary">{{ summaryText }}</p>
              <button
                v-if="summaryIsLong"
                type="button"
                class="ws-link"
                @click="summaryExpanded = !summaryExpanded"
              >
                {{ summaryExpanded ? '收起' : '展开全文' }}
              </button>
            </div>

            <div v-if="canEdit || selected.tags?.length" class="ws-tag-edit">
              <span
                v-for="tag in selected.tags || []"
                :key="tag.id"
                class="ws-tag ac"
              >
                {{ tag.label }}
                <button
                  v-if="canEdit"
                  type="button"
                  :aria-label="`移除标签 ${tag.label}`"
                  @click="removeTag(tag)"
                >
                  ×
                </button>
              </span>
              <select
                v-if="canEdit"
                v-model="tagToAdd"
                @focus="loadTags"
                @pointerdown="loadTags"
                aria-label="添加事件标签"
                @change="
                  addTag(
                    tags.find((item) => String(item.id) === String(tagToAdd))
                  )
                "
              >
                <option value="">
                  {{ tagsLoading ? '正在读取标签…' : '添加标签' }}
                </option>
                <option
                  v-for="tag in tags.filter(
                    (item) =>
                      !selected.tags?.some((current) => current.id === item.id)
                  )"
                  :key="tag.id"
                  :value="tag.id"
                >
                  {{ tag.label }}
                </option>
              </select>
              <button
                v-if="canEdit"
                type="button"
                class="ws-link"
                @click="createTag"
              >
                ＋ 新建标签
              </button>
            </div>

            <EventPersonalActions
              v-if="
                personalTodoSupported &&
                !detailLoading &&
                Array.isArray(selected.viewer_completed_actions)
              "
              :event="selected"
              :status-label="personalStatusLabel(selected)"
              :pending="personalActionPending || loading"
              :error="personalActionError"
              @update="emit('update-personal-action', $event)"
            />

            <section class="ws-sect" aria-labelledby="event-timeline-title">
              <div class="ws-sectt">
                <span id="event-timeline-title">时间线</span>
                <span class="spacer"></span>
                <button
                  v-if="selected.note_ids?.length"
                  type="button"
                  class="ws-link"
                  @click="$emit('show-notes')"
                >
                  查看整理信息 ↗
                </button>
              </div>
              <p v-if="!selected.evidence?.length" class="ws-note">
                暂无原文证据。
              </p>
              <div v-else class="ws-timeline">
                <article
                  v-for="evidence in selected.evidence"
                  :key="evidence.id"
                  class="ws-tl"
                >
                  <div class="ws-tl-time">
                    {{ formatShort(evidence.occurred_at) }}
                  </div>
                  <div class="ws-tl-rail" aria-hidden="true">
                    <span class="ws-tl-dot"></span>
                    <span class="ws-tl-line"></span>
                  </div>
                  <div class="ws-tl-body">
                    <div class="ws-tl-top">
                      <span v-if="evidence.sender_name">{{
                        evidence.sender_name
                      }}</span>
                      <button
                        type="button"
                        class="ws-link"
                        @click="openEvidence(evidence)"
                      >
                        查看原文 ↗
                      </button>
                    </div>
                    <div v-if="evidence.content" class="ws-tl-text">
                      {{ evidence.content }}
                    </div>
                  </div>
                </article>
              </div>
            </section>

            <div class="ws-clhint">
              <span class="ws-clmark">a</span>
              原始消息请到会话中查看。
            </div>
          </div>
        </div>

        <form
          v-if="selected && !detailLoading"
          class="ws-det-foot"
          @submit.prevent="ask"
        >
          <div class="ws-composer">
            <input
              v-model.trim="followup"
              type="text"
              placeholder="追问这件事，例如：客户最早什么时候提的？"
              aria-label="追问这件事"
            />
            <div class="ws-composer-foot">
              <span class="ws-tag ac"
                >范围：本事件 ·
                {{ selected.note_ids?.length || 0 }} 条整理</span
              >
              <span class="spacer"></span>
              <span class="hint">回答会保存到「问答」</span>
              <button
                type="submit"
                class="ws-btn primary"
                :disabled="!followup"
              >
                追问
              </button>
            </div>
          </div>
        </form>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import PageSpinner from '@/components/ui/PageSpinner.vue'
import SkeletonRows from '@/components/ui/SkeletonRows.vue'
import EventPersonalActions from './EventPersonalActions.vue'
import { usePageRequests } from '@/composables/usePageRequests'
import { spacesApi } from '@/api/spaces'
import { resolutionLabel } from '@/utils/eventStatus'

const props = defineProps({
  spaceId: { type: [String, Number], required: true },
  events: { type: Array, default: () => [] },
  selected: { type: Object, default: null },
  loading: Boolean,
  listFailed: Boolean,
  detailLoading: Boolean,
  canEdit: Boolean,
  canCreate: Boolean,
  hasMore: Boolean,
  loadingMore: Boolean,
  remoteFilters: Boolean,
  remoteFilter: { type: Object, default: () => ({}) },
  filteredTotal: { type: Number, default: null },
  personalTodoSupported: Boolean,
  personalActionPending: Boolean,
  personalActionError: { type: String, default: '' }
})
const emit = defineEmits([
  'select',
  'refresh',
  'show-notes',
  'edit',
  'create',
  'ask',
  'load-more',
  'select-citation',
  'filter-change',
  'update-personal-action'
])

const localFilter = ref({})
const currentFilter = computed(() =>
  props.remoteFilters ? props.remoteFilter : localFilter.value
)
const canFilterPersonal = computed(
  () => props.remoteFilters && props.personalTodoSupported
)
const personalScope = computed(
  () =>
    canFilterPersonal.value &&
    currentFilter.value.viewer_relevance === 'my_todo'
)
const updateFilter = (changes) => {
  const { q, status, viewer_relevance, viewer_todo_status } = {
    ...currentFilter.value,
    ...changes
  }
  const filter = q ? { q } : {}
  if (canFilterPersonal.value && viewer_relevance === 'my_todo') {
    filter.viewer_relevance = viewer_relevance
    if (viewer_todo_status) filter.viewer_todo_status = viewer_todo_status
  } else if (status) {
    filter.status = status
  }
  if (props.remoteFilters) emit('filter-change', filter)
  else localFilter.value = filter
}
const setPersonalScope = (mine) => {
  if (mine === personalScope.value) return
  updateFilter({
    viewer_relevance: mine ? 'my_todo' : undefined,
    viewer_todo_status: mine ? 'unfinished' : undefined,
    status: undefined
  })
}
const search = computed({
  get: () => currentFilter.value.q || '',
  set: (q) => updateFilter({ q })
})
const activeFilter = computed({
  get: () =>
    (personalScope.value
      ? currentFilter.value.viewer_todo_status
      : currentFilter.value.status) || 'all',
  set: (value) =>
    updateFilter({
      [personalScope.value ? 'viewer_todo_status' : 'status']:
        value === 'all' ? undefined : value
    })
})
const mobileDetail = ref(false)
const tags = ref([])
const tagsLoading = ref(false)
const requests = usePageRequests()
let tagsLoaded = false
const tagToAdd = ref('')
const followup = ref('')
const summaryExpanded = ref(false)
const summaryIsLong = computed(
  () => (props.selected?.content || '').length > 240
)
const summaryText = computed(() => {
  const content = props.selected?.content || '暂无情况描述'
  return summaryIsLong.value && !summaryExpanded.value
    ? `${content.slice(0, 240)}…`
    : content
})
const openCount = computed(
  () => props.events.filter((item) => item.status !== 'done').length
)
const personalStatusLabels = {
  unfinished: '未完成',
  done: '已完成',
  unknown: '待确认'
}
const personalStatusLabel = (event) =>
  personalStatusLabels[event.viewer_todo_status] || ''
const actionLabel = (item) =>
  `${item.kind === 'follow_up' ? '跟进：' : ''}${item.action}`
const filters = computed(() => [
  { value: 'unfinished', label: '未完成', count: openCount.value },
  {
    value: 'done',
    label: '已完成',
    count: props.events.length - openCount.value
  },
  ...(personalScope.value
    ? [{ value: 'unknown', label: personalStatusLabels.unknown }]
    : []),
  { value: 'all', label: '全部', count: props.events.length }
])
const filtered = computed(() =>
  props.remoteFilters
    ? props.events
    : props.events.filter((item) => {
        const matchesFilter =
          activeFilter.value === 'all' ||
          (activeFilter.value === 'done'
            ? item.status === 'done'
            : item.status !== 'done')
        const haystack = `${item.title} ${item.content || ''}`.toLowerCase()
        return matchesFilter && haystack.includes(search.value.toLowerCase())
      })
)
const statusLabel = (status) =>
  ({ open: '未完成', in_progress: '进行中', done: '已完成' })[status] ||
  '状态未设置'
const sharedStatusLabel = (event) =>
  resolutionLabel(event) || statusLabel(event.status)
const ringClass = (status) =>
  ({ done: 'done', in_progress: 'rel', unfinished: 'mine' })[status] || ''
const formatDate = (value) =>
  value
    ? new Date(value).toLocaleString('zh-CN', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
      })
    : ''
const formatShort = (value) =>
  value
    ? new Date(value).toLocaleString('zh-CN', {
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
      })
    : '—'
const eventMeta = (event) => {
  const label = personalScope.value
    ? personalStatusLabel(event) || '无个人待办'
    : sharedStatusLabel(event)
  const stamp = event.last_activity_at || event.opened_at
  return stamp ? `${label} · ${formatShort(stamp)}` : label
}
const metaLine = (event) => {
  const parts = []
  if (event.entity_key) parts.push(`实体 ${event.entity_key}`)
  if (event.opened_at) parts.push(`开始于 ${formatDate(event.opened_at)}`)
  if (event.last_activity_at)
    parts.push(`最近活动 ${formatDate(event.last_activity_at)}`)
  if (event.note_ids?.length) parts.push(`${event.note_ids.length} 条关联整理`)
  return parts.join(' · ')
}

function choose(event) {
  mobileDetail.value = true
  emit('select', event)
}
function ask() {
  if (!followup.value) return
  emit('ask', followup.value)
  followup.value = ''
}
function openEvidence(evidence) {
  emit('select-citation', {
    kind: 'message',
    id: evidence.message_id,
    conversation_id: evidence.conversation_id,
    title: evidence.sender_name || '原始消息',
    excerpt: evidence.content
  })
}
async function loadTags() {
  if (tagsLoaded || tagsLoading.value) return
  const signal = requests.start('tags')
  tagsLoading.value = true
  try {
    const response = await spacesApi.getEventTags(props.spaceId, signal)
    if (signal.aborted) return
    tags.value = response.data.data || response.data || []
    tagsLoaded = true
  } catch {
    // Opening the selector again retries this optional lookup.
  } finally {
    if (!signal.aborted) tagsLoading.value = false
  }
}
async function createTag() {
  const label = window.prompt('标签名称')
  if (!label?.trim()) return
  try {
    const response = await spacesApi.createEventTag(props.spaceId, {
      label: label.trim()
    })
    const tag = response.data.data || response.data
    tags.value.push(tag)
    await addTag(tag)
  } catch {
    /* parent refresh will expose the error state */
  }
}
async function addTag(tag) {
  if (!props.selected?.id || !tag) return
  try {
    await spacesApi.addEventTag(props.selected.id, tag.id)
    emit('select', {
      ...props.selected,
      tags: [...(props.selected.tags || []), tag]
    })
    tagToAdd.value = ''
  } catch {
    /* keep the current tags */
  }
}
async function removeTag(tag) {
  if (!props.selected?.id) return
  try {
    await spacesApi.removeEventTag(props.selected.id, tag.id)
    emit('select', {
      ...props.selected,
      tags: (props.selected.tags || []).filter((item) => item.id !== tag.id)
    })
  } catch {
    /* keep the current tags */
  }
}

watch([() => props.spaceId, () => props.selected?.id], () => {
  followup.value = ''
  summaryExpanded.value = false
})
watch(
  () => props.spaceId,
  () => {
    localFilter.value = {}
    mobileDetail.value = false
    requests.cancelAll()
    tags.value = []
    tagsLoading.value = false
    tagsLoaded = false
  },
  { immediate: true }
)
</script>

<style scoped>
.ws-event-summary .ws-summary {
  color: rgb(var(--c-tx));
}
.ws-event-summary .ws-link {
  margin-top: 6px;
}
.ws-det-intro {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ws-tag-edit {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.ws-tag-edit .ws-tag button {
  margin-left: 3px;
  color: inherit;
}
.ws-tag-edit select {
  border: 1px solid rgb(var(--c-line));
  border-radius: 6px;
  background: rgb(var(--c-panel));
  padding: 4px 6px;
  color: rgb(var(--c-tx2));
  font-size: 11.5px;
}
.ws-link {
  color: rgb(var(--c-ac));
  font-size: 12.5px;
}
.ws-note {
  margin: 0;
  color: rgb(var(--c-tx3));
  font-size: 12.5px;
  line-height: 1.7;
}
.ws-tl-text {
  overflow-wrap: anywhere;
}
.ws-det-foot {
  flex: none;
  border-top: 1px solid rgb(var(--c-line-soft));
  padding: 12px 32px 16px;
}
.ws-det-foot .ws-composer {
  max-width: 780px;
  margin: 0 auto;
  box-sizing: border-box;
}
</style>
