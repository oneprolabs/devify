<template>
  <div class="scene-selector">
    <p v-if="label" class="block text-sm font-medium text-ink-2 mb-1">
      {{ label }}
    </p>

    <FilterSelect
      :model-value="selectedScene"
      :label="sceneLabel"
      :accessible-label="label || t('settings.scene')"
      :options="sceneOptions"
      :invalid="Boolean(error)"
      :disabled="disabled || loading"
      block
      @update:model-value="handleChange"
    />

    <p
      v-if="selectedScene && currentSceneDescription"
      class="mt-2 text-sm text-ink-2"
    >
      {{ currentSceneDescription }}
    </p>

    <p v-if="error" class="mt-1 text-sm text-bad">
      {{ error }}
    </p>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { getAvailableScenes } from '@/api/auth'
import FilterSelect from '@/components/ui/FilterSelect.vue'

const props = defineProps({
  modelValue: {
    type: String,
    default: ''
  },
  label: {
    type: String,
    default: ''
  },
  error: {
    type: String,
    default: ''
  },
  disabled: {
    type: Boolean,
    default: false
  }
})

const emit = defineEmits(['update:modelValue'])

const { t, locale } = useI18n()

const scenes = ref([])
const loading = ref(false)
const selectedScene = ref(props.modelValue)

const currentScene = computed(() =>
  scenes.value.find((scene) => scene.key === selectedScene.value)
)
const currentSceneDescription = computed(() => currentScene.value?.description)
const sceneOptions = computed(() =>
  scenes.value.map((scene) => ({ value: scene.key, label: scene.name }))
)
const sceneLabel = computed(() =>
  loading.value
    ? t('common.loading')
    : currentScene.value?.name || t('auth.selectScene')
)

const loadScenes = async () => {
  loading.value = true
  try {
    const response = await getAvailableScenes(locale.value)

    const responseData = response.data.data || response.data || []
    scenes.value = Array.isArray(responseData) ? responseData : []

    if (scenes.value.length > 0 && !selectedScene.value) {
      selectedScene.value = scenes.value[0].key
      emit('update:modelValue', selectedScene.value)
    }
  } catch (error) {
    console.error('Failed to load scenes:', error)
  } finally {
    loading.value = false
  }
}

const handleChange = (value) => {
  selectedScene.value = value
  emit('update:modelValue', value)
}

watch(
  () => props.modelValue,
  (newValue) => {
    selectedScene.value = newValue
  }
)

watch(
  () => locale.value,
  () => {
    loadScenes()
  }
)

onMounted(() => {
  loadScenes()
})
</script>

<style scoped>
.scene-selector {
  width: 100%;
}
</style>
