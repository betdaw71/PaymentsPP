<script setup>
import { useBaseStore } from '@/stores/useBaseStore'

const baseStore = useBaseStore()

const TERRITORIES = [
  { symbol: 'USD', title: 'США', points: '48,92 210,84 198,210 58,218' },
  { symbol: 'EUR', title: 'Европа', points: '300,100 388,92 396,180 308,188' },
  { symbol: 'BYN', title: 'Беларусь', points: '406,56 488,50 494,104 412,110' },
  { symbol: 'UAH', title: 'Украина', points: '408,118 488,112 492,168 412,174' },
  { symbol: 'TRY', title: 'Турция', points: '404,186 528,176 536,252 412,260' },
  { symbol: 'GEL', title: 'Грузия', points: '536,150 598,144 604,206 540,212' },
  { symbol: 'AMD', title: 'Армения', points: '536,220 600,214 606,268 540,274' },
  { symbol: 'AZN', title: 'Азербайджан', points: '612,158 678,152 684,228 616,234' },
  { symbol: 'RUB', title: 'Россия', points: '504,58 930,48 942,142 700,150 520,124' },
  { symbol: 'KZT', title: 'Казахстан', points: '668,170 790,160 800,250 690,264 650,210' },
  { symbol: 'KGS', title: 'Кыргызстан', points: '812,164 930,156 940,236 822,244' },
  { symbol: 'UZS', title: 'Узбекистан', points: '640,278 790,268 806,352 656,364' },
  { symbol: 'TJS', title: 'Таджикистан', points: '812,250 910,242 918,320 820,328' },
]

const scopes = [
  { title: 'Сегодня', value: 'today' },
  { title: '24 часа', value: '24h' },
  { title: '7 дней', value: '7d' },
  { title: '30 дней', value: '30d' },
]

const scope = ref('today')
const loading = ref(false)
const currencies = ref([])
const hover = ref(null)
const pinned = ref(false)
const tip = ref({ x: 24, y: 24 })
const snackbar = ref({ enabled: false, type: 'error', message: '' })

const bySymbol = computed(() => {
  const map = {}
  for (const row of currencies.value)
    map[row.symbol] = row
  return map
})

const placed = computed(() => TERRITORIES.filter(item => bySymbol.value[item.symbol]))

const unplaced = computed(() => currencies.value.filter(row => !TERRITORIES.some(item => item.symbol === row.symbol)))

const maxUsd = computed(() => {
  const values = currencies.value.map(row => Number(row.volume_usd) || 0)
  return Math.max(1, ...values)
})

const centroid = points => {
  const pairs = points.split(' ').map(pair => pair.split(',').map(Number))
  const x = pairs.reduce((sum, pair) => sum + pair[0], 0) / pairs.length
  const y = pairs.reduce((sum, pair) => sum + pair[1], 0) / pairs.length
  return { x, y }
}

const tone = symbol => {
  const usd = Number(bySymbol.value[symbol]?.volume_usd) || 0
  const weight = Math.sqrt(usd / maxUsd.value)
  return 0.22 + weight * 0.7
}

const money = value => new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(Number(value) || 0)

const show = (event, symbol) => {
  const row = bySymbol.value[symbol]
  if (!row)
    return
  hover.value = row
  if (!pinned.value) {
    tip.value = {
      x: Math.min(event.clientX + 16, window.innerWidth - 320),
      y: Math.min(event.clientY + 16, window.innerHeight - 40),
    }
  }
}

const move = event => {
  if (!hover.value || pinned.value)
    return
  tip.value = {
    x: Math.min(event.clientX + 16, window.innerWidth - 320),
    y: Math.min(event.clientY + 16, window.innerHeight - 40),
  }
}

const leave = () => {
  if (!pinned.value)
    hover.value = null
}

const pin = (event, symbol) => {
  if (pinned.value && hover.value?.symbol === symbol) {
    pinned.value = false
    hover.value = null
    return
  }
  show(event, symbol)
  pinned.value = true
}

const load = () => {
  loading.value = true
  baseStore.getCurrencyMap({ scope: scope.value }).then(response => {
    if (response.error)
      throw response.error
    currencies.value = response.data.currencies || []
    if (hover.value)
      hover.value = bySymbol.value[hover.value.symbol] || null
  }).catch(error => {
    snackbar.value = {
      enabled: true,
      type: 'error',
      message: error?.detail || error || 'Ошибка',
    }
  }).finally(() => {
    loading.value = false
  })
}

watch(scope, load)
onMounted(load)
</script>

<template>
  <div>
    <div class="d-flex flex-wrap align-center ga-3 mb-3">
      <VSelect
        v-model="scope"
        :items="scopes"
        label="Статистика"
        density="compact"
        style="max-width: 180px"
        hide-details
      />
      <span class="text-caption text-medium-emphasis">
        Наведите на территорию. Клик оставляет карточку. Ярче — больше успешный объём в USD.
      </span>
    </div>

    <VCard :loading="loading">
      <svg
        viewBox="0 0 1000 430"
        class="currency-map"
        role="img"
        aria-label="Схематичная карта валют"
        @mousemove="move"
      >
        <rect
          width="1000"
          height="430"
          class="ocean"
        />
        <ellipse class="land" cx="140" cy="155" rx="100" ry="72" />
        <ellipse class="land" cx="185" cy="310" rx="42" ry="72" />
        <ellipse class="land" cx="390" cy="145" rx="70" ry="52" />
        <ellipse class="land" cx="455" cy="300" rx="58" ry="88" />
        <ellipse class="land" cx="730" cy="175" rx="210" ry="115" />
        <ellipse class="land" cx="880" cy="360" rx="62" ry="28" />

        <g
          v-for="item in placed"
          :key="item.symbol"
          class="territory"
          :class="{ 'is-hot': hover?.symbol === item.symbol }"
          @mouseenter="show($event, item.symbol)"
          @mouseleave="leave"
          @click="pin($event, item.symbol)"
        >
          <polygon
            :points="item.points"
            :fill="`rgba(14, 122, 110, ${tone(item.symbol)})`"
          />
          <text
            :x="centroid(item.points).x"
            :y="centroid(item.points).y"
            text-anchor="middle"
          >
            {{ item.symbol }}
          </text>
        </g>
      </svg>
    </VCard>

    <div
      v-if="unplaced.length"
      class="d-flex flex-wrap ga-2 mt-3"
    >
      <VChip
        v-for="row in unplaced"
        :key="row.symbol"
        variant="tonal"
        @mouseenter="show($event, row.symbol)"
        @mouseleave="leave"
        @click="pin($event, row.symbol)"
      >
        {{ row.symbol }} · {{ row.conversion }}%
      </VChip>
    </div>

    <div
      v-if="hover"
      class="map-tip"
      :class="{ 'is-pinned': pinned }"
      :style="{ left: `${tip.x}px`, top: `${tip.y}px` }"
    >
      <div class="text-subtitle-2">
        {{ hover.symbol }}
        <span class="text-medium-emphasis">· {{ hover.name }}</span>
      </div>
      <div class="text-caption mt-1">
        {{ hover.success }}/{{ hover.orders }} · {{ hover.conversion }}%
      </div>
      <div class="text-caption">
        {{ money(hover.volume) }} {{ hover.symbol }} · {{ money(hover.volume_usd) }} USD
      </div>
      <div class="text-caption text-medium-emphasis mt-2 mb-1">
        Методы
      </div>
      <div
        v-for="method in hover.methods"
        :key="method.name"
        class="text-caption d-flex justify-space-between ga-4"
      >
        <span>{{ method.name }}</span>
        <span>{{ method.success }}/{{ method.orders }} · {{ method.conversion }}% · {{ money(method.volume) }}</span>
      </div>
      <div
        v-if="!hover.methods.length"
        class="text-caption"
      >
        Методов нет
      </div>
    </div>

    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
      timeout="4000"
    >
      {{ snackbar.message }}
    </VSnackbar>
  </div>
</template>

<style scoped>
.currency-map {
  display: block;
  width: 100%;
  height: auto;
}

.ocean {
  fill: rgba(var(--v-theme-primary), 0.06);
}

.land {
  fill: rgba(var(--v-theme-on-surface), 0.06);
  stroke: rgba(var(--v-theme-on-surface), 0.08);
}

.territory {
  cursor: pointer;
}

.territory polygon {
  stroke: rgba(var(--v-theme-on-surface), 0.28);
  stroke-width: 1.5;
  transition: stroke 0.15s ease;
}

.territory.is-hot polygon {
  stroke: rgb(var(--v-theme-primary));
  stroke-width: 3;
}

.territory text {
  fill: rgb(var(--v-theme-on-surface));
  font-size: 15px;
  font-weight: 700;
  pointer-events: none;
}

.map-tip {
  position: fixed;
  z-index: 20;
  width: 300px;
  max-height: 320px;
  overflow: auto;
  padding: 12px 14px;
  border-radius: 12px;
  background: rgb(var(--v-theme-surface));
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.16);
  pointer-events: none;
}

.map-tip.is-pinned {
  pointer-events: auto;
}
</style>
