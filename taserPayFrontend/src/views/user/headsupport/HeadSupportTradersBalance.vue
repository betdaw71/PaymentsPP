<script setup>
import { useBaseStore } from "@/stores/useBaseStore"

const { t } = useI18n()
const baseStore = useBaseStore()

const snackbar = ref({
  enabled: false,
  type: 'error',
  message: '',
})

const loading = ref(false)
const searchQuery = ref('')

const data = ref({
  total_amount: 0,
  total_frozen: 0,
  data: [],
})

const formatMoney = value => new Intl.NumberFormat('ru-RU', {
  maximumFractionDigits: 2,
}).format(Number(value) || 0)

const groups = computed(() => {
  const query = (searchQuery.value || '').trim().replace(/^@/, '').toLowerCase()
  const result = []

  for (const currencyBlock of data.value.data || []) {
    const currency = currencyBlock.currency || ''

    for (const team of currencyBlock.data || []) {
      const teamName = team.team_name || ''
      const traders = team.data || []
      const teamMatches = !query
        || teamName.toLowerCase().includes(query)
        || currency.toLowerCase().includes(query)
      const visibleTraders = teamMatches
        ? traders
        : traders.filter(person => (person.username || '').toLowerCase().includes(query))

      if (!visibleTraders.length)
        continue

      result.push({
        key: `${currency}-${teamName}-${result.length}`,
        currency,
        team: teamName,
        total_amount: team.total_amount,
        total_frozen: team.total_frozen,
        insurance_deposit: team.insurance_deposit,
        traders: visibleTraders,
      })
    }
  }

  return result
})

const getBalances = () => {
  loading.value = true
  baseStore.getBalances({}).then(response => {
    if (response.error)
      throw response.error

    data.value = response.data
  }).catch(error => {
    snackbar.value = {
      enabled: true,
      type: 'error',
      message: `Error occurred: ${error?.detail || error}`,
    }
  }).finally(() => {
    loading.value = false
  })
}

onMounted(getBalances)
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
    <VRow>
      <VCol cols="12">
        <VCard :loading="loading">
          <VCardTitle class="mt-2 ms-2 d-flex align-center flex-wrap gap-2">
            <VAvatar
              size="42"
              variant="text"
              color="primary"
              icon="tabler-coin"
            />
            <span>{{ t('tabs.traders_balance') }}</span>
            <VTooltip location="bottom">
              <template #activator="{ props }">
                <VChip
                  v-bind="props"
                  size="small"
                  color="success"
                  variant="tonal"
                >
                  $ {{ formatMoney(data.total_amount) }}
                </VChip>
              </template>
              <span>{{ t('total_available_balance') }}</span>
            </VTooltip>
            <VTooltip location="bottom">
              <template #activator="{ props }">
                <VChip
                  v-bind="props"
                  size="small"
                  color="info"
                  variant="tonal"
                  append-icon="tabler-snowflake"
                >
                  $ {{ formatMoney(data.total_frozen) }}
                </VChip>
              </template>
              <span>{{ t('total_frozen_balance') }}</span>
            </VTooltip>
            <VSpacer />
            <VBtn
              class="float-end"
              icon="tabler-refresh"
              size="small"
              :loading="loading"
              @click="getBalances"
            />
          </VCardTitle>
          <VCol
            cols="12"
            class="pt-0"
          >
            <VTextField
              v-model="searchQuery"
              class="mb-3"
              density="compact"
              hide-details
              clearable
              prepend-inner-icon="tabler-search"
              :placeholder="t('search')"
            />
            <VCard>
              <VList
                density="compact"
                lines="one"
                class="balance-list py-0"
              >
                <template v-if="groups.length">
                  <template
                    v-for="group in groups"
                    :key="group.key"
                  >
                    <VListSubheader class="balance-group px-3">
                      <span class="text-body-2 font-weight-bold">{{ group.team }}</span>
                      <VChip
                        size="x-small"
                        variant="outlined"
                        label
                      >
                        {{ group.currency }}
                      </VChip>
                      <VSpacer />
                      <VTooltip location="top">
                        <template #activator="{ props }">
                          <VChip
                            v-bind="props"
                            size="x-small"
                            color="success"
                            variant="tonal"
                          >
                            $ {{ formatMoney(group.total_amount) }}
                          </VChip>
                        </template>
                        <span>{{ t('available_balance') }}</span>
                      </VTooltip>
                      <VTooltip location="top">
                        <template #activator="{ props }">
                          <VChip
                            v-bind="props"
                            size="x-small"
                            color="info"
                            variant="tonal"
                            append-icon="tabler-snowflake"
                          >
                            $ {{ formatMoney(group.total_frozen) }}
                          </VChip>
                        </template>
                        <span>{{ t('frozen_balance') }}</span>
                      </VTooltip>
                      <VTooltip location="top">
                        <template #activator="{ props }">
                          <VChip
                            v-bind="props"
                            size="x-small"
                            color="warning"
                            variant="tonal"
                            append-icon="tabler-coins"
                          >
                            $ {{ formatMoney(group.insurance_deposit) }}
                          </VChip>
                        </template>
                        <span>{{ t('insurance_deposit') }}</span>
                      </VTooltip>
                    </VListSubheader>
                    <VListItem
                      v-for="person in group.traders"
                      :key="`${group.key}-${person.username}`"
                      class="px-3"
                    >
                      <template #prepend>
                        <VIcon
                          icon="tabler-user"
                          size="18"
                          class="me-2"
                        />
                      </template>
                      <VListItemTitle class="d-flex align-center flex-wrap gap-1 text-body-2">
                        <span class="font-weight-bold me-1">@{{ person.username }}</span>
                        <VTooltip location="top">
                          <template #activator="{ props }">
                            <VChip
                              v-bind="props"
                              size="x-small"
                              color="success"
                            >
                              $ {{ formatMoney(person.available_balance_amount) }}
                            </VChip>
                          </template>
                          <span>{{ t('available_balance') }}</span>
                        </VTooltip>
                        <VTooltip location="top">
                          <template #activator="{ props }">
                            <VChip
                              v-bind="props"
                              size="x-small"
                              color="info"
                              append-icon="tabler-snowflake"
                            >
                              $ {{ formatMoney(person.frozen_balance_amount) }}
                            </VChip>
                          </template>
                          <span>{{ t('frozen_balance') }}</span>
                        </VTooltip>
                        <VTooltip location="top">
                          <template #activator="{ props }">
                            <VChip
                              v-bind="props"
                              size="x-small"
                              color="warning"
                              variant="tonal"
                            >
                              −$ {{ formatMoney(person.credit_limit) }}
                            </VChip>
                          </template>
                          <span>{{ t('credit_limit') }}</span>
                        </VTooltip>
                        <VTooltip location="top">
                          <template #activator="{ props }">
                            <VChip
                              v-bind="props"
                              size="x-small"
                              variant="tonal"
                              append-icon="tabler-cash"
                            >
                              $ {{ formatMoney(person.working_deposit) }}
                            </VChip>
                          </template>
                          <span>{{ t('working_deposit') }}</span>
                        </VTooltip>
                      </VListItemTitle>
                    </VListItem>
                  </template>
                </template>
                <VListItem v-else>
                  <VListItemTitle class="text-center text-medium-emphasis">
                    {{ t('no_data') }}
                  </VListItemTitle>
                </VListItem>
              </VList>
            </VCard>
          </VCol>
        </VCard>
      </VCol>
    </VRow>
  </div>
</template>

<style scoped>
.balance-list :deep(.v-list-item) {
  min-height: 34px;
}

.balance-group {
  min-height: 32px;
  background: rgba(var(--v-theme-on-surface), 0.04);
}

.balance-group :deep(.v-list-subheader__text) {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  overflow: visible;
  text-overflow: unset;
  white-space: nowrap;
}
</style>
