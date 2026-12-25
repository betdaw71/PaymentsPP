<script setup>
const props = defineProps({
  modelValue: {
    type: Object,
    required: true,
  },
  schema: {
    type: Object,
    default: null,
  },
  readonly: {
    type: Boolean,
    default: false,
  },
})

const emit = defineEmits(["update:modelValue"])

const banks = computed(() => {
  const geo = props.modelValue?.transgran_geo
  const byGeo = props.schema?.banks_by_geo || {}

  return (geo && byGeo[geo]) || []
})

const patch = changes => {
  // Меняем поля на месте: замена всего itemData снова запускает watcher платёжной системы
  // и он сбрасывает переключатель трансграна.
  Object.assign(props.modelValue, changes)
  emit("update:modelValue", props.modelValue)
}

watch(
  () => props.modelValue?.transgran_geo,
  geo => {
    if (props.readonly || !props.modelValue?.transgran) {
      return
    }
    const allowed = (geo && props.schema?.banks_by_geo?.[geo]) || []
    if (props.modelValue.bank_name && !allowed.includes(props.modelValue.bank_name)) {
      patch({ bank_name: "" })
    }
  },
)
</script>

<template>
  <template v-if="schema">
    <VCol cols="12">
      <VSwitch
        :model-value="!!modelValue.transgran"
        :readonly="readonly"
        :label="$t('fields.transgran')"
        @update:model-value="patch({ transgran: $event, transgran_geo: $event ? modelValue.transgran_geo : '', bank_name: $event ? modelValue.bank_name : '' })"
      />
    </VCol>
    <VCol
      v-if="modelValue.transgran || modelValue.transgran_geo"
      cols="12"
    >
      <AppSelect
        :model-value="modelValue.transgran_geo"
        :items="schema.geo_options || []"
        :label="$t('fields.transgran_geo')"
        :disabled="readonly"
        clearable
        @update:model-value="patch({ transgran_geo: $event || '' })"
      />
    </VCol>
    <VCol
      v-if="modelValue.transgran || modelValue.bank_name"
      cols="12"
    >
      <AppSelect
        :model-value="modelValue.bank_name"
        :items="banks"
        :label="$t('fields.bank_name')"
        :disabled="readonly"
        clearable
        @update:model-value="patch({ bank_name: $event || '' })"
      />
    </VCol>
  </template>
</template>
