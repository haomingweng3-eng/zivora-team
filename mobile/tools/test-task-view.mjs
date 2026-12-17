import assert from 'node:assert/strict'
import { progressText, resultCards } from '../src/services/taskView.ts'

assert.equal(progressText({ workers: [
  { id: 'a', agent: 'peer', name: '策划', activity: 'running' },
  { id: 'b', agent: 'peer', name: '预算', activity: 'queued' },
]}), '策划正在处理 · 正在联系预算')
assert.equal(progressText({ workers: [{id: 'c', agent: 'peer', activity: 'summarizing'}] }), '正在汇总伙伴的结果')
assert.equal(progressText({ progress: '正在整理资料' }), '正在整理资料')
assert.deepEqual(resultCards([
  null, { card: { kind: 'shopping', shopping: { items: [null, { title: '雨伞', merchant: '小店', price: 28, currency: 'CNY' }] } } },
  { card: { kind: 'weather', weather: { locationLabel: '长春', current: { temperatureC: 0 } } } },
  { card: { kind: 'places', places: [{ name: '书店', address: '东街' }] } },
]), [
  { title: '雨伞', detail: '小店', value: 'CNY 28' },
  { title: '长春', detail: '', value: '0 °C' },
  { title: '书店', detail: '东街', value: '' },
])
