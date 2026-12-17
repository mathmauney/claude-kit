import { expect, mock, test } from 'claude-code/testing'

type Body = Extract<Parameters<typeof test>[1], (...args: never[]) => unknown>
type On = Parameters<Body>[1]

const MIN = 60_000
const URL = 'https://ntfy.example.test/claude'
const start = { cwd: '/work/run-54', surface: 'desktop', isInteractive: true } as const

// The engine beneath the mod: the HTTP calls it posts, and an idle time it reads.
const engine = (on: On, idleSeconds: { value: number }) => {
  const posts: Array<{ url: string; headers: Record<string, string>; body: string }> = []
  on('session.id', () => ({ value: 'me' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('turn.start', () => ({ turnId: 't1' }))
  on('tool.call', () => ({ result: {} }))
  on('classic.PermissionRequest', () => ({}))
  on('fs.read', () => {
    throw new Error('ENOENT')
  })
  on('process.run', () => ({
    value: {
      exitCode: 0,
      stdout: `|   "HIDIdleTime" = ${idleSeconds.value * 1e9}\n`,
      stderr: '',
      isStdoutTruncated: false,
      isStderrTruncated: false,
    },
  }))
  on('http.fetch', (_, e) => {
    posts.push({
      url: e.url,
      headers: { ...((e.init?.headers ?? {}) as Record<string, string>) },
      body: String(e.init?.body ?? ''),
    })
    return { value: { status: 200, ok: true, headers: {}, text: '' } }
  })
  mock.env(on, {})

  return posts
}

const opts = { options: { url: URL, token: 'tk_test', minWorkMinutes: 10, idleMinutes: 3 } }

test('a long turn blocked on you while away sends one notification', opts, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const posts = engine(on, { value: 600 })

  await $.session.start(start)
  await $.turn.start({ text: 'go', turnId: 't1' })
  await clock.advance(15 * MIN)
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'VPN dropped.', ask: 'Reconnect the VPN, then tell me?', blocked: true })

  expect(posts.length).toBe(1)
  expect(posts[0]!.url).toBe(URL)
  expect(posts[0]!.body).toBe('Blocked: Reconnect the VPN, then tell me?')
  expect(posts[0]!.headers.Title).toBe('Claude: run-54')
  expect(posts[0]!.headers.Authorization).toBe('Bearer tk_test')

  // Later ticks don't send it again.
  await clock.advance(5 * MIN)
  expect(posts.length).toBe(1)
})

test('a short turn never notifies', opts, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const posts = engine(on, { value: 600 })

  await $.session.start(start)
  await $.turn.start({ text: 'go', turnId: 't1' })
  await clock.advance(2 * MIN)
  await $.classic.PermissionRequest({ tool_name: 'Bash', tool_input: { command: 'aws sso login' } })
  await clock.advance(10 * MIN)

  expect(posts.length).toBe(0)
})

test('a next-step box that is not blocked never notifies', opts, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const posts = engine(on, { value: 600 })

  await $.session.start(start)
  await $.turn.start({ text: 'go', turnId: 't1' })
  await clock.advance(30 * MIN)
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'Done.', ask: 'Commit?' })
  await clock.advance(5 * MIN)

  expect(posts.length).toBe(0)
})

test('while you are at the computer it waits, then sends once you step away', opts, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const idle = { value: 10 }
  const posts = engine(on, idle)

  await $.session.start(start)
  await $.turn.start({ text: 'go', turnId: 't1' })
  await clock.advance(12 * MIN)
  await $.classic.PermissionRequest({ tool_name: 'Bash', tool_input: { command: 'ssh box' } })
  expect(posts.length).toBe(0)

  idle.value = 400
  await clock.advance(1 * MIN)
  expect(posts.length).toBe(1)
  expect(posts[0]!.body).toBe('Needs approval: Bash')
})

test('an answered question cancels the pending notification', opts, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const idle = { value: 10 }
  const posts = engine(on, idle)

  await $.session.start(start)
  await $.turn.start({ text: 'go', turnId: 't1' })
  await clock.advance(12 * MIN)
  await $.tool.call({ tool: 'AskUserQuestion', questions: [] })
  idle.value = 400
  await clock.advance(1 * MIN)

  expect(posts.length).toBe(0)
})

test('with no URL set the mod stays quiet', { options: { url: '', minWorkMinutes: 0, idleMinutes: 0 } }, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const posts = engine(on, { value: 600 })

  await $.session.start(start)
  await $.turn.start({ text: 'go', turnId: 't1' })
  await clock.advance(30 * MIN)
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'x', ask: 'y?', blocked: true })

  expect(posts.length).toBe(0)
})

const blockedAfterLongTurn = async (
  $: Parameters<Body>[0],
  clock: ReturnType<typeof mock.clock>,
) => {
  await $.session.start(start)
  await $.turn.start({ text: 'go', turnId: 't1' })
  await clock.advance(15 * MIN)
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'x', ask: 'Reconnect the VPN to aws-prod?', blocked: true })
}

test('detail "name" keeps the session name but drops the question', { options: { ...opts.options, detail: 'name' } }, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const posts = engine(on, { value: 600 })
  await blockedAfterLongTurn($, clock)

  expect(posts[0]!.headers.Title).toBe('Claude: run-54')
  expect(posts[0]!.body).toBe('Blocked, waiting on you')
})

test('detail "none" says only that a session is waiting', { options: { ...opts.options, detail: 'none' } }, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const posts = engine(on, { value: 600 })
  await blockedAfterLongTurn($, clock)

  expect(posts[0]!.headers.Title).toBe('Claude')
  expect(posts[0]!.body).toBe('A session is waiting on you')
})

test('a short turn blocked on you still notifies: a blocked box is never quick back-and-forth', opts, async ($, on) => {
  const clock = mock.clock(on, { now: 0 })
  const posts = engine(on, { value: 600 })

  // A background job wakes the session, it finds the AWS sign-in expired and stops at once.
  await $.session.start(start)
  await $.turn.start({ text: '<task-notification>', turnId: 't1' })
  await clock.advance(1 * MIN)
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'AWS signed out.', ask: 'Run aws login?', blocked: true })

  expect(posts.length).toBe(1)
  expect(posts[0]!.body).toBe('Blocked: Run aws login?')
})
