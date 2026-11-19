import { expect, test } from 'claude-code/testing'

import type { Entry } from '../types'

type Body = Extract<Parameters<typeof test>[1], (...args: never[]) => unknown>
type On = Parameters<Body>[1]

const BAND = {
  plugin: 'attention-board',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 4,
    bodyColumns: 100,
    scroll: { offset: 0, bodyRows: 4 },
    view: {},
  },
} as const

const BOARD = 'Users/tester/.claude/attention-board/'
const APP_DATA = 'C:\\Users\\tester\\AppData\\Roaming'
const ACCOUNT = '11111111-2222-3333-4444-555555555555'
const ORG = '66666666-7777-8888-9999-000000000000'

// A path from the tester's home down, with forward slashes. Off Windows a
// C:\ home is no absolute path, so the engine roots it in the plugin folder
// before a hook sees it; comparing from Users/tester/ on works on both.
const local = (path: string) => {
  const forward = path.replace(/\\/g, '/')
  const at = forward.indexOf('Users/tester/')

  return at === -1 ? forward : forward.slice(at)
}

// The disk, held in memory: the shared board folder by file name, and any
// other file (the desktop app's session records) by its full path.
const fakeDisk = (on: On) => {
  const board = new Map<string, string>()
  const other = new Map<string, string>()
  const inBoard = (path: string) => local(path).startsWith(BOARD)
  const name = (path: string) => path.split(/[\\/]/).pop() ?? path
  on('fs.write', (_, e) => {
    expect(inBoard(e.path)).toBe(true)
    board.set(name(e.path), e.text)
    return { value: undefined }
  })
  on('fs.read', (_, e) => {
    const text = inBoard(e.path)
      ? board.get(name(e.path))
      : other.get(local(e.path))
    if (text === undefined) throw new Error('ENOENT')
    return { value: text }
  })
  on('fs.list', () => ({
    value: [...board.keys()].map(file => ({
      name: file,
      kind: 'file' as const,
      size: 1,
      mtimeMs: 0,
      isLink: false,
    })),
  }))

  return { board, other }
}

// The engine beneath the mod; `vars` are environment variables beyond a
// Windows home with no CLAUDE_CONFIG_DIR.
const engine = (on: On, now: number, vars: Record<string, string> = {}) => {
  const all: Record<string, string> = { USERPROFILE: 'C:\\Users\\tester', ...vars }
  on('session.id', () => ({ value: 'me' }))
  on('env.get', (_, e) => ({ value: all[e.name] }))
  on('clock.now', () => ({ value: now }))
  on('clock.every', () => ({ deny: 'no timers in this test' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  // The engine's own band, drawn where the mod hands the band on.
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)

    return <Text>engine</Text>
  })
}

const other = (status: Entry['status'], since: number): Entry => ({
  id: 'other',
  label: 'Review: auth refactor',
  cwd: '/work/review-482',
  status,
  detail: 'Bash',
  since,
  heartbeat: 1_000,
})

const start = { cwd: '/work/my-feature', surface: 'desktop', isInteractive: true } as const

const mine = (board: Map<string, string>) =>
  JSON.parse(board.get('me.json') ?? '{}') as Entry

test('another session waiting on approval shows in the band; this one does not', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 1_000)
  board.set('other.json', JSON.stringify(other('approval', 1_000)))

  await $.session.start(start)
  expect(mine(board).label).toBe('my-feature')

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ type: 'Text', text: /auth refactor/ }))?.text).toBe(
      'Review: auth refactor',
    )
    expect((await ui.find({ type: 'Text', text: /approval/ }))?.text).toBe(
      ' (needs approval, 0s)',
    )
    expect(await ui.find({ type: 'Text', text: /my-feature/ })).toBeUndefined()
    await ui.unmount()
  }
})

test('a session that is working or idle stays out of the band', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 1_000)
  board.set('other.json', JSON.stringify(other('idle', 900)))
  board.set('third.json', JSON.stringify({ ...other('working', 900), id: 'third' }))

  await $.session.start(start)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /Waiting on you/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /engine/ }))?.text).toBe('engine')
  await ui.unmount()
})

test('a session gone quiet for over 90s is left off', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 200_000)
  board.set('other.json', JSON.stringify(other('approval', 1_000)))

  await $.session.start(start)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /auth refactor/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /engine/ }))?.text).toBe('engine')
  await ui.unmount()
})

test('clicking a waiting session opens it in the app', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 1_000)
  const opened: string[][] = []
  on('process.run', (_, e) => {
    opened.push([...e.argv])
    const value = {
      exitCode: 1,
      stdout: '',
      stderr: '',
      isStdoutTruncated: false,
      isStderrTruncated: false,
    }
    return { value }
  })
  board.set('other.json', JSON.stringify({ ...other('question', 900), hostId: 'local_ab12-cd34' }))

  await $.session.start({ ...start, cwd: 'C:\\work\\my-feature' })

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect(await ui.find({ type: 'Button', key: 'go-other' })).toBeDefined()
    await ui.unmount()
  }
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  await ui.press({ key: 'go-other' })
  expect(opened).toEqual([['explorer.exe', 'claude://claude.ai/epitaxy/local_ab12-cd34']])
  await ui.unmount()
})

test('a session the app runs takes its sidebar name', async ($, on) => {
  const { board, other: files } = fakeDisk(on)
  engine(on, 1_000, {
    CLAUDE_CODE_HOST_SESSION_ID: 'local_ab12-cd34',
    CLAUDE_CODE_ACCOUNT_UUID: ACCOUNT,
    CLAUDE_CODE_ORGANIZATION_UUID: ORG,
    APPDATA: APP_DATA,
  })
  const record = `${local(APP_DATA)}/Claude/claude-code-sessions/${ACCOUNT}/${ORG}/local_ab12-cd34.json`
  files.set(record, JSON.stringify({ sessionId: 'local_ab12-cd34', title: 'Mods for Claude Code Desktop' }))

  await $.session.start(start)

  expect(mine(board).label).toBe('Mods for Claude Code Desktop')
  expect(mine(board).hostId).toBe('local_ab12-cd34')
})

test('a turn that ends on a next-step question waits on you until you answer', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 2_000)
  on('turn.start', () => ({ turnId: 't1' }))
  on('turn.complete', () => ({ text: 'Done.' }))
  on('tool.call', () => ({ result: {} }))
  const ended = { reason: 'answer', answer: 'Done.', durationMs: 10, isAborted: false } as const

  await $.session.start(start)
  await $.turn.start({ text: 'Fix the tests', turnId: 't1' })
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'Tests pass.', ask: 'Commit and push?' })
  await $.turn.complete({ ...ended, turnId: 't1' })
  expect(mine(board).status).toBe('question')
  expect(mine(board).detail).toBe('Commit and push?')

  await $.turn.start({ text: 'Commit and push', turnId: 't2' })
  expect(mine(board).status).toBe('working')
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'Pushed.' })
  await $.turn.complete({ ...ended, turnId: 't2' })
  expect(mine(board).status).toBe('idle')
})

test('a permission prompt marks this session as needing approval', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 3_000)
  // Stands for the dialog: no settings hook decides, so a person is asked.
  on('classic.PermissionRequest', () => ({}))

  await $.session.start(start)
  await $.classic.PermissionRequest({
    tool_name: 'Bash',
    tool_input: { command: 'git push' },
  })

  expect(mine(board).status).toBe('approval')
  expect(mine(board).detail).toBe('Bash')
})

test('a question to you shows, and clears once answered', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 3_000)
  let during = ''
  on('tool.call', () => {
    during = mine(board).status
    return { result: {} }
  })

  await $.session.start(start)
  await $.tool.call({ tool: 'AskUserQuestion', questions: [] })

  expect(during).toBe('question')
  expect(mine(board).status).toBe('working')
})

test('a turn ending leaves this session idle, not waiting', async ($, on) => {
  const { board } = fakeDisk(on)
  engine(on, 2_000)
  const answer = 'All tests pass.'
  on('turn.start', () => ({ turnId: 't1' }))
  on('turn.complete', () => ({ text: answer }))

  await $.session.start(start)
  await $.turn.start({ text: 'Run the test suite please', turnId: 't1' })
  expect(mine(board).status).toBe('working')

  await $.turn.complete({
    reason: 'answer',
    turnId: 't1',
    answer,
    durationMs: 10,
    isAborted: false,
  })

  expect(mine(board).status).toBe('idle')
})
