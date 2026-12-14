<script setup>
import instance from "@/services/api"
import ExchangeBotStats from "@/views/exchange/ExchangeBotStats.vue"

const { t } = useI18n()
const tab = ref(0)
const loading = ref(true)
const saving = ref(false)
const updatedAt = ref("")
const snackbar = ref({ enabled: false, type: "success", message: "" })

const form = ref(null)
const secretInputs = ref({})
const secretClear = ref({})

const tabs = [
  { icon: "tabler-chart-bar", title: "Статистика" },
  { icon: "tabler-settings", title: "Основное" },
  { icon: "tabler-key", title: "Ключи" },
  { icon: "tabler-address-book", title: "Контакты" },
  { icon: "tabler-message", title: "Тексты" },
  { icon: "tabler-photo", title: "Картинки" },
  { icon: "tabler-credit-card", title: "Методы" },
  { icon: "tabler-wallet", title: "Кошельки" },
]

const secretFields = [
  ["bot_token", "Токен Telegram-бота"],
  ["titanpay_token", "Публичный токен TitanPay"],
  ["titanpay_private_key", "Приватный ключ подписи TitanPay"],
  ["payout_token", "Токен казначейства"],
  ["payout_webhook_secret", "Секрет вебхука выплат"],
  ["tron_private_key", "Ключ TRON, если не задан у кошелька USDT"],
  ["tron_api_key", "Ключ TronGrid"],
]

const payoutModes = [
  { title: "Вручную, команда /sent", value: "manual" },
  { title: "Песочница, без сети", value: "sandbox" },
  { title: "HTTP-казначейство", value: "http" },
  { title: "USDT TRC20 с ключа", value: "tron" },
]

const methodKinds = [
  { title: "Карта", value: "card" },
  { title: "Телефон", value: "phone" },
  { title: "СБП", value: "sbp" },
  { title: "Трансграничный перевод", value: "cross_border" },
  { title: "QR или ссылка", value: "qr" },
  { title: "Группа банков", value: "bank_group" },
  { title: "Другое", value: "other" },
]

const contacts = [
  ["operator_url", "Оператор"],
  ["manager_url", "Менеджер"],
  ["chat_admin_url", "Администратор чата"],
  ["channel_url", "Канал"],
  ["reviews_url", "Отзывы"],
  ["chat_url", "Чат"],
  ["rules_url", "Правила"],
  ["vpn_url", "VPN"],
]

const imageTitles = {
  start: "Старт",
  exchange: "Обмен",
  contacts: "Контакты",
  cabinet: "Личный кабинет",
  partners: "Партнёрам",
  help: "Помощь",
  qr: "Инструкция QR",
  vpn: "VPN",
  payment: "Оплата",
}

const placeholderLine = screen => screen.placeholders.map(item => `{${item}}`).join(", ")

const notify = (type, message) => {
  snackbar.value = { enabled: true, type, message }
}

const applyPayload = data => {
  form.value = {
    ...data,
    methods: (data.methods || []).map(item => ({
      ...item,
      banksText: Array.isArray(item.banks) ? item.banks.join(", ") : "",
    })),
    wallets: (data.wallets || []).map(item => ({
      ...item,
      private_key: "",
      clear_key: false,
    })),
  }
  updatedAt.value = data.updated_at || ""
  secretInputs.value = {}
  secretClear.value = {}
}

const load = async () => {
  loading.value = true
  const response = await instance.get("/base/exchange-bot/settings/")
  loading.value = false
  if (response.status !== 200) {
    notify("error", "Не удалось открыть настройки бота")
    return
  }
  applyPayload(response.data)
}

const save = async () => {
  if (!form.value) return
  saving.value = true
  const secrets = {}
  for (const [name] of secretFields) {
    const value = (secretInputs.value[name] || "").trim()
    if (value) secrets[name] = value
    if (secretClear.value[name]) secrets[`${name}_clear`] = true
  }
  const body = {
    ...form.value,
    methods: form.value.methods.map(item => ({
      code: item.code,
      title: item.title,
      kind: item.kind,
      min: item.min,
      max: item.max,
      payment_system: item.payment_system || "",
      banks: String(item.banksText || "").split(",").map(part => part.trim()).filter(Boolean),
      enabled: item.enabled !== false,
    })),
    wallets: form.value.wallets.map(item => ({
      asset: item.asset,
      network: item.network,
      address: item.address || "",
      enabled: item.enabled !== false,
      private_key: item.private_key || "",
      clear_key: Boolean(item.clear_key),
    })),
    screens: Object.fromEntries(form.value.screens.map(item => [item.key, item.text])),
    secrets,
  }
  delete body.images
  const response = await instance.put("/base/exchange-bot/settings/", body)
  saving.value = false
  if (response.status !== 200) {
    notify("error", response.data?.detail || "Не удалось сохранить")
    return
  }
  applyPayload(response.data)
  notify("success", "Токен сохранён. Откройте бота в Telegram и нажмите Start. Ответ приходит, когда на сервере запущен контейнер exchange-bot.")
}

const uploadImage = async (key, value) => {
  const file = Array.isArray(value) ? value[0] : value
  if (!file) return
  const payload = new FormData()
  payload.append("file", file)
  const response = await instance.post(`/base/exchange-bot/images/${key}/`, payload)
  if (response.status !== 200) {
    notify("error", response.data?.detail || "Картинка не загрузилась")
    return
  }
  const image = form.value.images.find(item => item.key === key)
  if (image) image.url = response.data.url
  notify("success", "Картинка обновлена")
}

const resetImage = async key => {
  const response = await instance.delete(`/base/exchange-bot/images/${key}/`)
  if (response.status !== 200) {
    notify("error", "Не удалось вернуть картинку по умолчанию")
    return
  }
  const image = form.value.images.find(item => item.key === key)
  if (image) image.url = response.data.url
}

const addMethod = () => {
  form.value.methods.push({
    code: "",
    title: "",
    kind: "card",
    min: "1000",
    max: "30000",
    payment_system: "",
    banksText: "",
    enabled: true,
  })
}

const addWallet = () => {
  form.value.wallets.push({
    asset: "",
    network: "",
    address: "",
    enabled: false,
    key_set: false,
    key_hint: "",
    private_key: "",
    clear_key: false,
  })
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

    <div class="d-flex align-center justify-space-between flex-wrap gap-4 mb-4">
      <div>
        <h4 class="text-h4">
          {{ t("exchange_bot") }}
        </h4>
        <p class="mb-0 text-medium-emphasis">
          Статистика заявок из Telegram, название, тексты экранов, картинки, контакты, методы оплаты и ключи. Ключи после сохранения больше не показываются.
        </p>
      </div>
      <VBtn
        :loading="saving"
        :disabled="!form"
        @click="save"
      >
        Сохранить
      </VBtn>
    </div>

    <VProgressLinear
      v-if="loading"
      indeterminate
      class="mb-4"
    />

    <template v-if="form">
      <VTabs
        v-model="tab"
        class="v-tabs-pill"
        show-arrows
      >
        <VTab
          v-for="item in tabs"
          :key="item.title"
        >
          <VIcon
            :icon="item.icon"
            size="18"
            class="me-1"
          />
          {{ item.title }}
        </VTab>
      </VTabs>

      <VWindow
        v-model="tab"
        class="mt-6"
        :touch="false"
      >
        <VWindowItem>
          <ExchangeBotStats />
        </VWindowItem>
        <VWindowItem>
          <VCard>
            <VCardText>
              <VRow>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.brand"
                    label="Название бота"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.bot_username"
                    label="Username бота без @"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.rub_min"
                    label="Минимум, RUB"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.rub_max"
                    label="Максимум, RUB"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.payment_ttl_minutes"
                    label="Минут на оплату"
                    type="number"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.commission_percent"
                    label="Комиссия, %"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.referral_percent"
                    label="Реферальный процент"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.sandbox_discount_percent"
                    label="Скидка песочницы, %"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.admin_ids"
                    label="Telegram ID админов через запятую"
                  />
                </VCol>
                <VCol cols="12">
                  <VSwitch
                    v-model="form.sandbox_enabled"
                    label="Песочница методов, пока нет боевого провайдера"
                  />
                </VCol>
                <VCol
                  v-for="(value, code) in form.rates"
                  :key="code"
                  cols="12"
                  md="4"
                >
                  <VTextField
                    v-model="form.rates[code]"
                    :label="`Курс ${code}, RUB`"
                  />
                </VCol>
              </VRow>
            </VCardText>
          </VCard>
        </VWindowItem>

        <VWindowItem>
          <VCard>
            <VCardText>
              <VAlert
                type="info"
                variant="tonal"
                class="mb-4"
              >
                Токен из BotFather вставляется в поле «Токен Telegram-бота». Это одна строка с двоеточием, её присылает BotFather после создания бота. Название Rubix и username без @ задаются на вкладке «Основное». Пустое поле не затирает уже сохранённый ключ. Отметьте «удалить», чтобы стереть его. Автоотправка в сеть сейчас умеет только USDT TRC20.
              </VAlert>
              <VRow>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VSelect
                    v-model="form.payout_mode"
                    :items="payoutModes"
                    label="Как отправлять монету"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.payout_url"
                    label="Адрес казначейства"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.titanpay_base_url"
                    label="Адрес TitanPay"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.titanpay_gate"
                    label="Гейт TitanPay"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="form.titanpay_currency"
                    label="Валюта"
                  />
                </VCol>
                <VCol cols="12">
                  <VTextField
                    v-model="form.titanpay_callback_url"
                    label="Callback URL, если не собирается сам"
                  />
                </VCol>
                <VCol cols="12">
                  <VSwitch
                    v-model="form.titanpay_ftd"
                    label="TitanPay FTD"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.tron_api_url"
                    label="TronGrid URL"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.tron_usdt_contract"
                    label="Контракт USDT TRC20"
                  />
                </VCol>
                <VCol
                  v-for="[name, label] in secretFields"
                  :key="name"
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="secretInputs[name]"
                    :label="label"
                    :placeholder="form.secrets[`${name}_hint`] || 'не задан'"
                    type="password"
                    autocomplete="new-password"
                  />
                  <VSwitch
                    v-if="form.secrets[`${name}_set`]"
                    v-model="secretClear[name]"
                    label="Удалить сохранённый ключ"
                    density="compact"
                  />
                </VCol>
              </VRow>
            </VCardText>
          </VCard>
        </VWindowItem>

        <VWindowItem>
          <VCard>
            <VCardText>
              <VRow>
                <VCol
                  v-for="[key, label] in contacts"
                  :key="key"
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="form.contacts[key]"
                    :label="label"
                    placeholder="https://t.me/..."
                  />
                </VCol>
              </VRow>
            </VCardText>
          </VCard>
        </VWindowItem>

        <VWindowItem>
          <VCard
            v-for="screen in form.screens"
            :key="screen.key"
            class="mb-4"
          >
            <VCardItem>
              <VCardTitle>{{ screen.title }}</VCardTitle>
              <VCardSubtitle v-if="screen.placeholders.length">
                Подстановки: {{ placeholderLine(screen) }}
              </VCardSubtitle>
            </VCardItem>
            <VCardText>
              <VTextarea
                v-model="screen.text"
                rows="6"
                auto-grow
              />
            </VCardText>
          </VCard>
        </VWindowItem>

        <VWindowItem>
          <VAlert
            type="info"
            variant="tonal"
            class="mb-4"
          >
            Баннеры по умолчанию стоят на тех же экранах, что в референсе: старт, обмен, контакты, кабинет, партнёры, помощь, QR, VPN и оплата. Это свои картинки Rubix, их можно заменить.
          </VAlert>
          <VRow>
            <VCol
              v-for="image in form.images"
              :key="image.key"
              cols="12"
              md="4"
            >
              <VCard>
                <VImg
                  :src="image.url"
                  height="160"
                  cover
                />
                <VCardText>
                  <div class="mb-2">
                    {{ imageTitles[image.key] || image.key }}
                  </div>
                  <VFileInput
                    accept="image/png,image/jpeg,image/webp"
                    label="Заменить"
                    density="compact"
                    prepend-icon=""
                    prepend-inner-icon="tabler-upload"
                    @update:model-value="uploadImage(image.key, $event)"
                  />
                  <VBtn
                    variant="text"
                    size="small"
                    @click="resetImage(image.key)"
                  >
                    Вернуть стандартную
                  </VBtn>
                </VCardText>
              </VCard>
            </VCol>
          </VRow>
        </VWindowItem>

        <VWindowItem>
          <div class="d-flex justify-end mb-4">
            <VBtn
              variant="tonal"
              @click="addMethod"
            >
              Добавить метод
            </VBtn>
          </div>
          <VCard
            v-for="(method, index) in form.methods"
            :key="index"
            class="mb-4"
          >
            <VCardText>
              <VRow>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="method.code"
                    label="Код"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="5"
                >
                  <VTextField
                    v-model="method.title"
                    label="Название на кнопке"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="4"
                >
                  <VSelect
                    v-model="method.kind"
                    :items="methodKinds"
                    label="Тип"
                  />
                </VCol>
                <VCol
                  cols="6"
                  md="3"
                >
                  <VTextField
                    v-model="method.min"
                    label="Мин, RUB"
                  />
                </VCol>
                <VCol
                  cols="6"
                  md="3"
                >
                  <VTextField
                    v-model="method.max"
                    label="Макс, RUB"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                >
                  <VTextField
                    v-model="method.payment_system"
                    label="Система TitanPay"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                  class="d-flex align-center"
                >
                  <VSwitch
                    v-model="method.enabled"
                    label="Включён"
                  />
                </VCol>
                <VCol cols="12">
                  <VTextField
                    v-model="method.banksText"
                    label="Банки через запятую. Для TitanPay: Сбербанк:Sber"
                  />
                </VCol>
                <VCol cols="12">
                  <VBtn
                    color="error"
                    variant="text"
                    @click="form.methods.splice(index, 1)"
                  >
                    Удалить
                  </VBtn>
                </VCol>
              </VRow>
            </VCardText>
          </VCard>
        </VWindowItem>

        <VWindowItem>
          <VAlert
            type="warning"
            variant="tonal"
            class="mb-4"
          >
            Приватный ключ хранится в зашифрованном виде и в лог не пишется. В сеть бот сам отправляет только USDT TRC20. Остальные ключи сохраняются для оператора и сами перевод не делают.
          </VAlert>
          <div class="d-flex justify-end mb-4">
            <VBtn
              variant="tonal"
              @click="addWallet"
            >
              Добавить кошелёк
            </VBtn>
          </div>
          <VCard
            v-for="(wallet, index) in form.wallets"
            :key="index"
            class="mb-4"
          >
            <VCardText>
              <VRow>
                <VCol
                  cols="6"
                  md="2"
                >
                  <VTextField
                    v-model="wallet.asset"
                    label="Монета"
                  />
                </VCol>
                <VCol
                  cols="6"
                  md="2"
                >
                  <VTextField
                    v-model="wallet.network"
                    label="Сеть"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="4"
                >
                  <VTextField
                    v-model="wallet.address"
                    label="Адрес горячего кошелька"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="2"
                  class="d-flex align-center"
                >
                  <VSwitch
                    v-model="wallet.enabled"
                    label="Включён"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="6"
                >
                  <VTextField
                    v-model="wallet.private_key"
                    :label="wallet.key_set ? `Новый ключ, сейчас ${wallet.key_hint}` : 'Приватный ключ'"
                    type="password"
                    autocomplete="new-password"
                  />
                </VCol>
                <VCol
                  cols="12"
                  md="3"
                  class="d-flex align-center"
                >
                  <VSwitch
                    v-if="wallet.key_set"
                    v-model="wallet.clear_key"
                    label="Удалить ключ"
                  />
                </VCol>
                <VCol cols="12">
                  <VBtn
                    color="error"
                    variant="text"
                    @click="form.wallets.splice(index, 1)"
                  >
                    Удалить строку
                  </VBtn>
                </VCol>
              </VRow>
            </VCardText>
          </VCard>
        </VWindowItem>
      </VWindow>
    </template>
  </div>
</template>
