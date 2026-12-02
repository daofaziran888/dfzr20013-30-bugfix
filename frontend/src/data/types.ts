/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean | null | unknown[] | Record<string, unknown>
}

export type ModuleWorkflow = 'free-cost' | 'zero-settlement'

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 该模块挂载的专属业务工作台（免单零元入账 / 零元结清结算）。 */
  workflow?: ModuleWorkflow | null
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
  duplicated?: boolean
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

/** 跨模块结算轨迹：免单费用 / 零元凭据 / 付款 / 待核事项 / 差额。 */
export type SettlementTrace = {
  query?: Record<string, string>
  costs?: EntryRow[]
  final_writeoff?: EntryRow | null
  payments?: EntryRow[]
  linked_payment?: EntryRow | null
  verifications?: EntryRow[]
  linked_verification?: EntryRow | null
  vouchers?: EntryRow[]
  linked_voucher?: EntryRow | null
  difference?: Record<string, unknown>
  processing_location?: Record<string, unknown>
}
