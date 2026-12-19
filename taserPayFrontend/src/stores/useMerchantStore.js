import { defineStore } from 'pinia'
import instance from "@/services/api"

export const useMerchantStore = defineStore ({
  id: 'MerchantStore',
  actions: {
    async getMerchant (params) {
      const response = await instance.get (`/merchant/merchant/`, { params })
      if (response.status === 200) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async getMerchantById (params, id) {
      const response = await instance.get (`/merchant/merchant/${id}`, { params })
      if (response.status === 200) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async createMerchant (params) {
      const response = await instance.post (`/merchant/merchant/`, params)
      if (response.status === 200) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async getMerchantFees (params) {
      const response = await instance.get (`/merchant/get-fees/`, { params })
      if (response.status === 200) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async deleteMerchantFee (params, id) {
      const response = await instance.delete (`/merchant/merchant-fees/${id}/`, { params })
      if (response.status === 204) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async updateMerchantFee (params, id) {
      const response = await instance.patch (`/merchant/merchant-fees/${id}/`, params)
      if (response.status === 200) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async createMerchantFee (params) {
      const response = await instance.post (`/merchant/merchant-fees/`, params)
      if (response.status === 201) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async updateMerchantById (params, id) {
      const response = await instance.patch (`/merchant/merchant/${id}/`, params)
      if (response.status === 200) {
        return {
          data: response.data,
          error: null,
        }
      }

      return {
        data: [],
        error: response.data,
      }
    },
    async getPageDefaults () {
      const response = await instance.get ('/merchant/page-defaults/')
      if (response.status === 200) {
        return { data: response.data, error: null }
      }

      return { data: {}, error: response.data }
    },
    async updatePageDefaults (params) {
      const response = await instance.patch ('/merchant/page-defaults/', params)
      if (response.status === 200) {
        return { data: response.data, error: null }
      }

      return { data: {}, error: response.data }
    },
    async updateMerchantPageSettings (params, id) {
      const response = await instance.patch (`/merchant/merchant/${id}/page-settings/`, params)
      if (response.status === 200) {
        return { data: response.data, error: null }
      }

      return { data: {}, error: response.data }
    },
  },
})
