<script setup>
import api from "@/services/api"

const snackbar = ref({
  enabled: false,
  type: "success",
  message: "",
})

const busy = ref(false)
const result = ref(null)

const form = ref({
  amount: "",
  currency: "RUB",
  payment_system: "TBank",
  cross_border_currency: "UZS",
  merchant_order_id: "",
  callback_url: "",
  success_url: "",
  failed_url: "",
  ftd: false,
  client_id: "",
})

const methods = ["MTS", "VTB", "SberBank", "TBank", "Ozon", "Sber", "SBP", "C2C"]

const needsGeo = computed(() => ["MTS", "VTB", "SberBank", "TBank", "Ozon"].includes(form.value.payment_system))

const notify = (type, message) => {
  snackbar.value = { enabled: true, type, message }
}

const submit = async () => {
  busy.value = true
  result.value = null

  const body = {
    amount: form.value.amount,
    currency: form.value.currency.trim(),
    payment_system: form.value.payment_system.trim(),
    merchant_order_id: form.value.merchant_order_id.trim(),
    callback_url: form.value.callback_url.trim(),
    ftd: Boolean(form.value.ftd),
    client: { client_id: form.value.client_id.trim() },
  }

  if (form.value.success_url.trim())
    body.success_url = form.value.success_url.trim()
  if (form.value.failed_url.trim())
    body.failed_url = form.value.failed_url.trim()
  if (needsGeo.value)
    body.cross_border_currency = form.value.cross_border_currency.trim().toUpperCase()

  const response = await api.post("payments/in/h2h/", body)

  busy.value = false
  if (response.status >= 200 && response.status < 300) {
    result.value = response.data
    notify("success", "Заявка создана")

    return
  }

  const detail = response.data?.error || response.data?.detail || response.data

  notify("error", typeof detail === "string" ? detail : JSON.stringify(detail))
}
</script>

<template>
  <VCard>
    <VCardTitle>Создать заявку</VCardTitle>
    <VCardText>
      <VRow>
        <VCol
          cols="12"
          md="4"
        >
          <VTextField
            v-model="form.amount"
            label="Сумма"
            type="number"
          />
        </VCol>
        <VCol
          cols="12"
          md="4"
        >
          <VTextField
            v-model="form.currency"
            label="Валюта"
          />
        </VCol>
        <VCol
          cols="12"
          md="4"
        >
          <VSelect
            v-model="form.payment_system"
            :items="methods"
            label="Метод"
          />
        </VCol>
        <VCol
          v-if="needsGeo"
          cols="12"
          md="4"
        >
          <VTextField
            v-model="form.cross_border_currency"
            label="Куда трансгран (BRL, UZS, TJS)"
          />
        </VCol>
        <VCol
          cols="12"
          md="4"
        >
          <VTextField
            v-model="form.merchant_order_id"
            label="ID заявки"
          />
        </VCol>
        <VCol
          cols="12"
          md="4"
        >
          <VTextField
            v-model="form.client_id"
            label="ID клиента"
          />
        </VCol>
        <VCol
          cols="12"
          md="6"
        >
          <VTextField
            v-model="form.callback_url"
            label="Callback URL"
          />
        </VCol>
        <VCol
          cols="12"
          md="3"
        >
          <VTextField
            v-model="form.success_url"
            label="Success URL"
          />
        </VCol>
        <VCol
          cols="12"
          md="3"
        >
          <VTextField
            v-model="form.failed_url"
            label="Fail URL"
          />
        </VCol>
        <VCol
          cols="12"
          md="4"
        >
          <VCheckbox
            v-model="form.ftd"
            label="FTD"
          />
        </VCol>
        <VCol cols="12">
          <VBtn
            :loading="busy"
            @click="submit"
          >
            Создать
          </VBtn>
        </VCol>
      </VRow>
      <VAlert
        v-if="result"
        type="info"
        class="mt-4"
      >
        <div>id: {{ result.id }}</div>
        <div>status: {{ result.status }}</div>
        <div>cross_border_currency: {{ result.cross_border_currency || "—" }}</div>
        <pre class="mt-2">{{ JSON.stringify(result.payment_details || {}, null, 2) }}</pre>
      </VAlert>
    </VCardText>
    <VSnackbar
      v-model="snackbar.enabled"
      :color="snackbar.type"
    >
      {{ snackbar.message }}
    </VSnackbar>
  </VCard>
</template>
