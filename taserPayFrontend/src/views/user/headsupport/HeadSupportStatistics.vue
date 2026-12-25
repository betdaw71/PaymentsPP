<script setup>
import HeadSupportDashboard from '@/views/user/headsupport/HeadSupportDashboard.vue'
import HeadSupportCashRegister from '@/views/user/headsupport/HeadSupportCashRegister.vue'
import HeadSupportCascades from '@/views/user/headsupport/HeadSupportCascades.vue'
import HeadSupportCurrencyMap from '@/views/user/headsupport/HeadSupportCurrencyMap.vue'
import HeadSupportPayinLimits from '@/views/user/headsupport/HeadSupportPayinLimits.vue'

const STORAGE_KEY = 'headsupport_statistics_section'

const sections = [
  { key: 'dashboard', icon: 'tabler-chart-bar', title: 'Дашборд' },
  { key: 'cash', icon: 'tabler-report-money', title: 'Касса' },
  { key: 'cascades', icon: 'tabler-arrows-sort', title: 'Каскады' },
  { key: 'map', icon: 'tabler-world', title: 'Карта' },
  { key: 'limits', icon: 'tabler-clock', title: 'Лимиты ответа' },
]

const saved = localStorage.getItem(STORAGE_KEY)

const section = ref(sections.some(item => item.key === saved) ? saved : 'dashboard')

watch(section, value => localStorage.setItem(STORAGE_KEY, value))
</script>

<template>
  <div>
    <VBtnToggle
      v-model="section"
      mandatory
      divided
      density="comfortable"
      color="primary"
      variant="outlined"
      class="mb-4"
    >
      <VBtn
        v-for="item in sections"
        :key="item.key"
        :value="item.key"
        :prepend-icon="item.icon"
      >
        {{ item.title }}
      </VBtn>
    </VBtnToggle>

    <VWindow
      v-model="section"
      class="disable-tab-transition"
      :touch="false"
    >
      <VWindowItem value="dashboard">
        <HeadSupportDashboard />
      </VWindowItem>
      <VWindowItem value="cash">
        <HeadSupportCashRegister />
      </VWindowItem>
      <VWindowItem value="cascades">
        <HeadSupportCascades />
      </VWindowItem>
      <VWindowItem value="map">
        <HeadSupportCurrencyMap />
      </VWindowItem>
      <VWindowItem value="limits">
        <HeadSupportPayinLimits />
      </VWindowItem>
    </VWindow>
  </div>
</template>
