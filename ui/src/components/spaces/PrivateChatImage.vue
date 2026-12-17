<template>
  <span ref="container" class="private-chat-image">
    <img
      v-if="source"
      ref="thumbnail"
      v-bind="$attrs"
      class="chat-thumbnail"
      :src="source"
      role="button"
      tabindex="0"
      aria-label="放大图片"
      @click="openPreview"
      @keydown.enter.prevent="openPreview"
      @keydown.space.prevent="openPreview"
    />
    <button
      v-else-if="failed?.(url)"
      type="button"
      class="ws-btn"
      @click="retry(url)"
    >
      重试加载图片
    </button>
    <span v-else class="private-chat-image-placeholder" aria-hidden="true" />
    <Teleport to="body">
      <div
        v-if="previewSource"
        class="chat-image-preview"
        role="dialog"
        aria-modal="true"
        aria-label="图片预览"
        @click.self="closePreview"
        @keydown.esc.stop="closePreview"
        @keydown.tab.prevent
      >
        <button
          ref="closeButton"
          type="button"
          class="chat-image-preview-close"
          aria-label="关闭图片预览"
          @click="closePreview"
        >
          ×
        </button>
        <img :src="previewSource" alt="图片预览" />
      </div>
    </Teleport>
  </span>
</template>

<script setup>
import { computed, nextTick, onMounted, onScopeDispose, ref, watch } from 'vue'
import { useChatMedia } from '@/composables/useChatMedia'

defineOptions({ inheritAttrs: false })
const props = defineProps({ url: { type: String, required: true } })

const container = ref(null)
const thumbnail = ref(null)
const closeButton = ref(null)
const previewSource = ref('')
async function openPreview() {
  previewSource.value = source.value
  await nextTick()
  closeButton.value?.focus()
}
async function closePreview() {
  previewSource.value = ''
  await nextTick()
  thumbnail.value?.focus()
}
const visible = ref(false)
const { resolve, clear, failed, retry } = useChatMedia()
const source = computed(() => (visible.value ? resolve(props.url) : ''))
let observer
watch(
  () => props.url,
  () => {
    clear?.()
    previewSource.value = ''
  },
  { flush: 'sync' }
)
onMounted(() => {
  if (typeof IntersectionObserver === 'undefined') {
    visible.value = true
    return
  }
  observer = new IntersectionObserver(
    ([entry]) => {
      if (!entry.isIntersecting) return
      visible.value = true
      observer.disconnect()
    },
    { rootMargin: '160px' }
  )
  observer.observe(container.value)
})
onScopeDispose(() => observer?.disconnect())
</script>

<style scoped>
.private-chat-image {
  display: inline-flex;
  max-width: min(192px, 100%);
  min-width: 0;
}
.chat-thumbnail {
  display: block;
  max-width: 100%;
  min-width: 0;
  max-height: 216px;
  width: auto;
  height: auto;
  border-radius: 8px;
  object-fit: contain;
  background: rgb(var(--c-chip));
  cursor: zoom-in;
}
.chat-image-preview {
  position: fixed;
  inset: 0;
  z-index: 1100;
  display: grid;
  place-items: center;
  padding: 48px 20px 20px;
  background: rgba(0, 0, 0, 0.82);
}
.chat-image-preview img {
  display: block;
  max-width: 100%;
  max-height: calc(100dvh - 68px);
  object-fit: contain;
}
.chat-image-preview-close {
  position: absolute;
  top: 8px;
  right: 16px;
  min-width: 36px;
  min-height: 36px;
  color: white;
  font-size: 28px;
  line-height: 1;
  cursor: pointer;
}
.private-chat-image-placeholder {
  display: inline-block;
  width: 96px;
  height: 64px;
  border-radius: 8px;
  background: rgb(var(--c-bg2));
}
</style>
