import { headers } from "next/headers";
import type React from "react";

type DashboardSummary = {
  decision_records: number;
  changed_resources: number;
  deployment_events: number;
  incident_correlations: number;
};

type ResourceTimelineItem = {
  id: string;
  decision_record_title: string;
  address: string | null;
  resource_type: string;
  provider: string | null;
  actions: string[];
  created_at: string;
};

const emptySummary: DashboardSummary = {
  decision_records: 0,
  changed_resources: 0,
  deployment_events: 0,
  incident_correlations: 0,
};

async function getJson<T>(path: string, fallback: T, onRefused: () => void, onDown: () => void): Promise<T> {
  const apiUrl = process.env.API_URL || "http://localhost:8000";
  try {
    // With AUTH_MODE=oidc an auth proxy puts the signed-in user's token here. Pass it on.
    const authorization = (await headers()).get("authorization");
    const response = await fetch(`${apiUrl}${path}`, {
      cache: "no-store",
      headers: authorization ? { authorization } : {},
    });
    if (response.status === 401 || response.status === 403) {
      onRefused();
    }
    if (!response.ok) {
      if (response.status >= 500) onDown();
      return fallback;
    }
    return (await response.json()) as T;
  } catch {
    onDown();
    return fallback;
  }
}

export default async function Home() {
  let refused = false;
  const onRefused = () => {
    refused = true;
  };
  let down = false;
  const onDown = () => {
    down = true;
  };
  const [summary, timeline] = await Promise.all([
    getJson<DashboardSummary>("/api/v1/dashboard", emptySummary, onRefused, onDown),
    getJson<ResourceTimelineItem[]>("/api/v1/resources/timeline", [], onRefused, onDown),
  ]);

  return (
    <main className="page">
      <header className="header">
        <div>
          <h1 className="title">DevOpsLedger</h1>
          <p className="subtitle">Operational memory for infrastructure changes</p>
        </div>
        <span className="badge">Offline-first CE</span>
      </header>

      {refused && (
        <p role="alert" className="section alert">
          The API refused this request, so the numbers below are not real. Put the dashboard behind a
          proxy that signs you in and forwards your token. See docs/compliance/README.md.
        </p>
      )}

      {down && (
        <p role="alert" className="section alert">
          The API is not answering, so the numbers below are not real. Check it with{" "}
          <code>docker compose -f deploy/docker-compose/docker-compose.yml logs api</code>, then reload.
        </p>
      )}

      <section className="metrics" aria-label="Dashboard metrics">
        <Metric label="Decision records" value={summary.decision_records} />
        <Metric label="Changed resources" value={summary.changed_resources} />
        <Metric label="Deployments" value={summary.deployment_events} />
        <Metric label="Incident links" value={summary.incident_correlations} />
      </section>

      <section className="section">
        <div className="sectionHeader">
          <h2 className="heading">Changed resource timeline</h2>
        </div>
        {timeline.length === 0 ? (
          <div className="tableWrap empty">
            No resource changes recorded yet. Create your first decision record:
                    <code>{`curl -X POST http://localhost:8000/api/v1/decision-records -H 'Content-Type: application/json' -d '{"title":"first record"}'`}</code>
          </div>
        ) : (
        <div className="tableWrap">
          <table className="table">
            <thead>
              <tr>
                <th className="th">Resource</th>
                <th className="th">Action</th>
                <th className="th">Provider</th>
                <th className="th">Decision</th>
              </tr>
            </thead>
            <tbody>
              {timeline.map((item) => (
                  <tr key={item.id}>
                    <td className="td">
                      <strong>{item.address || item.resource_type}</strong>
                      <span className="muted">{item.resource_type}</span>
                    </td>
                    <td className="td">{item.actions.join(", ")}</td>
                    <td className="td">{item.provider || "unknown"}</td>
                    <td className="td">{item.decision_record_title}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
        )}
      </section>
    </main>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return (
    <div className="metric">
      <span className="metricValue" style={{ "--n": value } as React.CSSProperties} aria-label={String(value)} />
      <span className="metricLabel">{label}</span>
    </div>
  );
}
