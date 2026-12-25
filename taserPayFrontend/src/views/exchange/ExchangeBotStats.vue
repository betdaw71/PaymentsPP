<script setup>
import VueApexCharts from "vue3-apexcharts"
import { useTheme } from "vuetify"
import instance from "@/services/api"

const theme = useTheme()
const loading = ref(false)
const preset = ref("7d")
const dateFrom = ref("")
const dateTo = ref("")
const snackbar = ref({ enabled: false, type: "error", message: "" })

const empty = () => ({
  timezone: "Europe/Moscow",
  preset: "7d",
  from: "",
  to: "",
  linked: false,
  merchant: "",
  kpi: {
    turnover_usd: "0.00",
    turnover_rub: "0.00",
    created: 0,
    success: 0,
    declined: 0,
    conversion: "0.00",
    clients: 0,
  },
  daily: [],
})

const data = ref(empty())

const load = async () => {
  loading.value = true
  const params = { preset: preset.value }
  if (preset.value === "custom") {
    params.date_from = dateFrom.value || undefined
    params.date_to = dateTo.value || undefined
  }
  const response = await instance.get("/base/exchange-bot/stats/", { params })
  loading.value = false
  if (response.status !== 200) {
    snackbar.value = {
      enabled: true,
      type: "error",
      message: response.data?.detail || "Не удалось открыть статистику",
    }
    return
  }
  data.value = { ...empty(), ...response.data, kpi: { ...empty().kpi, ...(response.data.kpi || {}) } }
}

const chartSeries = computed(() => [
  {
    name: "USDT",
    data: (data.value.daily || []).map(row => Number(row.usd) || 0),
  },
])

const chartOptions = computed(() => {
  const primary = theme.current.value.colors.primary
  return {
    chart: {
      type: "bar",
      toolbar: { show: false },
      fontFamily: "inherit",
    },
    colors: [primary],
    plotOptions: {
      bar: { columnWidth: "55%", borderRadius: 4 },
    },
    dataLabels: { enabled: false },
    xaxis: {
      categories: (data.value.daily || []).map(row => (row.date || "").slice(5)),
      labels: { rotate: -45 },
    },
    yaxis: {
      labels: {
        formatter: value => Number(value).toLocaleString(undefined, { maximumFractionDigits: 0 }),
      },
      title: { text: "USDT" },
    },
    tooltip: {
      y: {
        formatter: value => `${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USDT`,
      },
    },
    grid: { strokeDashArray: 4 },
  }
})

onMounted(load)
</script>

<template>
  <div>
    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
      :timeout="3000"
      location="top"
    >
      {{ snackbar.message }}
    </VSnackbar>

    <VCard>
      <VCardTitle class="d-flex align-center flex-wrap ga-2">
        <VAvatar
          size="42"
          variant="text"
          color="primary"
          icon="tabler-chart-bar"
        />
        Статистика бота
        <VSpacer />
        <VBtn
          icon="tabler-refresh"
          size="small"
          :loading="loading"
          @click="load"
        />
      </VCardTitle>
      <VCardText>
        <div class="text-medium-emphasis mb-4">
          Заявки обменника на площадке
          <span v-if="data.merchant"> · мерчант {{ data.merchant }}</span>
          <span v-if="data.from"> · {{ data.from.slice(0, 16) }} → {{ data.to.slice(0, 16) }}</span>
          · {{ data.timezone }}
        </div>

        <VAlert
          v-if="!data.linked"
          type="info"
          variant="tonal"
          class="mb-4"
        >
          В ключах бота ещё нет токена мерчанта. После сохранения токена здесь появятся его заявки из Telegram.
        </VAlert>

        <VRow
          dense
          class="mb-4"
        >
          <VCol
            cols="12"
            sm="4"
            md="3"
          >
            <VSelect
              v-model="preset"
              :items="[
                { title: 'Сегодня', value: 'today' },
                { title: 'Вчера', value: 'yesterday' },
                { title: '7 дней', value: '7d' },
                { title: 'Месяц', value: 'month' },
                { title: 'Свой период', value: 'custom' },
              ]"
              label="Период"
              density="compact"
              hide-details
            />
          </VCol>
          <VCol
            v-if="preset === 'custom'"
            cols="6"
            sm="3"
          >
            <VTextField
              v-model="dateFrom"
              type="date"
              label="С"
              density="compact"
              hide-details
            />
          </VCol>
          <VCol
            v-if="preset === 'custom'"
            cols="6"
            sm="3"
          >
            <VTextField
              v-model="dateTo"
              type="date"
              label="По"
              density="compact"
              hide-details
            />
          </VCol>
          <VCol cols="12" sm="auto" class="d-flex align-center">
            <VBtn
              color="primary"
              :loading="loading"
              @click="load"
            >
              Показать
            </VBtn>
          </VCol>
        </VRow>

        <VRow>
          <VCol
            v-for="card in [
              ['Оборот', data.kpi.turnover_usd + ' USDT'],
              ['Оборот, RUB', data.kpi.turnover_rub],
              ['Заявки', data.kpi.created],
              ['Успешные', data.kpi.success],
              ['Конверсия', data.kpi.conversion + '%'],
              ['Клиенты', data.kpi.clients],
            ]"
            :key="card[0]"
            cols="6"
            sm="4"
            md="2"
          >
            <VCard variant="outlined">
              <VCardText>
                <div class="text-caption text-medium-emphasis">
                  {{ card[0] }}
                </div>
                <div class="text-h6 font-weight-medium">
                  {{ card[1] }}
                </div>
              </VCardText>
            </VCard>
          </VCol>
        </VRow>

        <VCard
          class="mt-4"
          variant="outlined"
        >
          <VCardTitle class="text-body-1">
            Оборот по дням
          </VCardTitle>
          <VCardText>
            <VueApexCharts
              type="bar"
              height="320"
              :series="chartSeries"
              :options="chartOptions"
            />
          </VCardText>
        </VCard>

        <VCard
          class="mt-4"
          variant="outlined"
        >
          <VCardText>
            <VRow>
              <VCol cols="6" md="3">
                <div class="text-caption text-medium-emphasis">
                  Создано
                </div>
                <div class="text-h6">
                  {{ data.kpi.created }}
                </div>
              </VCol>
              <VCol cols="6" md="3">
                <div class="text-caption text-medium-emphasis">
                  Отклонено
                </div>
                <div class="text-h6">
                  {{ data.kpi.declined }}
                </div>
              </VCol>
              <VCol cols="6" md="3">
                <div class="text-caption text-medium-emphasis">
                  Успешно
                </div>
                <div class="text-h6">
                  {{ data.kpi.success }}
                </div>
              </VCol>
              <VCol cols="6" md="3">
                <div class="text-caption text-medium-emphasis">
                  В успех
                </div>
                <div class="text-h6">
                  {{ data.kpi.conversion }}%
                </div>
              </VCol>
            </VRow>
          </VCardText>
        </VCard>
      </VCardText>
    </VCard>
  </div>
</template>
