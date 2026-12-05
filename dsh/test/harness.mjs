/**
 * Minimal cordis-like context for driving the plugin in tests.
 *
 * Only the faces the plugin actually uses are implemented: `tools.register`,
 * `on`, `agents.get`, `logger`, `effect`, and `inject`.
 */
export function fakeContext({ agents = new Map(), onEvents = new Map() } = {}) {
  const tools = new Map()
  const hooks = []
  const effects = []
  const ctx = {
    logger: { info() {}, debug() {}, warn() {}, error() {} },
    tools: {
      register(definition) {
        tools.set(definition.name, definition)
        return () => tools.delete(definition.name)
      },
    },
    agents: {
      get(id) {
        return agents.get(String(id))
      },
    },
    on(event, listener) {
      onEvents.set(event, listener)
      hooks.push({ event, listener })
      return () => {
        const index = hooks.findIndex(item => item.listener === listener)
        if (index >= 0) hooks.splice(index, 1)
      }
    },
    effect(callback) {
      const dispose = callback()
      effects.push(dispose)
      return dispose
    },
    inject(_deps, callback) {
      callback(ctx)
      return () => {}
    },
  }
  return { ctx, tools, hooks, effects, agents }
}

/** A fake live agent: the header carries the lineage the plugin walks. */
export function fakeAgent(id, { parentSession, cwd = '/work' } = {}) {
  return {
    id,
    session: {
      id,
      header: {
        id,
        ...(parentSession ? { parentSession } : {}),
        cwd,
      },
    },
  }
}

/** A fake tool execution context handed to `ToolDefinition.execute`. */
export function fakeExec(agent, args = {}, { name = 'mu_ssh_exec', signal } = {}) {
  return {
    name,
    arguments: args,
    agent,
    signal: signal ?? new AbortController().signal,
    callId: 'call-1',
    rootCallId: 'call-1',
    deferContext() {},
    concludeTurn() {},
  }
}

export function toolNames(tools) {
  return [...tools.keys()].sort()
}

export function parseJson(text) {
  try {
    return JSON.parse(text)
  } catch (error) {
    throw new Error(`expected JSON tool output, got: ${String(text).slice(0, 300)}`)
  }
}
