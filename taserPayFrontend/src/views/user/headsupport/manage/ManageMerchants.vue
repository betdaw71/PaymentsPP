<script setup>
import { useBaseStore } from "@/stores/useBaseStore"
import { useAuthStore } from "@/stores/useAuthStore"
import { requiredValidator } from "@validators"
import { useMerchantStore } from "@/stores/useMerchantStore"
import EditMerchantDialog from "@/views/user/headsupport/manage/EditMerchantDialog.vue"
import PaymentPageDesignSelect from "@/components/PaymentPageDesignSelect.vue"

const { t } = useI18n ()
const authStore = useAuthStore ()
const baseStore = useBaseStore ()
const merchantStore = useMerchantStore ()
const isEditDialogVisible = ref (false)

const snackbar = ref ({
  enabled: false,
  type: 'error',
  message: 'Permission denied!',
})

const usersData = ref ([])
const editData = ref ({})
const defaultDesign = ref ('auto')
const defaultDesignItems = ref ([
  { value: 'auto', title: 'Авто (по методу)' },
  { value: 'classic', title: 'AvaPay' },
  { value: 'melbet', title: 'Melbet' },
  { value: 'pipay', title: 'PiPay / Ozon' },
  { value: 'psb', title: 'PSB dark' },
])
const previewBase = ref ('')
const savingDefault = ref (false)

const loadPageDefaults = () => {
  merchantStore.getPageDefaults ().then (
    response => {
      if (response.error)
        return
      defaultDesign.value = response.data.payment_page_design || 'auto'
      if (Array.isArray (response.data.designs) && response.data.designs.length)
        defaultDesignItems.value = response.data.designs
      if (response.data.preview_base)
        previewBase.value = response.data.preview_base
    },
  )
}

const savePageDefaults = () => {
  savingDefault.value = true
  merchantStore.updatePageDefaults ({ payment_page_design: defaultDesign.value }).then (
    response => {
      savingDefault.value = false
      if (response.error)
        throw response.error
      defaultDesign.value = response.data.payment_page_design || defaultDesign.value
      snackbar.value = {
        enabled: true,
        type: 'success',
        message: t ('merchant_edit_dialog.success'),
      }
    },
  ).catch (
    error => {
      savingDefault.value = false
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: error?.error || error?.message || error,
      }
    },
  )
}

const updateUsers = () => {
  merchantStore.getMerchantFees ({}).then (
    response => {
      if (response.error) {
        snackbar.value = {
          enabled: true,
          type: 'error',
          message: response.error,
        }

        return
      }
      usersData.value = response.data
    },
  ).catch (
    error => {
      console.log ({ error })
      snackbar.value = {
        enabled: true,
        type: 'error',
        message: error,
      }
    },
  )
}


onMounted (
  () => {
    updateUsers ()
    loadPageDefaults ()
  },
)

const editUser = user => {
  isEditDialogVisible.value = true
  editData.value = structuredClone (toRaw (user))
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
    <VRow>
      <VCol cols="12">
        <VCard>
          <VCardTitle class="mt-2 ms-2">
            <VAvatar
              size="50"
              variant="text"
              color="primary"
              icon="tabler-coin"
            />
            {{ $t ('tabs.manage_merchants') }}
            <VBtn
              class="float-end"
              icon="tabler-refresh"
              size="small"
              @click="updateUsers"
            />
          </VCardTitle>
          <VCol cols="12">
            <VCard class="ma-2">
              <VCardTitle>{{ $t('payment_page_design_default') }}</VCardTitle>
              <VCardText>
                <p class="text-sm text-medium-emphasis mb-4">
                  {{ $t('payment_page_design_default_hint') }}
                </p>
                <VRow>
                  <VCol
                    cols="12"
                    md="6"
                  >
                    <PaymentPageDesignSelect
                      v-model="defaultDesign"
                      :items="defaultDesignItems"
                      :label="$t('payment_page_design')"
                      :preview-base="previewBase"
                    />
                  </VCol>
                  <VCol
                    cols="12"
                    md="6"
                    class="d-flex align-end"
                  >
                    <VBtn
                      color="primary"
                      :loading="savingDefault"
                      class="mb-2"
                      @click="savePageDefaults"
                    >
                      {{ $t('save_page_settings') }}
                    </VBtn>
                  </VCol>
                </VRow>
              </VCardText>
            </VCard>
          </VCol>
          <VCol cols="12">
            <VCard>
              <VCardText>
                <VList>
                  <VListItem
                    v-for="item in usersData"
                    :key="item.merchant_id"
                    class="px-4 py-2"
                  >
                    <template #prepend>
                      <VIcon
                        icon="tabler-user"
                        class="me-3"
                      />
                    </template>

                    <VListItemTitle>
                      <span class="font-weight-bold">@{{ item.username }}</span>
                      <VTooltip
                        location="end"
                      >
                        <template #activator="{ props }">
                          <VBtn
                            v-bind="props"
                            size="xs"
                            class="ma-1 pa-1"
                            color="warning"
                            icon="tabler-pencil"
                            @click="editUser (item)"
                          />
                        </template>
                        <span>
                          Edit User
                        </span>
                      </VTooltip>
                    </VListItemTitle>
                  </VListItem>
                </VList>
              </VCardText>
            </VCard>
          </VCol>
        </VCard>
      </VCol>
    </VRow>
    <EditMerchantDialog
      v-model:is-dialog-visible="isEditDialogVisible"
      :data="editData"
      :preview-base="previewBase"
      :fallback-design="defaultDesign"
      @update="updateUsers"
    />
  </div>
</template>

