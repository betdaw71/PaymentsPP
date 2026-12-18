<script setup>
const props = defineProps({
  modelValue: {
    type: String,
    default: '',
  },
  items: {
    type: Array,
    default: () => [],
  },
  label: {
    type: String,
    default: '',
  },
  fallbackDesign: {
    type: String,
    default: 'classic',
  },
  previewBase: {
    type: String,
    default: '',
  },
  density: {
    type: String,
    default: undefined,
  },
  compact: {
    type: Boolean,
    default: false,
  },
  showPreview: {
    type: Boolean,
    default: true,
  },
})

const emit = defineEmits(['update:modelValue'])
const { t } = useI18n()

const design = computed({
  get: () => props.modelValue,
  set: value => emit('update:modelValue', value),
})

const resolvedDesign = computed(() => {
  const chosen = String(props.modelValue || '').trim().toLowerCase()
  if (chosen && chosen !== 'auto')
    return chosen
  const fallback = String(props.fallbackDesign || 'classic').trim().toLowerCase()
  if (fallback && fallback !== 'auto')
    return fallback

  return 'classic'
})

const previewOrigin = computed(() => {
  if (props.previewBase)
    return String(props.previewBase).replace(/\/$/, '')

  return 'https://avapay.cc/preview/payment-page'
})

const previewSrc = computed(() => `${previewOrigin.value}/${resolvedDesign.value}/`)

const caption = computed(() => {
  const chosen = String(props.modelValue || '').trim().toLowerCase()
  if (!chosen)
    return t('payment_page_preview_inherit')
  if (chosen === 'auto')
    return t('payment_page_preview_auto')

  return t('payment_page_preview_hint')
})
</script>

<template>
  <div>
    <VSelect
      v-model="design"
      :items="items"
      item-title="title"
      item-value="value"
      :label="label"
      :density="density"
      prepend-inner-icon="tabler-palette"
    />
    <template v-if="showPreview">
      <p class="text-sm text-medium-emphasis mt-3 mb-2">
        {{ caption }}
      </p>
      <div
        class="payment-page-preview"
        :class="{ 'payment-page-preview--compact': compact }"
      >
        <iframe
          :key="previewSrc"
          :src="previewSrc"
          :title="t('payment_page_preview')"
          class="payment-page-preview__frame"
          loading="lazy"
          referrerpolicy="no-referrer"
        />
      </div>
    </template>
  </div>
</template>

<style scoped>
.payment-page-preview {
  width: 100%;
  max-width: 390px;
  height: 640px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 16px;
  overflow: hidden;
  background: #111;
}
.payment-page-preview--compact {
  height: 420px;
  max-width: 320px;
}
.payment-page-preview__frame {
  width: 100%;
  height: 100%;
  border: 0;
  background: #111;
}
</style>
