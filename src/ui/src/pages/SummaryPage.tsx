import { useCallback, useEffect, useMemo, useState } from 'react'
import { bindProject, type ApiClient } from '../api/client'
import type { TargetObject } from '../api/types'
import { useAsync } from '../hooks/useAsync'
import { formatRoute, useNavigate, type Route } from '../routing'
import { DetailDrawer } from '../components/DetailDrawer'
import { ErrorNotice, LoadingNotice } from '../components/Notices'
import { GraphDialog } from '../components/GraphDialog'
import { objectLabel } from '../components/objectLabel'
import { BusinessSearch, catalogSubtitle } from '../components/BusinessSearch'
import { SummaryTable } from '../components/SummaryTable'
import { TableSearch } from '../components/TableSearch'

type SummaryRoute = Extract<Route, { name: 'summary' }>

interface Props {
  client: ApiClient
  route: SummaryRoute
  /** Audience toggle state, owned by App so the control can sit in the topbar. */
  audience: 'business' | 'developer' | null
  onAudienceChange: (audience: 'business' | 'developer') => void
  onCatalogAvailable: (available: boolean) => void
  /** Project/catalog notes, shown through the info icon in the topbar. */
  onNotesChange: (notes: string[]) => void
}

/** Landing page: find a target table, then see every column with its paths and ultimate sources. */
export function SummaryPage({ client, route, audience, onAudienceChange, onCatalogAvailable, onNotesChange }: Props) {
  const navigate = useNavigate()
  const projects = useAsync((signal) => client.projects(signal), 'projects')
  const [chosenProject, setChosenProject] = useState<string | null>(null)
  const [graphColumn, setGraphColumn] = useState<{ id: string; name: string } | null>(null)
  const closeGraph = useCallback(() => setGraphColumn(null), [])
  const [detailStep, setDetailStep] = useState<string | null>(null)
  const [detailProject, setDetailProject] = useState<string | null>(null)
  const [developer, setDeveloper] = useState(false)
  const [showLookupDrivers, setShowLookupDrivers] = useState(true)

  const entries = projects.status === 'success' ? projects.data.filter((p) => p.startable !== false) : []
  const names = entries.map((p) => p.project_name)
  const onlyUsable = entries.length === 1 && entries[0].ready !== false ? names[0] : null
  const project = route.project ?? chosenProject ?? onlyUsable
  const projectMeta = projects.status === 'success' ? projects.data.find((p) => p.project_name === project) : undefined

  // Business view (cataloged tables only) is the default when a catalog exists;
  // the developer view lists every table of every project, as before.
  // The audience toggle lives in the topbar; its state is owned by App.
  // useMemo keeps a stable empty array so the notes effect below does not loop while loading.
  const projectsData = projects.status === 'success' ? projects.data : null
  const allProjects = useMemo(() => projectsData ?? [], [projectsData])
  const hasCatalog = allProjects.some((p) => p.business_tables !== undefined)
  const view: 'business' | 'developer' = hasCatalog ? (audience ?? 'business') : 'developer'

  useEffect(() => {
    onCatalogAvailable(hasCatalog)
    if (hasCatalog && audience === null) onAudienceChange('business')
  }, [hasCatalog, audience, onCatalogAvailable, onAudienceChange])

  // Project problems and catalog drift, shown through the info icon in the topbar.
  const notes = useMemo(
    () => [
      ...allProjects.filter((p) => p.ready === false).map((p) => `${p.project_name}: ${p.problem}`),
      ...allProjects.flatMap((p) => p.catalog_notes ?? []),
    ],
    [allProjects],
  )
  useEffect(() => {
    onNotesChange(notes)
    return () => onNotesChange([])
  }, [notes, onNotesChange])

  useEffect(() => {
    setGraphColumn(null)
    setDetailStep(null)
    setShowLookupDrivers(true)
  }, [project, route.objectId])

  useEffect(() => {
    if (route.project === null && chosenProject === null && onlyUsable) setChosenProject(onlyUsable)
  }, [route.project, chosenProject, onlyUsable])

  const summary = useAsync(
    project && route.objectId ? (signal) => client.tableSummary(project, route.objectId!, signal) : null,
    `summary:${project}:${route.objectId}`,
  )

  const open = (object: TargetObject) => navigate({ name: 'summary', project, objectId: object.object_id })

  return (
    <main className="page">
      {projects.status === 'loading' && <LoadingNotice text="Loading projects…" />}
      {projects.status === 'error' && <ErrorNotice error={projects.error} onRetry={projects.reload} />}

      {projects.status === 'success' && names.length === 0 && <p className="status">No projects available.</p>}
      {projects.status === 'success' && names.length > 0 && view === 'developer' && !route.objectId && (
        <div className="field project-field">
          <label htmlFor="summary-project">Project</label>
          <select
            id="summary-project"
            value={project ?? ''}
            onChange={(e) => {
              setChosenProject(e.target.value || null)
              navigate({ name: 'summary', project: e.target.value || null, objectId: null })
            }}
          >
            <option value="">Select a project</option>
            {entries.map((p) => (
              <option key={p.project_name} value={p.project_name} disabled={p.ready === false} title={p.problem}>
                {p.ready === false ? `${p.project_name} (not ready)` : p.project_name}
              </option>
            ))}
          </select>
        </div>
      )}
      {view === 'developer' && projects.status === 'success' && names.length > 1 && !project && (
        <p className="status">Choose a project to see its target tables.</p>
      )}

      {view === 'developer' && project && !route.objectId && (
        <TableSearch
          client={client}
          project={project}
          meta={projectMeta}
          onChoose={open}
        />
      )}
      {view === 'business' && !route.objectId && projects.status === 'success' && (
        <BusinessSearch
          client={client}
          entries={allProjects.filter((p) => p.business_tables !== undefined)}
          onChoose={(object, projectName) =>
            navigate({ name: 'summary', project: projectName, objectId: object.object_id })
          }
        />
      )}

      {project && route.objectId && (
        <>
          <nav className="crumbs" aria-label="Summary navigation">
            <a href={formatRoute({ name: 'summary', project, objectId: null })}>← All target tables</a>
            {client.summaryExportUrl && projects.status === 'success' && summary.status === 'success' && (
              <a className="download-link" href={client.summaryExportUrl(project, route.objectId!, showLookupDrivers)} download>
                Download Excel
              </a>
            )}
          </nav>
          {summary.status === 'loading' && <LoadingNotice text="Loading table summary…" />}
          {summary.status === 'error' && <ErrorNotice error={summary.error} onRetry={summary.reload} />}
          {summary.status === 'success' && (
            <>
              <header className="table-head">
                <h2>
                  {project && <span className="table-project">{project} / </span>}
                  {objectLabel(summary.data.object, [summary.data.object])}
                </h2>
                {projectMeta?.value_chain && <p className="table-subtitle">{catalogSubtitle(projectMeta)}</p>}
                <p className="table-totals">
                  {summary.data.totals.columns} columns · {summary.data.totals.with_lineage} with lineage
                </p>
              </header>
              {summary.data.stitching_enabled && (
                <p className="stitching-status" role="note">
                  Lineage: {(summary.data.stitched_projects ?? [project]).join(' → ')}
                </p>
              )}
              {(summary.data.warnings?.length ?? 0) > 0 && (
                <ul className="stitching-warnings" aria-label="Stitching warnings">
                  {summary.data.warnings!.map((warning) => <li key={warning}>{warning}</li>)}
                </ul>
              )}
              <SummaryTable
                key={`${project}/${route.objectId}`}
                summary={summary.data}
                showLookupDrivers={showLookupDrivers}
                onShowLookupDriversChange={setShowLookupDrivers}
                onOpenColumn={(column) =>
                  navigate({ name: 'lineage', project, objectId: route.objectId, columnId: column.column_id })
                }
                onOpenGraph={(column) => setGraphColumn({ id: column.column_id, name: column.column_name })}
                onOpenDetail={(stepId, _trigger, owner) => {
                  setDetailProject(owner ?? project)
                  setDetailStep(stepId)
                }}
              />
              {graphColumn && (
                <GraphDialog
                  client={client}
                  target={{ project, objectId: route.objectId, columnId: graphColumn.id }}
                  tableName={summary.data.object.object_name}
                  columnName={graphColumn.name}
                  onClose={closeGraph}
                />
              )}
              {detailStep && project && (
                <DetailDrawer
                  client={bindProject(client, detailProject ?? project)}
                  stepId={detailStep}
                  showFplColumnMappings
                  developer={developer}
                  onDeveloperChange={setDeveloper}
                  onClose={() => setDetailStep(null)}
                />
              )}
            </>
          )}
        </>
      )}
    </main>
  )
}
