import { useAuthStore } from '@/stores/useAuthStore'

// Only this merchant sees the new cabinet. Login stays on the current design for everyone.
export const CABINET_V2_USERNAMES = ['xconnect']

export function isCabinetV2User (authStore = useAuthStore()) {
  if (!authStore.is_authenticated())
    return false

  const username = String(authStore.userData?.username || '').trim().toLowerCase()
  const role = Number(authStore.userData?.role || 0)

  return role === 3 && CABINET_V2_USERNAMES.includes(username)
}

export function useCabinetDesign () {
  const authStore = useAuthStore()
  const route = useRoute()

  const enabled = computed(() => {
    if (route.name === 'auth-login' || route.name === 'auth-register' || route.name === 'auth-forgot')
      return false

    return isCabinetV2User(authStore)
  })

  return { enabled }
}
