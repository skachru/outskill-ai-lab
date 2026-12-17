// In local dev this is empty and Vite proxies /api to the backend.
// In production (Vercel) set VITE_API_URL to the backend's public URL.
const API_ORIGIN = (import.meta.env.VITE_API_URL ?? '').replace(/\/+$/, '')
const API_BASE = `${API_ORIGIN}/api/incident`

export interface StartIncidentResponse {
  run_id: string
  status: string
}

export interface ScenarioInfo {
  scenario_type: string
  description: string
}

export async function listScenarios(): Promise<ScenarioInfo[]> {
  const res = await fetch(`${API_BASE}/scenarios`)
  if (!res.ok) throw new Error(`Failed to load scenarios (${res.status})`)
  return res.json()
}

export async function startIncident(scenarioType: string): Promise<StartIncidentResponse> {
  const res = await fetch(API_BASE, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scenario_type: scenarioType }),
  })
  if (!res.ok) {
    let message = `Could not start the run (${res.status})`
    try {
      const body = await res.json()
      if (typeof body?.detail === 'string') message = body.detail
    } catch {
      // response was not JSON; keep the generic message
    }
    throw new Error(message)
  }
  return res.json()
}

export function getStreamUrl(runId: string): string {
  return `${API_BASE}/${runId}/stream`
}
