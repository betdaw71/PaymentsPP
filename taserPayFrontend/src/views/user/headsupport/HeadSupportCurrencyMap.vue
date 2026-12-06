<script setup>
import { useBaseStore } from '@/stores/useBaseStore'
import { WORLD_COUNTRIES, WORLD_SPHERE, WORLD_VIEWBOX } from '@/views/user/headsupport/worldMapData'

const baseStore = useBaseStore()

const group = (symbol, names) => names.split('|').map(name => [name, symbol])

// Страна в данных Natural Earth → валюта. Нет в списке — нейтральная.
const COUNTRY_CURRENCY = Object.fromEntries([
  ...group('USD', 'United States of America|Ecuador|El Salvador|Panama|Puerto Rico'),
  ...group('EUR', 'Austria|Belgium|Bulgaria|Croatia|Cyprus|Estonia|Finland|France|Germany|Greece|Ireland|Italy|Kosovo|Latvia|Lithuania|Luxembourg|Montenegro|Netherlands|Portugal|Slovakia|Slovenia|Spain'),
  ...group('RUB', 'Russia'),
  ...group('UAH', 'Ukraine'),
  ...group('BYN', 'Belarus'),
  ...group('MDL', 'Moldova'),
  ...group('KZT', 'Kazakhstan'),
  ...group('KGS', 'Kyrgyzstan'),
  ...group('UZS', 'Uzbekistan'),
  ...group('TJS', 'Tajikistan'),
  ...group('TMT', 'Turkmenistan'),
  ...group('AZN', 'Azerbaijan'),
  ...group('AMD', 'Armenia'),
  ...group('GEL', 'Georgia'),
  ...group('TRY', 'Turkey|N. Cyprus'),
  ...group('INR', 'India'),
  ...group('MMK', 'Myanmar'),
  ...group('PKR', 'Pakistan'),
  ...group('BDT', 'Bangladesh'),
  ...group('NPR', 'Nepal'),
  ...group('LKR', 'Sri Lanka'),
  ...group('IDR', 'Indonesia'),
  ...group('THB', 'Thailand'),
  ...group('VND', 'Vietnam'),
  ...group('PHP', 'Philippines'),
  ...group('MYR', 'Malaysia'),
  ...group('KHR', 'Cambodia'),
  ...group('LAK', 'Laos'),
  ...group('MNT', 'Mongolia'),
  ...group('CNY', 'China'),
  ...group('JPY', 'Japan'),
  ...group('KRW', 'South Korea'),
  ...group('AED', 'United Arab Emirates'),
  ...group('SAR', 'Saudi Arabia'),
  ...group('IRR', 'Iran'),
  ...group('IQD', 'Iraq'),
  ...group('ILS', 'Israel'),
  ...group('EGP', 'Egypt'),
  ...group('NGN', 'Nigeria'),
  ...group('GHS', 'Ghana'),
  ...group('KES', 'Kenya'),
  ...group('ZAR', 'South Africa'),
  ...group('MAD', 'Morocco'),
  ...group('DZD', 'Algeria'),
  ...group('TND', 'Tunisia'),
  ...group('BRL', 'Brazil'),
  ...group('MXN', 'Mexico'),
  ...group('ARS', 'Argentina'),
  ...group('CLP', 'Chile'),
  ...group('COP', 'Colombia'),
  ...group('PEN', 'Peru'),
  ...group('CAD', 'Canada'),
  ...group('AUD', 'Australia'),
  ...group('NZD', 'New Zealand'),
  ...group('GBP', 'United Kingdom'),
  ...group('PLN', 'Poland'),
  ...group('CZK', 'Czechia'),
  ...group('HUF', 'Hungary'),
  ...group('RON', 'Romania'),
  ...group('RSD', 'Serbia'),
  ...group('CHF', 'Switzerland'),
  ...group('SEK', 'Sweden'),
  ...group('NOK', 'Norway'),
  ...group('DKK', 'Denmark'),
])

const scopes = [
  { title: 'Сегодня', value: 'today' },
  { title: '24 часа', value: '24h' },
  { title: '7 дней', value: '7d' },
  { title: '30 дней', value: '30d' },
]

const scope = ref('today')
const loading = ref(false)
const currencies = ref([])
const hoverSymbol = ref('')
const hoverCountry = ref('')
const pinned = ref(false)
const tip = ref({ x: 24, y: 24 })
const snackbar = ref({ enabled: false, type: 'error', message: '' })

const countries = WORLD_COUNTRIES.map(item => ({
  ...item,
  symbol: COUNTRY_CURRENCY[item.n] || '',
}))

const bySymbol = computed(() => {
  const map = {}
  for (const row of currencies.value)
    map[row.symbol] = row
  return map
})

const hover = computed(() => bySymbol.value[hoverSymbol.value] || null)

const onMap = computed(() => new Set(countries.map(item => item.symbol).filter(Boolean)))

const offMap = computed(() => currencies.value.filter(row => !onMap.value.has(row.symbol)))

const maxUsd = computed(() => Math.max(1, ...currencies.value.map(row => Number(row.volume_usd) || 0)))

const fillFor = item => {
  const row = bySymbol.value[item.symbol]
  if (!row)
    return null
  const weight = Math.sqrt((Number(row.volume_usd) || 0) / maxUsd.value)
  return `rgba(14, 122, 110, ${(0.3 + weight * 0.65).toFixed(2)})`
}

const money = value => new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 }).format(Number(value) || 0)

const place = event => {
  const width = 320
  tip.value = {
    x: Math.max(8, Math.min(event.clientX + 16, window.innerWidth - width - 8)),
    y: Math.max(8, Math.min(event.clientY + 16, window.innerHeight - 340)),
  }
}

const enter = (event, item) => {
  if (pinned.value)
    return
  hoverCountry.value = item.n
  hoverSymbol.value = bySymbol.value[item.symbol] ? item.symbol : ''
  place(event)
}

const move = event => {
  if (hoverCountry.value && !pinned.value)
    place(event)
}

const leave = () => {
  if (pinned.value)
    return
  hoverSymbol.value = ''
  hoverCountry.value = ''
}

const pin = (event, item) => {
  if (!bySymbol.value[item.symbol])
    return
  if (pinned.value && hoverSymbol.value === item.symbol) {
    pinned.value = false
    leave()
    return
  }
  pinned.value = false
  enter(event, item)
  pinned.value = true
}

const enterChip = (event, row) => {
  if (pinned.value)
    return
  hoverCountry.value = row.name
  hoverSymbol.value = row.symbol
  place(event)
}

const load = () => {
  loading.value = true
  baseStore.getCurrencyMap({ scope: scope.value }).then(response => {
    if (response.error)
      throw response.error
    currencies.value = response.data.currencies || []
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
        Наведите на страну — подсветится вся валюта. Клик закрепляет карточку. Темнее — больше успешный объём в USD.
      </span>
    </div>

    <VCard :loading="loading">
      <svg
        :viewBox="WORLD_VIEWBOX"
        class="world-map"
        role="img"
        aria-label="Карта мира по валютам"
        @mousemove="move"
      >
        <path
          :d="WORLD_SPHERE"
          class="sphere"
        />
        <path
          v-for="item in countries"
          :key="item.n"
          :d="item.d"
          class="country"
          :class="{
            'has-data': !!bySymbol[item.symbol],
            'is-hot': !!hoverSymbol && item.symbol === hoverSymbol,
          }"
          :style="fillFor(item) ? { fill: fillFor(item) } : null"
          @mouseenter="enter($event, item)"
          @mouseleave="leave"
          @click="pin($event, item)"
        />
      </svg>
    </VCard>

    <div
      v-if="offMap.length"
      class="d-flex flex-wrap align-center ga-2 mt-3"
    >
      <span class="text-caption text-medium-emphasis">Без территории на карте:</span>
      <VChip
        v-for="row in offMap"
        :key="row.symbol"
        variant="tonal"
        @mouseenter="enterChip($event, row)"
        @mouseleave="leave"
        @click="enterChip($event, row)"
      >
        {{ row.symbol }} · {{ row.conversion }}%
      </VChip>
    </div>

    <div
      v-if="hoverCountry"
      class="map-tip"
      :class="{ 'is-pinned': pinned }"
      :style="{ left: `${tip.x}px`, top: `${tip.y}px` }"
    >
      <template v-if="hover">
        <div class="text-subtitle-2">
          {{ hover.symbol }}
          <span class="text-medium-emphasis">· {{ hoverCountry }}</span>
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
      </template>
      <template v-else>
        <div class="text-subtitle-2">
          {{ hoverCountry }}
        </div>
        <div class="text-caption text-medium-emphasis">
          Валюта не подключена
        </div>
      </template>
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
.world-map {
  display: block;
  width: 100%;
  height: auto;
}

.sphere {
  fill: rgba(var(--v-theme-primary), 0.05);
  stroke: rgba(var(--v-theme-on-surface), 0.1);
}

.country {
  fill: rgba(var(--v-theme-on-surface), 0.1);
  stroke: rgb(var(--v-theme-surface));
  stroke-width: 0.6;
  stroke-linejoin: round;
  transition: fill 0.15s ease;
}

.country.has-data {
  cursor: pointer;
}

.country.is-hot {
  stroke: rgb(var(--v-theme-primary));
  stroke-width: 1.4;
  paint-order: stroke;
}

.map-tip {
  position: fixed;
  z-index: 20;
  width: 320px;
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
