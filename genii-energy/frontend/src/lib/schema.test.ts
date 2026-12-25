import { expect, it } from 'vitest'
import { chosen, defaults, names, plain, problems } from './schema'
import type { Schema } from './types'

const schema = {
  type: 'object', required: ['bus'],
  properties: {
    demand: { type: 'number', default: 100, minimum: 0, maximum: 200 }, count: { anyOf: [{ type: 'integer', exclusiveMinimum: 0 }, { type: 'null' }], default: null },
    start: { type: 'string', default: '2030-01-14', pattern: '^\\d{4}-\\d{2}-\\d{2}$' }, bus: { type: 'string' }, notes: { type: 'string', default: '' }, turbine: { $ref: '#/$defs/Turbine' },
  },
  $defs: { Turbine: { type: 'string', enum: ['a', 'b'] } },
} as unknown as Schema

it('sends only what was chosen, so that a record shows the choices', () => {
  expect(chosen(schema, { ...defaults(schema), demand: 80 })).toEqual({ demand: 80 })
  expect(chosen(schema, { ...defaults(schema), count: 4, stray: 1 })).toEqual({ count: 4 })
})
it('says in words what is wrong with a value', () => {
  expect(problems(schema, { ...defaults(schema), bus: 'x' })).toEqual({})
  const bad = problems(schema, { demand: 250, count: 1.5, start: 'soon', bus: '' })
  expect(bad.demand).toBe('At most 200')
  expect(bad.count).toBe('Needs a whole number')
  expect(bad.start).toContain('2030-01-14')
  expect(bad.bus).toBe('Needs a value')
})
it('resolves references and optional values', () => {
  expect(plain(schema.properties!.turbine, schema).enum).toEqual(['a', 'b'])
  expect(plain(schema.properties!.count, schema)).toMatchObject({ type: 'integer', optional: true, exclusiveMinimum: 0 })
})
it('offers components only where a field holds a name', () => {
  expect(names('network', 'distribution.daily', { type: 'string' } as Schema)).toEqual(['distribution_network'])
  expect(names('network', 'generation.dispatch', { type: 'boolean' } as Schema)).toBeNull()
})
