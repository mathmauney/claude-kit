import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { BoardRow, Entry, Status } from '../types'

// Every session that runs this mod writes its own file into one shared folder
// under ~/.claude/attention-board/, and every session reads the whole folder
// back on a timer. One file per session means no two sessions ever write the
// same file, except seen.json, which only a button press writes.

const PANE = 'attention-board'
const rows = atom({ plugin: 'attention-board', key: 'rows' } as const, [], {
  shape: 'rows-1',
})

const REFRESH_MS = 3_000
const HEARTBEAT_MS = 20_000
// A session that has not written for this long was closed without saying so.
const STALE_MS = 90_000

const ORDER: Record<Status, number> = {
  approval: 0,
  question: 1,
  done: 2,
  working: 3,
  idle: 4,
  ended: 5,
}

const LOOK: Record<Status, { word: string; color: string }> = {
  approval: { word: 'needs approval', color: 'error' },
  question: { word: 'has a question', color: 'warning' },
  done: { word: 'finished', color: 'success' },
  working: { word: 'working', color: 'inactive' },
  idle: { word: 'idle', color: 'inactive' },
  ended: { word: 'ended', color: 'inactive' },
}

const NEEDS_YOU = (row: BoardRow) =>
  !row.isSelf &&
  (row.status === 'approval' ||
    row.status === 'question' ||
    (row.status === 'done' && !row.isSeen))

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

// The shared folder: attention-board/ in Claude Code's config folder, the same
// for every copy of the mod wherever it is installed from.
async function findBoardDir($: EngineInterface) {
  const read = (value: Promise<string | undefined>) => value.catch(() => undefined)
  const config = await read($.env.get('CLAUDE_CONFIG_DIR'))
  if (config !== undefined && config !== '') {
    return `${config.replace(/\\/g, '/')}/attention-board`
  }
  const home =
    (await read($.env.get('USERPROFILE'))) ?? (await read($.env.get('HOME')))
  if (home !== undefined && home !== '') {
    return `${home.replace(/\\/g, '/')}/.claude/attention-board`
  }
  // No home known: fall back to the config folder the mod sits under.
  const root = $.plugin.root.replace(/\\/g, '/')
  const at = root.indexOf('/.claude/')

  return at === -1 ? `${root}/board` : `${root.slice(0, at)}/.claude/attention-board`
}

let dir = ''
let me: Entry | null = null
let lastDrawn = ''
let timers: Array<{ cancel: () => void }> = []


async function save($: EngineInterface, patch: Partial<Entry> = {}) {
  if (me === null) return
  const now = await $.clock.now()
  const id = await $.session.id()
  if (id !== me.id) {
    // A /clear: the conversation goes on under a new id.
    me = { ...me, id, topic: '', status: 'idle', detail: '', since: now }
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
    // The board misses one update; the next heartbeat or event catches up.
  }
}

async function readSeen($: EngineInterface): Promise<Record<string, number>> {
  try {
    return JSON.parse(await $.fs.read(`${dir}/seen.json`)) as Record<string, number>
  } catch {
    return {}
  }
}

async function refresh($: EngineInterface) {
  if (dir === '' || me === null) return
  const now = await $.clock.now()
  const seen = await readSeen($)
  let files: Array<{ name: string; kind: string }> = []
  try {
    files = await $.fs.list(dir)
  } catch {
    files = []
  }
  const found: BoardRow[] = []
  for (const file of files) {
    if (file.kind !== 'file' || !file.name.endsWith('.json') || file.name === 'seen.json') {
      continue
    }
    try {
      const entry = JSON.parse(await $.fs.read(`${dir}/${file.name}`)) as Entry
      const isSelf = entry.id === me.id
      if (!isSelf && (entry.status === 'ended' || now - entry.heartbeat > STALE_MS)) {
        continue
      }
      found.push({ ...entry, isSelf, isSeen: seen[entry.id] === entry.since })
    } catch {
      // A file caught mid-write, or not ours: skip it this round.
    }
  }
  found.sort(
    (a, b) => ORDER[a.status] - ORDER[b.status] || b.since - a.since,
  )
  const drawn = JSON.stringify(found)
  if (drawn !== lastDrawn) {
    lastDrawn = drawn
    await update($, rows, () => found)
  }
}

async function markSeen($: EngineInterface, ids: string[]) {
  const list = await read($, rows)
  const seen = await readSeen($)
  for (const row of list) {
    if (ids.includes(row.id)) seen[row.id] = row.since
  }
  await $.fs.write(`${dir}/seen.json`, JSON.stringify(seen))
  await refresh($)
}

// Opens a session in the desktop app: the OS hands the claude:// link to the
// app, which switches to that session. Opening a finished one counts as seeing it.
async function openSession($: EngineInterface, row: BoardRow) {
  const url = sessionLink(row.hostId)
  if (url === undefined) return
  const cwd = me?.cwd ?? ''
  const tries: string[][] = /^[A-Za-z]:[\\/]/.test(cwd)
    ? [['explorer.exe', url]]
    : [['open', url], ['xdg-open', url]]
  let isOpened = false
  for (const argv of tries) {
    try {
      // explorer.exe exits 1 even when it opened the link, so any exit counts.
      await $.process.run(argv, { timeoutMs: 10_000 })
      isOpened = true
      break
    } catch {
      // That opener is not on this machine: try the next.
    }
  }
  if (!isOpened) {
    $.ui.toast(`Could not open ${row.label}`)
    return
  }
  if (row.status === 'done' && !row.isSeen) await markSeen($, [row.id])
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    dir = await findBoardDir($)
    const id = await $.session.id()
    const now = await $.clock.now()
    let kept: Entry | null = null
    try {
      kept = JSON.parse(await $.fs.read(`${dir}/${id}.json`)) as Entry
    } catch {
      kept = null
    }
    if (kept !== null && kept.topic.startsWith('<')) kept = { ...kept, topic: '' }
    // Set only where the desktop app runs the session.
    const hostId = await $.env.get('CLAUDE_CODE_HOST_SESSION_ID').catch(() => undefined)
    if (kept !== null) kept = { ...kept, hostId }
    me = kept ?? {
      id,
      label: baseName(e.cwd),
      topic: '',
      cwd: e.cwd,
      hostId,
      status: 'idle',
      detail: '',
      since: now,
      heartbeat: now,
    }

    await $.command.register({
      name: 'board',
      description: 'Open the board of sessions waiting on you',
    })
    await $.command.register({
      name: 'board-label',
      description: 'Name this session on the board, e.g. /board-label Review: auth refactor',
    })

    for (const timer of timers) timer.cancel()
    timers = [
      $.clock.every(REFRESH_MS, () => void refresh($).catch(() => undefined)),
      $.clock.every(HEARTBEAT_MS, () => void save($).catch(() => undefined)),
    ]
    await note($, {})

    return started
  })

  on('command.run', { command: 'board' }, async $ => {
    await refresh($)
    await $.ui.open({ id: PANE, title: 'Sessions' })

    return { text: 'Board opened.' }
  })

  on('command.run', { command: 'board-label' }, async ($, e) => {
    const label = e.args.trim()
    if (label === '') {
      return { text: `This session shows on the board as "${me?.label ?? ''}". Add a name to change it.` }
    }
    await note($, { label: firstLine(label, 50) })

    return { text: `This session now shows on the board as "${label}".` }
  })

  on('turn.start', async ($, e, next) => {
    const started = await next(e)
    if (e.agentId === undefined && me !== null) {
      // A turn the app or a notification starts opens with a tag, not your words.
      const isTyped = e.text.trim() !== '' && !e.text.trimStart().startsWith('<')
      const topic = me.topic === '' && isTyped ? firstLine(e.text, 60) : me.topic
      await note($, { status: 'working', detail: '', topic })
    }

    return started
  })

  on('turn.complete', async ($, e, next) => {
    const done = await next(e)
    if (e.agentId === undefined) {
      if (e.reason === 'aborted') {
        await note($, { status: 'idle', detail: 'interrupted' })
      } else if (e.reason === 'error') {
        await note($, { status: 'done', detail: 'stopped on an API error' })
      } else {
        await note($, { status: 'done', detail: firstLine(done.text, 90) })
      }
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
    }
    const ran = await next(e)
    if (me !== null && (me.status === 'approval' || me.status === 'question')) {
      await note($, { status: 'working', detail: '' })
    }

    return ran
  })

  on('session.end', async ($, e, next) => {
    if (me !== null && e.sessionId === me.id) {
      await note($, { status: 'ended' }).catch(() => undefined)
    }

    return next(e)
  })

  // The band above the prompt: only the other sessions that need you.
  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const waiting = (await read($, rows)).filter(NEEDS_YOU)
    if (e.props.hasSurvey || waiting.length === 0) {
      return next(e)
    }
    const { Box, Button, Text } = $.ui.resolve(e)
    const now = await $.clock.now()
    const finished = waiting.filter(row => row.status === 'done').map(row => row.id)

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
        <Button
          key="open"
          label="Board"
          onPress={() => $.ui.open({ id: PANE, title: 'Sessions' })}
        />
        {finished.length > 0 && (
          <Button key="clear" label="Seen" onPress={() => markSeen($, finished)} />
        )}
      </Box>
    )
  })

  // The full board, as a pane.
  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Button, Text } = $.ui.resolve(e)
    const list = await read($, rows)
    const now = await $.clock.now()

    return (
      <Box flexDirection="column" gap={1}>
        {list.length === 0 && <Text dimColor>No sessions with this mod are open.</Text>}
        {list.map(row => (
          <Box flexDirection="column">
            <Box flexDirection="row" gap={1}>
              {sessionLink(row.hostId) === undefined || row.isSelf ? (
                <Text weight="semibold">
                  {row.label}
                  {row.isSelf ? ' (this session)' : ''}
                </Text>
              ) : (
                <Button
                  key={`open-${row.id}`}
                  plain
                  label={row.label}
                  onPress={() => openSession($, row)}
                />
              )}
              <Text color={row.status === 'done' && row.isSeen ? 'inactive' : LOOK[row.status].color}>
                {LOOK[row.status].word}
                {row.status === 'done' && row.isSeen ? ', seen' : ''} · {age(now - row.since)}
              </Text>
              {row.status === 'done' && !row.isSeen && !row.isSelf && (
                <Button key={`seen-${row.id}`} label="Seen" onPress={() => markSeen($, [row.id])} />
              )}
            </Box>
            {row.topic !== '' && <Text dimColor>{row.topic}</Text>}
            {row.detail !== '' && <Text dimColor>{row.detail}</Text>}
          </Box>
        ))}
        <Text dimColor>Click a name to open that session. Name one with /board-label in it.</Text>
      </Box>
    )
  })
}
