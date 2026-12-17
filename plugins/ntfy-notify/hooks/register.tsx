import type { EngineInterface, Register } from 'claude-code'

// When a turn that has been working for a while stops to wait on you (a
// permission to grant, a question, a plan to approve, or a next-step box
// marked blocked), and the computer has been idle for a while, push one ntfy
// notification. One per wait: it is cleared when the wait ends.
//
// What the notification says is the `detail` option: the session's sidebar
// name and a short reason (full), the name and the kind of wait (name), or
// only that a session is waiting (none). Never transcript text.

const CHECK_MS = 30_000

type Kind = 'approval' | 'question' | 'plan' | 'blocked'
type Detail = 'full' | 'name' | 'none'
type Wait = { kind: Kind; reason: string; sent: boolean }

const KIND_TEXT: Record<Kind, string> = {
  approval: 'Needs approval',
  question: 'Has a question for you',
  plan: 'Has a plan for you to approve',
  blocked: 'Blocked, waiting on you',
}

// The title and body a wait is sent as, at the chosen detail.
export const message = (wait: Pick<Wait, 'kind' | 'reason'>, name: string, detail: Detail) =>
  detail === 'none'
    ? { title: 'Claude', body: 'A session is waiting on you' }
    : { title: `Claude: ${name}`, body: detail === 'name' ? KIND_TEXT[wait.kind] : wait.reason }

let turnStartedAt: number | undefined
let wait: Wait | undefined
let titleFile: string | undefined
let label = ''
let timer: { cancel: () => void } | undefined

const env = (value: Promise<string | undefined>) => value.catch(() => undefined)
const isId = (value: string | undefined): value is string =>
  value !== undefined && /^[0-9a-f-]{8,}$/i.test(value)
const slashes = (path: string) => path.replace(/\\/g, '/')
const baseName = (path: string) => path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() ?? path

export const firstLine = (text: string, max: number) => {
  const line = (text.split('\n').find(one => one.trim() !== '') ?? '').trim()

  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}

// The desktop app's record of a session, which holds its sidebar name.
async function findTitleFile($: EngineInterface) {
  const hostId = await env($.env.get('CLAUDE_CODE_HOST_SESSION_ID'))
  if (hostId === undefined || !/^local_[0-9a-f-]+$/.test(hostId)) return undefined
  const account = await env($.env.get('CLAUDE_CODE_ACCOUNT_UUID'))
  const org = await env($.env.get('CLAUDE_CODE_ORGANIZATION_UUID'))
  const home = await env($.env.get('HOME'))
  if (!isId(account) || !isId(org) || home === undefined || home === '') return undefined

  return `${slashes(home)}/Library/Application Support/Claude/claude-code-sessions/${account}/${org}/${hostId}.json`
}

async function sessionName($: EngineInterface) {
  if (titleFile === undefined) return label
  try {
    const record = JSON.parse(await $.fs.read(titleFile)) as { title?: unknown }
    if (typeof record.title === 'string' && record.title.trim() !== '') {
      return firstLine(record.title, 60)
    }
  } catch {
    // No record yet: the folder name stands in.
  }

  return label
}

// Seconds since the last keyboard or mouse input, from macOS's HID system.
// Undefined where it can't be read (not a Mac), which counts as away.
export const parseIdleSeconds = (ioreg: string) => {
  const m = /"HIDIdleTime"\s*=\s*(\d+)/.exec(ioreg)

  return m === null ? undefined : Number(m[1]) / 1e9
}

async function idleSeconds($: EngineInterface) {
  try {
    const { stdout } = await $.process.run(['ioreg', '-c', 'IOHIDSystem', '-d', '4'], {
      timeoutMs: 5_000,
    })
    return parseIdleSeconds(stdout)
  } catch {
    return undefined
  }
}

type Options = { url: string; token: string; detail: Detail; minWorkMinutes: number; idleMinutes: number }

const readOptions = (options: Readonly<Record<string, unknown>>): Options => ({
  url: typeof options.url === 'string' ? options.url.trim() : '',
  token: typeof options.token === 'string' ? options.token.trim() : '',
  detail: options.detail === 'name' || options.detail === 'none' ? options.detail : 'full',
  minWorkMinutes: typeof options.minWorkMinutes === 'number' ? options.minWorkMinutes : 10,
  idleMinutes: typeof options.idleMinutes === 'number' ? options.idleMinutes : 3,
})

let options: Options = readOptions({})

async function check($: EngineInterface) {
  if (wait === undefined || wait.sent || options.url === '') return
  if (options.idleMinutes > 0) {
    const idle = await idleSeconds($)
    if (idle !== undefined && idle < options.idleMinutes * 60) return
  }
  if (wait === undefined || wait.sent) return
  wait.sent = true
  const name = options.detail === 'none' ? '' : await sessionName($)
  const { title, body } = message(wait, name, options.detail)
  const headers: Record<string, string> = { Title: title, Priority: 'high', Tags: 'hourglass' }
  if (options.token !== '') headers.Authorization = `Bearer ${options.token}`
  try {
    const res = await $.http.fetch(options.url, {
      method: 'POST',
      headers,
      body,
      timeoutMs: 15_000,
    })
    if (!res.ok) $.ui.status(`ntfy: HTTP ${res.status}`)
  } catch {
    $.ui.status('ntfy: could not reach the server')
  }
}

// A wait begins: notify now or on a later tick, if the turn ran long enough.
// A box marked blocked skips the length check: the session can't go on until
// you act, and a short turn woken by a background job (which finds, say, an
// expired sign-in) is often the end of hours of work. The idle check still
// keeps it quiet while you're at the computer.
async function begin($: EngineInterface, kind: Kind, reason: string) {
  if (turnStartedAt === undefined || options.url === '') return
  const worked = (await $.clock.now()) - turnStartedAt
  if (kind !== 'blocked' && worked < options.minWorkMinutes * 60_000) return
  wait = { kind, reason, sent: false }
  await check($)
}


export const register: Register = (on, rawOptions) => {
  options = readOptions(rawOptions ?? {})

  on('session.start', async ($, e, next) => {
    const started = await next(e)
    label = baseName(e.cwd)
    titleFile = await findTitleFile($)
    timer?.cancel()
    timer = $.clock.every(CHECK_MS, () => void check($).catch(() => undefined))

    return started
  })

  on('turn.start', async ($, e, next) => {
    const started = await next(e)
    if (e.agentId === undefined) {
      turnStartedAt = await $.clock.now()
      wait = undefined
    }

    return started
  })

  on('classic.PermissionRequest', async ($, e, next) => {
    await begin($, 'approval', `Needs approval: ${e.tool_name}`).catch(() => undefined)

    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    if (e.tool === 'AskUserQuestion') {
      await begin($, 'question', 'Has a question for you').catch(() => undefined)
    } else if (e.tool === 'ExitPlanMode') {
      await begin($, 'plan', 'Has a plan for you to approve').catch(() => undefined)
    } else if (e.tool === 'mcp__ccd_turn__wrap_up' && e.agentId === undefined) {
      const { ask, blocked } = e as { ask?: unknown; blocked?: unknown }
      if (blocked === true) {
        const what = typeof ask === 'string' && ask.trim() !== '' ? firstLine(ask, 100) : 'waiting on you'
        // The box waits until your next message, so the wait outlives this call.
        await begin($, 'blocked', `Blocked: ${what}`).catch(() => undefined)

        return next(e)
      }
    }
    const ran = await next(e)
    // A permission or a question was answered: that wait is over.
    if (e.tool !== 'mcp__ccd_turn__wrap_up') wait = undefined

    return ran
  })

  on('session.end', async ($, e, next) => {
    timer?.cancel()
    timer = undefined
    wait = undefined

    return next(e)
  })
}
