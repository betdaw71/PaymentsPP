<script setup>
import { useBaseStore } from '@/stores/useBaseStore'
import { paymentSystemLabel } from '@core/utils/formatters'

const baseStore = useBaseStore()

const snackbar = ref({
  enabled: false,
  type: 'error',
  message: '',
})

const loading = ref(false)
const saving = ref(false)
const scope = ref('today')
const currency = ref('')
const currencies = ref([])
const psId = ref('')
const psName = ref('')
const merchant = ref('')
const systems = ref([])
const merchants = ref([])
const slots = ref([])
const pool = ref([])
const source = ref('rules')
const saved = ref(false)
const dirty = ref(false)

const scopes = [
  { title: 'Сегодня', value: 'today' },
  { title: '24 часа', value: '24h' },
  { title: '7 дней', value: '7d' },
  { title: '30 дней', value: '30d' },
]

const sourceLabel = computed(() => {
  if (merchant.value && source.value === 'merchant') return 'Свой каскад мерчанта'
  if (merchant.value && source.value === 'default') return 'Как стандарт этой системы'
  if (source.value === 'default') return 'Сохранённый стандарт'
  return 'Текущие правила сервера, ещё не сохранено'
})

const fail = error => {
  const message = error?.detail
    || error?.payment_system
    || error?.merchant
    || error?.items
    || error?.trader_ids
    || error
    || 'Ошибка'
  snackbar.value = {
    enabled: true,
    type: 'error',
    message: Array.isArray(message) ? message.join(', ') : String(message),
  }
}

const applyBoard = (data, keepOrder) => {
  currencies.value = (data.currencies || []).map(row => ({
    value: row.symbol,
    title: row.symbol === row.name ? row.symbol : `${row.symbol} · ${row.name}`,
  }))
  systems.value = data.payment_systems || []
  merchants.value = data.merchants || []
  source.value = data.source || 'rules'
  saved.value = !!data.saved
  currency.value = data.currency || ''
  psId.value = data.payment_system_id || ''
  psName.value = data.payment_system || ''
  if (!keepOrder) {
    slots.value = (data.slots || []).map(row => ({ ...row }))
    pool.value = (data.pool || []).map(row => ({ ...row }))
    dirty.value = false
    return
  }
  const fresh = {}
  for (const row of [...(data.slots || []), ...(data.pool || [])])
    fresh[`${row.kind}:${row.id}`] = row
  const paint = row => ({ ...row, ...(fresh[`${row.kind}:${row.id}`] || {}), position: row.position })
  slots.value = slots.value.map(paint)
  pool.value = pool.value.map(paint)
}

const load = (keepOrder = false) => {
  loading.value = true
  baseStore.getCascade({
    currency: currency.value || undefined,
    ps: psId.value || undefined,
    merchant: merchant.value || undefined,
    scope: scope.value,
  }).then(response => {
    if (response.error)
      throw response.error
    applyBoard(response.data, keepOrder)
  }).catch(fail).finally(() => {
    loading.value = false
  })
}

const selectCurrency = symbol => {
  if (symbol === currency.value)
    return
  if (dirty.value && !window.confirm('Есть несохранённый порядок. Сменить валюту?'))
    return
  currency.value = symbol
  psId.value = ''
  merchant.value = ''
  load(false)
}

const selectPs = id => {
  if (id === psId.value)
    return
  if (dirty.value && !window.confirm('Есть несохранённый порядок. Сменить систему?'))
    return
  psId.value = id
  merchant.value = ''
  load(false)
}

const selectMerchant = username => {
  if (dirty.value && !window.confirm('Есть несохранённый порядок. Сменить мерчанта?'))
    return
  merchant.value = username
  load(false)
}

const renumber = () => {
  slots.value = slots.value.map((row, index) => ({ ...row, position: index + 1 }))
}

const move = (index, delta) => {
  const next = index + delta
  if (next < 0 || next >= slots.value.length)
    return
  const copy = slots.value.slice()
  const [row] = copy.splice(index, 1)
  copy.splice(next, 0, row)
  slots.value = copy
  renumber()
  dirty.value = true
}

const removeSlot = index => {
  const [row] = slots.value.splice(index, 1)
  pool.value.push({ ...row, position: 0 })
  pool.value.sort((a, b) => a.username.localeCompare(b.username))
  renumber()
  dirty.value = true
}

const addSlot = (kind, id) => {
  const index = pool.value.findIndex(row => row.kind === kind && row.id === id)
  if (index < 0)
    return
  const [row] = pool.value.splice(index, 1)
  slots.value.push({ ...row, position: slots.value.length + 1 })
  dirty.value = true
}

const save = () => {
  if (!slots.value.length) {
    fail('В каскаде должен остаться хотя бы один провайдер')
    return
  }
  saving.value = true
  baseStore.saveCascade({
    payment_system: psId.value,
    merchant: merchant.value,
    items: slots.value.map(row => ({ kind: row.kind, id: row.id })),
  }).then(response => {
    if (response.error)
      throw response.error
    snackbar.value = {
      enabled: true,
      type: 'success',
      message: merchant.value ? `Каскад ${merchant.value} сохранён` : 'Стандартный каскад сохранён',
    }
    dirty.value = false
    load(false)
  }).catch(fail).finally(() => {
    saving.value = false
  })
}

const resetSaved = () => {
  const label = merchant.value
    ? `Сбросить свой каскад ${merchant.value}? Заявки пойдут по стандарту.`
    : 'Сбросить сохранённый стандарт? Порядок вернётся к правилам сервера.'
  if (!window.confirm(label))
    return
  saving.value = true
  baseStore.resetCascade({
    payment_system: psId.value,
    merchant: merchant.value,
  }).then(response => {
    if (response.error)
      throw response.error
    dirty.value = false
    load(false)
  }).catch(fail).finally(() => {
    saving.value = false
  })
}

watch(scope, () => load(dirty.value))

onMounted(() => load(false))
</script>

<template>
  <div>
    <div class="d-flex flex-wrap align-center ga-3 mb-4">
      <VSelect
        :model-value="currency"
        :items="currencies"
        label="Валюта"
        density="compact"
        style="max-width: 200px"
        hide-details
        @update:model-value="selectCurrency"
      />
      <VSelect
        :model-value="psId"
        :items="systems"
        :item-title="paymentSystemLabel"
        item-value="id"
        label="Платёжная система"
        density="compact"
        style="max-width: 240px"
        hide-details
        @update:model-value="selectPs"
      />
      <VSelect
        v-model="scope"
        :items="scopes"
        label="Статистика"
        density="compact"
        style="max-width: 180px"
        hide-details
      />
      <VChip
        :color="saved ? 'success' : 'warning'"
        variant="tonal"
      >
        {{ sourceLabel }}
      </VChip>
      <VSpacer />
      <VBtn
        v-if="saved || merchant"
        variant="text"
        :disabled="saving || !saved"
        @click="resetSaved"
      >
        {{ merchant ? 'Сбросить к стандарту' : 'Вернуть правила сервера' }}
      </VBtn>
      <VBtn
        color="primary"
        :loading="saving"
        :disabled="!dirty || !slots.length"
        @click="save"
      >
        Сохранить порядок
      </VBtn>
    </div>

    <div class="text-caption text-medium-emphasis mb-3">
      Заявка идёт сверху вниз. Ставка мерчанта — его mdr in, ставка в слоте — ставка команды провайдера.
      Успех считается по завершённым in-ордерам.
    </div>

    <div class="d-flex ga-3 overflow-x-auto pb-2 mb-4">
      <VCard
        :variant="merchant ? 'outlined' : 'flat'"
        :color="merchant ? undefined : 'primary'"
        class="pa-3 flex-shrink-0"
        style="min-width: 180px; cursor: pointer"
        @click="selectMerchant('')"
      >
        <div class="text-caption">
          Стандарт
        </div>
        <div class="text-subtitle-1">
          {{ psName ? `${psName} · ${currency}` : '—' }}
        </div>
        <div class="text-caption">
          Общий порядок
        </div>
      </VCard>
      <VCard
        v-for="row in merchants"
        :key="row.id"
        :variant="merchant === row.username ? 'flat' : 'outlined'"
        :color="merchant === row.username ? 'primary' : undefined"
        class="pa-3 flex-shrink-0"
        style="min-width: 200px; cursor: pointer"
        @click="selectMerchant(row.username)"
      >
        <div class="d-flex align-center ga-2">
          <span class="text-subtitle-2">{{ row.username }}</span>
          <VChip
            v-if="row.has_override"
            size="x-small"
            color="success"
            variant="flat"
          >
            свой
          </VChip>
        </div>
        <div class="text-caption mt-1">
          ставка {{ row.mdr_in || '—' }}%<span v-if="row.mdr_in_ftd"> · FTD {{ row.mdr_in_ftd }}%</span>
        </div>
        <div class="text-caption">
          {{ row.success }}/{{ row.orders }} · {{ row.conversion }}% · {{ row.volume }}
        </div>
      </VCard>
    </div>

    <VRow>
      <VCol
        cols="12"
        md="8"
      >
        <VCard :loading="loading">
          <VCardTitle class="text-subtitle-1">
            {{ merchant ? `Каскад ${merchant} · ${psName} ${currency}` : `Стандарт ${psName} ${currency}` }}
          </VCardTitle>
          <VCardText v-if="!slots.length && !loading">
            На этой системе нет провайдеров в порядке. Добавьте их справа и сохраните.
          </VCardText>
          <VList
            v-else
            lines="two"
          >
            <VListItem
              v-for="(row, index) in slots"
              :key="`${row.kind}:${row.id}`"
            >
              <template #prepend>
                <div
                  class="text-h6 me-3"
                  style="width: 28px"
                >
                  {{ index + 1 }}
                </div>
              </template>
              <VListItemTitle>
                {{ row.username }}
                <VChip
                  size="x-small"
                  class="ms-2"
                  :color="row.kind === 'psp' ? 'info' : 'secondary'"
                  variant="tonal"
                >
                  {{ row.kind === 'psp' ? 'PSP' : (row.kind === 'team' ? 'команда' : 'трейдер') }}
                </VChip>
                <VChip
                  v-if="!row.active"
                  size="x-small"
                  class="ms-1"
                  color="warning"
                  variant="tonal"
                >
                  выкл
                </VChip>
              </VListItemTitle>
              <VListItemSubtitle>
                ставка {{ row.rate || '—' }}%
                <span v-if="row.team"> · {{ row.team }}</span>
                · {{ row.success }}/{{ row.orders }} · {{ row.conversion }}% · {{ row.volume }}
              </VListItemSubtitle>
              <template #append>
                <div
                  class="me-3 rounded"
                  style="width: 72px; height: 8px; background: rgba(var(--v-theme-on-surface), 0.12)"
                >
                  <div
                    class="rounded"
                    :style="{
                      width: `${Math.min(100, Number(row.conversion) || 0)}%`,
                      height: '8px',
                      background: 'rgb(var(--v-theme-success))',
                    }"
                  />
                </div>
                <VBtn
                  icon="tabler-arrow-up"
                  size="small"
                  variant="text"
                  :disabled="index === 0"
                  @click="move(index, -1)"
                />
                <VBtn
                  icon="tabler-arrow-down"
                  size="small"
                  variant="text"
                  :disabled="index === slots.length - 1"
                  @click="move(index, 1)"
                />
                <VBtn
                  icon="tabler-x"
                  size="small"
                  variant="text"
                  @click="removeSlot(index)"
                />
              </template>
            </VListItem>
          </VList>
        </VCard>
      </VCol>
      <VCol
        cols="12"
        md="4"
      >
        <VCard>
          <VCardTitle class="text-subtitle-1">
            Не в каскаде
          </VCardTitle>
          <VCardText v-if="!pool.length">
            Все провайдеры с группами на {{ psName ? `${psName} ${currency}` : 'этой системе' }} уже в порядке.
          </VCardText>
          <VList
            v-else
            density="compact"
          >
            <VListItem
              v-for="row in pool"
              :key="`${row.kind}:${row.id}`"
              :title="row.username"
              :subtitle="`${row.kind === 'psp' ? 'PSP' : (row.kind === 'team' ? 'команда' : 'трейдер')} · ${row.rate || '—'}%`"
            >
              <template #append>
                <VBtn
                  size="small"
                  variant="tonal"
                  @click="addSlot(row.kind, row.id)"
                >
                  В конец
                </VBtn>
              </template>
            </VListItem>
          </VList>
        </VCard>
      </VCol>
    </VRow>

    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
      timeout="4000"
    >
      {{ snackbar.message }}
    </VSnackbar>
  </div>
</template>
