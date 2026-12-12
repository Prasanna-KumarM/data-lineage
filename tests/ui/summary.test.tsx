import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from '../../src/ui/src/App'
import { createApiClient, type ApiClient } from '../../src/ui/src/api/client'
import type { StepDetail, SummaryColumn, TableSummary } from '../../src/ui/src/api/types'
import { describeReal, realClient } from './helpers'

function show(client: ApiClient, hash: string) {
  cleanup()
  window.history.replaceState(null, '', hash)
  const user = userEvent.setup()
  render(<App client={client} />)
  return user
}

async function ids(objectName: string, sourceProject?: string) {
  const objects = await realClient().targets('SP_CLO')
  const object = objects.find((o) => o.object_name === objectName && (sourceProject === undefined || o.source_project === sourceProject))!
  return object.object_id
}

async function openTable(objectName: string, client: ApiClient = realClient()) {
  const objectId = await ids(objectName)
  const user = show(client, `#/summary/SP_CLO/${objectId}`)
  const table = await screen.findByRole('table')
  return { user, table, objectId }
}

const rowOf = (name: string) => screen.getByRole('button', { name, exact: true }).closest('tr') as HTMLTableRowElement
const textOf = (el: Element | null) => el?.textContent ?? ''

describeReal('summary landing page on the real SP_CLO lineage', () => {
  it('lists every target table with its column count', async () => {
    show(realClient(), '#/summary')
    const list = await screen.findByRole('list', { name: 'Target tables' })
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(5)
    expect(textOf(items[0])).toContain('AR_PAR_LOAN_EVENTS')
    expect(textOf(items[0])).toContain('46 columns')
    expect(textOf(items[0])).not.toContain('AR_CLO_EVENT_PROCESSING')
    expect((screen.getByLabelText('Project') as HTMLSelectElement).value).toBe('SP_CLO')
  })

  it('lists Aptitude targets once instead of listing intermediate roots as duplicate targets', async () => {
    show(realClient(), '#/summary')
    const list = await screen.findByRole('list', { name: 'Target tables' })
    const events = within(list).getAllByRole('listitem').map(textOf).filter((t) => t.includes('PAR_UNPROCESSED_EVENTS'))
    expect(events).toHaveLength(1)
    expect(events[0]).toContain('35 columns')
  })

  it('narrows the list as the user types, ignoring case', async () => {
    const user = show(realClient(), '#/summary')
    const box = await screen.findByLabelText('Search target tables')
    await within(await screen.findByRole('list', { name: 'Target tables' })).findAllByRole('listitem')

    await user.type(box, 'gfrs')
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Target tables' })).getAllByRole('listitem')).toHaveLength(1))
    expect(textOf(screen.getByRole('list', { name: 'Target tables' }))).toContain('PAR_GFRS_CLO_TRADES')

    await user.clear(box)
    await user.type(box, 'LOAN')
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Target tables' })).getAllByRole('listitem')).toHaveLength(2))

    await user.clear(box)
    await user.type(box, 'no_such_table')
    expect(await screen.findByText('No target tables match.')).toBeTruthy()

    await user.clear(box)
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Target tables' })).getAllByRole('listitem')).toHaveLength(5))
  })

  it('opens a table from the list and can return to the list', async () => {
    const user = show(realClient(), '#/summary')
    const list = await screen.findByRole('list', { name: 'Target tables' })
    await user.click(within(list).getByRole('button', { name: /AR_PAR_LOAN_EVENTS/ }))
    await screen.findByRole('table')
    const objectId = await ids('AR_PAR_LOAN_EVENTS')
    expect(window.location.hash).toBe(`#/summary/SP_CLO/${objectId}`)
    expect(screen.getByRole('heading', { name: /AR_PAR_LOAN_EVENTS/ })).toBeTruthy()
    expect(document.body.textContent).toContain('46 columns · 46 with lineage')
    expect(document.body.textContent).not.toContain('AR_CLO_EVENT_PROCESSING')

    await user.click(screen.getByRole('link', { name: '← All target tables' }))
    expect(await screen.findByRole('list', { name: 'Target tables' })).toBeTruthy()
    expect(window.location.hash).toBe('#/summary/SP_CLO')
  })

  it('shows an error for a table that is not in the data', async () => {
    show(realClient(), '#/summary/SP_CLO/OBJ_nope')
    expect((await screen.findByRole('alert')).textContent).toContain('Unknown target object')
  })

  it('reports a failed load and recovers on Retry', async () => {
    let fail = true
    const flaky: typeof fetch = (input, init) =>
      fail && String(input).includes('/summary')
        ? Promise.resolve(new Response(JSON.stringify({ error: { code: 'DATABASE_UNAVAILABLE', message: 'The lineage database is unavailable.' } }), { status: 503 }))
        : fetch(input, init)
    const objectId = await ids('CM_PAR_LOAN_TRADES')
    const user = show(realClient({ fetchImpl: flaky }), `#/summary/SP_CLO/${objectId}`)
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('The lineage database is unavailable.')
    fail = false
    await user.click(within(alert).getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('table')).toBeTruthy()
  })
})

describeReal('table summary on the real SP_CLO lineage', () => {
  it('is a three-column table: column, paths, ultimate sources', async () => {
    const { table } = await openTable('CM_PAR_LOAN_TRADES')
    const headers = within(table).getAllByRole('columnheader').map(textOf)
    expect(headers[0]).toBe('Column')
    expect(headers[1]).toContain('Paths')
    expect(headers[2]).toContain('Ultimate sources')
    expect(within(table).getAllByRole('row')).toHaveLength(1 + 26)
  })

  it('shows counts and hop ranges, with the ultimate sources open and the paths collapsed', async () => {
    await openTable('CM_PAR_LOAN_TRADES')
    const row = rowOf('FDK_MT')
    const paths = within(row).getByRole('button', { name: 'Paths of FDK_MT' })
    const sources = within(row).getByRole('button', { name: 'Ultimate sources of FDK_MT' })
    expect(textOf(paths)).toContain('3 paths · 4 hops')
    expect(textOf(sources)).toContain('3 sources')
    expect(paths.getAttribute('aria-expanded')).toBe('false')
    expect(sources.getAttribute('aria-expanded')).toBe('true')
    expect(screen.queryAllByRole('list', { name: /^Paths of/ })).toHaveLength(0)
    expect(screen.getAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(26)
  })

  it('expands to one line per ultimate source with its hop count and route', async () => {
    const { user } = await openTable('CM_PAR_LOAN_TRADES')
    const row = rowOf('FDK_MT')
    await user.click(within(row).getByRole('button', { name: 'Paths of FDK_MT' }))
    const list = within(row).getByRole('list', { name: 'Paths of FDK_MT' })
    const lines = within(list).getAllByRole('listitem')
    expect(lines).toHaveLength(3)
    for (const line of lines) {
      expect(line.querySelector('.hops-badge')?.textContent).toBe('4 hops')
      expect(textOf(line)).not.toContain('routes')
    }
    expect(textOf(lines[0].querySelector('.route'))).toBe(
      'FDK_MT ← CM_CLO_OFFER.e_fdk_mt ← FSD_FO_DESKS.FDK_MT ← (Lookup) ← CM_CLO_OFFER.e_bok_code ← CM_CLO_OFFER.OFR_HTCS_BOOK_CODE',
    )
    expect(lines[0].querySelector('.route-node[title]')?.getAttribute('title')).toContain('CM_CLO_OFR')

    await user.click(within(row).getByRole('button', { name: 'Paths of FDK_MT' }))
    expect(within(row).queryByRole('list', { name: 'Paths of FDK_MT' })).toBeNull()
  })

  it('lists the ultimate sources with their kind, and collapses them on request', async () => {
    const { user } = await openTable('CM_PAR_LOAN_TRADES')
    const row = rowOf('FDK_MT')
    const items = within(within(row).getByRole('list', { name: 'Ultimate sources of FDK_MT' })).getAllByRole('listitem')
    expect(items.map((i) => i.querySelector('.source-name')?.textContent)).toEqual([
      'CM_CLO_OFFER.OFR_HTCS_BOOK_CODE',
      'CM_CLO_OFFER.OFR_HTC_BOOK_CODE',
      'CM_CLO_OFFER.OFR_HTS_BOOK_CODE',
    ])
    expect(items.every((i) => i.querySelector('.badge.kind-column')?.textContent === 'Column')).toBe(true)
    await user.click(within(row).getByRole('button', { name: 'Ultimate sources of FDK_MT' }))
    expect(within(row).queryByRole('list', { name: 'Ultimate sources of FDK_MT' })).toBeNull()
  })

  it('shows CASE branches to one constant as separate sources with their conditions', async () => {
    await openTable('AR_PAR_LOAN_EVENTS')
    const row = rowOf('PDT_CODE')
    expect(textOf(within(row).getByRole('button', { name: 'Paths of PDT_CODE' }))).toContain('2 paths · 2 hops')
    const items = within(within(row).getByRole('list', { name: 'Ultimate sources of PDT_CODE' })).getAllByRole('listitem')
    expect(items).toHaveLength(2)
    expect(items.map((i) => i.querySelector('.expr-line code')?.textContent)).toEqual([
      'AEF_EVENT_CODE=="E011"',
      'ELSE',
    ])
    for (const item of items) {
      expect(item.querySelector('.badge.kind-constant')?.textContent).toBe('Constant')
      expect(textOf(item)).toContain('OUTPUT"OFFER"')
    }
    const flags = Array.from(row.querySelectorAll('.badge.flag')).map(textOf)
    expect(flags).toEqual(expect.arrayContaining(['Constant', 'CASE']))
  })

  it('marks constants, functions and not-persisted columns', async () => {
    await openTable('CM_PAR_LOAN_TRADES')
    const flagsOf = (name: string) => Array.from(rowOf(name).querySelectorAll('.badge.flag')).map(textOf)
    expect(flagsOf('TRADE_STATUS')).toContain('Constant')
    expect(flagsOf('PAR_TIMESTAMP')).toContain('Function')
    expect(flagsOf('END_DATE')).toEqual(expect.arrayContaining(['Not persisted', 'Inferred']))
    expect(flagsOf('FDK_MT')).toEqual([])

    expect(rowOf('END_DATE').querySelector('.badge.kind-not_persisted')?.textContent).toBe('Not persisted')
    expect(rowOf('PAR_TIMESTAMP').querySelector('.badge.kind-function')?.textContent).toBe('Function')
  })

  it('counts a direct mapping as one hop', async () => {
    await openTable('PAR_GFRS_CLO_TRADES')
    const row = rowOf('OFR_ACCEPTANCE_DATE')
    expect(textOf(within(row).getByRole('button', { name: 'Paths of OFR_ACCEPTANCE_DATE' }))).toContain('1 path · 1 hop')
    expect(textOf(within(row).getByRole('button', { name: 'Ultimate sources of OFR_ACCEPTANCE_DATE' }))).toContain('1 source')
  })

  it('expands and collapses everything at once', async () => {
    const { user, table } = await openTable('CM_PAR_LOAN_TRADES')
    await user.click(screen.getByRole('button', { name: 'Expand all' }))
    expect(within(table).getAllByRole('list', { name: /^Paths of/ })).toHaveLength(26)
    expect(within(table).getAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(26)
    await user.click(screen.getByRole('button', { name: 'Collapse all' }))
    expect(within(table).queryAllByRole('list', { name: /^Paths of/ })).toHaveLength(0)
    expect(within(table).queryAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(0)
  })

  it('expands and collapses the paths and sources columns independently', async () => {
    const { user, table } = await openTable('CM_PAR_LOAN_TRADES')
    // Initial state: paths collapsed, sources open.
    expect(within(table).queryAllByRole('list', { name: /^Paths of/ })).toHaveLength(0)
    expect(within(table).getAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(26)

    // Paths toggle affects only the paths column.
    await user.click(screen.getByRole('button', { name: 'Expand paths column' }))
    expect(within(table).getAllByRole('list', { name: /^Paths of/ })).toHaveLength(26)
    expect(within(table).getAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(26)
    await user.click(screen.getByRole('button', { name: 'Collapse paths column' }))
    expect(within(table).queryAllByRole('list', { name: /^Paths of/ })).toHaveLength(0)
    expect(within(table).getAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(26)

    // Sources toggle affects only the sources column.
    await user.click(screen.getByRole('button', { name: 'Collapse sources column' }))
    expect(within(table).queryAllByRole('list', { name: /^Paths of/ })).toHaveLength(0)
    expect(within(table).queryAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Expand sources column' }))
    expect(within(table).getAllByRole('list', { name: /^Ultimate sources of/ })).toHaveLength(26)
  })

  it('filters columns by name and says how many are shown', async () => {
    const { user, table } = await openTable('CM_PAR_LOAN_TRADES')
    await user.type(screen.getByLabelText('Filter columns'), 'date')
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.length).toBeGreaterThan(1)
    expect(rows.length).toBeLessThan(26)
    expect(rows.every((r) => textOf(r.querySelector('th')).toLowerCase().includes('date'))).toBe(true)
    expect(document.body.textContent).toContain(`Showing ${rows.length} of 26 columns`)

    await user.clear(screen.getByLabelText('Filter columns'))
    await user.type(screen.getByLabelText('Filter columns'), 'zzz')
    expect(await screen.findByText('No column matches the filter.')).toBeTruthy()
  })

  it('sorts by hops and by number of sources', async () => {
    const objectId = await ids('CM_PAR_LOAN_TRADES')
    const summary = await realClient().tableSummary('SP_CLO', objectId)
    const order = (key: (c: SummaryColumn) => number) =>
      [...summary.columns].sort((a, b) => key(b) - key(a) || a.column_name.localeCompare(b.column_name)).map((c) => c.column_name)
    const { user, table } = await openTable('CM_PAR_LOAN_TRADES')
    const shown = () => within(table).getAllByRole('row').slice(1).map((r) => textOf(r.querySelector('th button')))

    await user.selectOptions(screen.getByLabelText('Sort by'), 'hops')
    expect(shown()).toEqual(order((c) => c.hops_max ?? -1))
    await user.selectOptions(screen.getByLabelText('Sort by'), 'sources')
    expect(shown()).toEqual(order((c) => c.source_count))
    await user.selectOptions(screen.getByLabelText('Sort by'), 'name')
    expect(shown()).toEqual(summary.columns.map((c) => c.column_name))
  })

  it('shows exactly the numbers the API returns for every column', async () => {
    const objectId = await ids('CM_PAR_LOAN_TRADES')
    const summary = await realClient().tableSummary('SP_CLO', objectId)
    await openTable('CM_PAR_LOAN_TRADES')
    for (const column of summary.columns) {
      const row = rowOf(column.column_name)
      const hops = column.hops_min === column.hops_max ? `${column.hops_min} ${column.hops_min === 1 ? 'hop' : 'hops'}` : `${column.hops_min}–${column.hops_max} hops`
      const pathCount = column.sources.reduce((total, source) => total + source.route_count, 0)
      const paths = `${pathCount} ${pathCount === 1 ? 'path' : 'paths'} · ${hops}`
      expect(textOf(within(row).getByRole('button', { name: `Paths of ${column.column_name}` }))).toContain(paths)
      expect(textOf(within(row).getByRole('button', { name: `Ultimate sources of ${column.column_name}` }))).toContain(
        `${column.source_count} ${column.source_count === 1 ? 'source' : 'sources'}`,
      )
    }
  })
})

describeReal('moving between the summary and the walkthrough', () => {
  async function openFdkMt() {
    const { user, objectId } = await openTable('CM_PAR_LOAN_TRADES')
    const summary = await realClient().tableSummary('SP_CLO', objectId)
    const column = summary.columns.find((c) => c.column_name === 'FDK_MT')!
    await user.click(screen.getByRole('button', { name: 'FDK_MT', exact: true }))
    await screen.findByRole('region', { name: 'Lineage session' })
    return { user, objectId, columnId: column.column_id }
  }

  it('opens the walkthrough with the table and column already chosen', async () => {
    const { objectId, columnId } = await openFdkMt()
    expect(window.location.hash).toBe(`#/lineage/SP_CLO/${objectId}/${columnId}`)
    await waitFor(() => expect((screen.getByLabelText('Project') as HTMLSelectElement).value).toBe('SP_CLO'))
    await waitFor(() => expect((screen.getByLabelText('Target Object') as HTMLSelectElement).value).toBe(objectId))
    await waitFor(() => expect((screen.getByLabelText('Target Column') as HTMLSelectElement).value).toBe(columnId))
    const target = screen.getByRole('region', { name: 'Target' })
    await waitFor(() => expect(textOf(target)).toContain('FDK_MT'))
    expect(textOf(target)).toContain('CM_PAR_LOAN_TRADES')
    const choices = screen.getByRole('region', { name: 'Upstream choices' })
    await waitFor(() => expect(within(within(choices).getByRole('list', { name: 'Upstream mappings' })).getAllByRole('listitem')).toHaveLength(1))
  })

  it('goes back to the same table from the walkthrough', async () => {
    const { user, objectId } = await openFdkMt()
    const link = screen.getByRole('link', { name: '← Back to summary' })
    expect(link.getAttribute('href')).toBe(`#/summary/SP_CLO/${objectId}`)
    await user.click(link)
    expect(await screen.findByRole('table')).toBeTruthy()
    expect(screen.getByRole('heading', { name: /CM_PAR_LOAN_TRADES/ })).toBeTruthy()
  })

  it('supports the browser Back button', async () => {
    await openFdkMt()
    window.history.back()
    expect(await screen.findByRole('table')).toBeTruthy()
    expect(window.location.hash).toMatch(/^#\/summary\/SP_CLO\//)
  })

  it('keeps the address in step with the selectors without restarting the walk', async () => {
    const { user, objectId } = await openFdkMt()
    const choices = screen.getByRole('region', { name: 'Upstream choices' })
    await waitFor(() => expect(within(choices).getAllByRole('listitem').length).toBeGreaterThan(0))
    const summary = await realClient().tableSummary('SP_CLO', objectId)
    const mde = summary.columns.find((c) => c.column_name === 'MDE_CODE')!

    await user.selectOptions(screen.getByLabelText('Target Column'), 'MDE_CODE')
    await waitFor(() => expect(window.location.hash).toBe(`#/lineage/SP_CLO/${objectId}/${mde.column_id}`))
    await waitFor(() => expect(textOf(screen.getByRole('region', { name: 'Target' }))).toContain('MDE_CODE'))
  })

  it('opens a shared address straight into the walkthrough', async () => {
    const objectId = await ids('AR_PAR_LOAN_EVENTS')
    const summary = await realClient().tableSummary('SP_CLO', objectId)
    const column = summary.columns.find((c) => c.column_name === 'MDE_CODE')!
    show(realClient(), `#/lineage/SP_CLO/${objectId}/${column.column_id}`)
    await screen.findByRole('region', { name: 'Lineage session' })
    expect(textOf(screen.getByRole('region', { name: 'Target' }))).toContain('MDE_CODE')
    await waitFor(() => expect((screen.getByLabelText('Target Column') as HTMLSelectElement).value).toBe(column.column_id))
  })

  it('explains an address that no longer matches the data', async () => {
    show(realClient(), '#/lineage/SP_CLO/OBJ_nope/COL_nope')
    await waitFor(() =>
      expect(screen.getAllByRole('alert').map(textOf).join(' ')).toContain('not in the current lineage data'),
    )
  })

  it('has navigation between the two pages', async () => {
    const user = show(realClient(), '#/summary')
    const nav = screen.getByRole('navigation', { name: 'Pages' })
    expect(within(nav).getByRole('link', { name: 'Summary' }).getAttribute('aria-current')).toBe('page')
    await user.click(within(nav).getByRole('link', { name: 'Walkthrough' }))
    expect(await screen.findByLabelText('Target Object')).toBeTruthy()
    expect(within(nav).getByRole('link', { name: 'Walkthrough' }).getAttribute('aria-current')).toBe('page')
    await user.click(within(nav).getByRole('link', { name: 'Summary' }))
    expect(await screen.findByLabelText('Search target tables')).toBeTruthy()
  })
})

describe('summary page with a scripted client', () => {
  const column = (overrides: Partial<SummaryColumn>): SummaryColumn => ({
    column_id: 'c', column_name: 'C', has_lineage: true, source_count: 1, hops_min: 1, hops_max: 1,
    flags: { constant: false, function: false, not_persisted: false, case_branches: false, inferred: false },
    sources: [{
      terminal_id: 't', object_name: 'SRC', column_name: 'S', object_type: 'DataObject', kind: 'column',
      condition: null, result_expression: null, leaf_relation_types: ['EXPLICIT_INATTR'], hops_min: 1, hops_max: 1,
      route_count: 1, route: [{ endpoint: 'SRC.S', relation_type: 'EXPLICIT_INATTR', component_name: 'Comp' }],
    }],
    ...overrides,
  })
  const object = { object_id: 'o1', object_name: 'ORDERS', source_project: 'A', business_processes: [], column_count: 2 }
  const summary: TableSummary = {
    object,
    totals: { columns: 2, with_lineage: 1 },
    columns: [
      column({ column_id: 'a', column_name: 'ALL_GOOD' }),
      column({
        column_id: 'b', column_name: 'NO_LINEAGE', has_lineage: false, source_count: 0, hops_min: null, hops_max: null, sources: [],
      }),
    ],
  }
  const client = (projects = [{ project_name: 'A' }]): ApiClient => ({
    projects: async () => projects,
    targets: async () => [object],
    columns: async () => [],
    searchTargets: async () => [object],
    tableSummary: async () => summary,
    rootChoices: async () => ({ choices: [] }),
    upstream: async () => ({ choices: [] }),
    remainingDepth: async () => { throw new Error('unused') },
    stepDetail: async () => { throw new Error('unused') },
    ultimateSources: async (t) => ({ project: t.project, object_id: t.objectId, column_id: t.columnId, step_id: null, terminal_sources: [] }),
  })

  it('shows two two-hop paths to one ultimate source', async () => {
    const [source] = column({}).sources
    const paths = ['ARRANGEMENTS.C', 'BALANCES.C'].map((endpoint) => ({
      route: [{ ...source.route[0], endpoint }, ...source.route],
    }))
    const both = column({ paths, hops_min: 2, hops_max: 2, sources: [{ ...source, route_count: 2 }] })
    const user = show({ ...client(), tableSummary: async () => ({ ...summary, columns: [both] }) }, '#/summary/A/o1')
    const disclosure = await screen.findByRole('button', { name: 'Paths of C' })
    expect(textOf(disclosure)).toContain('2 paths · 2 hops')
    expect(textOf(screen.getByRole('button', { name: 'Ultimate sources of C' }))).toContain('1 source')
    await user.click(disclosure)
    const list = screen.getByRole('list', { name: 'Paths of C' })
    expect(within(list).getAllByRole('listitem').map(textOf)).toEqual([
      '2 hopsC ← ARRANGEMENTS.C ← SRC.S', '2 hopsC ← BALANCES.C ← SRC.S',
    ])
  })

  it.each([false, true])('shows source-specific FPL columns and statuses in Summary Details (normalized: %s)', async (normalized) => {
    const [source] = column({}).sources
    const detail: StepDetail = {
      step_id: 'step', path_id: 'path', lineage_level: 0, hop_count: 1, relation_id: 'relation', relation_type: 'EXPLICIT_INATTR',
      source: { object_id: 'source', object_name: 'SRC', object_type: 'DataObject', column_id: 'source-column', column_name: 'S' },
      target: { object_id: 'target', object_name: 'ORDERS', object_type: 'DataObject', column_id: 'target-column', column_name: 'C' },
      component: { component_id: null, component_name: 'Mapping', component_type: null },
      business_process: { business_process_id: null, business_process_name: 'Process' },
      confidence: { confidence_class: 'Explicit', reason_code: null, reason: null },
      traversal_path: null, expression_id: null, driving_expression: null, result_expression: null,
      dependencies: [], persistence: null, step_ids: ['step'],
      fpl_source_feeds: [
        { par_source: 'TIP', par_table_name: 'SRC', par_processing_unit: 1, delivery_set: 'TIP_AMS_EOD',
          portal_view_name: 'VIEW', fpl_table_name: null, fpl_table_version: null, source_file_name: null,
          match_status: 'UNSUPPORTED_VIEW', fpl_interface_id: 'IFACE-1' },
        { par_source: 'OTHER', par_table_name: 'SRC', par_processing_unit: 1, delivery_set: 'OTHER_EOD',
          portal_view_name: 'OTHER_VIEW', fpl_table_name: 'OTHER_TABLE', fpl_table_version: null, source_file_name: null,
          match_status: 'UNMATCHED' },
      ],
      fpl_source_column_mappings: [
        { mapping_id: 'one', par_source: 'TIP', par_table_name: 'SRC', par_processing_unit: 1, delivery_set: 'TIP_AMS_EOD', portal_view_name: 'VIEW',
          fpl_source_table: 'schema.fpl_table_5@db', fpl_table_name: 'FPL_TABLE', fpl_table_version: '5', source_file_name: 'AM_.*\\.txt', fpl_source_column: 'source_a', expression: 'source_a',
          mapping_kind: 'DIRECT', mapping_status: 'MATCHED', branch_index: 1, output_ordinal: 1 },
        { mapping_id: 'two', par_source: 'TIP', par_table_name: 'SRC', par_processing_unit: 1, delivery_set: 'TIP_AMS_EOD', portal_view_name: 'VIEW',
          fpl_source_table: 'schema.other_branch_2@db', fpl_table_name: 'OTHER_BRANCH', fpl_table_version: '2', source_file_name: 'BRANCH_.*\\.txt', fpl_source_column: 'source_b', expression: 'UPPER(source_b)',
          mapping_kind: 'EXPRESSION', mapping_status: 'MATCHED', branch_index: 2, output_ordinal: 1 },
        { mapping_id: 'four', par_source: 'TIP', par_table_name: 'SRC', par_processing_unit: 1, delivery_set: 'TIP_AMS_EOD', portal_view_name: 'VIEW',
          fpl_source_table: 'schema.branch_three_1@db', fpl_table_name: 'BRANCH_THREE', fpl_table_version: '1', fpl_source_column: 'source_c', expression: 'source_c',
          mapping_kind: 'DIRECT', mapping_status: 'MATCHED', branch_index: 3, output_ordinal: 1 },
        { mapping_id: 'five', par_source: 'TIP', par_table_name: 'SRC', par_processing_unit: 1, delivery_set: 'TIP_AMS_EOD', portal_view_name: 'VIEW',
          fpl_source_table: 'schema.branch_four_4@db', fpl_table_name: 'BRANCH_FOUR', fpl_table_version: '4', fpl_source_column: 'source_d', expression: 'source_d',
          mapping_kind: 'DIRECT', mapping_status: 'MATCHED', branch_index: 4, output_ordinal: 1 },
        { mapping_id: 'three', par_source: 'TIP', par_table_name: 'SRC', par_processing_unit: 2, delivery_set: null, portal_view_name: 'VIEW2',
          fpl_source_table: null, fpl_source_column: null, expression: null,
          mapping_kind: null, mapping_status: 'UNRESOLVED', branch_index: null, output_ordinal: null },
      ],
    }
    if (normalized) {
      const [feed, other] = detail.fpl_source_feeds!
      detail.fpl_source_feeds = [
        ...[1, 2, 3, 4].map((sourceId) => ({ ...feed, fpl_loader_mapping_id: 9, fpl_source_mapping_id: sourceId })),
        other,
      ]
      detail.fpl_source_column_mappings = detail.fpl_source_column_mappings!.map((mapping, index) => (
        index < 4 ? { ...mapping, fpl_loader_mapping_id: 9, fpl_source_mapping_id: index + 1 } : mapping
      ))
    }
    const user = show({
      ...client(),
      tableSummary: async () => ({ ...summary, columns: [column({ sources: [{ ...source, leaf_step_id: 'step' }] })] }),
      stepDetail: async () => detail,
    }, '#/summary/A/o1')
    await user.click(await screen.findByRole('button', { name: 'Details for SRC.S' }))
    const drawer = await screen.findByRole('dialog', { name: 'Mapping details' })
    const feeds = await within(drawer).findByRole('region', { name: 'FPL details' })
    expect(within(drawer).queryByRole('region', { name: 'FPL column mappings' })).toBeNull()
    expect(within(drawer).queryByRole('region', { name: 'FPL source feeds' })).toBeNull()
    const table = within(feeds).getByRole('table')
    expect(within(table).getAllByRole('columnheader').map(textOf)).toEqual([
      'FPL interface ID', 'FPL table', 'Version', 'FPL column', 'Input file pattern',
    ])
    const entries = within(table).getAllByRole('row').slice(1)
    expect(entries).toHaveLength(6)
    expect(entries[0].textContent).toContain('TIP_AMS_EOD')
    expect(entries[0].textContent).toContain('FPL_TABLE')
    expect(entries[0].textContent).toContain('UNSUPPORTED_VIEW')
    expect(entries[0].textContent).not.toContain('IFACE-1')
    expect(entries[0].textContent).toContain('AM_.*\\.txt')
    expect(entries[0].textContent).toContain('source_a')
    expect(entries[0].textContent).toContain('DIRECT')
    expect(entries[0].textContent).not.toContain('source_b')
    expect(entries[1].textContent).toContain('OTHER_BRANCH')
    expect(entries[1].textContent).toContain('source_b')
    expect(entries[1].textContent).toContain('BRANCH_.*\\.txt')
    expect(entries[1].textContent).not.toContain('AM_.*\\.txt')
    expect(entries[1].textContent).toContain('Expression: UPPER(source_b)')
    expect(entries[2].textContent).toContain('BRANCH_THREE')
    expect(entries[2].textContent).toContain('Not available')
    expect(entries[2].textContent).not.toContain('AM_.*\\.txt')
    expect(entries[3].textContent).toContain('BRANCH_FOUR')
    expect(entries[3].textContent).toContain('source_d')
    expect(entries[4].textContent).toContain('OTHER_EOD')
    expect(entries[4].textContent).not.toContain('source_a')
    expect(entries[4].textContent).not.toContain('source_b')
    expect(entries[4].textContent).toContain('UNMATCHED')
    expect(entries[5].textContent).toContain('Processing unit 2')
    expect(entries[5].textContent).toContain('UNRESOLVED')
    expect(entries[5].textContent).toContain('Not available')
  })

  it('marks lookup value and driver in the path, and can hide the driver side', async () => {
    const [source] = column({}).sources
    const route = [
      { endpoint: 'FSD_SUPER_PROFITCENTERS.CODE', relation_type: 'EXPLICIT_PATHFROM_PATHTO', component_name: null },
      { endpoint: 'CM_TIP_MASTER.BOOK_CODE', relation_type: 'ENRICHMENT_LOOKUP', component_name: null },
    ]
    const lookupColumn = column({
      paths: [{ route }],
      hops_min: 2,
      hops_max: 2,
      sources: [{ ...source, route, hops_min: 2, hops_max: 2 }],
    })
    const user = show({
      ...client(),
      summaryExportUrl: createApiClient({ sessionId: 'test' }).summaryExportUrl,
      tableSummary: async () => ({ ...summary, columns: [lookupColumn] }),
    }, '#/summary/A/o1')
    await user.click(await screen.findByRole('button', { name: 'Paths of C' }))

    const list = screen.getByRole('list', { name: 'Paths of C' })
    expect(screen.getByRole('checkbox', { name: 'Show lookup drivers' }).getAttribute('checked')).not.toBeNull()
    expect(textOf(list)).toContain('FSD_SUPER_PROFITCENTERS.CODE ← (Lookup) ← CM_TIP_MASTER.BOOK_CODE')
    expect(within(list).getByText('FSD_SUPER_PROFITCENTERS.CODE').className).toContain('route-source')
    expect(within(list).getByText('CM_TIP_MASTER.BOOK_CODE').className).toContain('route-driver')
    expect(screen.getByRole('link', { name: 'Download Excel' }).getAttribute('href')).toBe(
      '/targets/o1/export.xlsx?project=A&show_lookup_drivers=true',
    )

    await user.click(screen.getByRole('checkbox', { name: 'Show lookup drivers' }))
    expect(textOf(list)).toContain('FSD_SUPER_PROFITCENTERS.CODE')
    expect(textOf(list)).not.toContain('CM_TIP_MASTER.BOOK_CODE')
    expect(textOf(list)).not.toContain('(Lookup)')
    expect(within(list).getByText('FSD_SUPER_PROFITCENTERS.CODE').className).toContain('route-source')
    expect(screen.getByRole('link', { name: 'Download Excel' }).getAttribute('href')).toBe(
      '/targets/o1/export.xlsx?project=A&show_lookup_drivers=false',
    )

    await user.click(screen.getByRole('checkbox', { name: 'Show lookup drivers' }))
    expect(screen.getByRole('link', { name: 'Download Excel' }).getAttribute('href')).toContain('show_lookup_drivers=true')
  })

  it('lists a column without lineage and marks it', async () => {
    show(client(), '#/summary/A/o1')
    const table = await screen.findByRole('table')
    expect(document.body.textContent).toContain('2 columns · 1 with lineage')
    const row = within(table).getByRole('button', { name: 'NO_LINEAGE' }).closest('tr')!
    expect(textOf(row)).toContain('No lineage')
    expect(textOf(row)).toContain('No lineage found')
    expect(textOf(row)).toContain('No sources')
    expect(within(row).queryByRole('button', { name: /^Paths of/ })).toBeNull()
    expect(within(table).getByRole('button', { name: 'Paths of ALL_GOOD' })).toBeTruthy()
  })

  it('asks for a project first when there are several', async () => {
    const user = show(client([{ project_name: 'A' }, { project_name: 'B' }]), '#/summary')
    const project = (await screen.findByLabelText('Project')) as HTMLSelectElement
    expect(screen.queryByLabelText('Search target tables')).toBeNull()
    await user.selectOptions(project, 'B')
    expect(await screen.findByLabelText('Search target tables')).toBeTruthy()
    expect(window.location.hash).toBe('#/summary/B')
  })
})

describeReal('ultimate source details on the summary page', () => {
  it('opens the detail drawer from a source row', async () => {
    const { user } = await openTable('AR_PAR_LOAN_EVENTS')
    const row = rowOf('MDE_CODE')
    const details = within(row).getAllByRole('button', { name: /^Details for / })[0]
    await user.click(details)
    const drawer = await screen.findByRole('dialog')
    expect(drawer.textContent).toContain('Mapping')
    await user.keyboard('{Escape}')
  })
})
