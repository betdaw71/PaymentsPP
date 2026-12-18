<script setup>
import UserProfileV1 from '@/views/cabinet/UserProfileV1.vue'
import UserProfileV2 from '@/cabinet-v2/pages/UserProfile.vue'
import { useCabinetDesign } from '@/composables/useCabinetDesign'

const { enabled } = useCabinetDesign()
</script>

<template>
  <UserProfileV2 v-if="enabled" />
  <UserProfileV1 v-else />
</template>
