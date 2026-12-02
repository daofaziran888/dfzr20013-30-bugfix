<template>
  <section class="wf-panel" :data-workflow="mode" data-testid="settlement-workflow">
    <!-- ============================ 费用管控：免单零元入账 ============================ -->
    <div v-if="mode === 'cost'" class="wf-card" data-testid="wf-cost-panel">
      <header class="wf-head">
        <h3>免单零元入账工作台</h3>
        <p>数字 <code>0</code> 与未填支出分开校验；零元茶歇必须留存明确免单依据/回执，核销不触发付款；同一供应商同一费用项目只有一笔最终核销结果，回执重发自动并入。</p>
      </header>
      <form class="analysis-form wf-form" @submit.prevent="submitCost">
        <label>供应商
          <input v-model="costForm.supplier" data-testid="wf-cost-supplier" placeholder="如：茶歇供应商" />
        </label>
        <label>费用项目
          <input v-model="costForm.item" data-testid="wf-cost-item" placeholder="茶歇" />
        </label>
        <label>预算额度
          <input v-model.number="costForm.budget" type="number" step="0.01" data-testid="wf-cost-budget" />
        </label>
        <label>实际支出（数字 0）
          <input v-model.number="costForm.actual" type="number" step="0.01" data-testid="wf-cost-actual" />
        </label>
        <label class="wf-wide">免单依据
          <textarea v-model="costForm.basis" rows="2" data-testid="wf-cost-basis" placeholder="供应商更正为免单的说明"></textarea>
        </label>
        <label>免单回执编号
          <input v-model="costForm.receiptNo" data-testid="wf-cost-receipt" placeholder="如 FR-TEA-0001" />
        </label>
        <label class="wf-check">
          <input v-model="costForm.writeOff" type="checkbox" data-testid="wf-cost-writeoff" />
          登记后立即核销（落唯一最终结果）
        </label>
        <button class="btn primary" type="submit" data-testid="wf-cost-submit" :disabled="busy">
          {{ busy ? '提交中…' : '登记数字零茶歇（带免单回执）' }}
        </button>
        <button class="btn" type="button" data-testid="wf-trace-query-cost" @click="refreshTrace">查询结算轨迹</button>
      </form>
      <p v-if="costMessage" class="wf-msg" :class="{ 'wf-error': costError }" data-testid="wf-cost-message">
        {{ costMessage }}
      </p>
      <TraceSummary :trace="trace" />
    </div>

    <!-- ============================ 善后收尾：零元结清工作台 ============================ -->
    <div v-else class="wf-card" data-testid="wf-settlement-panel">
      <header class="wf-head">
        <h3>零元结清结算工作台</h3>
        <p>用零元结清凭据关联实际交付（茶歇验收）与旧 500 元付款详情；「完成结算」只关闭零元交付范围，旧付款仍在复核窗口，财务可凭独立待核事项之后确认差额。</p>
      </header>

      <p v-if="notice" class="wf-msg" :class="{ 'wf-error': noticeError }" data-testid="wf-post-message">{{ notice }}</p>

      <div class="wf-sub" data-testid="wf-payment-section">
        <h4>① 旧付款请求（到账回执返回前保持等待复核）</h4>
        <form class="analysis-form wf-form" @submit.prevent="createPaymentRequest">
          <label>供应商<input v-model="payForm.supplier" data-testid="wf-pay-supplier" /></label>
          <label>费用项目<input v-model="payForm.item" data-testid="wf-pay-item" /></label>
          <label>金额（元）<input v-model.number="payForm.amount" type="number" step="0.01" data-testid="wf-pay-amount" /></label>
          <label>付款方<input v-model="payForm.payer" data-testid="wf-pay-payer" /></label>
          <button class="btn primary" type="submit" data-testid="wf-payment-create" :disabled="busy">
            登记旧付款请求（留等待复核窗口）
          </button>
          <button class="btn" type="button" data-testid="wf-ledger-refresh" @click="loadLedgers">刷新台账</button>
        </form>
        <div class="table-scroll">
          <table class="data-table wf-table">
            <thead>
              <tr><th>付款编号</th><th>供应商</th><th>费用项目</th><th>金额</th><th>付款状态</th><th>实际支付</th><th>待核差额</th><th>回执 / 处理</th></tr>
            </thead>
            <tbody>
              <tr v-for="row in payments" :key="String(row.id)" :data-testid="`wf-payment-row-${row.id}`">
                <td>{{ display(row.付款编号) }}</td>
                <td>{{ display(row.供应商) }}</td>
                <td>{{ display(row.费用项目) }}</td>
                <td>{{ display(row.金额) }}</td>
                <td><span class="wf-badge" :data-status="String(row.status)">{{ row.status }}</span></td>
                <td>{{ display(row.实际支付金额) }}</td>
                <td>{{ display(row.待核差额) }}</td>
                <td class="row-actions">
                  <button class="link" type="button" :data-testid="`wf-receipt-success-${row.id}`"
                    @click="sendReceipt(row, '成功')">送成功回执（已到账）</button>
                  <button class="link" type="button" :data-testid="`wf-receipt-failed-${row.id}`"
                    @click="sendReceipt(row, '未扣款')">送未扣款回执</button>
                </td>
              </tr>
              <tr v-if="!payments.length"><td colspan="8" class="empty-state">暂无付款请求，先登记旧 500 元付款</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="wf-sub" data-testid="wf-voucher-section">
        <h4>② 零元结清凭据（关联实际交付和旧付款详情）</h4>
        <form class="analysis-form wf-form" @submit.prevent="settleZero">
          <label class="wf-wide">归还事项 / 交付内容
            <input v-model="voucherForm.matter" data-testid="wf-voucher-matter" />
          </label>
          <label>结算金额（数字 0）
            <input v-model.number="voucherForm.amount" type="number" step="0.01" data-testid="wf-voucher-amount" />
          </label>
          <label>完成日期
            <input v-model="voucherForm.date" type="date" data-testid="wf-voucher-date" />
          </label>
          <label>零元结清凭据号
            <input v-model="voucherForm.code" data-testid="wf-voucher-code" />
          </label>
          <label>关联免单费用
            <select v-model.number="voucherForm.costId" data-testid="wf-voucher-cost">
              <option :value="0">自动匹配（同供应商+茶歇零元条目）</option>
              <option v-for="c in zeroCosts" :key="String(c.id)" :value="Number(c.id)">
                {{ c.登记编号 }}｜{{ c.供应商 }}｜{{ c.费用项目 }}｜{{ c.status }}
              </option>
            </select>
          </label>
          <label>关联旧付款
            <select v-model.number="voucherForm.paymentId" data-testid="wf-voucher-payment">
              <option :value="0">自动匹配（该茶歇最新付款）</option>
              <option v-for="p in payments" :key="String(p.id)" :value="Number(p.id)">
                {{ p.付款编号 }}｜{{ p.供应商 }}｜{{ p.金额 }}｜{{ p.status }}
              </option>
            </select>
          </label>
          <label class="wf-wide">交付验收
            <input v-model="voucherForm.acceptance" data-testid="wf-voucher-acceptance" />
          </label>
          <button class="btn primary" type="submit" data-testid="wf-voucher-settle" :disabled="busy">
            {{ busy ? '结算中…' : '使用零元结清凭据完成结算' }}
          </button>
        </form>
        <p v-if="settleMessage" class="wf-msg" :class="{ 'wf-error': settleError }" data-testid="wf-settlement-result">
          {{ settleMessage }}
        </p>
        <div v-if="lastClosure" class="wf-closure" data-testid="wf-closure">
          <div class="wf-closure-col">
            <strong>当次关闭范围</strong>
            <ul>
              <li v-for="item in lastClosure.closed" :key="`c-${String(item.范围)}`">
                <b>{{ item.范围 }}</b>：{{ item.说明 }}
              </li>
            </ul>
          </div>
          <div class="wf-closure-col">
            <strong>保留 / 独立处理范围</strong>
            <ul>
              <li v-for="item in lastClosure.retained" :key="`r-${String(item.编号 ?? item.范围)}`">
                <b>{{ item.范围 }}</b>：{{ item.编号 }}（{{ item.当前状态 }}）— {{ item.原因 }}
                <span v-if="item.独立待核事项">；待核事项 {{ item.独立待核事项 }}</span>
              </li>
              <li v-if="!lastClosure.retained.length">无（本凭据未关联待核旧付款）</li>
            </ul>
          </div>
        </div>
      </div>

      <div class="wf-sub" data-testid="wf-verification-section">
        <h4>③ 财务独立待核事项（结算后仍可确认差额）</h4>
        <div class="table-scroll">
          <table class="data-table wf-table">
            <thead>
              <tr><th>核验编号</th><th>供应商/项目</th><th>原付款</th><th>实际支付</th><th>待核差额</th><th>回执结果</th><th>状态</th><th>财务结论 / 操作</th></tr>
            </thead>
            <tbody>
              <tr v-for="v in verifications" :key="String(v.id)" :data-testid="`wf-verification-row-${v.id}`">
                <td>{{ display(v.核验编号) }}</td>
                <td>{{ display(v.供应商) }} / {{ display(v.费用项目) }}</td>
                <td>{{ display(v.原付款金额) }}</td>
                <td>{{ display(v.实际支付金额) }}</td>
                <td>{{ display(v.待核差额) }}</td>
                <td>{{ v.回执结果 ?? '等待回执' }}</td>
                <td><span class="wf-badge" :data-status="String(v.status)">{{ v.status }}</span></td>
                <td>
                  <span v-if="v.确认结论" class="wf-conclusion">{{ v.确认结论 }}</span>
                  <button v-else class="link" type="button"
                    :data-testid="`wf-confirm-diff-${v.id}`"
                    @click="confirmDiff(v)">确认差额</button>
                </td>
              </tr>
              <tr v-if="!verifications.length"><td colspan="8" class="empty-state">暂无独立待核事项（登记付款请求后自动生成）</td></tr>
            </tbody>
          </table>
        </div>
        <div class="wf-trace-actions">
          <button class="btn" type="button" data-testid="wf-trace-query-post" @click="refreshTrace">刷新结算轨迹与差额</button>
        </div>
        <TraceSummary :trace="trace" />
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  confirmVerification,
  createEntry,
  getSettlementTrace,
  listEntries,
  registerFreeReceipt,
  runAction,
  submitPaymentReceipt,
} from '@/api/backend-service'
import type { EntryRow, SettlementTrace } from '@/data/types'
import TraceSummary from './TraceSummary.vue'

const props = defineProps<{ moduleKey: string }>()
const emit = defineEmits<{ changed: [] }>()

const mode = computed<'cost' | 'settlement'>(() =>
  props.moduleKey === 'cost_control' ? 'cost' : 'settlement',
)

type ClosureItem = {
  范围?: string
  说明?: string
  编号?: string
  当前状态?: string
  原因?: string
  独立待核事项?: string
  [key: string]: unknown
}

const busy = ref(false)
const costMessage = ref('')
const costError = ref(false)
const settleMessage = ref('')
const settleError = ref(false)
const notice = ref('')
const noticeError = ref(false)
const trace = ref<SettlementTrace | null>(null)

const costs = ref<EntryRow[]>([])
const payments = ref<EntryRow[]>([])
const verifications = ref<EntryRow[]>([])
const lastClosure = ref<{ closed: ClosureItem[]; retained: ClosureItem[] } | null>(null)

function todayLocal(): string {
  const d = new Date()
  const month = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${month}-${day}`
}

const costForm = ref({
  supplier: '茶歇供应商',
  item: '茶歇',
  budget: 500,
  actual: 0,
  basis: '供应商更正茶歇为免单，赠送茶歇服务',
  receiptNo: 'FR-TEA-UI-0001',
  writeOff: true,
})

const payForm = ref({ supplier: '茶歇供应商', item: '茶歇', amount: 500, payer: '新人财务' })

const voucherForm = ref({
  matter: '茶歇交付验收（供应商更正免单，零元赠送）',
  amount: 0,
  date: todayLocal(),
  code: 'ZV-TEA-UI-0001',
  costId: 0,
  paymentId: 0,
  acceptance: '茶歇已按约定交付并验收合格，供应商免单，无需付款',
})

const zeroCosts = computed(() =>
  costs.value.filter((row) => Number(row.实际支出) === 0 || String(row.实际支出) === '0'),
)

function display(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value) || typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

async function loadLedgers() {
  const [costPage, payPage, verPage] = await Promise.all([
    listEntries('cost_control'),
    listEntries('payment'),
    listEntries('verification'),
  ])
  costs.value = costPage.items
  payments.value = payPage.items
  verifications.value = verPage.items
}

async function refreshTrace() {
  try {
    const params: Record<string, string> = {}
    if (mode.value === 'cost') {
      params['供应商'] = costForm.value.supplier
      params['费用项目'] = costForm.value.item
    } else if (voucherForm.value.paymentId) {
      params.payment_id = String(voucherForm.value.paymentId)
    } else {
      params['费用项目'] = payForm.value.item || '茶歇'
    }
    trace.value = await getSettlementTrace(params)
  } catch {
    trace.value = null
  }
}

function flashNotice(text: string, isError = false) {
  notice.value = text
  noticeError.value = isError
}

async function submitCost() {
  busy.value = true
  costError.value = false
  costMessage.value = ''
  try {
    const result = await registerFreeReceipt({
      values: {
        费用项目: costForm.value.item,
        供应商: costForm.value.supplier,
        预算额度: costForm.value.budget,
        实际支出: costForm.value.actual,
        免单依据: costForm.value.basis,
        免单回执: costForm.value.receiptNo,
      },
    })
    if (!result.ok || !result.entry) throw new Error(result.message || '零元茶歇登记失败')
    let message = result.message
    if (costForm.value.writeOff) {
      const wo = await runAction('cost_control', Number(result.entry.id), '核销支出')
      if (!wo.ok) throw new Error(wo.message)
      message = `${message}；已执行「核销支出」：${wo.message}`
    }
    costMessage.value = message
    await loadLedgers()
    await refreshTrace()
    emit('changed')
  } catch (error) {
    costError.value = true
    costMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    busy.value = false
  }
}

async function createPaymentRequest() {
  busy.value = true
  notice.value = ''
  try {
    const result = await createEntry('payment', {
      供应商: payForm.value.supplier,
      费用项目: payForm.value.item,
      金额: payForm.value.amount,
      付款方: payForm.value.payer,
      备注说明: '旧茶歇付款请求：付款已交付款方，到账回执尚未返回，留等待复核窗口',
    })
    if (!result.ok) throw new Error(result.message)
    flashNotice(result.message)
    await loadLedgers()
    await refreshTrace()
    emit('changed')
  } catch (error) {
    flashNotice(error instanceof Error ? error.message : '付款请求登记失败', true)
  } finally {
    busy.value = false
  }
}

async function sendReceipt(row: EntryRow, kind: '成功' | '未扣款') {
  busy.value = true
  notice.value = ''
  try {
    const suffix = kind === '成功' ? 'S' : 'F'
    const result = await submitPaymentReceipt(Number(row.id), {
      回执结果: kind,
      回执编号: `RCP-${suffix}-${row.id}-${Date.now()}`,
      备注: kind === '成功' ? '到账成功回执' : '银行未扣款回执',
    })
    if (!result.ok) throw new Error(result.message)
    flashNotice(result.message)
    await loadLedgers()
    await refreshTrace()
    emit('changed')
  } catch (error) {
    flashNotice(error instanceof Error ? error.message : '回执提交失败', true)
  } finally {
    busy.value = false
  }
}

async function settleZero() {
  busy.value = true
  settleError.value = false
  settleMessage.value = ''
  try {
    const values: Record<string, string | number> = {
      归还事项: voucherForm.value.matter,
      结算金额: voucherForm.value.amount,
      完成日期: voucherForm.value.date,
      零元结清凭据号: voucherForm.value.code,
      交付验收: voucherForm.value.acceptance,
    }
    if (voucherForm.value.costId) values['关联费用id'] = voucherForm.value.costId
    if (voucherForm.value.paymentId) values['关联付款id'] = voucherForm.value.paymentId

    const created = await createEntry('post_wedding', values)
    if (!created.ok || !created.entry) throw new Error(created.message)
    const settled = await runAction('post_wedding', Number(created.entry.id), '完成结算')
    if (!settled.ok || !settled.entry) throw new Error(settled.message)

    const entry = settled.entry as EntryRow & {
      结算范围?: ClosureItem[]
      保留待核范围?: ClosureItem[]
    }
    lastClosure.value = {
      closed: Array.isArray(entry.结算范围) ? entry.结算范围 : [],
      retained: Array.isArray(entry.保留待核范围) ? entry.保留待核范围 : [],
    }
    settleMessage.value = settled.message
    await loadLedgers()
    await refreshTrace()
    emit('changed')
  } catch (error) {
    settleError.value = true
    settleMessage.value = error instanceof Error ? error.message : '零元结算失败'
  } finally {
    busy.value = false
  }
}

async function confirmDiff(row: EntryRow) {
  busy.value = true
  notice.value = ''
  try {
    const result = await confirmVerification(Number(row.id), { 确认人员: '财务（结算工作台）' })
    if (!result.ok) throw new Error(result.message)
    flashNotice(result.message)
    await loadLedgers()
    await refreshTrace()
    emit('changed')
  } catch (error) {
    flashNotice(error instanceof Error ? error.message : '差额确认失败', true)
  } finally {
    busy.value = false
  }
}

onMounted(async () => {
  try {
    await loadLedgers()
  } catch {
    // 台账读取失败不阻塞主工作台表格。
  }
  await refreshTrace()
})
</script>

<style scoped>
.wf-panel { margin: 12px 0 16px; }
.wf-card { background: #fff; border: 1px solid var(--border, #d0d7de); border-radius: 12px; padding: 14px 16px; }
.wf-head h3 { margin: 0 0 4px; font-size: 16px; color: #1f2937; }
.wf-head p { margin: 0 0 10px; color: var(--muted, #6b7280); font-size: 12.5px; line-height: 1.6; }
.wf-head code { background: #f0f2f5; padding: 1px 5px; border-radius: 4px; }
.wf-form { margin: 8px 0 4px; }
.wf-form label { min-width: 150px; flex: 1 1 150px; }
.wf-form .wf-wide { flex-basis: 100%; }
.wf-form textarea { font: inherit; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; width: 100%; box-sizing: border-box; }
.wf-check { flex-direction: row !important; align-items: center; gap: 6px; font-size: 13px; color: #374151; }
.wf-check input { width: auto; }
.wf-msg { margin: 8px 0; padding: 8px 10px; border-radius: 6px; background: #ecfdf3; color: #067647; font-size: 13px; white-space: pre-wrap; }
.wf-error { background: #fef3f2; color: #b42318; }
.wf-sub { border-top: 1px dashed var(--border, #d0d7de); padding-top: 12px; margin-top: 14px; }
.wf-sub h4 { margin: 0 0 8px; font-size: 14px; color: #344e40; }
.wf-table { margin-top: 8px; }
.wf-badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; background: #eef2ff; color: #3730a3; white-space: nowrap; }
.wf-badge[data-status="已确认"], .wf-badge[data-status="已到账"], .wf-badge[data-status="未扣款"] { background: #ecfdf3; color: #067647; }
.wf-badge[data-status="待核"], .wf-badge[data-status="等待复核"] { background: #fffaeb; color: #b54708; }
.wf-conclusion { font-size: 12px; color: #344054; max-width: 320px; }
.wf-closure { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-top: 10px; }
.wf-closure-col { background: #f8fafc; border: 1px solid var(--border, #d0d7de); border-radius: 8px; padding: 10px 12px; font-size: 13px; }
.wf-closure-col ul { margin: 6px 0 0; padding-left: 18px; }
.wf-closure-col li { margin-bottom: 6px; line-height: 1.5; }
.wf-trace-actions { margin: 10px 0 4px; }
@media (max-width: 720px) {
  .wf-closure { grid-template-columns: 1fr; }
}
</style>
