import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { BoardRow, Entry, Status } from '../types'

// Every session that runs this mod writes its own file into one shared folder
// under ~/.claude/attention-board/, and every session reads the whole folder
// back on a timer. One file per session means no two sessions ever write the
// same file. The band above the prompt lists the other sessions waiting on
// your input: a permission to grant, a question to answer or a plan to approve.

const rows = atom({ plugin: 'attention-board', key: 'rows' } as const, [], {
  shape: 'rows-2',
})

const REFRESH_MS = 3_000
const HEARTBEAT_MS = 20_000
// A session that has not written for this long was closed without saying so.
const STALE_MS = 90_000
// How often a session looks up its own sidebar name, to follow renames.
const TITLE_MS = 15_000

const LOOK: Record<'approval' | 'question', { word: string; color: string }> = {
  approval: { word: 'needs approval', color: 'error' },
  question: { word: 'has a question', color: 'warning' },
}

const needsYou = (row: BoardRow): row is BoardRow & { status: 'approval' | 'question' } =>
  !row.isSelf && (row.status === 'approval' || row.status === 'question')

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

const age = (ms: number) => {
  const s = Math.max(0, Math.round(ms / 1000))
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.round(s / 60)}m`

  return `${Math.round(s / 3600)}h`
}

const isId = (value: string | undefined): value is string =>
  value !== undefined && /^[0-9a-f-]{8,}$/i.test(value)

const slashes = (path: string) => path.replace(/\\/g, '/')

const env = (value: Promise<string | undefined>) => value.catch(() => undefined)

let dir = ''
let me: Entry | null = null
let lastDrawn = ''
let timers: Array<{ cancel: () => void }> = []
// Where the desktop app keeps this session's record, holding its sidebar name.
let titleFile: string | undefined
// When the sidebar name was last looked up; undefined looks it up at once.
let titleReadAt: number | undefined
// The question this turn's next-step box puts to you (the desktop app's
// wrap_up), shown once the turn ends; undefined when the box asks nothing.
let boxAsk: string | undefined

// The shared folder: attention-board/ in Claude Code's config folder, the same
// for every copy of the mod wherever it is installed from.
async function findBoardDir($: EngineInterface) {
  const config = await env($.env.get('CLAUDE_CONFIG_DIR'))
  if (config !== undefined && config !== '') return `${slashes(config)}/attention-board`
  const home = (await env($.env.get('USERPROFILE'))) ?? (await env($.env.get('HOME')))
  if (home !== undefined && home !== '') return `${slashes(home)}/.claude/attention-board`
  // No home known: fall back to the config folder the mod sits under.
  const root = slashes($.plugin.root)
  const at = root.indexOf('/.claude/')

  return at === -1 ? `${root}/board` : `${root.slice(0, at)}/.claude/attention-board`
}

// The desktop app's record of a session sits at
// <app data>/Claude/claude-code-sessions/<account>/<organization>/<session>.json.
// A session the app does not run (a terminal) has none and keeps its folder name.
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
      ? firstLine(record.title, 50)
      : undefined
  } catch {
    return undefined
  }
}

async function save($: EngineInterface, patch: Partial<Entry> = {}) {
  if (me === null) return
  const now = await $.clock.now()
  const id = await $.session.id()
  if (id !== me.id) {
    // A /clear: the conversation goes on under a new id.
    me = { ...me, id, status: 'idle', detail: '', since: now }
  }
  if (titleReadAt === undefined || now - titleReadAt >= TITLE_MS) {
    titleReadAt = now
    const title = await sidebarTitle($)
    if (title !== undefined) me = { ...me, label: title }
  }
  const isNewStatus = patch.status !== undefined && patch.status !== me.status
  me = { ...me, ...patch, heartbeat: now, since: isNewStatus ? now : me.since }
  await $.fs.write(`${dir}/${me.id}.json`, JSON.stringify(me))
  await refresh($)
}

// A status write that never fails the hook it runs in.
async function note($: EngineInterface, patch: Partial<Entry>) {
  try {
    await save($, patch)
  } catch {
    // The band misses one update; the next heartbeat or event catches up.
  }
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
  const found: BoardRow[] = []
  for (const file of files) {
    // seen.json is left from an earlier version of the mod.
    if (file.kind !== 'file' || !file.name.endsWith('.json') || file.name === 'seen.json') {
      continue
    }
    try {
      const entry = JSON.parse(await $.fs.read(`${dir}/${file.name}`)) as Entry
      const isSelf = entry.id === me.id
      if (!isSelf && (entry.status === 'ended' || now - entry.heartbeat > STALE_MS)) {
        continue
      }
      found.push({ ...entry, isSelf })
    } catch {
      // A file caught mid-write, or not ours: skip it this round.
    }
  }
  // Approvals first, then questions; the longest waiting first within each.
  const rank = (row: BoardRow) =>
    row.status === 'approval' ? 0 : row.status === 'question' ? 1 : 2
  found.sort((a, b) => rank(a) - rank(b) || a.since - b.since)
  const drawn = JSON.stringify(found)
  if (drawn !== lastDrawn) {
    lastDrawn = drawn
    await update($, rows, () => found)
  }
}

// Opens a session in the desktop app: the OS hands the claude:// link to the
// app, which switches to that session.
async function openSession($: EngineInterface, row: BoardRow) {
  const url = sessionLink(row.hostId)
  if (url === undefined) return
  const cwd = me?.cwd ?? ''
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
    dir = await findBoardDir($)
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
      cwd: e.cwd,
      hostId,
      status: kept?.status ?? 'idle',
      detail: kept?.detail ?? '',
      since: kept?.since ?? now,
      heartbeat: now,
    }

    for (const timer of timers) timer.cancel()
    timers = [
      $.clock.every(REFRESH_MS, () => void refresh($).catch(() => undefined)),
      $.clock.every(HEARTBEAT_MS, () => void save($).catch(() => undefined)),
    ]
    await note($, {})

    return started
  })

  on('turn.start', async ($, e, next) => {
    const started = await next(e)
    if (e.agentId === undefined) {
      boxAsk = undefined
      await note($, { status: 'working', detail: '' })
    }

    return started
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    if (e.agentId === undefined) {
      await note($, boxAsk === undefined ? { status: 'idle', detail: '' } : { status: 'question', detail: boxAsk })
    }

    return done
  })

  // Fires when a permission dialog is about to be put to you.
  on('classic.PermissionRequest', async ($, e, next) => {
    await note($, { status: 'approval', detail: e.tool_name })

    return next(e)
  })

  on('tool.call', async ($, e, next) => {
    if (e.tool === 'AskUserQuestion') {
      await note($, { status: 'question', detail: 'waiting for your pick' })
    } else if (e.tool === 'ExitPlanMode') {
      await note($, { status: 'question', detail: 'plan to approve' })
    } else if (e.tool === 'mcp__ccd_turn__wrap_up' && e.agentId === undefined) {
      const ask = (e as { ask?: unknown }).ask
      boxAsk = typeof ask === 'string' && ask.trim() !== '' ? firstLine(ask, 60) : undefined
    }
    const ran = await next(e)
    if (me !== null && (me.status === 'approval' || me.status === 'question')) {
      await note($, { status: 'working', detail: '' })
    }

    return ran
  })

  on('session.end', async ($, e, next) => {
    if (me !== null && e.sessionId === me.id) {
      const ended: Status = 'ended'
      await note($, { status: ended })
    }

    return next(e)
  })

  // The band above the prompt: only the other sessions waiting on your input.
  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const waiting = (await read($, rows)).filter(needsYou)
    if (e.props.hasSurvey || waiting.length === 0) {
      return next(e)
    }
    const { Box, Button, Text } = $.ui.resolve(e)
    const now = await $.clock.now()

    return (
      <Box flexDirection="row" flexWrap="wrap" gap={1}>
        <Text weight="semibold">Waiting on you:</Text>
        {waiting.slice(0, 5).map(row => (
          <Box flexDirection="row">
            {sessionLink(row.hostId) === undefined ? (
              <Text color={LOOK[row.status].color}>{row.label}</Text>
            ) : (
              <Button
                key={`go-${row.id}`}
                plain
                label={row.label}
                onPress={() => openSession($, row)}
              />
            )}
            <Text color={LOOK[row.status].color}>
              {' '}({LOOK[row.status].word}, {age(now - row.since)})
            </Text>
          </Box>
        ))}
        {waiting.length > 5 && <Text dimColor>+{waiting.length - 5} more</Text>}
      </Box>
    )
  })
}
