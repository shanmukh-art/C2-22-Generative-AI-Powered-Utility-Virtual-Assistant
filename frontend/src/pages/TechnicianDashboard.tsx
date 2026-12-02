import React, { useState, useEffect } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { requestsApi, operationsApi } from '../services/api';
import { ServiceRequest, OperationalLog } from '../types';
import {
  Wrench, MapPin, Navigation, CheckCircle2, Clock, AlertTriangle,
  RefreshCw, Sparkles, Truck, ShieldCheck, ClipboardCheck, Radio
} from 'lucide-react';

interface TechnicianDashboardProps {
  onNavigate: (page: string, prompt?: string) => void;
}

export const TechnicianDashboard: React.FC<TechnicianDashboardProps> = ({ onNavigate }) => {
  const { user } = useAuth();
  const [requests, setRequests] = useState<ServiceRequest[]>([]);
  const [incidents, setIncidents] = useState<OperationalLog[]>([]);
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [updatingId, setUpdatingId] = useState<string | null>(null);
  const [filterMode, setFilterMode] = useState<'assigned' | 'all'>('assigned');
  const [statusNote, setStatusNote] = useState<string | null>(null);

  const techName = user?.name || 'Rajesh Kumar';

  const loadData = async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [reqRes, opsRes, statsRes] = await Promise.all([
        requestsApi.listRequests({ limit: 50 }).catch(() => ({ requests: [] })),
        operationsApi.getLogs({ limit: 50 }).catch(() => []),
        operationsApi.getStats().catch(() => null)
      ]);
      setRequests(reqRes.requests || reqRes.records || []);
      setIncidents(Array.isArray(opsRes) ? opsRes : (opsRes.logs || []));
      if (statsRes) setStats(statsRes);
    } catch (err) {
      console.error('Failed to load technician field data:', err);
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    loadData();

    const handleDataUpdate = () => loadData(true);
    window.addEventListener('utilityai:data-updated', handleDataUpdate);

    const handleFocus = () => {
      if (document.visibilityState === 'visible') loadData(true);
    };
    window.addEventListener('focus', handleFocus);
    document.addEventListener('visibilitychange', handleFocus);

    const interval = setInterval(() => {
      if (document.visibilityState === 'visible') loadData(true);
    }, 8000);

    return () => {
      window.removeEventListener('utilityai:data-updated', handleDataUpdate);
      window.removeEventListener('focus', handleFocus);
      document.removeEventListener('visibilitychange', handleFocus);
      clearInterval(interval);
    };
  }, [user]);

  const isAssignedToMe = (r: ServiceRequest) => {
    const tName = (r.technician_name || '').toLowerCase();
    const first = techName.split(' ')[0].toLowerCase();
    return tName.includes(first) || (r.assigned_staff_id === user?.user_id);
  };

  const myAssignedJobs = requests.filter(
    (r) => isAssignedToMe(r) && r.status !== 'Completed' && r.status !== 'Resolved' && r.status !== 'Rejected'
  );
  const activeFieldPool = requests.filter(
    (r) => r.status === 'Assigned' || r.status === 'In Progress' || r.status === 'Submitted'
  );
  const completedJobs = requests.filter((r) => r.status === 'Completed' || r.status === 'Resolved');
  const criticalOutages = incidents.filter(
    (inc) => (inc.severity || '').toLowerCase() === 'critical' && (inc.status || '').toLowerCase() !== 'resolved'
  );

  const visibleJobs = filterMode === 'assigned'
    ? (myAssignedJobs.length > 0 ? myAssignedJobs : activeFieldPool.slice(0, 8))
    : activeFieldPool.slice(0, 12);

  const handleDispatchAction = async (
    req: ServiceRequest,
    nextTechStatus: 'En Route' | 'Arrived at Site' | 'Completed'
  ) => {
    setUpdatingId(req.request_id);
    try {
      const payload: any = {
        technician_name: req.technician_name || `${techName} (Field Engineer)`,
        technician_phone: user?.phone || '+91 98480 22319',
        technician_status: nextTechStatus
      };
      if (nextTechStatus === 'En Route') {
        payload.status = 'Assigned';
        payload.technician_eta_mins = 12;
        payload.technician_distance_km = 1.4;
      } else if (nextTechStatus === 'Arrived at Site') {
        payload.status = 'In Progress';
        payload.technician_eta_mins = 0;
        payload.technician_distance_km = 0.0;
      } else if (nextTechStatus === 'Completed') {
        payload.status = 'Completed';
        payload.notes = `Site work & safety verification completed by ${techName}`;
      }
      await requestsApi.updateDispatch(req.request_id, payload);
      setStatusNote(`Updated ${req.request_id} → ${nextTechStatus}`);
      setTimeout(() => setStatusNote(null), 3500);
      await loadData(true);
      window.dispatchEvent(new CustomEvent('utilityai:data-updated', { detail: { request_id: req.request_id, nextTechStatus } }));
    } catch (err: any) {
      alert(`Failed to update dispatch for ${req.request_id}: ${err?.response?.data?.detail || err.message}`);
    } finally {
      setUpdatingId(null);
    }
  };

  const getBadge = (status: string) => {
    const s = (status || '').toLowerCase();
    if (s.includes('complete') || s.includes('resolve')) {
      return <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-100 text-emerald-800 border border-emerald-200">{status}</span>;
    }
    if (s.includes('progress') || s.includes('arrived')) {
      return <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-amber-100 text-amber-800 border border-amber-200">{status}</span>;
    }
    if (s.includes('assign') || s.includes('route')) {
      return <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-blue-100 text-blue-800 border border-blue-200">{status}</span>;
    }
    return <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-slate-100 text-slate-700 border border-slate-200">{status}</span>;
  };

  return (
    <div className="p-8 max-w-7xl mx-auto space-y-6 font-sans">
      {/* Header */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div className="flex items-center space-x-3.5">
          <div className="w-11 h-11 rounded-2xl bg-amber-100 text-amber-700 flex items-center justify-center shadow-xs">
            <Wrench className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-2xl font-black text-[#171642] tracking-tight">Technician Field Dashboard</h1>
            <p className="text-xs text-[#64748B]">
              {techName} · On-Site Dispatch Queue, Live GPS Telemetry & Engineering SOPs
            </p>
          </div>
        </div>

        <div className="flex items-center space-x-3">
          {statusNote && (
            <span className="px-3 py-1.5 rounded-xl bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-bold flex items-center gap-1.5">
              <CheckCircle2 className="w-3.5 h-3.5" />
              <span>{statusNote}</span>
            </span>
          )}
          <button
            onClick={() => onNavigate('chat')}
            className="px-4 py-2 bg-white hover:bg-slate-50 text-[#171642] border border-[#E5E7EB] text-xs font-bold rounded-xl shadow-xs transition flex items-center space-x-1.5"
          >
            <Sparkles className="w-4 h-4 text-[#6D28F5]" />
            <span>AI Field Copilot</span>
          </button>
          <button
            onClick={() => loadData()}
            className="p-2 bg-white hover:bg-slate-50 text-slate-600 rounded-xl border border-slate-200 shadow-xs transition"
            title="Refresh Field Queue"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5">
        <div className="bg-white p-5 rounded-2xl border border-[#E5E7EB] shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#64748B] uppercase tracking-wider">Assigned to Me</span>
            <div className="w-8 h-8 rounded-lg bg-purple-50 text-[#6D28F5] flex items-center justify-center">
              <Truck className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-black text-[#171642]">{myAssignedJobs.length}</div>
          <p className="text-[11px] text-slate-500 mt-1">Active dispatches for {techName.split(' ')[0]}</p>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-[#E5E7EB] shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#64748B] uppercase tracking-wider">Active Field Queue</span>
            <div className="w-8 h-8 rounded-lg bg-amber-50 text-amber-600 flex items-center justify-center">
              <Clock className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-black text-[#171642]">
            {stats?.service_requests?.assigned_in_progress ?? activeFieldPool.length}
          </div>
          <p className="text-[11px] text-slate-500 mt-1">Assigned & In-Progress system-wide</p>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-[#E5E7EB] shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#64748B] uppercase tracking-wider">Critical SCADA Outages</span>
            <div className="w-8 h-8 rounded-lg bg-rose-50 text-rose-600 flex items-center justify-center">
              <AlertTriangle className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-black text-[#171642]">
            {stats?.incidents?.critical ?? criticalOutages.length}
          </div>
          <p className="text-[11px] text-slate-500 mt-1">High-voltage & feeder alerts</p>
        </div>

        <div className="bg-white p-5 rounded-2xl border border-[#E5E7EB] shadow-xs">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-[#64748B] uppercase tracking-wider">Completed Jobs</span>
            <div className="w-8 h-8 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center">
              <CheckCircle2 className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-black text-[#171642]">
            {stats?.service_requests?.resolved ?? completedJobs.length}
          </div>
          <p className="text-[11px] text-slate-500 mt-1">Verified site sign-offs</p>
        </div>
      </div>

      {/* Main Content Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Field Work Queue (2 cols) */}
        <div className="lg:col-span-2 bg-white rounded-2xl border border-[#E5E7EB] shadow-xs p-6 space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div>
              <h3 className="font-bold text-[#171642] text-sm">Field Service & Telemetry Queue</h3>
              <p className="text-[11px] text-slate-500">Update live dispatch status to notify customers & operations immediately</p>
            </div>
            <div className="flex items-center bg-slate-100 p-1 rounded-xl text-xs font-bold">
              <button
                onClick={() => setFilterMode('assigned')}
                className={`px-3 py-1 rounded-lg transition ${filterMode === 'assigned' ? 'bg-white text-[#6D28F5] shadow-xs' : 'text-slate-600'}`}
              >
                My Dispatch ({myAssignedJobs.length})
              </button>
              <button
                onClick={() => setFilterMode('all')}
                className={`px-3 py-1 rounded-lg transition ${filterMode === 'all' ? 'bg-white text-[#6D28F5] shadow-xs' : 'text-slate-600'}`}
              >
                All Active Pool
              </button>
            </div>
          </div>

          <div className="divide-y divide-slate-100">
            {visibleJobs.length > 0 ? (
              visibleJobs.map((req) => (
                <div key={req.request_id} className="py-4 flex flex-col md:flex-row md:items-center justify-between gap-3 hover:bg-slate-50/70 px-2 rounded-xl transition">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-[#171642]">{req.request_id}</span>
                      <span className="text-xs font-semibold text-slate-700">{req.request_type}</span>
                      {getBadge(req.status)}
                      {req.technician_status && (
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-purple-50 text-[#6D28F5] font-bold border border-purple-200">
                          GPS: {req.technician_status}
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-500">
                      <span className="flex items-center gap-1 font-medium text-slate-600">
                        <MapPin className="w-3 h-3 text-rose-500" />
                        <span>{req.service_location || 'Ward 12'}</span>
                      </span>
                      <span>· {req.utility} Department</span>
                      {req.technician_name && <span>· Crew: {req.technician_name}</span>}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      disabled={updatingId === req.request_id}
                      onClick={() => handleDispatchAction(req, 'En Route')}
                      className="px-2.5 py-1.5 rounded-lg bg-blue-50 hover:bg-blue-100 text-blue-700 text-[11px] font-bold border border-blue-200 transition flex items-center gap-1 disabled:opacity-50"
                    >
                      <Navigation className="w-3 h-3" />
                      <span>En Route</span>
                    </button>
                    <button
                      disabled={updatingId === req.request_id}
                      onClick={() => handleDispatchAction(req, 'Arrived at Site')}
                      className="px-2.5 py-1.5 rounded-lg bg-amber-50 hover:bg-amber-100 text-amber-800 text-[11px] font-bold border border-amber-200 transition flex items-center gap-1 disabled:opacity-50"
                    >
                      <MapPin className="w-3 h-3" />
                      <span>Arrived</span>
                    </button>
                    <button
                      disabled={updatingId === req.request_id}
                      onClick={() => handleDispatchAction(req, 'Completed')}
                      className="px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-[11px] font-bold transition flex items-center gap-1 disabled:opacity-50"
                    >
                      <ClipboardCheck className="w-3 h-3" />
                      <span>Complete</span>
                    </button>
                  </div>
                </div>
              ))
            ) : (
              <div className="py-10 text-center text-xs text-slate-500">
                No active field dispatches in queue.
              </div>
            )}
          </div>
        </div>

        {/* Right Column: Critical SCADA Alerts & Quick SOPs */}
        <div className="space-y-5">
          <div className="bg-white rounded-2xl border border-[#E5E7EB] shadow-xs p-5 space-y-3">
            <div className="flex items-center justify-between border-b border-slate-100 pb-2.5">
              <div className="flex items-center gap-2">
                <Radio className="w-4 h-4 text-rose-500 animate-pulse" />
                <h3 className="font-bold text-[#171642] text-sm">Critical Field Outages</h3>
              </div>
              <button
                onClick={() => onNavigate('operations')}
                className="text-xs font-bold text-[#6D28F5] hover:underline"
              >
                Operations
              </button>
            </div>
            <div className="space-y-2.5">
              {criticalOutages.slice(0, 4).map((inc, idx) => (
                <div key={inc.log_id || idx} className="p-3 rounded-xl bg-rose-50/70 border border-rose-200/70 space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-mono text-xs font-bold text-rose-800">{inc.log_id}</span>
                    <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-rose-200 text-rose-900">
                      {inc.utility}
                    </span>
                  </div>
                  <p className="text-xs font-semibold text-slate-800">{inc.affected_area}</p>
                  <p className="text-[11px] text-slate-600 line-clamp-2">{inc.description}</p>
                </div>
              ))}
              {criticalOutages.length === 0 && (
                <p className="text-xs text-slate-500 py-4 text-center">No active critical SCADA faults.</p>
              )}
            </div>
          </div>

          <div className="bg-[#171642] text-white rounded-2xl p-5 space-y-3 shadow-md">
            <div className="flex items-center gap-2">
              <ShieldCheck className="w-5 h-5 text-[#A78BFA]" />
              <h3 className="font-bold text-sm">Field Safety SOP Access</h3>
            </div>
            <p className="text-xs text-slate-300 leading-relaxed">
              Ask the AI Copilot for internal substation isolation (`SOP_INTERNAL_001`) or pipeline burst protocols (`SOP_INTERNAL_002`) before starting live line work.
            </p>
            <button
              onClick={() => onNavigate('chat', 'Find an SOP for outage isolation')}
              className="w-full py-2 bg-[#6D28F5] hover:bg-[#5B21B6] text-white text-xs font-bold rounded-xl transition"
            >
              Open Safety SOP Guide
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
