<script setup>
import { useBaseStore } from "@/stores/useBaseStore"

const baseStore = useBaseStore()
const isLoading = ref(false)
const studio = ref({ admins: [], merchants: [], teams: [], agents: [], teamleads: [] })
const selectedId = ref(null)
const merchantIds = ref([])
const teamIds = ref([])
const agentIds = ref([])
const teamleadIds = ref([])

const form = ref({
  username: "",
  email: "",
  first_name: "",
  telegram: "",
  phone: "",
  password: "",
  password2: "",
})

const snackbar = ref({
  enabled: false,
  type: "error",
  message: "",
})

const showError = error => {
  const message = error?.error || error?.detail || error?.message || "Request failed"
  snackbar.value = { enabled: true, type: "error", message }
}

const loadStudio = async () => {
  const response = await baseStore.getCreationStudio()
  if (response.error) {
    showError(response.error)
    return
  }
  studio.value = response.data
  if (!selectedId.value && studio.value.admins.length) {
    selectAdmin(studio.value.admins[0].id)
  }
}

const selectAdmin = id => {
  selectedId.value = id
  const admin = studio.value.admins.find(item => item.id === id)
  merchantIds.value = admin ? [...admin.merchant_ids] : []
  teamIds.value = admin ? [...admin.team_ids] : []
  agentIds.value = admin ? [...(admin.agent_ids || [])] : []
  teamleadIds.value = admin ? [...(admin.teamlead_ids || [])] : []
}

const createAdmin = async () => {
  isLoading.value = true
  const response = await baseStore.createPartnerAdmin({ ...form.value })
  isLoading.value = false
  if (response.error) {
    showError(response.error)
    return
  }
  snackbar.value = { enabled: true, type: "success", message: "Partner admin created" }
  form.value = {
    username: "",
    email: "",
    first_name: "",
    telegram: "",
    phone: "",
    password: "",
    password2: "",
  }
  await loadStudio()
  selectAdmin(response.data.id)
}

const savePool = async () => {
  if (!selectedId.value) {
    return
  }
  isLoading.value = true
  const response = await baseStore.savePartnerPool({
    admin_id: selectedId.value,
    merchant_ids: merchantIds.value,
    team_ids: teamIds.value,
    agent_ids: agentIds.value,
    teamlead_ids: teamleadIds.value,
  })
  isLoading.value = false
  if (response.error) {
    showError(response.error)
    return
  }
  snackbar.value = { enabled: true, type: "success", message: "Pool saved" }
  await loadStudio()
  selectAdmin(response.data.id)
}

onMounted(loadStudio)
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
    <VAlert
      type="info"
      variant="tonal"
      class="mb-4"
    >
      {{ $t('partner_admin_hint') }}
    </VAlert>
    <VRow>
      <VCol
        cols="12"
        md="5"
      >
        <VCard :title="$t('tabs.add_partner_admin')">
          <VCardText>
            <VRow>
              <VCol cols="12">
                <VTextField
                  v-model="form.username"
                  :label="$t('username')"
                />
              </VCol>
              <VCol cols="12">
                <VTextField
                  v-model="form.email"
                  :label="$t('email')"
                />
              </VCol>
              <VCol cols="12">
                <VTextField
                  v-model="form.first_name"
                  :label="$t('name')"
                />
              </VCol>
              <VCol cols="6">
                <VTextField
                  v-model="form.password"
                  :label="$t('new_password')"
                  type="password"
                />
              </VCol>
              <VCol cols="6">
                <VTextField
                  v-model="form.password2"
                  :label="$t('confirm_password')"
                  type="password"
                />
              </VCol>
              <VCol cols="12">
                <VBtn
                  color="primary"
                  :loading="isLoading"
                  @click="createAdmin"
                >
                  {{ $t('tabs.add_partner_admin') }}
                </VBtn>
              </VCol>
            </VRow>
          </VCardText>
        </VCard>
      </VCol>
      <VCol
        cols="12"
        md="7"
      >
        <VCard :title="$t('partner_pool')">
          <VCardText>
            <VSelect
              :model-value="selectedId"
              :items="studio.admins"
              item-title="username"
              item-value="id"
              :label="$t('roles.partner_admin')"
              class="mb-4"
              @update:model-value="selectAdmin"
            />
            <VSelect
              v-model="merchantIds"
              multiple
              :items="studio.merchants"
              item-title="username"
              item-value="id"
              :label="$t('controlled_merchants')"
              class="mb-4"
            />
            <VSelect
              v-model="teamIds"
              multiple
              :items="studio.teams"
              item-title="name"
              item-value="id"
              :label="$t('controlled_teams')"
              class="mb-4"
            />
            <VSelect
              v-model="agentIds"
              multiple
              :items="studio.agents"
              item-title="username"
              item-value="id"
              :label="$t('controlled_agents')"
              class="mb-4"
            />
            <VSelect
              v-model="teamleadIds"
              multiple
              :items="studio.teamleads"
              item-title="username"
              item-value="id"
              :label="$t('controlled_teamleads')"
              class="mb-4"
            />
            <VBtn
              color="primary"
              :disabled="!selectedId"
              :loading="isLoading"
              @click="savePool"
            >
              {{ $t('save_pool') }}
            </VBtn>
          </VCardText>
        </VCard>
      </VCol>
    </VRow>
  </div>
</template>
