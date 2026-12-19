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

const BASE_W = 1000
const BASE_H = 520
const MAX_ZOOM = 14

const scope = ref('today')
const loading = ref(false)
const currencies = ref([])
const hoverSymbol = ref('')
const hoverCountry = ref('')
const selected = ref('')
const selectedMethod = ref('')
const tip = ref({ x: 24, y: 24 })
const snackbar = ref({ enabled: false, type: 'error', message: '' })
const svgRef = ref(null)

// Видимая область карты в координатах viewBox: x, y — левый верхний угол, w — ширина.
const view = ref({ x: 0, y: 0, w: BASE_W })

const viewBox = computed(() => {
  const { x, y, w } = view.value

  return `${x.toFixed(2)} ${y.toFixed(2)} ${w.toFixed(2)} ${(w * BASE_H / BASE_W).toFixed(2)}`
})

const zoomLevel = computed(() => BASE_W / view.value.w)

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

// ——— приближение и перетаскивание ———

const clampView = next => {
  const w = Math.min(BASE_W, Math.max(BASE_W / MAX_ZOOM, next.w))
  const h = w * BASE_H / BASE_W

  return {
    w,
    x: Math.min(BASE_W - w, Math.max(0, next.x)),
    y: Math.min(BASE_H - h, Math.max(0, next.y)),
  }
}

// Точка под курсором в координатах viewBox.
const pointAt = (clientX, clientY) => {
  const rect = svgRef.value.getBoundingClientRect()
  const { x, y, w } = view.value

  return {
    x: x + (clientX - rect.left) / rect.width * w,
    y: y + (clientY - rect.top) / rect.height * (w * BASE_H / BASE_W),
  }
}

const zoomAt = (factor, anchor) => {
  const { x, y, w } = view.value
  const nextW = Math.min(BASE_W, Math.max(BASE_W / MAX_ZOOM, w / factor))
  const ratio = nextW / w

  view.value = clampView({
    w: nextW,
    x: anchor.x - (anchor.x - x) * ratio,
    y: anchor.y - (anchor.y - y) * ratio,
  })
}

const zoomCenter = factor => {
  const { x, y, w } = view.value

  zoomAt(factor, { x: x + w / 2, y: y + w * BASE_H / BASE_W / 2 })
}

const onWheel = event => {
  zoomAt(event.deltaY < 0 ? 1.25 : 0.8, pointAt(event.clientX, event.clientY))
}

let frame = 0

const animateTo = target => {
  cancelAnimationFrame(frame)
  const from = { ...view.value }
  const to = clampView(target)
  const started = performance.now()
  const duration = 320

  const step = now => {
    const t = Math.min(1, (now - started) / duration)
    const k = 1 - (1 - t) ** 3

    view.value = {
      x: from.x + (to.x - from.x) * k,
      y: from.y + (to.y - from.y) * k,
      w: from.w + (to.w - from.w) * k,
    }
    if (t < 1)
      frame = requestAnimationFrame(step)
  }

  frame = requestAnimationFrame(step)
}

const resetView = () => animateTo({ x: 0, y: 0, w: BASE_W })

const fitCurrency = symbol => {
  if (!svgRef.value)
    return
  const nodes = [...svgRef.value.querySelectorAll('.country')].filter(node => node.dataset.symbol === symbol)
  if (!nodes.length)
    return
  let minX = Infinity
  let minY = Infinity
  let maxX = -Infinity
  let maxY = -Infinity
  for (const node of nodes) {
    const box = node.getBBox()

    minX = Math.min(minX, box.x)
    minY = Math.min(minY, box.y)
    maxX = Math.max(maxX, box.x + box.width)
    maxY = Math.max(maxY, box.y + box.height)
  }

  // Для рассеянных валют (USD, EUR) не уходим дальше общего вида.
  const w = Math.max((maxX - minX) * 1.5, (maxY - minY) * 1.5 * BASE_W / BASE_H, 70)
  const h = w * BASE_H / BASE_W

  animateTo({ w, x: (minX + maxX) / 2 - w / 2, y: (minY + maxY) / 2 - h / 2 })
}

const drag = { active: false, moved: false, startX: 0, startY: 0, origin: null }

const onPointerDown = event => {
  if (event.button !== 0)
    return
  drag.active = true
  drag.moved = false
  drag.startX = event.clientX
  drag.startY = event.clientY
  drag.origin = { ...view.value }
}

const onPointerMove = event => {
  if (hoverCountry.value && !drag.moved)
    place(event)
  if (!drag.active)
    return
  const dx = event.clientX - drag.startX
  const dy = event.clientY - drag.startY
  if (!drag.moved && Math.hypot(dx, dy) < 5)
    return
  if (!drag.moved) {
    drag.moved = true
    cancelAnimationFrame(frame)
    leave()
    svgRef.value.setPointerCapture?.(event.pointerId)
  }
  const rect = svgRef.value.getBoundingClientRect()
  const unit = drag.origin.w / rect.width

  view.value = clampView({
    w: drag.origin.w,
    x: drag.origin.x - dx * unit,
    y: drag.origin.y - dy * unit,
  })
}

const onPointerUp = event => {
  drag.active = false
  if (drag.moved)
    svgRef.value.releasePointerCapture?.(event.pointerId)
  setTimeout(() => {
    drag.moved = false
  }, 0)
}

// ——— подсказка и выбор ———

const place = event => {
  const width = 320
  tip.value = {
    x: Math.max(8, Math.min(event.clientX + 16, window.innerWidth - width - 8)),
    y: Math.max(8, Math.min(event.clientY + 16, window.innerHeight - 260)),
  }
}

const enter = (event, item) => {
  if (drag.moved)
    return
  hoverCountry.value = item.n
  hoverSymbol.value = bySymbol.value[item.symbol] ? item.symbol : ''
  place(event)
}

const leave = () => {
  hoverSymbol.value = ''
  hoverCountry.value = ''
}

const enterChip = (event, row) => {
  hoverCountry.value = row.name
  hoverSymbol.value = row.symbol
  place(event)
}

const select = symbol => {
  if (!bySymbol.value[symbol])
    return
  if (selected.value !== symbol)
    selectedMethod.value = ''
  selected.value = symbol
}

const clickCountry = item => {
  if (drag.moved)
    return
  select(item.symbol)
}

const clickChip = row => {
  leave()
  select(row.symbol)
}

const current = computed(() => bySymbol.value[selected.value] || null)

const methodRow = computed(() => current.value?.methods.find(item => item.name === selectedMethod.value) || null)

// Данные блока: по выбранному методу или по всей валюте.
const detail = computed(() => methodRow.value || current.value)

const kpis = computed(() => {
  const row = detail.value
  if (!row)
    return []

  return [
    { label: 'Ордера', value: money(row.orders) },
    { label: 'Успешных', value: money(row.success) },
    { label: 'Конверсия', value: `${row.conversion}%` },
    { label: `Объём, ${current.value.symbol}`, value: money(row.volume) },
    { label: 'Объём, USD', value: money(row.volume_usd) },
    { label: 'Средний чек', value: money(row.avg_check) },
  ]
})

const statusColor = name => {
  if (name === 'Completed')
    return 'success'
  if (/cancel|fail|expire|reject|timeout/i.test(name))
    return 'error'

  return 'warning'
}

const statusShare = count => {
  const total = detail.value?.orders || 0

  return total ? Math.round(count / total * 100) : 0
}

const load = () => {
  loading.value = true
  baseStore.getCurrencyMap({ scope: scope.value }).then(response => {
    if (response.error)
      throw response.error
    currencies.value = response.data.currencies || []
    if (selected.value && !bySymbol.value[selected.value]) {
      selected.value = ''
      selectedMethod.value = ''
    }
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
onBeforeUnmount(() => cancelAnimationFrame(frame))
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
        Колесо мыши — приближение, перетаскивание — сдвиг. Наведите на страну для сводки, клик — подробная статистика ниже.
      </span>
    </div>

    <VCard :loading="loading">
      <div class="map-wrap">
        <svg
          ref="svgRef"
          :viewBox="viewBox"
          class="world-map"
          :class="{ 'is-zoomed': zoomLevel > 1.01 }"
          role="img"
          aria-label="Карта мира по валютам"
          @wheel.prevent="onWheel"
          @pointerdown="onPointerDown"
          @pointermove="onPointerMove"
          @pointerup="onPointerUp"
          @pointercancel="onPointerUp"
        >
          <path
            :d="WORLD_SPHERE"
            class="sphere"
          />
          <path
            v-for="item in countries"
            :key="item.n"
            :d="item.d"
            :data-symbol="item.symbol"
            class="country"
            :class="{
              'has-data': !!bySymbol[item.symbol],
              'is-hot': !!hoverSymbol && item.symbol === hoverSymbol,
              'is-selected': !!selected && item.symbol === selected,
            }"
            :style="fillFor(item) ? { fill: fillFor(item) } : null"
            @mouseenter="enter($event, item)"
            @mouseleave="leave"
            @click="clickCountry(item)"
          />
        </svg>

        <div class="map-controls">
          <VBtn
            icon="tabler-plus"
            size="small"
            variant="flat"
            :disabled="zoomLevel >= MAX_ZOOM - 0.01"
            @click="zoomCenter(1.6)"
          />
          <VBtn
            icon="tabler-minus"
            size="small"
            variant="flat"
            :disabled="zoomLevel <= 1.01"
            @click="zoomCenter(1 / 1.6)"
          />
          <VBtn
            icon="tabler-arrows-maximize"
            size="small"
            variant="flat"
            :disabled="zoomLevel <= 1.01"
            @click="resetView"
          />
          <VBtn
            icon="tabler-focus-2"
            size="small"
            variant="flat"
            color="primary"
            :disabled="!selected"
            @click="fitCurrency(selected)"
          />
        </div>
      </div>
    </VCard>

    <div
      v-if="offMap.length"
      class="d-flex flex-wrap align-center ga-2 mt-3"
    >
      <span class="text-caption text-medium-emphasis">Без территории на карте:</span>
      <VChip
        v-for="row in offMap"
        :key="row.symbol"
        :variant="selected === row.symbol ? 'flat' : 'tonal'"
        :color="selected === row.symbol ? 'primary' : undefined"
        @mouseenter="enterChip($event, row)"
        @mouseleave="leave"
        @click="clickChip(row)"
      >
        {{ row.symbol }} · {{ row.conversion }}%
      </VChip>
    </div>

    <VCard
      v-if="current"
      class="mt-4"
    >
      <VCardItem>
        <div class="d-flex flex-wrap align-center ga-3">
          <span class="text-h5">{{ current.symbol }}</span>
          <span class="text-medium-emphasis">{{ current.name }}</span>
          <VChip
            size="small"
            variant="tonal"
          >
            {{ scopes.find(item => item.value === scope)?.title }}
          </VChip>
          <VSpacer />
          <VBtn
            variant="tonal"
            size="small"
            prepend-icon="tabler-focus-2"
            @click="fitCurrency(current.symbol)"
          >
            На карте
          </VBtn>
          <VBtn
            icon="tabler-x"
            size="small"
            variant="text"
            @click="selected = ''"
          />
        </div>
      </VCardItem>

      <VCardText>
        <div class="d-flex flex-wrap align-center ga-2 mb-4">
          <span class="text-caption text-medium-emphasis me-1">Метод:</span>
          <VChip
            :variant="selectedMethod ? 'tonal' : 'flat'"
            :color="selectedMethod ? undefined : 'primary'"
            size="small"
            @click="selectedMethod = ''"
          >
            Все методы
          </VChip>
          <VChip
            v-for="method in current.methods"
            :key="method.name"
            :variant="selectedMethod === method.name ? 'flat' : 'tonal'"
            :color="selectedMethod === method.name ? 'primary' : undefined"
            size="small"
            @click="selectedMethod = selectedMethod === method.name ? '' : method.name"
          >
            {{ method.name }} · {{ method.orders }}
          </VChip>
        </div>

        <VRow dense>
          <VCol
            v-for="kpi in kpis"
            :key="kpi.label"
            cols="6"
            sm="4"
            lg="2"
          >
            <div class="kpi">
              <div class="text-caption text-medium-emphasis">
                {{ kpi.label }}
              </div>
              <div class="text-h6">
                {{ kpi.value }}
              </div>
            </div>
          </VCol>
        </VRow>

        <VRow class="mt-2">
          <VCol
            cols="12"
            md="4"
          >
            <div class="text-subtitle-2 mb-2">
              Статусы
            </div>
            <div
              v-for="status in detail.statuses"
              :key="status.name"
              class="mb-2"
            >
              <div class="d-flex justify-space-between text-caption">
                <span>{{ status.name }}</span>
                <span>{{ status.count }} · {{ statusShare(status.count) }}%</span>
              </div>
              <VProgressLinear
                :model-value="statusShare(status.count)"
                :color="statusColor(status.name)"
                height="6"
                rounded
              />
            </div>
            <div
              v-if="!detail.statuses.length"
              class="text-caption text-medium-emphasis"
            >
              Ордеров за период нет
            </div>
          </VCol>

          <VCol
            cols="12"
            md="4"
          >
            <div class="text-subtitle-2 mb-2">
              Мерчанты
            </div>
            <VTable density="compact">
              <thead>
                <tr>
                  <th>Мерчант</th>
                  <th class="text-end">
                    Успех
                  </th>
                  <th class="text-end">
                    Объём
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in detail.merchants"
                  :key="row.name"
                >
                  <td>{{ row.name }}</td>
                  <td class="text-end">
                    {{ row.success }}/{{ row.orders }} · {{ row.conversion }}%
                  </td>
                  <td class="text-end">
                    {{ money(row.volume) }}
                  </td>
                </tr>
                <tr v-if="!detail.merchants.length">
                  <td
                    colspan="3"
                    class="text-medium-emphasis"
                  >
                    Нет данных
                  </td>
                </tr>
              </tbody>
            </VTable>
          </VCol>

          <VCol
            cols="12"
            md="4"
          >
            <div class="text-subtitle-2 mb-2">
              Провайдеры / трейдеры
            </div>
            <VTable density="compact">
              <thead>
                <tr>
                  <th>Провайдер</th>
                  <th class="text-end">
                    Успех
                  </th>
                  <th class="text-end">
                    Объём
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in detail.providers"
                  :key="row.name"
                >
                  <td>{{ row.name }}</td>
                  <td class="text-end">
                    {{ row.success }}/{{ row.orders }} · {{ row.conversion }}%
                  </td>
                  <td class="text-end">
                    {{ money(row.volume) }}
                  </td>
                </tr>
                <tr v-if="!detail.providers.length">
                  <td
                    colspan="3"
                    class="text-medium-emphasis"
                  >
                    Нет данных
                  </td>
                </tr>
              </tbody>
            </VTable>
          </VCol>
        </VRow>

        <template v-if="!selectedMethod && current.methods.length">
          <div class="text-subtitle-2 mt-4 mb-2">
            Методы внутри валюты
          </div>
          <VTable density="compact">
            <thead>
              <tr>
                <th>Метод</th>
                <th class="text-end">
                  Ордера
                </th>
                <th class="text-end">
                  Успешных
                </th>
                <th class="text-end">
                  Конверсия
                </th>
                <th class="text-end">
                  Объём, {{ current.symbol }}
                </th>
                <th class="text-end">
                  Ср. чек
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="method in current.methods"
                :key="method.name"
                class="method-row"
                @click="selectedMethod = method.name"
              >
                <td class="font-weight-medium">
                  {{ method.name }}
                </td>
                <td class="text-end">
                  {{ method.orders }}
                </td>
                <td class="text-end">
                  {{ method.success }}
                </td>
                <td class="text-end">
                  {{ method.conversion }}%
                </td>
                <td class="text-end">
                  {{ money(method.volume) }}
                </td>
                <td class="text-end">
                  {{ money(method.avg_check) }}
                </td>
              </tr>
            </tbody>
          </VTable>
        </template>
      </VCardText>
    </VCard>

    <VCard
      v-else
      class="mt-4"
      variant="tonal"
    >
      <VCardText class="text-center text-medium-emphasis">
        Выберите валюту на карте, чтобы увидеть подробную статистику.
      </VCardText>
    </VCard>

    <div
      v-if="hoverCountry"
      class="map-tip"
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
        <div class="text-caption text-medium-emphasis mt-2">
          Клик — подробности внизу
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
.map-wrap {
  position: relative;
  overflow: hidden;
}

.world-map {
  display: block;
  width: 100%;
  height: auto;
  touch-action: none;
  user-select: none;
}

.world-map.is-zoomed {
  cursor: grab;
}

.world-map.is-zoomed:active {
  cursor: grabbing;
}

.map-controls {
  position: absolute;
  top: 12px;
  right: 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sphere {
  fill: rgba(var(--v-theme-primary), 0.05);
  stroke: rgba(var(--v-theme-on-surface), 0.1);
  vector-effect: non-scaling-stroke;
}

.country {
  fill: rgba(var(--v-theme-on-surface), 0.1);
  stroke: rgb(var(--v-theme-surface));
  stroke-width: 0.6px;
  stroke-linejoin: round;
  vector-effect: non-scaling-stroke;
  transition: fill 0.15s ease;
}

.country.has-data {
  cursor: pointer;
}

.country.is-hot {
  stroke: rgb(var(--v-theme-primary));
  stroke-width: 1.4px;
  paint-order: stroke;
}

.country.is-selected {
  stroke: rgb(var(--v-theme-on-surface));
  stroke-width: 2px;
  paint-order: stroke;
}

.map-tip {
  position: fixed;
  z-index: 20;
  width: 300px;
  padding: 12px 14px;
  border-radius: 12px;
  background: rgb(var(--v-theme-surface));
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.16);
  pointer-events: none;
}

.kpi {
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), 0.04);
}

.method-row {
  cursor: pointer;
}
</style>
