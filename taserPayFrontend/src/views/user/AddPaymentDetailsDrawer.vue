<script setup>
import { PerfectScrollbar } from 'vue3-perfect-scrollbar'
import {
  regexValidator,
  requiredValidator,
} from '@validators'
import { useTradeStore } from "@/stores/useTradeStore"
import {
  capitalize, formatTimeDelta, formatTimeDeltaSeconds,
  paymentSystemLabel,
  resolveOrderInStatusVariantAndIcon,
} from "@core/utils/formatters"
import { useAuthStore } from "@/stores/useAuthStore"
import { useBaseStore } from "@/stores/useBaseStore"
import PaymentDetails from "@/views/user/PaymentDetails.vue"
import TransgranGroupFields from "@/views/user/TransgranGroupFields.vue"
import VaslSenderBanks from "@/views/user/VaslSenderBanks.vue"

const props = defineProps ({
  isDrawerOpen: {
    type: Boolean,
    required: true,
  },
  time: {
    type: Number,
    required: true,
  },
})

const emit = defineEmits ([
  'update:isDrawerOpen',
  'update:items',
])

const { t } = useI18n ()

const baseStore = useBaseStore ()

const workTypes = ref([
  "by_card",
  "by_cash",
  "by_deposit_number",
])

const options = ref ({
  payment_systems: [],
  traffic_types: [],
  currencies: [],
})

const payment_system_options = ref ({})
const system_field_required = ref (false)

const baseData = ref ({
  payment_system: null,
  currency: null,
  owner: "",
  min_amount_out: 0,
  max_amount_out: 10000,
  min_amount_in: 0,
  max_amount_in: 999999999,
  amount_diff: 0,
  deal_interval_hours: 0,
  deal_interval_minutes: 0,
  deal_interval_seconds: 0,
  allowed_traffic: [],
  in_active: false,
  out_active: false,
  work_type: "by_card",
  transgran: false,
  transgran_geo: "",
  bank_name: "",
})

const transgranSchema = computed(() => {
  const schemas = options.value.transgran_groups || {}

  return schemas[itemData.value.payment_system] || null
})

const vaslSenderBanks = computed(() => {
  const schemas = options.value.vasl_sender_banks || {}

  return schemas[itemData.value.payment_system] || []
})


const currentFields = ref ({})

const snackbar = ref ({
  enabled: false,
  type: 'error',
  message: 'Permission denied!',
})


const tradeStore = useTradeStore ()
const authStore = useAuthStore ()


const isFormValid = ref (false)
const refForm = ref ()

const detailsBaseData = computed (() => {
  if (itemData.value.payment_system) {
    console.log({ currentFields: currentFields.value })

    return {
      ...Object.keys(currentFields.value).reduce ((acc, key) => {
        acc[key] = currentFields.value[key]?.type === "bool" ? false : ""

        return acc
      }, {}),
    }
  }

  return {}
})

const closeNavigationDrawer = () => {
  emit ('update:isDrawerOpen', false)
  nextTick (() => {
    resetItemData ()
  })
}


const handleDrawerModelValueUpdate = val => {
  emit ('update:isDrawerOpen', val)
}

const itemData = ref (structuredClone (toRaw (baseData.value)))

watch (
  () => props.isDrawerOpen,
  open => {
    if (open) {
      resetItemData ()
    }
  },
)

watch (
  () => itemData.value.work_type,
  () => {
    console.log({ work_type: itemData.value.work_type })
  },
  { deep: true },
)

const copyToClipboard = (valueToCopy, alertMessage, alertType = "error") => {
  navigator.clipboard.writeText (valueToCopy)
    .then (() => {
      snackbar.value = {
        enabled: true,
        type: alertType,
        message: alertMessage,
      }
    })
    .catch (error => {
      console.error ('Failed to copy to clipboard: ', error)
      snackbar.value = {
        enabled: true,
        type: "error",
        message: `Error occurred: ${error}`,
      }
    })
}

const getGroupCreationData = async () => {
  baseStore.getPaymentDetailsGroupCreationData ({}).then (
    response => {
      if (response.error) {
        throw response.error
      }
      options.value = response.data
    },
  ).catch (
    error => {
      snackbar.value = {
        enabled: true,
        message: error,
        type: "error",
      }
    },
  )
}

const getCreationData = async () => {
  baseStore.getPaymentDetailsCreationData ({}).then (
    response => {
      if (response.error) {
        throw response.error
      }
      payment_system_options.value = response.data
    },
  ).catch (
    error => {
      snackbar.value = {
        enabled: true,
        message: error,
        type: "error",
      }
    },
  )
}

const saveItem = async () => {
  const result = await refForm.value.validate ()
  if (!result?.valid) {
    console.log ("validation error")

    return
  }
  console.log ("validation success")
  const h = Number(itemData.value.deal_interval_hours) || 0
  const m = Number(itemData.value.deal_interval_minutes) || 0
  const s = Number(itemData.value.deal_interval_seconds) || 0
  const {
    deal_interval_hours,
    deal_interval_minutes,
    deal_interval_seconds,
    ...payload
  } = itemData.value

  baseStore.createPaymentDetails ({
    ...payload,
    deal_interval_sec: Math.max(0, h * 3600 + m * 60 + s),
  }).then (
    response => {
      if (response.error) {
        throw response.error
      }
      snackbar.value = {
        enabled: true,
        message: `${t ('payment_system')} ${t ('created')}!`,
        type: "success",
      }
      closeNavigationDrawer ()
      emit ('update:items')
    },
  ).catch (
    error => {
      snackbar.value = {
        enabled: true,
        message: error,
        type: "error",
      }
    },
  )
}

const resetItemData = async () => {
  // form.reset() возвращает поля к состоянию первого открытия и затирает значения.
  itemData.value = structuredClone (toRaw (baseData.value))
  currentFields.value = {}
  system_field_required.value = false
  nextTick (() => {
    refForm.value?.resetValidation ()
  })
}

watch (
  () => itemData.value.payment_system,
  () => {
    if (itemData.value.payment_system) {
      const schema = payment_system_options.value[itemData.value.payment_system]
      currentFields.value = structuredClone (toRaw (schema || {
        card_number: { type: "number", unique: false, cash: false },
      }))
      itemData.value.details = []
      itemData.value.transgran = false
      itemData.value.transgran_geo = ""
      itemData.value.bank_name = ""
      // C2CKGS / PHONEKGS / QRKGS: сразу показать карту/телефон/банк/фото QR
      // (иначе селект банка только после кнопки «Add payment detail» внизу).
      const psName = (options.value.payment_systems || []).find(
        ps => ps.id === itemData.value.payment_system,
      )?.name
      const psUpper = String(psName || "").toUpperCase()
      if (psName && (
        ["C2CKGS", "PHONEKGS", "QRKGS", "NSPKQR", "PSB", "URALSIB", "GAZPROMBANK", "OZON"].includes(psUpper)
        || ["VASL BANK", "DUSHANBE CITY BANK"].includes(psUpper)
      )) {
        nextTick(() => addDetails())
      }
    }
  },
)
onMounted (
  () => {
    getGroupCreationData ()
    getCreationData ()
  },
)

const switchSelection = (values, name, key) => {
  if (itemData.value[name].length !== 0) {
    itemData.value[name] = []
  } else {
    itemData.value[name] = JSON.parse (JSON.stringify (values.map (item => item[key])))
  }
}

const addDetails = () => {
  if (!itemData.value.payment_system) {
    snackbar.value = {
      enabled: true,
      type: "error",
      message: `${t('payment_system')}: ${t('required')}`,
    }

    return
  }
  if (!Array.isArray (itemData.value.details)) {
    itemData.value.details = []
  }
  const tmpId = Math.random ().toString (36).substring (2, 15) + Math.random ().toString (36).substring (2, 15)

  itemData.value.details.push ({
    ...structuredClone (toRaw (detailsBaseData.value)),
    tmpId: tmpId,
  })
}

const removeDetail = index => {
  itemData.value.details.splice (index, 1)
}

const saveDetail = index => {}

const updateDetail = (index, data) => {
  console.log ({ index, data })
  itemData.value.details[index] = data
}
</script>

<template>
  <VNavigationDrawer
    temporary
    :width="400"
    location="end"
    class="scrollable-content"
    :model-value="props.isDrawerOpen"
    @update:model-value="handleDrawerModelValueUpdate"
  >
    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
      :timeout="3000"
      top
    >
      {{ snackbar.message }}
    </VSnackbar>
    <AppDrawerHeaderSection
      :title="$t('payment_details_creation')"
      @cancel="closeNavigationDrawer"
    >
      <template #beforeClose>
        <VSpacer />
        <VBtn
          icon="tabler-deselect"
          size="small"
          @click="resetItemData"
        />
      </template>
    </AppDrawerHeaderSection>

    <PerfectScrollbar :options="{ wheelPropagation: false }">
      <VCard flat>
        <VCardText>
          <!-- 👉 Form -->
          <VForm
            ref="refForm"
            v-model="isFormValid"
          >
            <VRow>
              <VCol cols="12">
                <VTextField
                  v-model="itemData.owner"
                  :label="$t('owner')"
                  :rules="[
                    requiredValidator,
                  ]"
                />
              </VCol>
              <VCol
                v-if="itemData.work_type === 'by_deposit_number' || itemData.work_type === 'by_cash'"
                cols="12"
              >
                <VTextField
                  v-model="itemData.bic"
                  :label="$t('bic')"
                  :rules="[
                    requiredValidator,
                  ]"
                />
              </VCol>
              <VCol cols="12">
                <AppSelect
                  v-model="itemData.payment_system"
                  :label="$t('payment_system')"
                  :items="options.payment_systems"
                  :item-title="paymentSystemLabel"
                  item-value="id"
                  :rules="[
                    requiredValidator
                  ]"
                />
              </VCol>
              <TransgranGroupFields
                v-if="transgranSchema"
                v-model="itemData"
                :schema="transgranSchema"
              />
              <VaslSenderBanks
                v-if="vaslSenderBanks.length"
                v-model="itemData"
                :banks="vaslSenderBanks"
              />
              <VCol cols="12">
                <AppSelect
                  v-model="itemData.currency"
                  :label="$t('currency')"
                  :items="options.currencies"
                  item-title="name"
                  item-value="id"
                  :rules="[
                    requiredValidator
                  ]"
                />
              </VCol>
              <VCol cols="12">
                <AppSelect
                  v-model="itemData.allowed_traffic"
                  :label="$t('allowed_traffic_types')"
                  :items="options.traffic_types"
                  item-title="name"
                  item-value="id"
                  multiple
                  clearable
                  clear-icon="tabler-x"
                  :prepend-inner-icon="itemData.allowed_traffic.length === options.traffic_types.length ? 'tabler-square-check-filled': 'tabler-square-check'"
                  @click:prepend-inner="switchSelection(options.traffic_types, 'allowed_traffic', 'id')"
                />
              </VCol>
              <VCol cols="12">
                <AppSelect
                  v-model="itemData.work_type"
                  :label="$t('work_type')"
                  :items="workTypes"
                  :item-title="(item) => $t(item)"
                  :item-value="(item) => item"
                  :rules="[
                    requiredValidator
                  ]"
                />
              </VCol>
              <VCol cols="12">
                <VSwitch
                  v-model="itemData.in_active"
                  :label="$t('in_active')"
                />
              </VCol>
              <VCol cols="12">
                <VSwitch
                  v-model="itemData.out_active"
                  :label="$t('out_active')"
                />
              </VCol>
              <VCol cols="6">
                <VTextField
                  v-model="itemData.min_amount_in"
                  :label="$t('min_amount_in')"
                  :rules="[
                    requiredValidator
                  ]"
                />
              </VCol>
              <VCol cols="6">
                <VTextField
                  v-model="itemData.max_amount_in"
                  :label="$t('max_amount_in')"
                  :rules="[
                    requiredValidator
                  ]"
                />
              </VCol>
              <VCol cols="6">
                <VTextField
                  v-model="itemData.min_amount_out"
                  :label="$t('min_amount_out')"
                  :rules="[
                    requiredValidator
                  ]"
                />
              </VCol>
              <VCol cols="6">
                <VTextField
                  v-model="itemData.max_amount_out"
                  :label="$t('max_amount_out')"
                  :rules="[
                    requiredValidator
                  ]"
                />
              </VCol>
              <VCol cols="12">
                <VTextField
                  v-model="itemData.amount_diff"
                  :label="$t('amount_diff')"
                  type="number"
                  min="0"
                />
              </VCol>
              <VCol cols="12">
                <div class="text-body-2 mb-2">
                  {{ $t('deal_interval') }}
                </div>
              </VCol>
              <VCol cols="4">
                <VTextField
                  v-model="itemData.deal_interval_hours"
                  :label="$t('hours')"
                  type="number"
                  min="0"
                />
              </VCol>
              <VCol cols="4">
                <VTextField
                  v-model="itemData.deal_interval_minutes"
                  :label="$t('minutes')"
                  type="number"
                  min="0"
                />
              </VCol>
              <VCol cols="4">
                <VTextField
                  v-model="itemData.deal_interval_seconds"
                  :label="$t('seconds')"
                  type="number"
                  min="0"
                />
              </VCol>
              <VCol
                v-if="itemData.payment_system"
                cols="12"
              >
                <div
                  v-for="(detail, index) in itemData.details || []"
                  :key="detail.tmpId"
                  class="my-4"
                >
                  <PaymentDetails
                    :id="index"
                    type="creation"
                    :work-type="itemData.work_type"
                    :fields="currentFields"
                    :data="detail"
                    @save="saveDetail"
                    @remove="removeDetail"
                    @update="updateDetail"
                  />
                </div>
                <VBtn
                  class="w-100"
                  variant="outlined"
                  color="primary"
                  append-icon="tabler-plus"
                  @click="addDetails"
                >
                  {{ $t ('add_payment_detail') }}
                </VBtn>
              </VCol>
              <VCol
                cols="12"
              >
                <VBtn
                  class="w-100"
                  color="primary"
                  @click="saveItem"
                >
                  {{ $t ('save') }}
                </VBtn>
              </VCol>
            </VRow>
          </VForm>
        </VCardText>
      </VCard>
    </PerfectScrollbar>
  </VNavigationDrawer>
</template>
