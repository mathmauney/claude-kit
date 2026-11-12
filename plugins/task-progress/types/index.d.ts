export type StepStatus = 'pending' | 'in_progress' | 'completed'

// One step of a session's task list. `id` is set for steps made by TaskCreate.
export type Step = { text: string; status: StepStatus; id?: string }

// What each session writes to its file in the shared folder.
export type Entry = {
  id: string
  label: string
  hostId?: string
  steps: Step[]
  // When the list last changed; a finished list drops off 10 minutes after.
  updated: number
  heartbeat: number
  isEnded?: boolean
}

export type Row = Entry & { isSelf: boolean }

declare module 'claude-code' {
  interface PluginState {
    'task-progress': { rows: Shaped<Row[]> }
  }
}
