import { expect, test } from 'claude-code/testing'

import type { Entry, Step } from '../types'

type Body = Extract<Parameters<typeof test>[1], (...args: never[]) => unknown>
type On = Parameters<Body>[1]

const BAND = {
  plugin: 'task-progress',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 4,
    bodyColumns: 120,
    scroll: { offset: 0, bodyRows: 4 },
    view: {},
  },
} as const

const DIR = 'Users/tester/.claude/task-progress/'
const BOARD = 'Users/tester/.claude/attention-board/'

// A path from the tester's home down, with forward slashes. Off Windows a
// C:\ home is no absolute path, so the engine roots it in the plugin folder
// before a hook sees it; comparing from Users/tester/ on works on both.
const local = (path: string) => {
  const forward = path.replace(/\\/g, '/')
  const at = forward.indexOf('Users/tester/')

  return at === -1 ? forward : forward.slice(at)
}

// The shared folder, held in memory by file name; `board` stands for
// attention-board's folder beside it.
const fakeDisk = (on: On, board = new Map<string, string>()) => {
  const files = new Map<string, string>()
  const name = (path: string) => path.split(/[\\/]/).pop() ?? path
  const under = (path: string, folder: string) =>
    `${local(path)}/`.startsWith(folder)
  const holder = (path: string) =>
    under(path, DIR) ? files : under(path, BOARD) ? board : undefined
  on('fs.write', (_, e) => {
    expect(under(e.path, DIR)).toBe(true)
    files.set(name(e.path), e.text)
    return { value: undefined }
  })
  on('fs.read', (_, e) => {
    const text = holder(e.path)?.get(name(e.path))
    if (text === undefined) throw new Error('ENOENT')
    return { value: text }
  })
  on('fs.list', (_, e) => {
    const folder = holder(e.path)
    if (folder === undefined) throw new Error('ENOENT')
    return {
      value: [...folder.keys()].map(file => ({
        name: file,
        kind: 'file' as const,
        size: 1,
        mtimeMs: 0,
        isLink: false,
      })),
    }
  })

  return files
}

const engine = (on: On, now: number) => {
  on('session.id', () => ({ value: 'me' }))
  on('env.get', (_, e) => ({ value: e.name === 'USERPROFILE' ? 'C:\\Users\\tester' : undefined }))
  on('clock.now', () => ({ value: now }))
  on('clock.every', () => ({ deny: 'no timers in this test' }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  // The engine's own band, drawn where the mod hands the band on.
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)

    return <Text>engine</Text>
  })
}

// Stands for the tools themselves: each call answers, TaskCreate with an id.
const tools = (on: On) => {
  let made = 0
  on('tool.call', (_, e) =>
    e.tool === 'TaskCreate'
      ? { result: { task: { id: String(++made), subject: 'x' } } }
      : { result: {} },
  )
}

const start = { cwd: 'C:\\work\\my-feature', surface: 'desktop', isInteractive: true } as const

const steps = (done: number, total: number): Step[] =>
  Array.from({ length: total }, (_, i) => ({
    text: `Step ${i + 1}`,
    status: i < done ? 'completed' : i === done ? 'in_progress' : 'pending',
  }))

const other = (id: string, done: number, total: number, at: number): Entry => ({
  id,
  label: `Review ${id}`,
  hostId: 'local_ab12-cd34',
  steps: steps(done, total),
  updated: at,
  heartbeat: at,
})

const plan = (count: number) =>
  Array.from({ length: count }, (_, i) => ({
    content: `Step ${i + 1}`,
    status: i === 0 ? 'in_progress' : 'pending',
  }))

test('a 12-step plan that advances twice shows 2 of 12 dots for this session', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 1_000)
  tools(on)

  await $.session.start(start)
  await $.tool.call({ tool: 'mcp__ccd_turn__update_plan', items: plan(12) })
  await $.tool.call({ tool: 'mcp__ccd_turn__update_plan', advance: true })
  await $.tool.call({ tool: 'mcp__ccd_turn__update_plan', advance: true })

  const mine = JSON.parse(files.get('me.json') ?? '{}') as Entry
  expect(mine.steps.filter(step => step.status === 'completed').length).toBe(2)
  expect(mine.steps[2]?.status).toBe('in_progress')

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ type: 'Text', text: /here/ }))?.text).toBe('my-feature (here)')
    // One dot per task: 2 done, 10 to go.
    expect(await ui.find({ type: 'Text', text: /^●{2}$/ })).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /^●{10}$/ })).toBeDefined()
    await ui.unmount()
  }
})

test('done and start move steps out of order; a finished list drops off', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 1_000)
  tools(on)

  await $.session.start(start)
  await $.tool.call({ tool: 'mcp__ccd_turn__update_plan', items: plan(4) })
  await $.tool.call({ tool: 'mcp__ccd_turn__update_plan', done: [1, 2], start: 4 })
  const mine = () => JSON.parse(files.get('me.json') ?? '{}') as Entry
  expect(mine().steps.map(step => step.status)).toEqual([
    'completed',
    'completed',
    'pending',
    'in_progress',
  ])

  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'Done.' })
  expect(mine().steps.every(step => step.status === 'completed')).toBe(true)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /Progress/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /engine/ }))?.text).toBe('engine')
  await ui.unmount()
})

test('a session with no task list shows no band', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 1_000)
  tools(on)

  await $.session.start(start)
  await $.tool.call({ tool: 'mcp__ccd_turn__wrap_up', recap: 'Answered.' })

  expect(files.has('me.json')).toBe(false)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /Progress/ })).toBeUndefined()
  expect((await ui.find({ type: 'Text', text: /engine/ }))?.text).toBe('engine')
  await ui.unmount()
})

test('other sessions show; stale, ended and finished ones drop off', async ($, on) => {
  const files = fakeDisk(on)
  const now = 1_000_000
  engine(on, now)
  files.set('a.json', JSON.stringify(other('a', 3, 10, now - 5_000)))
  files.set('b.json', JSON.stringify(other('b', 1, 4, now - 60_000)))
  files.set('old.json', JSON.stringify(other('old', 2, 5, now - 200_000)))
  files.set(
    'done.json',
    JSON.stringify(other('done', 5, 5, now - 1_000)),
  )
  files.set('gone.json', JSON.stringify({ ...other('gone', 1, 5, now - 1_000), isEnded: true }))

  await $.session.start(start)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Button', key: 'go-a' })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'go-b' })).toBeDefined()
  // 3 of 10 done: 7 dots still to go.
  expect(await ui.find({ type: 'Text', text: /^●{7}$/ })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'go-old' })).toBeUndefined()
  expect(await ui.find({ type: 'Button', key: 'go-done' })).toBeUndefined()
  expect(await ui.find({ type: 'Button', key: 'go-gone' })).toBeUndefined()
  await ui.unmount()
})

test('a session waiting on you in attention-board is left out', async ($, on) => {
  const now = 1_000_000
  const board = new Map<string, string>()
  const files = fakeDisk(on, board)
  engine(on, now)
  files.set('a.json', JSON.stringify(other('a', 3, 10, now - 5_000)))
  files.set('b.json', JSON.stringify(other('b', 1, 4, now - 5_000)))
  files.set('c.json', JSON.stringify(other('c', 2, 6, now - 5_000)))
  board.set('a.json', JSON.stringify({ id: 'a', status: 'question', heartbeat: now - 1_000 }))
  board.set('b.json', JSON.stringify({ id: 'b', status: 'working', heartbeat: now - 1_000 }))
  // Gone quiet in attention-board, so not shown there: keep its bar.
  board.set('c.json', JSON.stringify({ id: 'c', status: 'approval', heartbeat: now - 200_000 }))

  await $.session.start(start)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Button', key: 'go-a' })).toBeUndefined()
  expect(await ui.find({ type: 'Button', key: 'go-b' })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'go-c' })).toBeDefined()
  await ui.unmount()
})

test('clicking another session opens it in the app', async ($, on) => {
  const files = fakeDisk(on)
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
  files.set('a.json', JSON.stringify(other('a', 1, 3, 1_000)))

  await $.session.start(start)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  await ui.press({ key: 'go-a' })
  expect(opened).toEqual([['explorer.exe', 'claude://claude.ai/epitaxy/local_ab12-cd34']])
  await ui.unmount()
})

test('a terminal session tracks TodoWrite and the Task tools', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 1_000)
  tools(on)
  const mine = () => JSON.parse(files.get('me.json') ?? '{}') as Entry

  await $.session.start({ ...start, surface: 'terminal' })
  await $.tool.call({
    tool: 'TodoWrite',
    todos: [
      { content: 'Read', status: 'completed', activeForm: 'Reading' },
      { content: 'Write', status: 'in_progress', activeForm: 'Writing' },
      { content: 'Test', status: 'pending', activeForm: 'Testing' },
    ],
  })
  expect(mine().steps.map(step => step.status)).toEqual(['completed', 'in_progress', 'pending'])

  await $.tool.call({ tool: 'TaskCreate', subject: 'Ship', description: 'Ship it' })
  expect(mine().steps).toHaveLength(4)
  await $.tool.call({ tool: 'TaskUpdate', taskId: '1', status: 'completed' })
  expect(mine().steps[3]?.status).toBe('completed')
  await $.tool.call({ tool: 'TaskUpdate', taskId: '1', status: 'deleted' })
  expect(mine().steps).toHaveLength(3)
})
