/** What a session is doing, as other sessions see it. */
export type Status = 'working' | 'approval' | 'question' | 'idle' | 'ended'

/** One session's file in the shared board folder. */
export type Entry = {
  id: string
  /** The session's name in the desktop app's sidebar, else its folder's name. */
  label: string
  cwd: string
  /** The desktop app's id for the session (local_…), when the app runs it. */
  hostId?: string
  status: Status
  /** A short line: the tool awaiting approval, or what the question is. */
  detail: string
  /** When the status last changed, epoch ms. */
  since: number
  /** Last time the session wrote its file, epoch ms. */
  heartbeat: number
}

/** A row the band draws. */
export type BoardRow = Entry & { isSelf: boolean }

declare module 'claude-code' {
  interface PluginState {
    'attention-board': { rows: Shaped<BoardRow[]> }
  }
}
