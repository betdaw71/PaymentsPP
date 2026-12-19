<script setup>
import OrdersInV1 from '@/views/cabinet/OrdersInV1.vue'
import OrdersInV2 from '@/cabinet-v2/pages/OrdersIn.vue'
import { useCabinetDesign } from '@/composables/useCabinetDesign'

const props = defineProps({
  type: {
    type: String,
    required: false,
    default: 'all',
  },
})

const { enabled } = useCabinetDesign()
</script>

<template>
  <OrdersInV2
    v-if="enabled"
    :type="props.type"
  />
  <OrdersInV1
    v-else
    :type="props.type"
  />
</template>
