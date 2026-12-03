<template>
  <span ref="container" class="private-chat-image">
    <img
      v-if="source"
      v-bind="$attrs"
      :src="source"
      role="button"
      tabindex="0"
      aria-label="放大图片"
      @click="$emit('preview', source)"
      @keydown.enter.prevent="$emit('preview', source)"
      @keydown.space.prevent="$emit('preview', source)"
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
  </span>
</template>

<script setup>
import { computed, onMounted, onScopeDispose, ref, watch } from 'vue'
import { useChatMedia } from '@/composables/useChatMedia'

defineOptions({ inheritAttrs: false })
const props = defineProps({ url: { type: String, required: true } })
defineEmits(['preview'])

const container = ref(null)
const visible = ref(false)
const { resolve, clear, failed, retry } = useChatMedia()
const source = computed(() => (visible.value ? resolve(props.url) : ''))
let observer
watch(
  () => props.url,
  () => clear?.(),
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
  display: inline-block;
}
.private-chat-image-placeholder {
  display: inline-block;
  width: 96px;
  height: 64px;
  border-radius: 8px;
  background: rgb(var(--c-bg2));
}
</style>
