import { useEffect, useRef } from 'react'
import { ApiError, type ApiClient } from '../api/client'
import type { Endpoint, FPLSourceColumnMapping, FPLSourceFeed, StepDetail } from '../api/types'
import { useAsync } from '../hooks/useAsync'
import { ConfidenceBadge, RelationBadge } from './Badges'

interface Props {
  client: ApiClient
  stepId: string
  developer: boolean
  onDeveloperChange: (value: boolean) => void
  onClose: () => void
  showFplColumnMappings?: boolean
}

const endpointText = (e: Endpoint) => `${e.object_name ?? '?'}.${e.column_name ?? '?'}`

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </>
  )
}

function feedKey(value: { par_source?: string | null; par_table_name?: string | null; par_processing_unit: number; fpl_loader_mapping_id?: number | null; fpl_source_mapping_id?: number | null }): string | null {
  if (value.fpl_loader_mapping_id != null) {
    return JSON.stringify(['normalized', value.fpl_loader_mapping_id, value.fpl_source_mapping_id ?? null])
  }
  return value.par_source && value.par_table_name
    ? JSON.stringify([value.par_source, value.par_table_name, value.par_processing_unit])
    : null
}

function FPLFeeds({ feeds, mappings }: { feeds: FPLSourceFeed[]; mappings: FPLSourceColumnMapping[] }) {
  const feedKeys = new Set(feeds.map(feedKey).filter((key) => key !== null))
  const unmatched = mappings.filter((mapping) => {
    const key = feedKey(mapping)
    return key === null || !feedKeys.has(key)
  })
  return (
    <section className="drawer-section" aria-label="FPL source feeds">
      <h3>FPL source feeds</h3>
      <ol className="fpl-feed-list">
        {feeds.map((feed, index) => {
          const key = feedKey(feed)
          const columns = key === null ? [] : mappings.filter((mapping) => feedKey(mapping) === key)
          return (
            <li key={key ?? `feed-${index}`}>
              <strong>{feed.delivery_set ?? `Processing unit ${feed.par_processing_unit}`}</strong>
              <dl className="fpl-feed-facts">
                <Row label="FPL table">{feed.fpl_table_name ?? 'Not available'}</Row>
                <Row label="FPL table version">{feed.fpl_table_version ?? 'Not available'}</Row>
                <Row label="FPL column">
                  {columns.length ? columns.map((mapping) => (
                    <span className="fpl-column-detail" key={mapping.mapping_id}>
                      {mapping.fpl_source_column ?? 'Not available'}
                      {' · '}{mapping.mapping_kind ? `${mapping.mapping_kind} · ` : ''}{mapping.mapping_status}
                      {mapping.branch_index !== null && ` · Branch ${mapping.branch_index}`}
                      {mapping.mapping_kind === 'EXPRESSION' && mapping.expression && (
                        <span className="fpl-column-detail">Expression: {mapping.expression}</span>
                      )}
                    </span>
                  )) : 'Not available'}
                </Row>
                <Row label="FPL interface ID">{feed.delivery_set ?? 'Not available'}</Row>
                <Row label="Input file pattern">{feed.source_file_name ?? 'Not available'}</Row>
                <Row label="Feed status">{feed.match_status}</Row>
              </dl>
            </li>
          )
        })}
        {unmatched.map((mapping) => (
          <li key={mapping.mapping_id}>
            <strong>{mapping.delivery_set ?? `Processing unit ${mapping.par_processing_unit}`}</strong>
            <dl className="fpl-feed-facts">
              <Row label="FPL table">{mapping.fpl_source_table ?? 'Not available'}</Row>
              <Row label="FPL table version">Not available</Row>
              <Row label="FPL column">{mapping.fpl_source_column ?? 'Not available'}</Row>
              <Row label="FPL interface ID">{mapping.delivery_set ?? 'Not available'}</Row>
              <Row label="Input file pattern">Not available</Row>
              <Row label="Mapping status">{mapping.mapping_kind ? `${mapping.mapping_kind} · ` : ''}{mapping.mapping_status}</Row>
              {mapping.branch_index !== null && <Row label="Branch">{mapping.branch_index}</Row>}
              {mapping.mapping_kind === 'EXPRESSION' && mapping.expression && <Row label="Expression">{mapping.expression}</Row>}
            </dl>
          </li>
        ))}
      </ol>
    </section>
  )
}

function FPLMappingDetails({ mappings }: { mappings: FPLSourceColumnMapping[] }) {
  if (!mappings.length) return <>Not available</>
  return mappings.map((mapping) => (
    <span className="fpl-column-detail" key={mapping.mapping_id}>
      {mapping.fpl_source_column ?? 'Not available'}
      <span className="fpl-table-meta">
        {mapping.mapping_kind ? `${mapping.mapping_kind} · ` : ''}{mapping.mapping_status}
        {mapping.branch_index !== null && ` · Branch ${mapping.branch_index}`}
      </span>
      {mapping.mapping_kind === 'EXPRESSION' && mapping.expression && (
        <span className="fpl-table-meta">Expression: {mapping.expression}</span>
      )}
    </span>
  ))
}

function FPLTableRow({ feed, mapping }: { feed?: FPLSourceFeed; mapping?: FPLSourceColumnMapping }) {
  const mappedTable = mapping?.fpl_table_name ?? mapping?.fpl_source_table
  const sameTable = !mappedTable || (feed?.fpl_table_name?.toUpperCase() === mappedTable.toUpperCase()
    && (!mapping?.fpl_table_version || feed?.fpl_table_version === mapping.fpl_table_version))
  const table = mappedTable ?? feed?.fpl_table_name
  const version = mapping?.fpl_table_version ?? (sameTable ? feed?.fpl_table_version : null)
  const filename = mapping?.source_file_name ?? (sameTable ? feed?.source_file_name : null)
  return (
    <tr>
      <td>
        {feed?.delivery_set ?? mapping?.delivery_set ?? 'Not available'}
        {!feed && mapping && <span className="fpl-table-meta">Processing unit {mapping.par_processing_unit}</span>}
      </td>
      <td>{table ?? 'Not available'}{feed && <span className="fpl-table-meta">Feed: {feed.match_status}</span>}</td>
      <td>{version ?? 'Not available'}</td>
      <td><FPLMappingDetails mappings={mapping ? [mapping] : []} /></td>
      <td>{filename ?? 'Not available'}</td>
    </tr>
  )
}

function FPLDetailsTable({ feeds, mappings }: { feeds: FPLSourceFeed[]; mappings: FPLSourceColumnMapping[] }) {
  const feedKeys = new Set(feeds.map(feedKey).filter((key) => key !== null))
  const unmatched = mappings.filter((mapping) => {
    const key = feedKey(mapping)
    return key === null || !feedKeys.has(key)
  })
  return (
    <section className="drawer-section" aria-label="FPL details">
      <h3>FPL details</h3>
      <div className="fpl-table-wrap" role="region" aria-label="FPL details table" tabIndex={0}>
        <table className="fpl-table">
          <thead>
            <tr>
              <th scope="col">FPL interface ID</th>
              <th scope="col">FPL table</th>
              <th scope="col">Version</th>
              <th scope="col">FPL column</th>
              <th scope="col">Input file pattern</th>
            </tr>
          </thead>
          <tbody>
            {feeds.map((feed, index) => {
              const key = feedKey(feed)
              const columns = key === null ? [] : mappings.filter((mapping) => feedKey(mapping) === key)
              return columns.length
                ? columns.map((mapping) => <FPLTableRow key={`${key}-${mapping.mapping_id}`} feed={feed} mapping={mapping} />)
                : <FPLTableRow key={key ?? `feed-${index}`} feed={feed} />
            })}
            {unmatched.map((mapping) => (
              <FPLTableRow key={mapping.mapping_id} mapping={mapping} />
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Body({ detail, developer, showFplColumnMappings }: { detail: StepDetail; developer: boolean; showFplColumnMappings: boolean }) {
  const hasExpression = Boolean(detail.expression_id || detail.driving_expression || detail.result_expression)
  const reason = detail.confidence.reason ?? detail.confidence.reason_code
  // A merged path has several components; name them all, not just the representative one.
  const contributors = detail.contributors ?? []
  const componentText =
    contributors.length > 1
      ? contributors.map((c) => c.component_name ?? 'No component').join(', ')
      : detail.component.component_name ?? '—'
  return (
    <>
      <section className="drawer-section" aria-label="Mapping">
        <h3>Mapping</h3>
        <p className="drawer-flow">
          <span className="drawer-endpoint">{endpointText(detail.source)}</span>
          <span aria-hidden="true"> → </span>
          <span className="drawer-endpoint">{endpointText(detail.target)}</span>
        </p>
        <p>
          <RelationBadge type={detail.relation_type} />
        </p>
        <dl className="facts">
          <Row label="Component">{componentText}</Row>
          <Row label="Business process">{detail.business_process.business_process_name ?? '—'}</Row>
          {detail.traversal_path && <Row label="Traversal path">{detail.traversal_path}</Row>}
        </dl>
      </section>

      {detail.source.business_description && (
        <section className="drawer-section" aria-label="Business descriptions">
          <h3>Business descriptions</h3>
          <h4 className="business-description-label">Source: {endpointText(detail.source)}</h4>
          <p className="business-description">{detail.source.business_description}</p>
        </section>
      )}

      {((detail.fpl_source_feeds?.length ?? 0) > 0 || (showFplColumnMappings && (detail.fpl_source_column_mappings?.length ?? 0) > 0)) && (
        showFplColumnMappings
          ? <FPLDetailsTable feeds={detail.fpl_source_feeds ?? []} mappings={detail.fpl_source_column_mappings ?? []} />
          : <FPLFeeds feeds={detail.fpl_source_feeds ?? []} mappings={[]} />
      )}

      <section className="drawer-section" aria-label="Confidence">
        <h3>Confidence</h3>
        <p>
          <ConfidenceBadge value={detail.confidence.confidence_class} />
        </p>
        {reason && <p className="drawer-reason">{reason}</p>}
      </section>

      {detail.persistence && (
        <section className="drawer-section" aria-label="Persistence">
          <h3>Persistence</h3>
          <p className="callout not-persisted">
            <strong>{detail.persistence.status}</strong>
            {(detail.persistence.reason ?? detail.persistence.reason_code) && (
              <span> · {detail.persistence.reason ?? detail.persistence.reason_code}</span>
            )}
          </p>
        </section>
      )}

      {hasExpression && (
        <section className="drawer-section" aria-label="Expression">
          <h3>Expression</h3>
          <div className="expr-block when">
            <span className="expr-tag when">EXPR</span>
            <code>{detail.driving_expression ?? '—'}</code>
          </div>
          <div className="expr-block value">
            <span className="expr-tag value">OUTPUT</span>
            <code>{detail.result_expression ?? '—'}</code>
          </div>
        </section>
      )}

      {detail.dependencies.length > 0 && (
        <section className="drawer-section" aria-label="Operands">
          <h3>Operands</h3>
          <ol className="operands">
            {detail.dependencies.map((d, i) => (
              <li key={`${d.operand_order}-${i}`}>
                {endpointText(d)}
                {d.object_type && <span className="card-meta"> · {d.object_type}</span>}
              </li>
            ))}
          </ol>
        </section>
      )}

      {(detail.contributors?.length ?? 0) > 1 && (
        <section className="drawer-section" aria-label="Contributing mappings">
          <h3>Contributing mappings</h3>
          <p className="card-meta">
            This path is populated by {detail.contributors!.length} mappings:
          </p>
          <ol className="operands">
            {detail.contributors!.map((c) => (
              <li key={c.relation_id}>
                <RelationBadge type={c.relation_type} /> {c.component_name ?? 'No component'}
                {c.business_process_name && <span className="card-meta"> · {c.business_process_name}</span>}
                {c.driving_expression && <div className="card-meta">EXPR {c.driving_expression}</div>}
                {c.result_expression && <div className="card-meta">OUTPUT {c.result_expression}</div>}
              </li>
            ))}
          </ol>
        </section>
      )}

      {developer && (
        <section className="drawer-section developer" aria-label="Developer details">
          <h3>Developer details</h3>
          <dl className="facts">
            <Row label="Step ID">{detail.step_id}</Row>
            <Row label="Relation ID">{detail.relation_id}</Row>
            <Row label="Expression ID">{detail.expression_id ?? '—'}</Row>
            <Row label="Path ID">{detail.path_id}</Row>
            <Row label="Level">{detail.lineage_level}</Row>
            <Row label="Hop count">{detail.hop_count ?? '—'}</Row>
            <Row label="Steps using this relation">{detail.step_ids.length}</Row>
            <Row label="Component ID">{detail.component.component_id ?? '—'}</Row>
            <Row label="Component type">{detail.component.component_type ?? '—'}</Row>
            <Row label="Business process ID">{detail.business_process.business_process_id ?? '—'}</Row>
            <Row label="Source object ID">{detail.source.object_id ?? '—'}</Row>
            <Row label="Source column ID">{detail.source.column_id ?? '—'}</Row>
            <Row label="Source object type">{detail.source.object_type ?? '—'}</Row>
            <Row label="Target object ID">{detail.target.object_id ?? '—'}</Row>
            <Row label="Target column ID">{detail.target.column_id ?? '—'}</Row>
            <Row label="Confidence reason code">{detail.confidence.reason_code ?? '—'}</Row>
          </dl>
        </section>
      )}
    </>
  )
}

/** Side drawer with the full detail of one mapping; it does not touch the navigation state. */
export function DetailDrawer({ client, stepId, developer, onDeveloperChange, onClose, showFplColumnMappings = false }: Props) {
  const detail = useAsync<StepDetail>((signal) => client.stepDetail(stepId, signal), `detail:${stepId}`)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    closeRef.current?.focus()
  }, [stepId])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <aside className={`drawer${showFplColumnMappings ? ' drawer-wide' : ''}`} role="dialog" aria-modal="false" aria-labelledby="drawer-title">
      <header className="drawer-head">
        <h2 id="drawer-title">Mapping details</h2>
        <button ref={closeRef} type="button" className="drawer-close" aria-label="Close details" onClick={onClose}>
          ✕
        </button>
      </header>
      <div className="drawer-body">
        {detail.status === 'loading' && (
          <p className="status" role="status">
            Loading details…
          </p>
        )}
        {detail.status === 'error' && (
          <p className="status error" role="alert">
            {detail.error instanceof ApiError ? detail.error.message : 'Something went wrong.'}{' '}
            <button type="button" onClick={detail.reload}>
              Retry
            </button>
          </p>
        )}
        {detail.status === 'success' && <Body detail={detail.data} developer={developer} showFplColumnMappings={showFplColumnMappings} />}
      </div>
      <footer className="drawer-foot">
        <label>
          <input type="checkbox" checked={developer} onChange={(e) => onDeveloperChange(e.target.checked)} /> Show developer
          details
        </label>
      </footer>
    </aside>
  )
}
