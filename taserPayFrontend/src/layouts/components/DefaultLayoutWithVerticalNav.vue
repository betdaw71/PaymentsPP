<script setup>
import navItems from '@/navigation/vertical'
import { useThemeConfig } from '@core/composable/useThemeConfig'

// Components
import Footer from '@/layouts/components/Footer.vue'
import NavBarI18n from '@/layouts/components/NavBarI18n.vue'
import UserProfile from '@/layouts/components/UserProfile.vue'
import { isNavLinkActive } from "@layouts/utils"
import { useAuthStore } from "@/stores/useAuthStore"
import TraderData from "@/layouts/components/TraderData.vue"
import MerchantData from "@/layouts/components/MerchantData.vue"

const authStore = useAuthStore ()

// @layouts plugin
import { VerticalNavLayout } from '@layouts'
import { useLayouts } from '@layouts/composable/useLayouts'
import NavBarNotifications from "@/layouts/components/NavBarNotifications.vue"

const { appRouteTransition, isLessThanOverlayNavBreakpoint } = useThemeConfig()
const { isVerticalNavCollapsed } = useLayouts()
const { width: windowWidth } = useWindowSize()

let navItemsFiltered = ref([])

watchEffect(
  () => {
    navItemsFiltered.value = navItems.filter (navItem => (
      !navItem.role ||
        (Number.isInteger(navItem.role) && authStore.userData.role >= navItem.role) ||
        (Array.isArray(navItem.role) && navItem.role.includes(authStore.userData.role))
    ),
    )
  },
)
</script>

<template>
  <VerticalNavLayout :nav-items="navItemsFiltered">
    <!-- 👉 navbar -->
    <template #navbar="{ toggleVerticalOverlayNavActive }">
      <div class="d-flex h-100 align-center navbar-tools">
        <IconBtn
          v-if="isLessThanOverlayNavBreakpoint(windowWidth)"
          id="vertical-nav-toggle-btn"
          class="ms-n3"
          @click="toggleVerticalOverlayNavActive(true)"
        >
          <VIcon
            size="26"
            icon="tabler-menu-2"
          />
        </IconBtn>
        <IconBtn
          v-else-if="isVerticalNavCollapsed"
          id="vertical-nav-expand-btn"
          class="ms-n3"
          title="Развернуть меню"
          @click="isVerticalNavCollapsed = false"
        >
          <VIcon
            size="26"
            icon="tabler-menu-2"
          />
        </IconBtn>

        <VSpacer />
        <TraderData
          v-if="authStore.is_trader()"
        />
        <MerchantData
          v-if="authStore.is_merchant()"
        />
        <NavBarI18n />
        <template
          v-if="isNavLinkActive({to: 'auth-login'}, $router) || isNavLinkActive({to: 'auth-register'}, $router)"
        />
        <template v-else-if="!authStore.userData.role">
          <VBtn
            rounded="lg"
            class="mr-4"
            color="primary"
            :to="{ name: 'auth-login' }"
          >
            Войти
          </VBtn>
        </template>
        <template v-else>
          <NavBarNotifications class="me-2" />
          <UserProfile />
        </template>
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

<style scoped>
.navbar-tools {
  min-width: 0;
  overflow: hidden;
  width: 100%;
}
</style>
