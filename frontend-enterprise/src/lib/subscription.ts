export const plans = { PRO: '专业版', TEAM: '团队版', TRIAL: '团队版试用', ENTERPRISE: '企业版' };

export type Subscription = {
  state: 'disabled' | 'unbound' | 'expired' | 'active' | 'invalid';
  plan?: keyof typeof plans;
  cloud_tenant_id?: string;
  device_name?: string;
  device_id?: string;
  limits?: Record<string, number>;
  allocated?: Record<string, number>;
  usage?: Record<string, number>;
  offline_until?: number;
  expires_at?: number;
  message?: string;
};
