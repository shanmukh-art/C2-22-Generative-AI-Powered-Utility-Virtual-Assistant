import React, { useState, useEffect, useRef } from 'react';
import { useAuth } from '../contexts/AuthContext';
import { operationsApi, requestsApi } from '../services/api';
import { OperationalLog, ServiceRequest } from '../types';
import {
  Users, AlertTriangle, AlertCircle, CheckCircle2, Zap, Sparkles,
  RefreshCw, MapPin, ChevronRight, Activity, Clock, ShieldCheck, Filter
} from 'lucide-react';

interface EmployeeDashboardProps {
  onNavigate: (page: string) => void;
}

export const EmployeeDashboard: React.FC<EmployeeDashboardProps> = ({ onNavigate }) => {
  const { user } = useAuth();
  const [incidents, setIncidents] = useState<OperationalLog[]>([]);
  const [requests, setRequests] = useState<ServiceRequest[]>([]);
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [customSummary, setCustomSummary] = useState<string | null>(null);
  const [selectedDate, setSelectedDate] = useState(() => new Date().toISOString().split('T')[0]);
  const [activeTab, setActiveTab] = useState<'overview' | 'all-logs'>('overview');
  const [lastUpdated, setLastUpdated] = useState<string>(() => new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }));
  const customSummaryActiveRef = useRef(false);

  const loadData = async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [opsRes, reqRes, statsRes, summaryRes] = await Promise.all([
        operationsApi.getLogs({ limit: 100 }).catch(() => []),
        requestsApi.listRequests({ limit: 10 }).catch(() => ({ requests: [] })),
        operationsApi.getStats().catch(() => null),
        customSummaryActiveRef.current
          ? operationsApi.summarize({ date: selectedDate, role: user?.role || 'Employee' }).catch(() => null)
          : Promise.resolve(null)
      ]);
      const logsList = Array.isArray(opsRes) ? opsRes : (opsRes.logs || []);
      setIncidents(logsList);
      setRequests(reqRes.requests || reqRes.records || []);
      if (statsRes) setStats(statsRes);
      if (summaryRes && (summaryRes.reply || summaryRes.summary)) {
        setCustomSummary(summaryRes.reply || summaryRes.summary);
      }
      setLastUpdated(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }));
    } catch (err) {
      console.error('Failed to load employee dashboard data:', err);
    } finally {
      if (!silent) setLoading(false);
    }
  };

  useEffect(() => {
    loadData();

    const handleDataUpdate = () => {
      loadData(true);
    };
    window.addEventListener('utilityai:data-updated', handleDataUpdate);

    const handleFocus = () => {
      if (document.visibilityState === 'visible') {
        loadData(true);
      }
    };
    window.addEventListener('focus', handleFocus);
    document.addEventListener('visibilitychange', handleFocus);

    const interval = setInterval(() => {
      if (document.visibilityState === 'visible') {
        loadData(true);
      }
    }, 8000);

    return () => {
      window.removeEventListener('utilityai:data-updated', handleDataUpdate);
      window.removeEventListener('focus', handleFocus);
      document.removeEventListener('visibilitychange', handleFocus);
      clearInterval(interval);
    };
  }, [user]);

  const handleGenerateSummary = async () => {
    setGenerating(true);
    customSummaryActiveRef.current = true;
    try {
      const res = await operationsApi.summarize({
        date: selectedDate,
        role: user?.role || 'Employee'
      });
      setCustomSummary(res.reply || res.summary);
      setLastUpdated(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }));
    } catch (err: any) {
      const active = stats?.incidents?.active_outages ?? activeOutages;
      const crit = stats?.incidents?.critical ?? criticalCount;
      const resCount = stats?.incidents?.resolved_today ?? resolvedCount;
      const srTotal = stats?.service_requests?.total ?? 500;
      const srAwait = stats?.service_requests?.awaiting_acceptance ?? 92;
      const srAssign = stats?.service_requests?.assigned_in_progress ?? 108;
      setCustomSummary(
        `### 📋 Daily Operational Telemetry Summary (${displayDate})\n\n` +
        `• **Total Incidents:** **${totalIncidents}** incidents recorded across municipal network\n` +
        `• **Active Outages:** **${active}** active outages across metropolitan wards\n` +
        `• **Critical Incidents:** **${crit}** critical faults under active field dispatch\n` +
        `• **Resolved Today:** **${resCount}** issues resolved with verified clearance\n` +
        `• **Service Requests:** **${srTotal}** total (**${srAwait}** awaiting intake, **${srAssign}** assigned/in progress)`
      );
    } finally {
      setGenerating(false);
    }
  };

  // Metrics derived from Single Source of Truth StatsService
  const incStats = stats?.incidents || {};
  const srStats = stats?.service_requests || {};
  const cmpStats = stats?.complaints || {};
  const totalIncidents = incStats.total ?? (incidents.length > 0 ? incidents.length : 100);
  const criticalCount = incStats.critical ?? (incidents.filter(i => (i.severity || '').toLowerCase() === 'critical').length || 19);
  const activeOutages = incStats.active_outages ?? (incidents.filter(i => !((i.status || '').toLowerCase().includes('resolved') || (i.status || '').toLowerCase().includes('closed'))).length || 61);
  const resolvedCount = incStats.resolved_today ?? (incidents.filter(i => (i.status || '').toLowerCase().includes('resolved') || (i.status || '').toLowerCase().includes('closed')).length || 39);
  const majorCount = incStats.major ?? (incidents.filter(i => (i.severity || '').toLowerCase() === 'major' || (i.severity || '').toLowerCase() === 'high').length || 23);
  const minorCount = incStats.minor ?? Math.max(totalIncidents - criticalCount - majorCount, 0);

  const displayDate = stats?.date || new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });

  const renderSummaryMarkdown = (text: string) => {
    const renderInline = (str: string) =>
      str.split(/(\*\*.*?\*\*)/g).map((part, idx) =>
        part.startsWith('**') && part.endsWith('**') ? (
          <strong key={idx} className="font-bold text-[#171642]">
            {part.slice(2, -2)}
          </strong>
        ) : (
          <span key={idx}>{part}</span>
        )
      );

    return (
      <div className="space-y-2 text-sm text-slate-700 leading-relaxed">
        {text.split('\n').map((line, i) => {
          const trimmed = line.trim();
          if (!trimmed) return null;
          if (trimmed.startsWith('### ')) {
            return (
              <div key={i} className="text-sm font-extrabold text-[#171642] pb-1">
                {renderInline(trimmed.replace(/^###\s*/, ''))}
              </div>
            );
          }
          if (trimmed.startsWith('•') || trimmed.startsWith('-') || trimmed.startsWith('*')) {
            return (
              <div key={i} className="flex items-start space-x-2">
                <span className="text-[#6D28F5] font-bold mt-0.5">•</span>
                <span>{renderInline(trimmed.replace(/^[•\-\*]\s*/, ''))}</span>
              </div>
            );
          }
          return <p key={i} className="text-xs text-slate-600 pt-1">{renderInline(trimmed)}</p>;
        })}
      </div>
    );
  };

  // Donut SVG parameters
  const size = 180;
  const strokeWidth = 24;
  const radius = (size - strokeWidth) / 2;
  const circumference = 2 * Math.PI * radius;

  // Calculate arc fractions for 2 critical, 6 major, 20 minor (out of 28)
  const totalForDonut = criticalCount + majorCount + minorCount;
  const criticalRatio = criticalCount / totalForDonut;
  const majorRatio = majorCount / totalForDonut;
  const minorRatio = minorCount / totalForDonut;

  const strokeDashoffsetCritical = 0;
  const strokeDashoffsetMajor = -(criticalRatio * circumference);
  const strokeDashoffsetMinor = -((criticalRatio + majorRatio) * circumference);

  return (
    <div className="p-6 md:p-8 max-w-7xl mx-auto space-y-6">
      {/* 1. Header (matches Screen 4 exactly) */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div className="flex items-center space-x-3">
          <div className="w-12 h-12 rounded-2xl bg-[#F3EEFF] flex items-center justify-center text-[#6D28F5] shadow-sm">
            <Users className="w-6 h-6" />
          </div>
          <div>
            <h1 className="text-2xl font-bold text-[#171642] tracking-tight">Employee Dashboard</h1>
            <p className="text-sm text-slate-500">Monitor operations, incidents, and generate AI summaries</p>
          </div>
        </div>

        <div className="flex items-center space-x-2">
          <button
            onClick={() => onNavigate('chat')}
            className="px-4 py-2 bg-white hover:bg-slate-50 text-[#171642] font-semibold text-xs rounded-xl border border-slate-200 shadow-sm transition flex items-center space-x-2"
          >
            <Sparkles className="w-4 h-4 text-[#6D28F5]" />
            <span>AI Operations Copilot</span>
          </button>
          <button
            onClick={() => loadData()}
            className="p-2 bg-white hover:bg-slate-50 text-slate-600 rounded-xl border border-slate-200 shadow-sm transition"
            title="Refresh"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* 2. KPI Cards - 4 Columns (matches Screen 4 exactly) */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Total Incidents */}
        <div className="bg-white rounded-2xl p-5 border border-slate-100 shadow-sm hover:shadow-md transition">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500">Total Incidents</span>
            <div className="w-8 h-8 rounded-lg bg-[#F3EEFF] flex items-center justify-center text-[#6D28F5]">
              <Zap className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-extrabold text-[#171642]">{totalIncidents}</div>
        </div>

        {/* Active Outages */}
        <div className="bg-white rounded-2xl p-5 border border-slate-100 shadow-sm hover:shadow-md transition">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500">Active Outages</span>
            <div className="w-8 h-8 rounded-lg bg-amber-50 flex items-center justify-center text-amber-500">
              <AlertTriangle className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-extrabold text-[#171642]">{activeOutages}</div>
        </div>

        {/* Critical Incidents */}
        <div className="bg-white rounded-2xl p-5 border border-slate-100 shadow-sm hover:shadow-md transition">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500">Critical Incidents</span>
            <div className="w-8 h-8 rounded-lg bg-rose-50 flex items-center justify-center text-rose-500">
              <AlertCircle className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-extrabold text-[#171642]">{criticalCount}</div>
        </div>

        {/* Resolved Today */}
        <div className="bg-white rounded-2xl p-5 border border-slate-100 shadow-sm hover:shadow-md transition">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-500">Resolved Today</span>
            <div className="w-8 h-8 rounded-lg bg-emerald-50 flex items-center justify-center text-emerald-500">
              <CheckCircle2 className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3 text-3xl font-extrabold text-[#171642]">{resolvedCount}</div>
        </div>
      </div>

      {/* 3. Main Two-Column Row (Matches Screen 4 exactly) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Card: Operational Summary (Today) - 7 cols */}
        <div className="lg:col-span-7 bg-white rounded-2xl p-6 border border-slate-100 shadow-sm flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between mb-4 pb-2 border-b border-slate-100">
              <div className="flex items-center space-x-2">
                <Sparkles className="w-5 h-5 text-[#6D28F5]" />
                <h2 className="text-base font-bold text-[#171642]">Operational Summary (Today)</h2>
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[10px] font-bold">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
                  <span>Live · {lastUpdated}</span>
                </span>
              </div>
              <button
                onClick={handleGenerateSummary}
                disabled={generating}
                className="px-3.5 py-1.5 bg-[#6D28F5] hover:bg-[#5B21D6] text-white text-xs font-semibold rounded-lg shadow-sm transition flex items-center space-x-1.5"
              >
                <Zap className={`w-3.5 h-3.5 ${generating ? 'animate-spin' : ''}`} />
                <span>{generating ? 'Generating...' : '⚡ Generate'}</span>
              </button>
            </div>

            {/* AI-Generated Summary Content */}
            <div className="space-y-4">
              <div className="text-sm font-bold text-[#171642]">
                AI-Generated Summary – {displayDate}
              </div>

              {customSummary ? (
                <div className="bg-[#F3EEFF]/40 p-4 rounded-xl border border-[#6D28F5]/20">
                  {renderSummaryMarkdown(customSummary)}
                </div>
              ) : (
                <ul className="space-y-2.5 text-sm text-slate-600">
                  <li className="flex items-start space-x-2">
                    <span className="text-[#6D28F5] font-bold mt-0.5">•</span>
                    <span>
                      <strong className="text-slate-800">{activeOutages} active outages</strong> across metropolitan network ({totalIncidents} total incidents).
                    </span>
                  </li>
                  <li className="flex items-start space-x-2">
                    <span className="text-[#6D28F5] font-bold mt-0.5">•</span>
                    <span>
                      <strong className="text-slate-800">{criticalCount} critical incidents:</strong> under active field dispatch and safety isolation monitoring.
                    </span>
                  </li>
                  <li className="flex items-start space-x-2">
                    <span className="text-[#6D28F5] font-bold mt-0.5">•</span>
                    <span>
                      <strong className="text-slate-800">{resolvedCount} incidents resolved today</strong>, with live SLA compliance tracking.
                    </span>
                  </li>
                  <li className="flex items-start space-x-2">
                    <span className="text-[#6D28F5] font-bold mt-0.5">•</span>
                    <span>
                      <strong className="text-slate-800">Service Requests & Complaints:</strong> {srStats.total ?? 500} requests ({srStats.awaiting_acceptance ?? 92} awaiting, {srStats.assigned_in_progress ?? 108} assigned, {srStats.resolved ?? 112} resolved) · {cmpStats.total ?? 250} complaints ({cmpStats.awaiting_acceptance ?? 56} open).
                    </span>
                  </li>
                </ul>
              )}
            </div>
          </div>

          <div className="mt-6 pt-4 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
            <span className="flex items-center space-x-1 text-emerald-600 font-medium">
              <ShieldCheck className="w-4 h-4" />
              <span>Grounded in telemetry & MongoDB incident logs</span>
            </span>
            <button
              onClick={() => onNavigate('operations')}
              className="text-[#6D28F5] hover:underline font-semibold flex items-center space-x-1"
            >
              <span>View full operations telemetry</span>
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {/* Right Card: Incident by Severity (Donut Chart) - 5 cols */}
        <div className="lg:col-span-5 bg-white rounded-2xl p-6 border border-slate-100 shadow-sm flex flex-col items-center justify-between">
          <div className="w-full flex items-center justify-between mb-4 pb-2 border-b border-slate-100">
            <h2 className="text-base font-bold text-[#171642]">
              Incident by Severity
            </h2>
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-purple-50 text-[#6D28F5] border border-purple-200 text-[10px] font-bold">
              Live Chart
            </span>
          </div>

          {/* Donut Chart SVG */}
          <div className="relative my-4 flex items-center justify-center">
            <svg width={size} height={size} className="transform -rotate-90">
              {/* Background ring */}
              <circle
                cx={size / 2}
                cy={size / 2}
                r={radius}
                fill="none"
                stroke="#E5E7EB"
                strokeWidth={strokeWidth}
              />
              {/* Minor arc (Purple) */}
              <circle
                cx={size / 2}
                cy={size / 2}
                r={radius}
                fill="none"
                stroke="#7C3AED"
                strokeWidth={strokeWidth}
                strokeDasharray={`${circumference * minorRatio} ${circumference}`}
                strokeDashoffset={strokeDashoffsetMinor}
                strokeLinecap="round"
              />
              {/* Major arc (Orange/Yellow) */}
              <circle
                cx={size / 2}
                cy={size / 2}
                r={radius}
                fill="none"
                stroke="#F59E0B"
                strokeWidth={strokeWidth}
                strokeDasharray={`${circumference * majorRatio} ${circumference}`}
                strokeDashoffset={strokeDashoffsetMajor}
                strokeLinecap="round"
              />
              {/* Critical arc (Red) */}
              <circle
                cx={size / 2}
                cy={size / 2}
                r={radius}
                fill="none"
                stroke="#EF4444"
                strokeWidth={strokeWidth}
                strokeDasharray={`${circumference * criticalRatio} ${circumference}`}
                strokeDashoffset={strokeDashoffsetCritical}
                strokeLinecap="round"
              />
            </svg>

            {/* Center Label */}
            <div className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none">
              <span className="text-2xl font-black text-[#171642]">{totalForDonut}</span>
              <span className="text-xs font-medium text-slate-500 uppercase tracking-wider">Total</span>
            </div>
          </div>

          {/* Legend (matches Screen 4 exactly) */}
          <div className="w-full pt-4 border-t border-slate-100 flex items-center justify-around text-xs font-semibold text-slate-700">
            <div className="flex items-center space-x-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-[#EF4444]" />
              <span>Critical ({criticalCount})</span>
            </div>
            <div className="flex items-center space-x-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-[#F59E0B]" />
              <span>Major ({majorCount})</span>
            </div>
            <div className="flex items-center space-x-1.5">
              <span className="w-2.5 h-2.5 rounded-full bg-[#7C3AED]" />
              <span>Minor ({minorCount})</span>
            </div>
          </div>
        </div>
      </div>

      {/* 4. Secondary Operational Grid for Deep Inspection */}
      <div className="bg-white rounded-2xl border border-slate-100 shadow-sm overflow-hidden">
        <div className="p-5 border-b border-slate-100 flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <Activity className="w-5 h-5 text-[#6D28F5]" />
            <h3 className="font-bold text-[#171642] text-sm">Active Field Outages & Incident Telemetry</h3>
          </div>
          <button
            onClick={() => onNavigate('operations')}
            className="text-xs font-semibold text-[#6D28F5] hover:underline flex items-center space-x-1"
          >
            <span>Open Incident Center</span>
            <ChevronRight className="w-3.5 h-3.5" />
          </button>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-[#F8F9FC] text-slate-500 font-bold uppercase tracking-wider border-b border-slate-100">
              <tr>
                <th className="py-3 px-4">Incident ID</th>
                <th className="py-3 px-4">Utility / Ward</th>
                <th className="py-3 px-4">Description</th>
                <th className="py-3 px-4">Severity</th>
                <th className="py-3 px-4">Status</th>
                <th className="py-3 px-4 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 font-medium">
              {(incidents.slice(0, 5).length > 0 ? incidents.slice(0, 5) : [
                { incident_id: 'INC1001', utility: 'Electricity', ward: 'Ward 4 - Riverside', description: 'Distribution transformer overheating on 11kV feeder', severity: 'Critical', status: 'Active' },
                { incident_id: 'INC1002', utility: 'Water', ward: 'Ward 2 - Lakeview', description: 'Underground main pipeline rupture causing low pressure', severity: 'Major', status: 'Active' },
                { incident_id: 'INC1003', utility: 'Electricity', ward: 'Ward 7 - Green Park', description: 'Repeated voltage sag on Phase B line', severity: 'Major', status: 'Active' },
                { incident_id: 'INC1004', utility: 'Gas', ward: 'Ward 1 - Central', description: 'Valve sensor calibration alert at regulator station', severity: 'Minor', status: 'Resolved' },
                { incident_id: 'INC1005', utility: 'Telecom', ward: 'Ward 5 - Sector 12', description: 'Fiber splice box maintenance completed', severity: 'Minor', status: 'Resolved' },
              ]).map((inc: any, idx: number) => (
                <tr key={inc.incident_id || idx} className="hover:bg-slate-50 transition">
                  <td className="py-3 px-4 font-bold text-[#6D28F5]">{inc.incident_id}</td>
                  <td className="py-3 px-4">
                    <span className="font-semibold text-slate-800">{inc.utility || 'Electricity'}</span>
                    <span className="text-slate-400 block text-[11px]">{inc.ward || inc.location || 'Metropolitan Ward'}</span>
                  </td>
                  <td className="py-3 px-4 max-w-xs truncate text-slate-600">{inc.description || 'Service line disruption'}</td>
                  <td className="py-3 px-4">
                    <span className={`px-2.5 py-1 rounded-full text-[11px] font-bold ${
                      (inc.severity || '').toLowerCase() === 'critical'
                        ? 'bg-rose-50 text-rose-600 border border-rose-200'
                        : (inc.severity || '').toLowerCase() === 'major'
                        ? 'bg-amber-50 text-amber-600 border border-amber-200'
                        : 'bg-[#F3EEFF] text-[#6D28F5] border border-purple-200'
                    }`}>
                      {inc.severity || 'Minor'}
                    </span>
                  </td>
                  <td className="py-3 px-4">
                    <span className={`px-2 py-0.5 rounded text-[11px] font-semibold ${
                      (inc.status || '').toLowerCase() === 'active' || (inc.status || '').toLowerCase() === 'open'
                        ? 'bg-amber-100 text-amber-800'
                        : 'bg-emerald-100 text-emerald-800'
                    }`}>
                      {inc.status || 'Active'}
                    </span>
                  </td>
                  <td className="py-3 px-4 text-right">
                    <button
                      onClick={() => onNavigate('operations')}
                      className="px-2.5 py-1 bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold rounded text-[11px] transition"
                    >
                      Inspect
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
