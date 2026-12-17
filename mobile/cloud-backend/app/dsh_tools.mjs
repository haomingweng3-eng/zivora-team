// Cordis plugin for sdk-minimal. Only the parent runner executes tools.
import { createInterface } from 'node:readline'
import { randomUUID } from 'node:crypto'

export default function apply(ctx) {
  const input = createInterface({ input: process.stdin })
  const installed = new Set()
  const pending = new Map()
  const notify = (method, params) =>
    process.stdout.write(JSON.stringify({ jsonrpc: '2.0', method, params }) + '\n')

  ctx.tools.guard(({ name }) => installed.has(name) ? undefined : 'Use the workstation tools only')
  function bind({ name, description, parameters }) {
    if (installed.has(name)) return
    ctx.tools.register({
      name, description, parameters,
      output: { schema: { type: 'string' }, render: (_, text) => [{ type: 'text', text }] },
      async execute(args, { signal }) {
        signal.throwIfAborted()
        const id = randomUUID()
        const { promise, resolve, reject } = Promise.withResolvers()
        const abort = () => reject(signal.reason)
        pending.set(id, resolve)
        signal.addEventListener('abort', abort, { once: true })
        try {
          notify('phonework.call', { id, name, args })
          return await promise
        } finally {
          pending.delete(id)
          signal.removeEventListener('abort', abort)
        }
      },
    })
    installed.add(name)
  }

  input.on('line', line => {
    const { method, params } = JSON.parse(line)
    if (method === 'phonework.bind') {
      for (const tool of params.tools) bind(tool)
      notify('phonework.bound', { count: installed.size })
    } else if (method === 'phonework.result') {
      pending.get(params.id)?.(params.text)
    }
  })
  ctx.on('dispose', () => input.close())
}
