<script setup>
import OrdersOutV1 from '@/views/cabinet/OrdersOutV1.vue'
import OrdersOutV2 from '@/cabinet-v2/pages/OrdersOut.vue'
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
  <OrdersOutV2
    v-if="enabled"
    :type="props.type"
  />
  <OrdersOutV1
    v-else
    :type="props.type"
  />
</template>
