import React, { useEffect, useState } from 'react';
import {
  User as UserIcon,
  CheckSquare,
  Shield,
  Settings,
  ArrowRight,
  X,
  Eye,
  EyeOff,
  Loader2,
  AlertCircle
} from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { Role, User } from '../types';

export interface LoginModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: (user: User) => void;
}

interface RoleOption {
  role: Role;
  label: string;
  tag: string;
  defaultUsername: string;
  icon: React.ReactNode;
}

const ROLE_OPTIONS: RoleOption[] = [
  {
    role: 'Customer',
    label: 'Citizen',
    tag: 'citizen',
    defaultUsername: 'CUST0001',
    icon: <UserIcon className="w-4 h-4 shrink-0" />
  },
  {
    role: 'Employee',
    label: 'Employee',
    tag: 'employee',
    defaultUsername: 'EMP0001',
    icon: <CheckSquare className="w-4 h-4 shrink-0" />
  },
  {
    role: 'Administrator',
    label: 'Admin',
    tag: 'admin',
    defaultUsername: 'ADM0001',
    icon: <Shield className="w-4 h-4 shrink-0" />
  },
  {
    role: 'Technician',
    label: 'Technician',
    tag: 'technician',
    defaultUsername: 'TECH0001',
    icon: <Settings className="w-4 h-4 shrink-0" />
  }
];

export const LoginModal: React.FC<LoginModalProps> = ({ isOpen, onClose, onSuccess }) => {
  const { loginWithRole, registerWithEmail } = useAuth();
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [selectedRole, setSelectedRole] = useState<Role>('Customer');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);

  // Registration fields
  const [fullName, setFullName] = useState('');
  const [city, setCity] = useState('Vizag');

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const activeOption = ROLE_OPTIONS.find((r) => r.role === selectedRole) || ROLE_OPTIONS[0];

  const handleLoginSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const loggedInUser = await loginWithRole(selectedRole, username.trim(), password);
      onSuccess(loggedInUser);
    } catch (err: any) {
      setError(err?.message || 'Unable to sign in. Please check your credentials.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleRegisterSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!fullName.trim() || !username.trim() || password.length < 4) {
      setError('Enter your full name, email/username, and a password (min 4 characters).');
      return;
    }
    setSubmitting(true);
    try {
      const createdUser = await registerWithEmail(fullName.trim(), username.trim(), password, city.trim());
      onSuccess(createdUser);
    } catch (err: any) {
      setError(err?.message || 'Unable to create account.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 backdrop-blur-md p-4 animate-in fade-in duration-150"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby="login-modal-title"
    >
      <div
        className="relative w-full max-w-[420px] rounded-2xl bg-[#0B1221]/95 border border-slate-700/70 p-6 sm:p-7 text-slate-100 shadow-2xl shadow-black/60"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          onClick={onClose}
          aria-label="Close login dialog"
          className="absolute top-4 right-4 p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800/80 transition"
        >
          <X className="w-4 h-4" />
        </button>

        {mode === 'login' ? (
          <>
            <div className="mb-5 pr-6">
              <h2 id="login-modal-title" className="text-xl font-bold text-white tracking-tight">
                Login to UtilityAI
              </h2>
              <p className="text-xs text-slate-400 mt-1">
                Choose your role to continue
              </p>
            </div>

            <form onSubmit={handleLoginSubmit} className="space-y-4">
              {/* Stacked Role Selector */}
              <div className="space-y-2.5" role="radiogroup" aria-label="Select Role">
                {ROLE_OPTIONS.map((opt) => {
                  const isActive = selectedRole === opt.role;
                  return (
                    <button
                      key={opt.role}
                      type="button"
                      role="radio"
                      aria-checked={isActive}
                      onClick={() => {
                        setSelectedRole(opt.role);
                        setError(null);
                      }}
                      className={`w-full px-4 py-3 rounded-xl border flex items-center justify-between text-left transition-all ${
                        isActive
                          ? 'bg-[#2563EB] border-[#60A5FA]/80 text-white shadow-lg shadow-blue-600/25'
                          : 'bg-[#111A2E]/90 border-slate-700/70 text-slate-200 hover:border-slate-500 hover:bg-[#17223B]'
                      }`}
                    >
                      <span className="flex items-center space-x-3 text-sm font-semibold">
                        <span className={isActive ? 'text-white' : 'text-slate-300'}>{opt.icon}</span>
                        <span>{opt.label}</span>
                      </span>
                      <span
                        className={`text-xs font-medium lowercase ${
                          isActive ? 'text-blue-100' : 'text-slate-400'
                        }`}
                      >
                        {opt.tag}
                      </span>
                    </button>
                  );
                })}
              </div>

              {/* Username & Password Fields */}
              <div className="space-y-3 pt-1">
                <div>
                  <label htmlFor="login-username" className="block text-xs font-medium text-slate-300 mb-1.5">
                    Username
                  </label>
                  <input
                    id="login-username"
                    type="text"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    placeholder={`Enter username (optional: ${activeOption.defaultUsername})`}
                    autoComplete="username"
                    className="w-full px-3.5 py-2.5 rounded-xl bg-[#0F172A] border border-slate-700/80 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-[#3B82F6] focus:ring-1 focus:ring-[#3B82F6] transition"
                  />
                </div>

                <div>
                  <label htmlFor="login-password" className="block text-xs font-medium text-slate-300 mb-1.5">
                    Password
                  </label>
                  <div className="relative">
                    <input
                      id="login-password"
                      type={showPassword ? 'text' : 'password'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="Enter password"
                      autoComplete="current-password"
                      className="w-full px-3.5 py-2.5 pr-10 rounded-xl bg-[#0F172A] border border-slate-700/80 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-[#3B82F6] focus:ring-1 focus:ring-[#3B82F6] transition"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((prev) => !prev)}
                      aria-label={showPassword ? 'Hide password' : 'Show password'}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-200"
                    >
                      {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                </div>
              </div>

              {error && (
                <div className="flex items-center space-x-2 text-xs text-rose-300 bg-rose-950/50 border border-rose-800/60 px-3 py-2 rounded-lg">
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="w-full py-3 rounded-xl bg-[#2563EB] hover:bg-[#1D4ED8] disabled:opacity-60 text-white text-sm font-semibold shadow-lg shadow-blue-600/30 transition flex items-center justify-center space-x-2"
              >
                {submitting ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <>
                    <span>Continue</span>
                    <ArrowRight className="w-4 h-4" />
                  </>
                )}
              </button>
            </form>

            <div className="mt-4 text-center">
              <button
                type="button"
                onClick={() => {
                  setError(null);
                  setMode('register');
                }}
                className="text-xs font-medium text-[#3B82F6] hover:text-blue-300 transition"
              >
                New citizen? Create an account
              </button>
            </div>
          </>
        ) : (
          <>
            <div className="mb-5 pr-6">
              <h2 id="login-modal-title" className="text-xl font-bold text-white tracking-tight">
                Create Citizen Account
              </h2>
              <p className="text-xs text-slate-400 mt-1">
                Register to submit utility requests & track status
              </p>
            </div>

            <form onSubmit={handleRegisterSubmit} className="space-y-3.5">
              <div>
                <label htmlFor="reg-fullname" className="block text-xs font-medium text-slate-300 mb-1">
                  Full Name
                </label>
                <input
                  id="reg-fullname"
                  type="text"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Enter your full name"
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#0F172A] border border-slate-700/80 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-[#3B82F6] focus:ring-1 focus:ring-[#3B82F6]"
                />
              </div>

              <div>
                <label htmlFor="reg-email" className="block text-xs font-medium text-slate-300 mb-1">
                  Email / Username
                </label>
                <input
                  id="reg-email"
                  type="text"
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="citizen@example.com"
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#0F172A] border border-slate-700/80 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-[#3B82F6] focus:ring-1 focus:ring-[#3B82F6]"
                />
              </div>

              <div>
                <label htmlFor="reg-city" className="block text-xs font-medium text-slate-300 mb-1">
                  City / Ward
                </label>
                <input
                  id="reg-city"
                  type="text"
                  value={city}
                  onChange={(e) => setCity(e.target.value)}
                  placeholder="Vizag"
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#0F172A] border border-slate-700/80 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-[#3B82F6] focus:ring-1 focus:ring-[#3B82F6]"
                />
              </div>

              <div>
                <label htmlFor="reg-password" className="block text-xs font-medium text-slate-300 mb-1">
                  Password
                </label>
                <input
                  id="reg-password"
                  type="password"
                  required
                  minLength={4}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Create password (min 4 chars)"
                  className="w-full px-3.5 py-2.5 rounded-xl bg-[#0F172A] border border-slate-700/80 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-[#3B82F6] focus:ring-1 focus:ring-[#3B82F6]"
                />
              </div>

              {error && (
                <div className="flex items-center space-x-2 text-xs text-rose-300 bg-rose-950/50 border border-rose-800/60 px-3 py-2 rounded-lg">
                  <AlertCircle className="w-3.5 h-3.5 shrink-0" />
                  <span>{error}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="w-full py-3 rounded-xl bg-[#2563EB] hover:bg-[#1D4ED8] disabled:opacity-60 text-white text-sm font-semibold shadow-lg shadow-blue-600/30 transition flex items-center justify-center space-x-2"
              >
                {submitting ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <>
                    <span>Create Account</span>
                    <ArrowRight className="w-4 h-4" />
                  </>
                )}
              </button>
            </form>

            <div className="mt-4 text-center">
              <button
                type="button"
                onClick={() => {
                  setError(null);
                  setMode('login');
                }}
                className="text-xs font-medium text-[#3B82F6] hover:text-blue-300 transition"
              >
                Already have an account? Back to login
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
};
