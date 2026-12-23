import { useMemo } from 'react';
import { Navigate, Route, Routes, useLocation, useParams } from 'react-router-dom';
import { EmptyState, LoadingState } from '../../components/Monitor';
import { useLabResource } from '../lab/useLab';
import { investigationApi } from './api';
import { Details } from './Details';
import { RecordsWorkspace } from './Records';
import { eventPath } from '../../lib/navigation';
import '../network/network.css';
import './investigation.css';

/** Stable alert links resolve to the event revision that raised the alert. */
function AlertLink() {
  const { alertId = '' } = useParams();
  const location = useLocation();
  const valid = /^0x[0-9a-f]{64}$/.test(alertId);
  const read = useMemo(() => valid ? (signal: AbortSignal) =>
    investigationApi.records(`scope=all&limit=1&alert_id=${alertId}`, signal) : null, [alertId, valid]);
  const { data, error } = useLabResource(read, 10_000);
  const record = data?.items[0];
  if (record) return <Navigate replace state={location.state} to={eventPath(record.event_id, record.revision, 'audit')} />;
  return <div className="panel inv-waiting">{data || !valid ? <EmptyState>This alert was not found.</EmptyState>
    : error ? <p className="resource-error" role="alert">{error}</p> : <LoadingState label="Loading alert" />}</div>;
}

export function InvestigationCenter() {
  return (
    <Routes>
      <Route index element={<RecordsWorkspace />} />
      <Route path="alerts/:alertId" element={<AlertLink />} />
      <Route path=":eventId" element={<Details />} />
    </Routes>
  );
}
