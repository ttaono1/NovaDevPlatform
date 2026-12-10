export interface DraftAssertionItem {
  field: string
  operator: string
  expected: string
  enabled: boolean
}

export interface AssertionConflict {
  field: string
  operator: string
  oldExpected: string
  newExpected: string
}

const VALUE_FREE_OPS = new Set(['exists', 'not_exists', 'is_null', 'not_null', 'is_empty'])
const OPPOSITE_OP: Record<string, string> = { is_null: 'not_null', not_null: 'is_null' }
const OP_DISPLAY: Record<string, string> = { is_null: '为null', not_null: '非null' }

export function extractAssertionsFromResponse(
  httpStatus: number | undefined,
  bodyInput: any,
): DraftAssertionItem[] {
  const out: DraftAssertionItem[] = []
  if (httpStatus && httpStatus > 0) {
    out.push({ field: 'status_code', operator: 'eq', expected: String(httpStatus), enabled: true })
  }
  let obj: any = bodyInput
  if (typeof obj === 'string') {
    const trimmed = obj.trim()
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try {
        obj = JSON.parse(trimmed)
      } catch {
        obj = null
      }
    } else {
      obj = null
    }
  }
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
    return out
  }

  if (obj.code !== undefined && obj.code !== null) {
    out.push({ field: '$.code', operator: 'eq', expected: String(obj.code), enabled: true })
  }
  if (typeof obj.message === 'string' && obj.message.trim()) {
    out.push({
      field: '$.message',
      operator: 'contains',
      expected: obj.message.trim().slice(0, 40),
      enabled: true,
    })
  }

  const data = obj.data
  if (data === null && 'data' in obj && obj.code !== 200) {
    out.push({ field: '$.data', operator: 'is_null', expected: '', enabled: true })
  } else if (data !== undefined && data !== null) {
    out.push({ field: '$.data', operator: 'not_null', expected: '', enabled: true })
    if (Array.isArray(data)) {
      const first = data[0]
      if (first && typeof first === 'object' && !Array.isArray(first)) {
        for (const k of Object.keys(first).slice(0, 4)) {
          out.push({ field: `$.data[0].${k}`, operator: 'exists', expected: '', enabled: true })
        }
      }
    } else if (typeof data === 'object') {
      if (Array.isArray(data.list)) {
        out.push({ field: '$.data.list', operator: 'exists', expected: '', enabled: true })
        const first = data.list[0]
        if (first && typeof first === 'object' && !Array.isArray(first)) {
          for (const k of Object.keys(first).slice(0, 3)) {
            out.push({ field: `$.data.list[0].${k}`, operator: 'exists', expected: '', enabled: true })
          }
        }
      } else {
        for (const k of Object.keys(data).slice(0, 4)) {
          out.push({ field: `$.data.${k}`, operator: 'exists', expected: '', enabled: true })
        }
      }
    }
  }
  return out
}

export function diffAssertionsWithExisting(
  existing: DraftAssertionItem[],
  incoming: DraftAssertionItem[],
): {
  conflicts: AssertionConflict[]
  toAdd: DraftAssertionItem[]
} {
  const byKey = new Map<string, DraftAssertionItem>()
  const byField = new Map<string, DraftAssertionItem[]>()
  for (const a of existing) {
    byKey.set(`${a.field}::${a.operator}`, a)
    const list = byField.get(a.field) || []
    list.push(a)
    byField.set(a.field, list)
  }
  const conflicts: AssertionConflict[] = []
  const toAdd: DraftAssertionItem[] = []
  const seenIncoming = new Set<string>()

  for (const item of incoming) {
    const key = `${item.field}::${item.operator}`
    if (seenIncoming.has(key)) continue
    seenIncoming.add(key)

    const cur = byKey.get(key)
    if (cur) {
      if (!VALUE_FREE_OPS.has(item.operator) && String(cur.expected ?? '') !== String(item.expected ?? '')) {
        conflicts.push({
          field: item.field,
          operator: item.operator,
          oldExpected: String(cur.expected ?? ''),
          newExpected: String(item.expected ?? ''),
        })
      }
      continue
    }

    const oppOp = OPPOSITE_OP[item.operator]
    const oppCur = oppOp ? (byField.get(item.field) || []).find((a) => a.operator === oppOp) : undefined
    if (oppCur) {
      conflicts.push({
        field: item.field,
        operator: item.operator,
        oldExpected: OP_DISPLAY[oppCur.operator] || oppCur.operator,
        newExpected: OP_DISPLAY[item.operator] || item.operator,
      })
      continue
    }

    toAdd.push({ ...item })
  }
  return { conflicts, toAdd }
}

export function applyAssertionsMerge(
  existing: DraftAssertionItem[],
  incoming: DraftAssertionItem[],
  overwriteConflicts: boolean,
): { merged: DraftAssertionItem[]; added: number; updated: number } {
  const incomingMap = new Map<string, DraftAssertionItem>()
  const incomingByField = new Map<string, DraftAssertionItem[]>()
  for (const item of incoming) {
    incomingMap.set(`${item.field}::${item.operator}`, item)
    const list = incomingByField.get(item.field) || []
    list.push(item)
    incomingByField.set(item.field, list)
  }

  let updated = 0
  const next = existing.map((cur) => {
    const key = `${cur.field}::${cur.operator}`
    const inc = incomingMap.get(key)
    if (
      overwriteConflicts &&
      inc &&
      !VALUE_FREE_OPS.has(cur.operator) &&
      String(cur.expected ?? '') !== String(inc.expected ?? '')
    ) {
      updated += 1
      return { ...cur, expected: String(inc.expected ?? ''), enabled: true }
    }
    const oppOp = OPPOSITE_OP[cur.operator]
    const oppInc = oppOp ? (incomingByField.get(cur.field) || []).find((a) => a.operator === oppOp) : undefined
    if (overwriteConflicts && oppInc) {
      updated += 1
      return { ...cur, operator: oppInc.operator, expected: '', enabled: true }
    }
    return { ...cur }
  })

  const existingKeys = new Set(next.map((a) => `${a.field}::${a.operator}`))
  let added = 0
  for (const item of incoming) {
    const key = `${item.field}::${item.operator}`
    const oppOp = OPPOSITE_OP[item.operator]
    const hasOpp = oppOp ? existingKeys.has(`${item.field}::${oppOp}`) : false
    if (!existingKeys.has(key) && !hasOpp) {
      existingKeys.add(key)
      next.push({ ...item })
      added += 1
    }
  }
  return { merged: next, added, updated }
}
