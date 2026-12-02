import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  EntryRow,
  OverviewResult,
  PageResult,
  SettlementTrace,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string | number>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json() as ActionResult
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  remark?: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, remark: remark ?? null }),
  })
  return await response.json() as ActionResult
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json() as OverviewResult
}

// ---------------------------------------------------------------- 免单结算工作流

/** 免单回执登记/重发：同供应商同项目幂等合并，不产生重复已结清行。 */
export async function registerFreeReceipt(body: Record<string, unknown>): Promise<ActionResult> {
  const response = await request('/api/cost_control/free-receipt', {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return await response.json() as ActionResult
}

/** 发送旧付款的到账回执：结果取「成功/已到账」或「未扣款」。 */
export async function submitPaymentReceipt(
  paymentId: number,
  body: { 回执结果: string; 回执编号?: string; 备注?: string },
): Promise<ActionResult> {
  const response = await request(`/api/payment/${paymentId}/receipts`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return await response.json() as ActionResult
}

/** 财务确认独立待核事项的差额结论。 */
export async function confirmVerification(
  itemId: number,
  body: { 确认人员?: string; conclusion?: string } = {},
): Promise<ActionResult> {
  const response = await request(`/api/verification/${itemId}/confirm`, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return await response.json() as ActionResult
}

/** 跨模块结算轨迹：实际支付、待核差额、关闭范围与处理位置。 */
export async function getSettlementTrace(params: Record<string, string> = {}): Promise<SettlementTrace> {
  const query = new URLSearchParams(params).toString()
  const path = query ? `/api/settlement/trace?${query}` : '/api/settlement/trace'
  const response = await request(path)
  if (!response.ok) throw new Error('结算轨迹读取失败')
  return await response.json() as SettlementTrace
}
