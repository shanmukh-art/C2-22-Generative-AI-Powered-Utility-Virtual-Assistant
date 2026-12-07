import axios from 'axios';
import {
  User, ChatMessage, ServiceRequest, Complaint,
  OperationalLog, KnowledgeDocument, AuditLog
} from '../types';

const API_BASE = import.meta.env.VITE_API_URL
  ? `${import.meta.env.VITE_API_URL.replace(/\/+$/, '')}/api`
  : '/api';

const client = axios.create({
  baseURL: API_BASE,
  headers: {
    'Content-Type': 'application/json'
  }
});

// Interceptor to attach active persona identifier
client.interceptors.request.use((config) => {
  const activeUserId = localStorage.getItem('utilityai_active_user_id') || 'CUST0001';
  config.headers.Authorization = `Bearer ${activeUserId}`;
  config.headers['X-User-Id'] = activeUserId;
  return config;
});

// Interceptor to handle unauthenticated (401) responses cleanly
client.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response && error.response.status === 401) {
      window.dispatchEvent(new CustomEvent('utilityai:unauthorized'));
    }
    return Promise.reject(error);
  }
);
export const authApi = {
  getMe: async (): Promise<User> => {
    const res = await client.get('/auth/me');
    return res.data;
  },
  login: async (payload: { role: string; username?: string; password?: string }): Promise<{ success: boolean; user: User }> => {
    const res = await client.post('/auth/login', payload);
    return res.data;
  },
  register: async (payload: { name: string; email: string; password: string; city?: string }): Promise<{ success: boolean; user: User }> => {
    const res = await client.post('/auth/register', payload);
    return res.data;
  },
  updateProfile: async (data: Partial<User>): Promise<{ success: boolean; user: User; message: string }> => {
    const res = await client.put('/auth/profile', data);
    return res.data;
  }
};

export const chatApi = {
  sendMessage: async (message: string, sessionId?: string, role?: string, userId?: string) => {
    const res = await client.post('/chat', {
      message,
      session_id: sessionId,
      role,
      user_id: userId
    });
    return res.data;
  },
  getHistory: async (sessionId?: string) => {
    const res = await client.get('/chat/history', { params: { session_id: sessionId } });
    return res.data.history || [];
  }
};

export const requestsApi = {
  listRequests: async (params?: any) => {
    const res = await client.get('/requests', { params });
    return res.data;
  },
  getRequest: async (id: string): Promise<ServiceRequest> => {
    const res = await client.get(`/requests/${id}`);
    return res.data;
  },
  createRequest: async (data: any) => {
    const res = await client.post('/requests', data);
    return res.data;
  },
  getTracking: async (id: string) => {
    const res = await client.get(`/requests/${id}/tracking`);
    return res.data;
  },
  updateDispatch: async (id: string, data: any) => {
    const res = await client.patch(`/requests/${id}/dispatch`, data);
    return res.data;
  },
  updateRequest: async (id: string, data: any) => {
    const res = await client.patch(`/requests/${id}`, data);
    return res.data;
  }
};

export const complaintsApi = {
  listComplaints: async (params?: any) => {
    const res = await client.get('/complaints', { params });
    return res.data;
  },
  getComplaint: async (id: string): Promise<Complaint> => {
    const res = await client.get(`/complaints/${id}`);
    return res.data;
  },
  createComplaint: async (data: any) => {
    const res = await client.post('/complaints', data);
    return res.data;
  },
  updateComplaint: async (id: string, data: any) => {
    const res = await client.patch(`/complaints/${id}`, data);
    return res.data;
  }
};

export const operationsApi = {
  getStats: async () => {
    const res = await client.get('/operations/stats');
    return res.data;
  },
  getLogs: async (params?: any) => {
    const res = await client.get('/operations/logs', { params });
    return res.data.logs || [];
  },
  summarize: async (data?: any) => {
    const res = await client.post('/operations/summarize', data || {});
    return res.data;
  }
};

export const knowledgeApi = {
  listDocuments: async () => {
    const res = await client.get('/knowledge/documents');
    return res.data;
  },
  search: async (query: string, topK: number = 4) => {
    const res = await client.post('/knowledge/search', { query, top_k: topK });
    return res.data.results || [];
  },
  ingest: async (data: any) => {
    const res = await client.post('/knowledge/ingest', data);
    return res.data;
  },
  uploadDocument: async (file: File, meta?: { category?: string; visibility?: string; utility?: string; role?: string }) => {
    const base64Data = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => reject(new Error('Failed to read file'));
      reader.readAsDataURL(file);
    });
    const res = await client.post('/knowledge/upload', {
      filename: file.name,
      file_base64: base64Data,
      title: file.name,
      scope: (meta?.visibility || 'public').toLowerCase(),
      utility: meta?.utility || (meta?.category === 'Tariff Schedule' ? 'Electricity' : 'Electricity'),
      version: '2026.1'
    });
    return res.data;
  },
  delete: async (id: string) => {
    const res = await client.delete(`/knowledge/documents/${id}`);
    return res.data;
  }
};

export interface CreateUserPayload {
  name: string;
  email: string;
  department?: string;
  phone?: string;
  city?: string;
  user_id?: string;
  password?: string;
}

export interface CreateUserResult {
  success: boolean;
  message: string;
  user: User;
  activation_link?: string;
  email_delivery: string;
}

export const adminApi = {
  listUsers: async (
    params?: number | { limit?: number; skip?: number; role?: string; status?: string; search?: string }
  ): Promise<User[]> => {
    const queryParams = typeof params === 'number' ? { limit: params } : params;
    const res = await client.get('/admin/users', { params: queryParams });
    return res.data.users || [];
  },
  listAuditLogs: async (limit: number = 100): Promise<AuditLog[]> => {
    const res = await client.get('/admin/audit-logs', { params: { limit } });
    return res.data.logs || [];
  },
  createEmployee: async (data: CreateUserPayload): Promise<CreateUserResult> => {
    const res = await client.post('/admin/users/employee', data);
    return res.data;
  },
  createAdministrator: async (data: CreateUserPayload): Promise<CreateUserResult> => {
    const res = await client.post('/admin/users/administrator', data);
    return res.data;
  },
  updateUserStatus: async (
    userId: string,
    data: { is_active: boolean; reason?: string }
  ): Promise<{ success: boolean; message: string; user: User }> => {
    const res = await client.patch(`/admin/users/${userId}/status`, data);
    return res.data;
  }
};

export const settingsApi = {
  getSystemSettings: async () => {
    const res = await client.get('/settings/system');
    return res.data;
  },
  updateSystemSettings: async (payload: any) => {
    const res = await client.put('/settings/system', payload);
    return res.data;
  },
  getIntegrations: async () => {
    const res = await client.get('/settings/integrations');
    return res.data;
  },
  testIntegration: async (serviceName: string) => {
    const res = await client.post(`/settings/integrations/${encodeURIComponent(serviceName)}/test`);
    return res.data;
  }
};
