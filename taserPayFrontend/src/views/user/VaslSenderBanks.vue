<script setup>
const props = defineProps({
  modelValue: {
    type: Object,
    required: true,
  },
  banks: {
    type: Array,
    default: () => [],
  },
  readonly: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(["update:modelValue"])

const selected = computed(() => {
  const current = props.modelValue?.allowed_sender_banks
  if (!Array.isArray(current) || (!props.modelValue?.sender_banks_restricted && current.length === 0)) {
    return [...props.banks]
  }

  return current
})

const patch = banks => {
  Object.assign(props.modelValue, {
    allowed_sender_banks: banks || [],
    sender_banks_restricted: true,
  })
  emit("update:modelValue", props.modelValue)
}
</script>

<template>
  <VCol
    v-if="banks.length"
    cols="12"
  >
    <AppSelect
      :model-value="selected"
      :items="banks"
      :label="$t('fields.sender_banks')"
      :disabled="readonly"
      multiple
      chips
      closable-chips
      @update:model-value="patch"
    />
    <div class="text-caption text-medium-emphasis mt-1">
      {{ $t('fields.sender_banks_hint') }}
    </div>
  </VCol>
</template>
