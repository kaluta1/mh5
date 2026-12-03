'use client'

import { AdvertiserDashboard } from '@/components/dashboard/advertiser-dashboard'
import { useAdText } from '@/components/dashboard/ad-text'

export default function AdvertisePage() {
  const tx = useAdText()
  return (
    <div className="mx-auto max-w-5xl p-3 sm:p-4">
      <h1 className="mb-1 text-2xl font-bold text-gray-900 dark:text-white">{tx('page.title')}</h1>
      <p className="mb-6 text-sm text-gray-600 dark:text-gray-400">{tx('page.subtitle')}</p>
      <AdvertiserDashboard />
    </div>
  )
}
