<template>
  <div v-if="trace" class="wf-trace" data-testid="wf-trace-summary">
    <div class="wf-trace-cards">
      <article v-for="card in cards" :key="card.label" class="wf-trace-card">
        <span class="wf-trace-label">{{ card.label }}</span>
        <strong class="wf-trace-value">{{ card.value }}</strong>
      </article>
    </div>
    <p v-if="diff['说明']" class="wf-trace-note" data-testid="wf-trace-diff-note">{{ String(diff['说明']) }}</p>
    <p v-if="location['位置']" class="wf-trace-note" data-testid="wf-trace-location">
      处理位置：{{ String(location['位置']) }}；可确认差额方：{{ String(location['可确认差额方'] ?? '财务') }}
    </p>
    <p v-if="diff['财务结论']" class="wf-conclusion" data-testid="wf-trace-conclusion">
      财务结论：{{ String(diff['财务结论']) }}
    </p>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import type { SettlementTrace } from '@/data/types'

const props = defineProps<{ trace: SettlementTrace | null }>()

const diff = computed<Record<string, unknown>>(() => (props.trace?.difference ?? {}) as Record<string, unknown>)
const location = computed<Record<string, unknown>>(
  () => (props.trace?.processing_location ?? {}) as Record<string, unknown>,
)

const cards = computed<Array<{ label: string; value: string }>>(() => {
  const d = diff.value
  const voucher = props.trace?.linked_voucher
  const value = (v: unknown) => (v === null || v === undefined || v === '' ? '—' : String(v))
  return [
    { label: '付款状态', value: value(d['付款状态']) },
    { label: '实际支付（元）', value: d['实际支付金额'] === null || d['实际支付金额'] === undefined ? '待回执' : value(d['实际支付金额']) },
    { label: '免单核销（元）', value: value(d['免单核销金额'] ?? 0) },
    { label: '待核差额（元）', value: value(d['待核差额']) },
    { label: '差额确认状态', value: value(d['差额状态']) },
    { label: '零元凭据状态', value: value(voucher?.status) },
  ]
})
</script>

<style scoped>
.wf-trace { margin-top: 12px; }
.wf-trace-cards { display: flex; gap: 10px; flex-wrap: wrap; }
.wf-trace-card { flex: 1; min-width: 130px; background: #f8fafc; border: 1px solid var(--border, #d0d7de); border-radius: 8px; padding: 8px 10px; }
.wf-trace-label { display: block; font-size: 12px; color: var(--muted, #6b7280); }
.wf-trace-value { font-size: 18px; }
.wf-trace-note { font-size: 12.5px; color: #475467; margin: 8px 0 0; line-height: 1.6; }
.wf-conclusion { font-size: 12px; color: #344054; margin: 8px 0 0; white-space: pre-wrap; }
</style>
