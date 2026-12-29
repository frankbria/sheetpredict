import { METRIC_LABELS, limitLabel, metricWords, planFor, storageLabel, type Metric } from '@/lib/billing/plans'
import { UPLOAD_EXTENSIONS } from '@/lib/trust/datasetFacts'

/** ".csv, .xls or .xlsx", from the list the upload routes read. */
export function uploadTypes(): string {
  return new Intl.ListFormat('en', { type: 'disjunction' }).format(UPLOAD_EXTENSIONS)
}

/** The Free plan's per-period quotas in words ("5 training runs, 1,000 predictions, …"), from `PLANS`. */
export function freePlanQuotas(): string {
  const free = planFor('free')
  const quotas = (Object.keys(METRIC_LABELS) as Metric[]).map(
    (metric) => `${limitLabel(free.limits[metric])} ${metricWords(metric)}`,
  )
  return new Intl.ListFormat('en', { type: 'conjunction' }).format(quotas)
}

/** The Free plan's storage cap ("500 MB"), from `PLANS`. */
export function freePlanStorage(): string {
  return storageLabel(planFor('free').storage_mb)
}
