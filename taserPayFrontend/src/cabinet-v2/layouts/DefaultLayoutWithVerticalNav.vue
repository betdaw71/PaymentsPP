<script setup>
import { buildVerticalNavItems } from '@/navigation/vertical/build'
import { useThemeConfig } from '@core/composable/useThemeConfig'

// Components
import Footer from '@/cabinet-v2/layouts/Footer.vue'
import NavBarI18n from '@/layouts/components/NavBarI18n.vue'
import UserProfile from '@/cabinet-v2/layouts/UserProfile.vue'
import { isNavLinkActive } from "@layouts/utils"
import { useAuthStore } from "@/stores/useAuthStore"
import TraderData from "@/cabinet-v2/layouts/TraderData.vue"
import MerchantData from "@/cabinet-v2/layouts/MerchantData.vue"

const authStore = useAuthStore ()

// @layouts plugin
import VerticalNavLayout from '@/cabinet-v2/layouts/VerticalNavLayout.vue'
import NavBarNotifications from "@/layouts/components/NavBarNotifications.vue"

const { appRouteTransition, isLessThanOverlayNavBreakpoint } = useThemeConfig()
const { width: windowWidth } = useWindowSize()

let navItemsFiltered = ref([])

watchEffect(
  () => {
    navItemsFiltered.value = buildVerticalNavItems(authStore)
  },
)
</script>

<template>
  <VerticalNavLayout :nav-items="navItemsFiltered">
    <!-- 👉 navbar -->
    <template #navbar="{ toggleVerticalOverlayNavActive }">
      <div class="d-flex h-100 align-center">
        <IconBtn
          v-if="isLessThanOverlayNavBreakpoint(windowWidth)"
          id="vertical-nav-toggle-btn"
          class="ms-n3"
          @click="toggleVerticalOverlayNavActive(true)"
        >
          <VIcon
            size="26"
            icon="lucide-menu"
          />
        </IconBtn>

        <VSpacer />
        <TraderData
          v-if="authStore.is_trader()"
        />
        <MerchantData
          v-if="authStore.is_merchant()"
        />
        <div class="ap-header-actions">
          <NavBarI18n />
          <template
            v-if="isNavLinkActive({to: 'auth-login'}, $router) || isNavLinkActive({to: 'auth-register'}, $router)"
          />
          <template v-else-if="!authStore.userData.role">
            <VBtn
              rounded="lg"
              class="ms-2"
              color="primary"
              :to="{ name: 'auth-login' }"
            >
              Войти
            </VBtn>
          </template>
          <template v-else>
            <NavBarNotifications class="me-1" />
            <UserProfile />
          </template>
        </div>
      </div>
    </template>

    <!-- 👉 Pages -->
    <RouterView v-slot="{ Component }">
      <Transition
        :name="appRouteTransition"
        mode="out-in"
      >
        <Component :is="Component" />
      </Transition>
    </RouterView>

    <!-- 👉 Footer -->
    <template #footer>
      <Footer />
    </template>

  </VerticalNavLayout>
</template>
