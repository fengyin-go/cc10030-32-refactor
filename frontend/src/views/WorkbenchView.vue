<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <section v-if="showsReceipts" class="panel" data-testid="receipt-panel">
      <h3>办理回执</h3>
      <p class="panel-hint">封存与终止共用同一份未完成航次判断；阻断回执保留本次读取到的未完成航次，旧回执始终可按原消息格式查询。</p>
      <table class="data-table">
        <thead>
          <tr><th>编号</th><th>类型</th><th>动作</th><th>回执消息</th><th>关联航次</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in receipts" :key="item.id" :data-testid="`receipt-${item.id}`">
            <td>{{ item.id }}</td>
            <td>{{ item.kind_label }}</td>
            <td>{{ item.action }}</td>
            <td>{{ item.message }}</td>
            <td>{{ item.voyage_id ?? '—' }}</td>
            <td class="row-actions">
              <button
                v-if="item.kind === 'success'"
                class="link"
                type="button"
                :data-testid="`receipt-${item.id}-confirm`"
                @click="confirmHandover(item)"
              >
                确认调度交接
              </button>
            </td>
          </tr>
          <tr v-if="!receipts.length"><td colspan="6" class="empty-state">暂无办理回执</td></tr>
        </tbody>
      </table>
    </section>

    <section v-if="showsHandovers" class="panel" data-testid="handover-panel">
      <h3>调度交接</h3>
      <p class="panel-hint">交接只在封存或终止正式成功后生成；未执行前可办理改派，改派后由接班人凭改派回执完成交接。</p>
      <table class="data-table">
        <thead>
          <tr><th>交接编号</th><th>来源回执</th><th>接收方</th><th>接替人</th><th>状态</th><th>操作</th></tr>
        </thead>
        <tbody>
          <tr v-for="item in handovers" :key="item.id" :data-testid="`handover-${item.id}`">
            <td>{{ item.id }}</td>
            <td>{{ item.source_receipt_id }}</td>
            <td>{{ item.recipient }}</td>
            <td>{{ item.successor ?? '—' }}</td>
            <td>{{ item.status }}</td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`handover-${item.id}-receive`" @click="receiveHandover(item)">接收交接</button>
              <button class="link" type="button" :data-testid="`handover-${item.id}-reassign`" @click="reassignHandover(item)">办理改派</button>
              <button class="link" type="button" :data-testid="`handover-${item.id}-complete`" @click="completeHandover(item)">确认交接</button>
            </td>
          </tr>
          <tr v-if="!handovers.length"><td colspan="6" class="empty-state">暂无调度交接</td></tr>
        </tbody>
      </table>
    </section>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  confirmHandover as applyConfirmHandover,
  createEntry,
  downloadEntries,
  listEntries,
  listHandovers,
  listReceipts,
  moduleMeta,
  runAction as applyAction,
  runHandoverAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

const showsReceipts = computed(() => ['vessel', 'charter'].includes(meta.key))
const showsHandovers = computed(() => meta.key === 'dispatch_note')
const receipts = ref<EntryRow[]>([])
const handovers = ref<EntryRow[]>([])

async function reloadReceipts() {
  if (!showsReceipts.value) return
  const payload = await listReceipts({ module: meta.key })
  receipts.value = payload.items
}

async function reloadHandovers() {
  if (!showsHandovers.value) return
  const payload = await listHandovers()
  handovers.value = payload.items
}

async function confirmHandover(receipt: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyConfirmHandover(Number(receipt.id))
    if (!result.ok) throw new Error(result.message)
    await reloadHandovers()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '确认调度交接失败'
  }
}

async function receiveHandover(handover: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await runHandoverAction(Number(handover.id), '接收指令')
    if (!result.ok) throw new Error(result.message)
    await reloadHandovers()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '接收调度交接失败'
  }
}

async function reassignHandover(handover: EntryRow) {
  const successor = window.prompt('改派给哪位接班人？')
  if (!successor) return
  errorMessage.value = ''
  try {
    const result = await runHandoverAction(Number(handover.id), '办理改派', { successor })
    if (!result.ok) throw new Error(result.message)
    await reloadHandovers()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '办理改派失败'
  }
}

async function completeHandover(handover: EntryRow) {
  errorMessage.value = ''
  try {
    const options: Record<string, string | number> = {}
    if (handover.reassign_receipt_id) options.receipt_id = Number(handover.reassign_receipt_id)
    const result = await runHandoverAction(Number(handover.id), '确认执行', options)
    if (!result.ok) throw new Error(result.message)
    await reloadHandovers()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '确认交接失败'
  }
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    await reloadReceipts()
    await reloadHandovers()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(async () => {
  await reload()
  await reloadHandovers()
})
</script>
