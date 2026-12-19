<script setup>
import { useTradeStore } from "@/stores/useTradeStore"
import { useAuthStore } from "@/stores/useAuthStore"
import { useBaseStore } from "@/stores/useBaseStore"
import { requiredValidator } from "@validators"
import { paymentSystemLabel } from "@core/utils/formatters"
import { useMerchantStore } from "@/stores/useMerchantStore"
import PaymentPageDesignSelect from "@/components/PaymentPageDesignSelect.vue"

const props = defineProps ({
  data: {
    type: Object,
    required: false,
    default: () => {
      return {
        merchant_id: "",
        username: "",
        fees: [],
      }
    },
  },
  isDialogVisible: {
    type: Boolean,
    required: true,
  },
  previewBase: {
    type: String,
    default: '',
  },
  fallbackDesign: {
    type: String,
    default: 'classic',
  },
})

const emit = defineEmits ([
  'update',
  'submit',
  'update:isDialogVisible',
])

const refForm = ref ()
const { t } = useI18n ()

const feeBase = computed (
  () => {
    return {
      mdr_in: 0,
      mdr_out: 0,
      xe_markup: null,
      payment_page_design: '',
      ftd: false,
      min_limit_in: 0,
      min_limit_out: 0,
      max_limit_in: 0,
      max_limit_out: 0,
      merchant: props.data.merchant_id,
    }
  },
)

const snackbar = ref ({
  enabled: false,
  type: 'error',
  message: 'Permission denied!',
})

const tradeStore = useTradeStore ()
const authStore = useAuthStore ()
const baseStore = useBaseStore ()
const merchantStore = useMerchantStore ()
const fees = ref ({})
const data = ref (structuredClone (toRaw (props.data)))
const paymentSystems = ref ([])
const trafficTypes = ref ([])

watch (props, () => {
  data.value = structuredClone (toRaw (props.data))
}, { deep: true })

const saveAllPaymentSystems = () => {
  data.value.fees.forEach (
    async (fee, index) => {
      if (!fee.id) {
        await savePaymentSystem(index)
      }
    },
  )
}

const onFormSubmit = async () => {
  await saveAllPaymentSystems ()
}

const onFormReset = () => {
  data.value.fees = data.value.fees.filter(fee => fee.id)
}

const dialogModelValueUpdate = val => {
  emit ('update:isDialogVisible', val)
}

const updatePaymentSystems = () => {
  baseStore.getPaymentSystem ({}).then (
    response => {
      if (response.error) {
        throw response.error
      }
      paymentSystems.value = response.data
    },
  ).catch (
    error => {
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: error.message,
      }
    },
  )
}

const updateTrafficTypes = () => {
  baseStore.getTrafficType ({}).then (
    response => {
      if (response.error) {
        throw response.error
      }
      trafficTypes.value = response.data
    },
  ).catch (
    error => {
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: error.message,
      }
    },
  )
}

onMounted (
  () => {
    updatePaymentSystems ()
    updateTrafficTypes ()
  },
)

const pairTaken = (paymentSystemId, ftd, exceptIndex = -1) => {
  return data.value.fees.some ((fee, index) => {
    return index !== exceptIndex
      && fee.payment_system === paymentSystemId
      && Boolean (fee.ftd) === Boolean (ftd)
  })
}

const availablePaymentSystems = computed (() => {
  return paymentSystems.value.filter (item => {
    return !(pairTaken (item.id, false) && pairTaken (item.id, true))
  })
})

const paymentSystemChoices = fee => {
  if (fee.id)
    return paymentSystems.value
  const current = paymentSystems.value.filter (item => item.id === fee.payment_system)
  const rest = availablePaymentSystems.value.filter (item => item.id !== fee.payment_system)

  return [...current, ...rest]
}

const solutionPairValidator = index => {
  const fee = data.value.fees[index]
  if (!fee?.payment_system)
    return true
  if (!pairTaken (fee.payment_system, fee.ftd, index))
    return true

  return t ('validation.solution_pair')
}

const onPaymentSystemChange = (index, paymentSystemId) => {
  const fee = data.value.fees[index]
  if (!fee || fee.id || !paymentSystemId)
    return
  if (pairTaken (paymentSystemId, fee.ftd, index))
    fee.ftd = !fee.ftd
}

const feeCardTitle = fee => {
  const label = paymentSystemLabel (paymentSystems.value.find (item => item.id === fee.payment_system))
  if (!label)
    return ''

  return `${label} · ${fee.ftd ? t ('ftd') : t ('solution_repeat')}`
}

const describeFeeError = error => {
  if (typeof error === 'string')
    return error
  const raw = error?.error || error?.ftd || error?.detail || error?.message
  if (Array.isArray (raw))
    return raw.join (' ')
  if (raw)
    return String (raw)

  return t ('validation.solution_pair')
}

const addPaymentSystem = () => {
  data.value.fees.push (structuredClone (toRaw (feeBase.value)))
}

const removePaymentSystem = index => {
  data.value.fees[index].loading = true
  if (!data.value.fees[index]?.id)
    return data.value.fees.splice (index, 1)
  merchantStore.deleteMerchantFee ({}, data.value.fees[index].id).then (
    response => {
      if (response.error) {
        throw response.error
      }
      data.value.fees.splice (index, 1)
    },
  ).catch (
    error => {
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: error.message,
      }
    },
  )
}

const xeMarkupItems = [
  { title: 'По умолчанию', value: null },
  { title: 'XE +0', value: '1.00' },
  { title: 'XE +2', value: '1.02' },
  { title: 'XE +3', value: '1.03' },
  { title: 'XE +4', value: '1.04' },
  { title: 'XE +5', value: '1.05' },
  { title: 'XE +6', value: '1.06' },
]

const saveXeMarkup = index => {
  const fee = data.value.fees[index]
  if (!fee?.id)
    return
  fee.loading = true
  merchantStore.updateMerchantFee({
    xe_markup: fee.xe_markup || null,
    payment_page_design: fee.payment_page_design || '',
  }, fee.id).then(
    response => {
      if (response.error)
        throw response.error
      data.value.fees[index] = {
        ...data.value.fees[index],
        ...response.data,
        loading: false,
      }
    },
  ).catch(
    error => {
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: error?.detail || error?.xe_markup || error.message || error,
      }
      data.value.fees[index].loading = false
    },
  )
}

const pageDesignItems = [
  { value: '', title: 'Как на платформе' },
  { value: 'auto', title: 'Авто (по методу)' },
  { value: 'classic', title: 'AvaPay' },
  { value: 'melbet', title: 'Melbet' },
  { value: 'pipay', title: 'PiPay / Ozon' },
  { value: 'psb', title: 'PSB dark' },
]

const savePageSettings = () => {
  merchantStore.updateMerchantPageSettings({
    payment_page_design: data.value.payment_page_design || '',
    deferred_invoice: Boolean(data.value.deferred_invoice),
  }, data.value.merchant_id).then(
    response => {
      if (response.error)
        throw response.error
      data.value.payment_page_design = response.data.payment_page_design
      data.value.deferred_invoice = response.data.deferred_invoice
      snackbar.value = {
        enabled: true,
        type: 'success',
        message: t('merchant_edit_dialog.success'),
      }
      emit('update')
    },
  ).catch(
    error => {
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: error?.error || error?.message || error,
      }
    },
  )
}

const savePaymentSystem = index => {
  const clash = solutionPairValidator (index)
  if (clash !== true) {
    snackbar.value = {
      enabled: true,
      type: 'error',
      message: clash,
    }

    return
  }
  data.value.fees[index].loading = true
  merchantStore.createMerchantFee ({
    ...data.value.fees[index],
  }).then (
    response => {
      if (response.error) {
        throw response.error
      }
      data.value.fees[index] = response.data
      data.value.fees[index].loading = false
    },
  ).catch (
    error => {
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: describeFeeError (error),
      }
      data.value.fees[index].loading = false
    },
  )
}
</script>

<template>
  <VDialog
    :width="$vuetify.display.smAndDown ? 'auto' : 700"
    :model-value="props.isDialogVisible"
    @update:model-value="dialogModelValueUpdate"
  >
    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
      :timeout="3000"
      top
    >
      {{ snackbar.message }}
    </VSnackbar>
    <!-- Dialog close btn -->
    <DialogCloseBtn @click="dialogModelValueUpdate(false)" />

    <VCard class="pa-sm-14 pa-5">
      <VCardItem class="text-center">
        <VCardTitle class="text-h5 mb-3 text-wrap">
          {{ t ('merchant_edit_dialog.title') }} @{{ data.username }}
        </VCardTitle>
        <p class="mb-0">
          {{ t ('merchant_edit_dialog.description') }}
        </p>
      </VCardItem>

      <VCardText>
        <!-- 👉 Form -->
        <VForm
          ref="refForm"
          class="mt-6"
          @submit.prevent="onFormSubmit"
        >
          <VRow>
            <VCol cols="12">
              <VCard class="ma-2 w-100">
                <VCardTitle>{{ t('payment_page_settings') }}</VCardTitle>
                <VCardText>
                  <VRow>
                    <VCol
                      cols="12"
                      md="6"
                    >
                      <PaymentPageDesignSelect
                        v-model="data.payment_page_design"
                        :items="pageDesignItems"
                        :label="t('payment_page_design')"
                        :preview-base="previewBase"
                        :fallback-design="fallbackDesign"
                      />
                    </VCol>
                    <VCol
                      cols="12"
                      md="6"
                      class="d-flex align-center"
                    >
                      <VSwitch
                        v-model="data.deferred_invoice"
                        :label="t('deferred_invoice')"
                        color="primary"
                      />
                    </VCol>
                    <VCol cols="12">
                      <p class="text-sm text-medium-emphasis mb-3">
                        {{ t('deferred_invoice_hint') }}
                      </p>
                      <VBtn
                        color="primary"
                        @click="savePageSettings"
                      >
                        {{ t('save_page_settings') }}
                      </VBtn>
                    </VCol>
                  </VRow>
                </VCardText>
              </VCard>
            </VCol>
            <VRow>
              <VCol
                cols="12"
              >
                <VCard
                  v-for="(fee, index) in data.fees"
                  :key="index"
                  class="ma-2 w-100"
                  :loading="fee?.loading"
                >
                  <VToolbar
                    color="rgb(255,255,255)"
                    dark
                    flat
                  >
                    <VToolbarTitle>
                      {{ feeCardTitle(fee) || ($t('payment_system') + ` ${index + 1}`) }}
                    </VToolbarTitle>
                    <template #append>
                      <VBtn
                        size="30"
                        color="success"
                        variant="flat"
                        class="me-1"
                        icon
                        @click="fee.id ? saveXeMarkup(index) : savePaymentSystem(index)"
                      >
                        <VIcon
                          size="18"
                          icon="tabler-device-floppy"
                          color="white"
                        />
                      </VBtn>
                      <VBtn
                        size="30"
                        color="error"
                        variant="flat"
                        icon
                        @click="removePaymentSystem (index)"
                      >
                        <VIcon
                          size="18"
                          icon="tabler-trash"
                          color="white"
                        />
                      </VBtn>
                    </template>
                  </VToolbar>
                  <VDivider color="secondary" />
                  <VCardText>
                    <VRow>
                      <VCol
                        cols="12"
                        sm="6"
                      >
                        <VTextField
                          v-model="fee.mdr_in"
                          :label="$t('rate_in')"
                          outlined
                          dense
                          :rules="[
                            requiredValidator
                          ]"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                        sm="6"
                      >
                        <VTextField
                          v-model="fee.mdr_out"
                          :label="$t('rate_out')"
                          outlined
                          dense
                          :rules="[
                            requiredValidator
                          ]"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                        sm="6"
                      >
                        <VTextField
                          v-model="fee.min_limit_in"
                          :label="$t('min_limit_in')"
                          outlined
                          dense
                          :rules="[
                            requiredValidator
                          ]"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                        sm="6"
                      >
                        <VTextField
                          v-model="fee.min_limit_out"
                          :label="$t('min_limit_out')"
                          outlined
                          dense
                          :rules="[
                            requiredValidator
                          ]"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                        sm="6"
                      >
                        <VTextField
                          v-model="fee.max_limit_in"
                          :label="$t('max_limit_in')"
                          outlined
                          dense
                          :rules="[
                            requiredValidator
                          ]"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                        sm="6"
                      >
                        <VTextField
                          v-model="fee.max_limit_out"
                          :label="$t('max_limit_out')"
                          outlined
                          dense
                          :rules="[
                            requiredValidator
                          ]"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                      >
                        <VSelect
                          v-model="fee.payment_system"
                          :items="paymentSystemChoices(fee)"
                          :item-title="paymentSystemLabel"
                          item-value="id"
                          :loading="paymentSystems.length === 0"
                          :label="t ('payment_systems')"
                          prepend-inner-icon="tabler-cash"
                          outlined
                          dense
                          :rules="[
                            () => solutionPairValidator(index),
                            requiredValidator
                          ]"
                          scroll-strategy="close"
                          :disabled="fee.id"
                          @update:model-value="onPaymentSystemChange(index, $event)"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                      >
                        <VSelect
                          v-model="fee.traffic"
                          :items="trafficTypes"
                          item-title="name"
                          item-value="id"
                          :loading="trafficTypes.length === 0"
                          :label="t ('traffic_type')"
                          prepend-inner-icon="tabler-cash"
                          outlined
                          dense
                          :rules="[
                            requiredValidator
                          ]"
                          scroll-strategy="close"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol
                        cols="12"
                        sm="6"
                      >
                        <VSwitch
                          v-model="fee.ftd"
                          :label="$t('ftd')"
                          :disabled="fee.id"
                        />
                      </VCol>
                      <VCol cols="12">
                        <VSelect
                          v-model="fee.xe_markup"
                          :items="xeMarkupItems"
                          item-title="title"
                          item-value="value"
                          :label="$t('xe_markup')"
                          density="compact"
                          clearable
                          prepend-inner-icon="tabler-currency-dollar"
                        />
                      </VCol>
                      <VCol cols="12">
                        <PaymentPageDesignSelect
                          v-model="fee.payment_page_design"
                          :items="pageDesignItems"
                          :label="$t('payment_page_design')"
                          :preview-base="previewBase"
                          :fallback-design="data.payment_page_design || fallbackDesign"
                          density="compact"
                          compact
                        />
                      </VCol>
                    </VRow>
                  </VCardText>
                </VCard>
              </VCol>
              <VCol
                cols="12"
              >
                <VBtn
                  v-if="availablePaymentSystems.length !== 0"
                  class="w-100"
                  variant="outlined"
                  color="primary"
                  append-icon="tabler-plus"
                  @click="addPaymentSystem"
                >
                  {{ $t ('add_supported_payment_system') }}
                </VBtn>
                <VAlert
                  v-else
                  icon="tabler-checks"
                  variant="tonal"
                  color="success"
                  class="ma-4"
                >
                  <VAlertTitle class="mb-1">
                    {{ $t ('alerts.no_more_payment_systems_available.title') }}
                  </VAlertTitle>
                  <span>
                    {{ $t ('alerts.no_more_payment_systems_available.description') }}
                  </span>
                </VAlert>
              </VCol>
            </VRow>
            <VCol
              cols="12"
              class="d-flex flex-wrap justify-center gap-4"
            >
              <VBtn
                type="submit"
              >
                {{ t ('merchant_edit_dialog.submit_btn') }}
              </VBtn>

              <VBtn
                color="secondary"
                variant="tonal"
                @click="onFormReset"
              >
                {{ t ('merchant_edit_dialog.reset_btn') }}
              </VBtn>
            </VCol>
          </VRow>
        </VForm>
      </VCardText>
    </VCard>
  </VDialog>
</template>
