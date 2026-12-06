<script setup>
import { useBaseStore } from "@/stores/useBaseStore"

const baseStore = useBaseStore ()

const snackbar = ref ({
  enabled: false,
  type: 'error',
  message: '',
})

const loading = ref (false)
const search = ref ('')

const data = ref ({
  total_amount: 0,
  total_frozen: 0,
  data: [],
})

const getBalances = () => {
  loading.value = true
  baseStore.getBalances ({}).then (response => {
    if (response.error)
      throw response.error
    data.value = response.data
  }).catch (error => {
    snackbar.value = {
      enabled: true,
      type: 'error',
      message: `Error occurred: ${error?.detail || error}`,
    }
  }).finally (() => {
    loading.value = false
  })
}

onMounted (getBalances)

const money = value => new Intl.NumberFormat ('ru-RU', { maximumFractionDigits: 2 }).format (Number (value) || 0)

const needle = computed (() => search.value.trim ().replace (/^@/, '').toLowerCase ())

// Поиск оставляет только подходящих трейдеров, пустые команды и валюты скрываются.
const currencies = computed (() => {
  const query = needle.value
  if (!query)
    return data.value.data || []

  return (data.value.data || []).map (item => ({
    ...item,
    data: item.data.map (team => ({
      ...team,
      data: team.data.filter (person => person.username.toLowerCase ().includes (query)),
    })).filter (team => team.data.length),
  })).filter (item => item.data.length)
})

const headers = [
  { title: 'Трейдер', key: 'username' },
  { title: 'Доступно', key: 'available', align: 'end' },
  { title: 'Заморожено', key: 'frozen', align: 'end' },
  { title: 'Кредитный лимит', key: 'credit', align: 'end' },
  { title: 'Депозит провайдера', key: 'deposit', align: 'end' },
]

const sort = ref ({ key: 'available', desc: true })

const sortBy = key => {
  sort.value = {
    key,
    desc: sort.value.key === key ? !sort.value.desc : key !== 'username',
  }
}

const rowsOf = team => {
  const rows = team.data.map (person => ({
    username: person.username,
    available: Number (person.available_balance_amount) || 0,
    frozen: Number (person.frozen_balance_amount) || 0,
    credit: Number (person.credit_limit) || 0,
    deposit: Number (person.working_deposit) || 0,
  }))
  const { key, desc } = sort.value
  const dir = desc ? -1 : 1

  return rows.sort ((a, b) => (key === 'username'
    ? a.username.localeCompare (b.username)
    : a[key] - b[key]) * dir)
}
</script>

<template>
  <div>
    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
      :timeout="3000"
      top
    >
      {{ snackbar.message }}
    </VSnackbar>

    <VCard
      :loading="loading"
      class="mb-4"
    >
      <VCardText class="d-flex flex-wrap align-center ga-4">
        <VAvatar
          size="44"
          variant="tonal"
          color="primary"
          icon="tabler-coin"
        />
        <div>
          <div class="text-h6">
            {{ $t ('tabs.traders_balance') }}
          </div>
          <div class="text-caption text-medium-emphasis">
            {{ $t ('tabs.total_balance') }}
          </div>
        </div>
        <VChip
          color="success"
          label
          class="font-weight-bold"
        >
          $ {{ money (data.total_amount) }}
        </VChip>
        <VChip
          color="info"
          label
          class="font-weight-bold"
          append-icon="tabler-snowflake"
        >
          $ {{ money (data.total_frozen) }}
        </VChip>
        <VSpacer />
        <VTextField
          v-model="search"
          placeholder="Поиск по трейдеру"
          prepend-inner-icon="tabler-search"
          density="compact"
          clearable
          hide-details
          style="max-width: 260px"
        />
        <VBtn
          icon="tabler-refresh"
          size="small"
          :loading="loading"
          @click="getBalances"
        />
      </VCardText>
    </VCard>

    <VCard
      v-for="item in currencies"
      :key="item.currency"
      class="mb-4"
    >
      <VCardItem>
        <div class="d-flex flex-wrap align-center ga-3">
          <span class="text-h6">{{ item.currency }}</span>
          <VChip
            color="success"
            size="small"
            label
          >
            $ {{ money (item.total_amount) }}
          </VChip>
          <VChip
            color="info"
            size="small"
            label
            append-icon="tabler-snowflake"
          >
            $ {{ money (item.total_frozen) }}
          </VChip>
        </div>
      </VCardItem>

      <VDivider />

      <template
        v-for="(team, index) in item.data"
        :key="team.team_name"
      >
        <VDivider v-if="index" />
        <div class="d-flex flex-wrap align-center ga-3 px-4 pt-4 pb-2">
          <VIcon
            icon="tabler-vector-triangle"
            size="20"
          />
          <span class="text-subtitle-1 font-weight-bold">{{ team.team_name }}</span>
          <VChip
            color="success"
            size="small"
            variant="tonal"
          >
            $ {{ money (team.total_amount) }}
          </VChip>
          <VChip
            color="info"
            size="small"
            variant="tonal"
            append-icon="tabler-snowflake"
          >
            $ {{ money (team.total_frozen) }}
          </VChip>
          <VChip
            v-if="Number (team.insurance_deposit) > 0"
            color="warning"
            size="small"
            variant="tonal"
            append-icon="tabler-coins"
          >
            {{ $t ('insurance_deposit') }}: $ {{ money (team.insurance_deposit) }}
          </VChip>
          <span class="text-caption text-medium-emphasis">
            {{ team.data.length }} трейд.
          </span>
        </div>

        <VTable
          density="compact"
          class="balance-table"
        >
          <thead>
            <tr>
              <th
                v-for="head in headers"
                :key="head.key"
                :class="head.align === 'end' ? 'text-end' : ''"
                class="sortable"
                @click="sortBy (head.key)"
              >
                {{ head.title }}
                <VIcon
                  v-if="sort.key === head.key"
                  :icon="sort.desc ? 'tabler-arrow-down' : 'tabler-arrow-up'"
                  size="14"
                />
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in rowsOf (team)"
              :key="row.username"
            >
              <td class="font-weight-bold">
                @{{ row.username }}
              </td>
              <td class="text-end text-success font-weight-medium">
                $ {{ money (row.available) }}
              </td>
              <td
                class="text-end"
                :class="row.frozen ? 'text-info' : 'text-disabled'"
              >
                $ {{ money (row.frozen) }}
              </td>
              <td
                class="text-end"
                :class="row.credit ? 'text-warning' : 'text-disabled'"
              >
                {{ row.credit ? `−$ ${money (row.credit)}` : '—' }}
              </td>
              <td
                class="text-end"
                :class="row.deposit ? '' : 'text-disabled'"
              >
                {{ row.deposit ? `$ ${money (row.deposit)}` : '—' }}
              </td>
            </tr>
          </tbody>
        </VTable>
      </template>
    </VCard>

    <VCard v-if="!loading && !currencies.length">
      <VCardText class="text-center text-medium-emphasis">
        {{ needle ? 'Никого не найдено' : 'Нет данных' }}
      </VCardText>
    </VCard>
  </div>
</template>

<style scoped>
.sortable {
  cursor: pointer;
  user-select: none;
}

.balance-table :deep(td),
.balance-table :deep(th) {
  white-space: nowrap;
}
</style>
