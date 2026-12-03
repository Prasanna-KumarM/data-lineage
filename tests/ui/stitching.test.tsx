import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import App from '../../src/ui/src/App'
import type { ApiClient } from '../../src/ui/src/api/client'
import type { ColumnGraph, GraphNode, StepDetail, TableSummary } from '../../src/ui/src/api/types'

const object = { object_id: 'target-object', object_name: 'PAR_ACCOUNTING_ENTRIES', source_project: 'GP_SHARED', business_processes: [], column_count: 1 }
const node = (node_id: string, object_name: string, column_name: string, role: GraphNode['role'], project: string, hop: number): GraphNode => ({
  node_id, object_name, column_name, role, project, object_type: 'DataObject',
  kind: role === 'source' ? 'column' : null, condition: null, result_expression: null, hops_min: hop, hops_max: hop,
})
const graph: ColumnGraph = {
  project: 'GP_CLO', object_id: object.object_id, column_id: 'target-column', has_lineage: true,
  stitching_enabled: true, stitched_projects: ['GP_CLO', 'SP_CLO'], warnings: [],
  nodes: [
    node('target', object.object_name, 'ALT_CONTRACT_REF', 'target', 'GP_CLO', 0),
    { ...node('stage', 'AR_PAR_LOAN_EVENTS', 'CONTRACT_ID', 'intermediate', 'GP_CLO', 1), bridge_project: 'SP_CLO', bridge_status: 'stitched' },
    node('middle', 'AR_CLO_ACCOUNTING_EVENTS', 'e_contract_id', 'intermediate', 'SP_CLO', 2),
    node('leaf', 'AR_CLO_ACCOUNTING_EVENTS', 'AEF_OFFER_ID', 'source', 'SP_CLO', 3),
  ],
  edges: ['stage', 'middle', 'leaf'].map((to_node, index) => ({
    edge_id: `edge-${index}`, from_node: ['target', 'stage', 'middle'][index], to_node,
    relation_id: `relation-${index}`, step_ids: [`step-${index}`], relation_type: 'EXPLICIT_INATTR',
    component_name: `Component ${index}`, condition: null, result_expression: null, hop: index + 1,
    project: index === 0 ? 'GP_CLO' : 'SP_CLO',
  })),
  totals: { nodes: 4, edges: 3, sources: 1, hops_max: 3 },
}
const route = graph.edges.map((edge) => {
  const endpoint = graph.nodes.find((entry) => entry.node_id === edge.to_node)!
  return {
    endpoint: `${endpoint.object_name}.${endpoint.column_name}`, relation_type: edge.relation_type,
    component_name: edge.component_name, project: edge.project,
    bridge_project: endpoint.bridge_project, bridge_status: endpoint.bridge_status,
  }
})
const summary: TableSummary = {
  object, totals: { columns: 1, with_lineage: 1 }, stitching_enabled: true,
  stitched_projects: ['GP_CLO', 'SP_CLO'], warnings: [],
  columns: [{
    column_id: 'target-column', column_name: 'ALT_CONTRACT_REF', has_lineage: true, source_count: 1,
    hops_min: 3, hops_max: 3,
    flags: { constant: false, function: false, not_persisted: false, case_branches: false, inferred: false },
    paths: [{ route }],
    sources: [{
      terminal_id: 'terminal', leaf_step_id: 'step-2', project: 'SP_CLO', object_name: 'AR_CLO_ACCOUNTING_EVENTS',
      column_name: 'AEF_OFFER_ID', object_type: 'DataObject', kind: 'column', condition: null, result_expression: null,
      leaf_relation_types: ['EXPLICIT_INATTR'], hops_min: 3, hops_max: 3, route_count: 1, route,
    }],
  }],
}

function show(hash: string, warnings: string[] = []) {
  cleanup()
  window.history.replaceState(null, '', hash)
  const owners: string[] = []
  const detail: StepDetail = {
    step_id: 'step-2', path_id: 'path', lineage_level: 1, hop_count: 2, relation_id: 'relation-2', relation_type: 'EXPLICIT_INATTR',
    source: { object_id: 'source', object_name: 'AR_CLO_ACCOUNTING_EVENTS', object_type: 'DataObject', column_id: 'source-column', column_name: 'AEF_OFFER_ID' },
    target: { object_id: 'middle', object_name: 'AR_CLO_ACCOUNTING_EVENTS', object_type: 'DataObject', column_id: 'middle-column', column_name: 'e_contract_id' },
    component: { component_id: null, component_name: 'Upstream component', component_type: null },
    business_process: { business_process_id: 'bp', business_process_name: 'AR_CLO_EVENT_PROCESSING' },
    confidence: { confidence_class: 'Explicit', reason_code: null, reason: null },
    traversal_path: null, expression_id: null, driving_expression: null, result_expression: null,
    dependencies: [], persistence: null, step_ids: ['step-2'],
  }
  const client: ApiClient = {
    projects: async () => [
      { project_name: 'GP_CLO', upstream_project: 'SP_CLO', bridge_tables: ['AR_PAR_LOAN_EVENTS'] },
      { project_name: 'SP_CLO' },
    ],
    targets: async () => [object], searchTargets: async () => [object],
    columns: async () => [{ column_id: 'target-column', column_name: 'ALT_CONTRACT_REF', has_lineage: true, column_position: null }],
    tableSummary: async () => ({ ...summary, warnings }), columnGraph: async () => ({ ...graph, warnings }),
    summaryExportUrl: (_project, _object, showDrivers) => `/stitched-export?show_lookup_drivers=${showDrivers}`,
    rootChoices: async () => ({ choices: [] }), upstream: async () => ({ choices: [] }),
    remainingDepth: async () => ({ step_id: 'step-2', is_terminal: true, remaining_hops_exact: 0, remaining_hops_min: 0, remaining_hops_max: 0 }),
    ultimateSources: async () => ({ project: 'GP_CLO', object_id: object.object_id, column_id: 'target-column', step_id: null, terminal_sources: [] }),
    continuations: async () => [{ project: 'GP_SHARED', object_id: 'shared', column_id: 'shared-column' }], stepDetail: async () => detail,
    forProject: (project) => ({ ...client, stepDetail: async () => { owners.push(project); return detail } }),
  }
  render(<App client={client} />)
  return { user: userEvent.setup(), owners }
}

it('shows staging in Summary, enables stitched Excel, and opens upstream-owned Details', async () => {
  const { user, owners } = show('#/summary/GP_CLO/target-object')
  await user.click(await screen.findByRole('button', { name: 'Paths of ALT_CONTRACT_REF' }))
  expect(screen.getByText('Staging · GP_CLO → SP_CLO')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Download Excel' }).getAttribute('href')).toBe('/stitched-export?show_lookup_drivers=true')
  await user.click(screen.getByRole('checkbox', { name: 'Show lookup drivers' }))
  expect(screen.getByRole('link', { name: 'Download Excel' }).getAttribute('href')).toBe('/stitched-export?show_lookup_drivers=false')
  await user.click(screen.getByRole('button', { name: 'Details for AR_CLO_ACCOUNTING_EVENTS.AEF_OFFER_ID' }))
  await within(await screen.findByRole('dialog')).findByRole('region', { name: 'Mapping' })
  expect(owners).toEqual(['SP_CLO'])
})

it('crosses the staging boundary in List view and keeps Details in the upstream project', async () => {
  const { user, owners } = show('#/lineage/GP_CLO/target-object/target-column')
  const walkthrough = await screen.findByRole('region', { name: 'Stitched list walkthrough' })
  expect(walkthrough.classList.contains('choices-panel')).toBe(true)
  expect(walkthrough.querySelector('.walk-bar')?.closest('.choices-scroll')).toBeNull()
  expect(walkthrough.querySelector('.stitched-current')?.closest('.choices-scroll')).toBeNull()
  expect(within(walkthrough).getByRole('list', { name: 'Upstream mappings' }).closest('.choices-scroll')).not.toBeNull()
  const fixedTarget = screen.getByRole('region', { name: 'Target', exact: true })
  const fixedSources = screen.getByRole('region', { name: 'Ultimate sources', exact: true })
  const targetText = fixedTarget.textContent
  expect(targetText).toContain('PAR_ACCOUNTING_ENTRIES')
  expect(targetText).toContain('ALT_CONTRACT_REF')
  expect(fixedSources.textContent).toContain('AR_CLO_ACCOUNTING_EVENTS.AEF_OFFER_ID')
  for (let hop = 0; hop < 3; hop += 1) {
    await user.click(within(walkthrough).getByRole('button', { name: /^Next/ }))
    expect(screen.getByRole('region', { name: 'Target', exact: true }).textContent).toBe(targetText)
    expect(screen.getByRole('region', { name: 'Ultimate sources', exact: true }).textContent).toContain('AEF_OFFER_ID')
  }
  expect(within(walkthrough).getByRole('button', { name: /^Next/ }).hasAttribute('disabled')).toBe(true)
  expect(within(walkthrough).queryByRole('button', { name: /Track in/ })).toBeNull()
  await user.click(within(walkthrough).getByRole('button', { name: 'Full details' }))
  await within(await screen.findByRole('dialog')).findByRole('region', { name: 'Mapping' })
  expect(owners).toEqual(['SP_CLO'])
  await user.click(screen.getByRole('button', { name: 'Close details', exact: true }))
  await user.click(within(fixedSources).getByRole('button', { name: 'Details for AR_CLO_ACCOUNTING_EVENTS.AEF_OFFER_ID' }))
  await within(await screen.findByRole('dialog')).findByRole('region', { name: 'Mapping' })
  expect(owners).toEqual(['SP_CLO', 'SP_CLO'])
})

it('shows unresolved bridge warnings without silently hiding the problem', async () => {
  show('#/summary/GP_CLO/target-object', ['Bridge SP_CLO.AR_PAR_LOAN_EVENTS.CONTRACT_ID is ambiguous.'])
  const warnings = await screen.findByRole('list', { name: 'Stitching warnings' })
  expect(warnings.textContent).toContain('ambiguous')
})