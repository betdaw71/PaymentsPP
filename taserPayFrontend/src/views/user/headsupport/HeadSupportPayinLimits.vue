<script setup>
import { useBaseStore } from '@/stores/useBaseStore'

const baseStore = useBaseStore()

const loading = ref(false)
const saving = ref(false)
const providerTimeoutMs = ref(1500)
const cascadeBudgetMs = ref(2000)
const maxCascadeProviders = ref(2)
const snackbar = ref({ enabled: false, type: 'error', message: '' })
const saveStatus = ref('')

const load = async () => {
  loading.value = true
  const { data, error } = await baseStore.getPayinLimits()
  loading.value = false
  if (error) {
    snackbar.value = { enabled: true, type: 'error', message: 'Не удалось загрузить лимиты' }
    return
  }
  providerTimeoutMs.value = data.provider_timeout_ms
  cascadeBudgetMs.value = data.cascade_budget_ms
  maxCascadeProviders.value = data.max_cascade_providers
}

const save = async () => {
  saving.value = true
  saveStatus.value = ''
  const { data, error } = await baseStore.savePayinLimits({
    provider_timeout_ms: Number(providerTimeoutMs.value),
    cascade_budget_ms: Number(cascadeBudgetMs.value),
    max_cascade_providers: Number(maxCascadeProviders.value),
  })
  saving.value = false
  if (error) {
    saveStatus.value = 'Не удалось сохранить лимиты'
    snackbar.value = { enabled: true, type: 'error', message: 'Не удалось сохранить лимиты' }
    return
  }
  providerTimeoutMs.value = data.provider_timeout_ms
  cascadeBudgetMs.value = data.cascade_budget_ms
  maxCascadeProviders.value = data.max_cascade_providers
  saveStatus.value = 'Лимиты сохранены'
  snackbar.value = { enabled: true, type: 'success', message: 'Лимиты сохранены' }
}

onMounted(load)
</script>

<template>
  <div>
    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
      :timeout="4000"
      location="top"
    >
      {{ snackbar.message }}
    </VSnackbar>
    <VCard>
    <VCardText>
      <div class="text-h6 mb-2">
        Лимиты ответа pay-in
      </div>
      <p class="text-body-2 text-medium-emphasis mb-4">
        Создание заявки останавливает каскад, если провайдеры не уложились в эти лимиты.
        Для рубля реквизит уже в системе, внешний вызов не нужен.
      </p>
      <VRow>
        <VCol
          cols="12"
          md="4"
        >
          <VTextField
            v-model="providerTimeoutMs"
            type="number"
            label="Таймаут одного провайдера, мс"
            :disabled="loading || saving"
          />
        </VCol>
        <VCol
          cols="12"
          md="4"
        >
          <VTextField
            v-model="cascadeBudgetMs"
            type="number"
            label="Лимит всего каскада, мс"
            :disabled="loading || saving"
          />
        </VCol>
        <VCol
          cols="12"
          md="4"
        >
          <VTextField
            v-model="maxCascadeProviders"
            type="number"
            label="Максимум провайдеров в каскаде"
            :disabled="loading || saving"
          />
        </VCol>
      </VRow>
      <VBtn
        color="primary"
        :loading="saving"
        :disabled="loading"
        @click="save"
      >
        Сохранить
      </VBtn>
      <div
        v-if="saveStatus"
        class="text-body-2 mt-3"
        :class="saveStatus === 'Лимиты сохранены' ? 'text-success' : 'text-error'"
      >
        {{ saveStatus }}
      </div>
    </VCardText>
    </VCard>
  </div>
</template>
