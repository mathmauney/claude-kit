import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Entry, Row, Step, StepStatus } from '../types'

// Every session that runs this mod follows its own task list (the desktop
// app's update_plan, or TodoWrite and the Task tools in a terminal) and writes
// it to its own file in one shared folder, ~/.claude/task-progress/. Every
// session reads the folder back on a timer, and the band above the prompt
// draws one progress bar per session with a task list, this one included.

const rows = atom({ plugin: 'task-progress', key: 'rows' } as const, [], {
  shape: 'rows-1',
})

const REFRESH_MS = 3_000
const HEARTBEAT_MS = 20_000
// A session that has not written for this long was closed without saying so.
const STALE_MS = 90_000
// How often a session looks up its own sidebar name, to follow renames.
const TITLE_MS = 15_000
const MAX_DOTS = 20
const MAX_SHOWN = 6

// The desktop app opens a session from a link of this form.
const sessionLink = (hostId: string | undefined) =>
  hostId !== undefined && /^local_[0-9a-f-]+$/.test(hostId)
    ? `claude://claude.ai/epitaxy/${hostId}`
    : undefined

const firstLine = (text: string, max: number) => {
  const line = (text.split('\n').find(one => one.trim() !== '') ?? '').trim()

  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}

const baseName = (path: string) =>
  path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() ?? path

const isId = (value: string | undefined): value is string =>
  value !== undefined && /^[0-9a-f-]{8,}$/i.test(value)

const slashes = (path: string) => path.replace(/\\/g, '/')

const env = (value: Promise<string | undefined>) => value.catch(() => undefined)

const countDone = (steps: readonly Step[]) =>
  steps.filter(step => step.status === 'completed').length

const isFinished = (steps: readonly Step[]) =>
  steps.length > 0 && countDone(steps) === steps.length

// One dot per task: the done ones in orange, the rest in the text color. A
// list longer than MAX_DOTS is scaled down to that many.
const bar = (done: number, total: number) => {
  const cells = Math.min(total, MAX_DOTS)
  const filled = total === 0 ? 0 : Math.round((done / total) * cells)

  return { done: '●'.repeat(filled), left: '●'.repeat(cells - filled) }
}

const isStatus = (value: unknown): value is StepStatus =>
  value === 'pending' || value === 'in_progress' || value === 'completed'

// --- How each task-list tool changes the list ------------------------------

type PlanInput = {
  items?: ReadonlyArray<{ content: string; status: string }>
  advance?: boolean
  done?: readonly number[]
  start?: number
}

// The desktop app's update_plan: a whole list, or advance / done / start.
const applyPlan = (steps: readonly Step[], input: PlanInput): Step[] => {
  if (input.items !== undefined) {
    return input.items.map(item => ({
      text: item.content,
      status: isStatus(item.status) ? item.status : 'pending',
    }))
  }
  const set = (list: Step[], at: number, status: StepStatus) =>
    list.map((step, i) => (i === at ? { ...step, status } : step))
  let next = [...steps]
  if (input.advance === true) {
    const at = next.findIndex(step => step.status === 'in_progress')
    if (at !== -1) next = set(next, at, 'completed')
    const after = next.findIndex((step, i) => i > at && step.status === 'pending')
    const then = after !== -1 ? after : next.findIndex(step => step.status === 'pending')
    if (then !== -1) next = set(next, then, 'in_progress')
  }
  for (const n of input.done ?? []) next = set(next, n - 1, 'completed')
  const start = input.start
  if (start !== undefined && start >= 1 && start <= next.length) {
    next = next.map((step, i) =>
      i === start - 1
        ? { ...step, status: 'in_progress' }
        : step.status === 'in_progress'
          ? { ...step, status: 'pending' }
          : step,
    )
  }

  return next
}

// wrap_up checks off whatever is left.
const finishAll = (steps: readonly Step[]): Step[] =>
  steps.map(step => ({ ...step, status: 'completed' }))

// --- Session state ----------------------------------------------------------

let dir = ''
let cwd = ''
let me: Entry | null = null
let lastDrawn = ''
let timers: Array<{ cancel: () => void }> = []
// Where the desktop app keeps this session's record, holding its sidebar name.
let titleFile: string | undefined
// When the sidebar name was last looked up; undefined looks it up at once.
let titleReadAt: number | undefined

// The shared folder: task-progress/ in Claude Code's config folder.
async function findDir($: EngineInterface) {
  const config = await env($.env.get('CLAUDE_CONFIG_DIR'))
  if (config !== undefined && config !== '') return `${slashes(config)}/task-progress`
  const home = (await env($.env.get('USERPROFILE'))) ?? (await env($.env.get('HOME')))
  if (home !== undefined && home !== '') return `${slashes(home)}/.claude/task-progress`
  const root = slashes($.plugin.root)
  const at = root.indexOf('/.claude/')

  return at === -1 ? `${root}/progress` : `${root.slice(0, at)}/.claude/task-progress`
}

// The desktop app's record of a session sits at
// <app data>/Claude/claude-code-sessions/<account>/<organization>/<session>.json.
async function findTitleFile($: EngineInterface, hostId: string | undefined) {
  if (sessionLink(hostId) === undefined) return undefined
  const account = await env($.env.get('CLAUDE_CODE_ACCOUNT_UUID'))
  const org = await env($.env.get('CLAUDE_CODE_ORGANIZATION_UUID'))
  if (!isId(account) || !isId(org)) return undefined
  const appData = await env($.env.get('APPDATA'))
  const home = await env($.env.get('HOME'))
  const base =
    appData !== undefined && appData !== ''
      ? slashes(appData)
      : home !== undefined && home !== ''
        ? `${slashes(home)}/Library/Application Support`
        : undefined
  if (base === undefined) return undefined

  return `${base}/Claude/claude-code-sessions/${account}/${org}/${hostId}.json`
}

async function sidebarTitle($: EngineInterface) {
  if (titleFile === undefined) return undefined
  try {
    const record = JSON.parse(await $.fs.read(titleFile)) as { title?: unknown }
    return typeof record.title === 'string' && record.title.trim() !== ''
      ? firstLine(record.title, 40)
      : undefined
  } catch {
    return undefined
  }
}

// Writes this session's file. A session with no task list yet writes none.
async function save($: EngineInterface, steps?: Step[], isEnded = false) {
  if (me === null) return
  const now = await $.clock.now()
  const id = await $.session.id()
  if (id !== me.id) {
    // A /clear: the conversation goes on under a new id, with no list yet.
    me = { ...me, id, steps: [], updated: now }
  }
  if (titleReadAt === undefined || now - titleReadAt >= TITLE_MS) {
    titleReadAt = now
    const title = await sidebarTitle($)
    if (title !== undefined) me = { ...me, label: title }
  }
  me = {
    ...me,
    steps: steps ?? me.steps,
    updated: steps !== undefined ? now : me.updated,
    heartbeat: now,
    isEnded,
  }
  if (me.steps.length > 0 || isEnded) {
    await $.fs.write(`${dir}/${me.id}.json`, JSON.stringify(me))
  }
  await refresh($)
}

// A write that never fails the hook it runs in.
async function note($: EngineInterface, steps?: Step[], isEnded = false) {
  try {
    await save($, steps, isEnded)
  } catch {
    // The band misses one update; the next heartbeat or event catches up.
  }
}

// The sessions attention-board lists as waiting on you (a permission or a
// question). Its files sit beside this mod's folder, one per session id, the
// same ids this mod uses. Without attention-board the folder is missing and
// nothing is hidden.
async function waitingOnYou($: EngineInterface, now: number) {
  const board = `${dir.slice(0, dir.lastIndexOf('/'))}/attention-board`
  const ids = new Set<string>()
  let files: Array<{ name: string; kind: string }> = []
  try {
    files = await $.fs.list(board)
  } catch {
    return ids
  }
  for (const file of files) {
    if (file.kind !== 'file' || !file.name.endsWith('.json')) continue
    try {
      const entry = JSON.parse(await $.fs.read(`${board}/${file.name}`)) as {
        id?: unknown
        status?: unknown
        heartbeat?: unknown
      }
      const isWaiting = entry.status === 'approval' || entry.status === 'question'
      const isFresh = typeof entry.heartbeat === 'number' && now - entry.heartbeat <= STALE_MS
      if (typeof entry.id === 'string' && isWaiting && isFresh) ids.add(entry.id)
    } catch {
      // A file caught mid-write: skip it this round.
    }
  }

  return ids
}

async function refresh($: EngineInterface) {
  if (dir === '' || me === null) return
  const now = await $.clock.now()
  let files: Array<{ name: string; kind: string }> = []
  try {
    files = await $.fs.list(dir)
  } catch {
    files = []
  }
  const waiting = await waitingOnYou($, now)
  const found: Row[] = []
  for (const file of files) {
    if (file.kind !== 'file' || !file.name.endsWith('.json')) continue
    try {
      const entry = JSON.parse(await $.fs.read(`${dir}/${file.name}`)) as Entry
      const isSelf = entry.id === me.id
      // This session's own list comes from memory, the freshest copy.
      if (isSelf || !Array.isArray(entry.steps)) continue
      if (entry.isEnded === true || now - entry.heartbeat > STALE_MS) continue
      // Already in attention-board's "Waiting on you" band.
      if (waiting.has(entry.id)) continue
      found.push({ ...entry, isSelf: false })
    } catch {
      // A file caught mid-write, or not ours: skip it this round.
    }
  }
  if (me.steps.length > 0) found.push({ ...me, isSelf: true })
  // A finished list is waiting for you, not making progress: it drops off.
  const shown = found.filter(row => row.steps.length > 0 && !isFinished(row.steps))
  // The most recently moved first; this session last.
  shown.sort((a, b) => Number(a.isSelf) - Number(b.isSelf) || b.updated - a.updated)
  const drawn = JSON.stringify(shown)
  if (drawn !== lastDrawn) {
    lastDrawn = drawn
    await update($, rows, () => shown)
  }
}

// Opens a session in the desktop app: the OS hands the claude:// link to the
// app, which switches to that session.
async function openSession($: EngineInterface, row: Row) {
  const url = sessionLink(row.hostId)
  if (url === undefined) return
  const tries: string[][] = /^[A-Za-z]:[\\/]/.test(cwd)
    ? [['explorer.exe', url]]
    : [['open', url], ['xdg-open', url]]
  for (const argv of tries) {
    try {
      // explorer.exe exits 1 even when it opened the link, so any exit counts.
      await $.process.run(argv, { timeoutMs: 10_000 })
      return
    } catch {
      // That opener is not on this machine: try the next.
    }
  }
  $.ui.toast(`Could not open ${row.label}`)
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    dir = await findDir($)
    cwd = e.cwd
    const id = await $.session.id()
    const now = await $.clock.now()
    // Set only where the desktop app runs the session.
    const hostId = await env($.env.get('CLAUDE_CODE_HOST_SESSION_ID'))
    titleFile = await findTitleFile($, hostId)
    titleReadAt = undefined
    let kept: Entry | null = null
    try {
      kept = JSON.parse(await $.fs.read(`${dir}/${id}.json`)) as Entry
    } catch {
      kept = null
    }
    me = {
      id,
      label: kept?.label ?? baseName(e.cwd),
      hostId,
      steps: Array.isArray(kept?.steps) ? kept.steps : [],
      updated: kept?.updated ?? now,
      heartbeat: now,
    }

    for (const timer of timers) timer.cancel()
    timers = [
      $.clock.every(REFRESH_MS, () => void refresh($).catch(() => undefined)),
      $.clock.every(HEARTBEAT_MS, () => void save($).catch(() => undefined)),
    ]
    await note($)

    return started
  })

  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    // Only the main conversation's list; a subagent's own list is not tracked.
    if (me === null || e.agentId !== undefined || 'deny' in ran || ran.isError === true) {
      return ran
    }
    try {
      const steps = me.steps
      if (e.tool === 'mcp__ccd_turn__update_plan') {
        await note($, applyPlan(steps, e as unknown as PlanInput))
      } else if (e.tool === 'mcp__ccd_turn__wrap_up') {
        if (steps.length > 0) await note($, finishAll(steps))
      } else if (e.tool === 'TodoWrite') {
        await note(
          $,
          e.todos.map(todo => ({ text: todo.content, status: todo.status })),
        )
      } else if (e.tool === 'TaskCreate') {
        const made = (ran.result as { task?: { id?: unknown } } | undefined)?.task?.id
        const id = typeof made === 'string' ? made : undefined
        await note($, [...steps, { text: e.subject, status: 'pending', id }])
      } else if (e.tool === 'TaskUpdate') {
        const status = e.status
        if (status === 'deleted') {
          await note($, steps.filter(step => step.id !== e.taskId))
        } else {
          await note(
            $,
            steps.map(step =>
              step.id === e.taskId
                ? { ...step, status: status ?? step.status, text: e.subject ?? step.text }
                : step,
            ),
          )
        }
      }
    } catch {
      // A call shaped other than expected: the list stays as it was.
    }

    return ran
  })

  on('session.end', async ($, e, next) => {
    if (me !== null && e.sessionId === me.id) await note($, undefined, true)

    return next(e)
  })

  // The band above the prompt: one bar per session with a task list.
  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const shown = await read($, rows)
    if (e.props.hasSurvey || shown.length === 0) return next(e)
    const { Box, Button, Text } = $.ui.resolve(e)
    const visible = shown.slice(0, MAX_SHOWN)
    const nameOf = (row: Row) => (row.isSelf ? `${row.label} (here)` : row.label)
    // Names sit in one column as wide as the longest, so the dots line up.
    const nameWidth = Math.max(...visible.map(row => nameOf(row).length)) + 1

    return (
      <Box flexDirection="column">
        <Text weight="semibold">Progress</Text>
        {visible.map(row => {
          const done = countDone(row.steps)
          const total = row.steps.length
          const name = nameOf(row)
          const line = bar(done, total)

          // One line each: the name, then a dot per task.
          return (
            <Box flexDirection="row" gap={1}>
              <Box width={nameWidth}>
                {row.isSelf || sessionLink(row.hostId) === undefined ? (
                  <Text dimColor={row.isSelf}>{name}</Text>
                ) : (
                  <Button
                    key={`go-${row.id}`}
                    plain
                    label={name}
                    onPress={() => openSession($, row)}
                  />
                )}
              </Box>
              <Box flexDirection="row">
                <Text color="claude">{line.done}</Text>
                <Text color="text">{line.left}</Text>
              </Box>
            </Box>
          )
        })}
        {shown.length > MAX_SHOWN && <Text dimColor>+{shown.length - MAX_SHOWN} more</Text>}
      </Box>
    )
  })
}
