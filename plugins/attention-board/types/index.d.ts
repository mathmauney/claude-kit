/** What a session is doing, as the board shows it. */
export type Status =
  | 'working'
  | 'approval'
  | 'question'
  | 'done'
  | 'idle'
  | 'ended'

/** One session's file in the shared board folder. */
export type Entry = {
  id: string
  label: string
  topic: string
  cwd: string
  /** The desktop app's id for the session (local_…), when the app runs it. */
  hostId?: string
  status: Status
  /** A short line: the tool awaiting approval, or the start of the answer. */
  detail: string
  /** When the status last changed, epoch ms. */
  since: number
  /** Last time the session wrote its file, epoch ms. */
  heartbeat: number
}

/** A row the board draws. */
export type BoardRow = Entry & { isSelf: boolean; isSeen: boolean }

declare module 'claude-code' {
  interface PluginState {
    'attention-board': { rows: Shaped<BoardRow[]> }
  }
}
