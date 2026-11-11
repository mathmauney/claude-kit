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

// The shared board folder, held in memory by file name.
const fakeDisk = (on: On) => {
  const files = new Map<string, string>()
  const name = (path: string) => path.split(/[\\/]/).pop() ?? path
  on('fs.write', (_, e) => {
    expect(e.path.replace(/\\/g, '/')).toContain('C:/Users/tester/.claude/attention-board/')
    files.set(name(e.path), e.text)
    return { value: undefined }
  })
  on('fs.read', (_, e) => {
    const text = files.get(name(e.path))
    if (text === undefined) throw new Error('ENOENT')
    return { value: text }
  })
  on('fs.list', () => ({
    value: [...files.keys()].map(file => ({
      name: file,
      kind: 'file' as const,
      size: 1,
      mtimeMs: 0,
      isLink: false,
    })),
  }))

  return files
}

const engine = (on: On, now: number) => {
  on('session.id', () => ({ value: 'me' }))
  // A Windows home and no CLAUDE_CONFIG_DIR: the board sits in ~/.claude.
  on('env.get', (_, e) => ({
    value: e.name === 'USERPROFILE' ? 'C:\\Users\\tester' : undefined,
  }))
  on('clock.now', () => ({ value: now }))
  on('clock.every', () => ({ deny: 'no timers in this test' }))
  on('command.register', () => ({ value: { command: 'board' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
}

const other = (status: Entry['status'], since: number): Entry => ({
  id: 'other',
  label: 'review-482',
  topic: 'Review PR 482',
  cwd: '/work/review-482',
  status,
  detail: 'Bash',
  since,
  heartbeat: 1_000,
})

const start = { cwd: '/work/my-feature', surface: 'desktop', isInteractive: true } as const

test('another session waiting on approval shows in the band; this one does not', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 1_000)
  files.set('other.json', JSON.stringify(other('approval', 1_000)))

  await $.session.start(start)

  const mine = JSON.parse(files.get('me.json') ?? '{}') as Entry
  expect(mine.label).toBe('my-feature')
  expect(mine.status).toBe('idle')

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ type: 'Text', text: /review-482/ }))?.text).toBe('review-482')
    expect((await ui.find({ type: 'Text', text: /approval/ }))?.text).toBe(' (needs approval, 0s)')
    expect(await ui.find({ type: 'Text', text: /my-feature/ })).toBeUndefined()
    await ui.unmount()
  }
})

test('clicking a finished session opens it in the app and marks it seen', async ($, on) => {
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
  files.set('other.json', JSON.stringify({ ...other('done', 900), hostId: 'local_ab12-cd34' }))

  await $.session.start({ ...start, cwd: 'C:\\work\\my-feature' })

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect(await ui.find({ type: 'Button', key: 'go-other' })).toBeDefined()
    await ui.unmount()
  }
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  await ui.press({ key: 'go-other' })
  expect(opened).toEqual([['explorer.exe', 'claude://claude.ai/epitaxy/local_ab12-cd34']])
  expect(JSON.parse(files.get('seen.json') ?? '{}')).toEqual({ other: 900 })
  await ui.unmount()
})

test('a finished session leaves the band once marked seen', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 1_000)
  files.set('other.json', JSON.stringify(other('done', 900)))

  await $.session.start(start)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect((await ui.find({ type: 'Text', text: /finished/ }))?.text).toBe(' (finished, 0s)')
  await ui.press({ key: 'clear' })
  expect(JSON.parse(files.get('seen.json') ?? '{}')).toEqual({ other: 900 })
  expect(await ui.find({ type: 'Text', text: /review-482/ })).toBeUndefined()
  await ui.unmount()
})

test('a session gone quiet for over 90s is left off', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 200_000)
  files.set('other.json', JSON.stringify(other('approval', 1_000)))

  await $.session.start(start)

  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /review-482/ })).toBeUndefined()
  await ui.unmount()
})

test('a permission prompt marks this session as needing approval', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 3_000)
  // Stands for the dialog: no settings hook decides, so a person is asked.
  on('classic.PermissionRequest', () => ({}))

  await $.session.start(start)
  await $.classic.PermissionRequest({
    tool_name: 'Bash',
    tool_input: { command: 'git push' },
  })

  const mine = JSON.parse(files.get('me.json') ?? '{}') as Entry
  expect(mine.status).toBe('approval')
  expect(mine.detail).toBe('Bash')
})

test('a question to you shows, and clears once answered', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 3_000)
  let during = ''
  on('tool.call', () => {
    during = (JSON.parse(files.get('me.json') ?? '{}') as Entry).status
    return { result: {} }
  })

  await $.session.start(start)
  await $.tool.call({ tool: 'AskUserQuestion', questions: [] })

  expect(during).toBe('question')
  expect((JSON.parse(files.get('me.json') ?? '{}') as Entry).status).toBe('working')
})

test('a turn ending marks this session finished with the answer\'s first line', async ($, on) => {
  const files = fakeDisk(on)
  engine(on, 2_000)
  const answer = '\nAll tests pass.\nMore detail here.'
  on('turn.start', () => ({ turnId: 't1' }))
  on('turn.complete', () => ({ text: answer }))

  await $.session.start(start)
  await $.turn.start({ text: 'Run the test suite please', turnId: 't1' })
  expect((JSON.parse(files.get('me.json') ?? '{}') as Entry).status).toBe('working')

  await $.turn.complete({
    reason: 'answer',
    turnId: 't1',
    answer,
    durationMs: 10,
    isAborted: false,
  })

  const mine = JSON.parse(files.get('me.json') ?? '{}') as Entry
  expect(mine.status).toBe('done')
  expect(mine.detail).toBe('All tests pass.')
  expect(mine.topic).toBe('Run the test suite please')
})
