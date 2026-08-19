export type Course = {
  teaching_class_id: string;
  course_code: string;
  name: string;
  credits: string;
  hours: string;
  teacher: string;
  schedule: string;
  location: string;
  campus: string;
  capacity: number;
  enrolled: number;
  remaining: number;
  conflict_message: string;
  restriction_message: string;
  category: string;
  nature: string;
  selectable: boolean;
  arrangements: Record<string, unknown>[];
};

export type Target = Course & {
  priority: number;
  status: string;
  message: string;
  updated_at: string;
  active: boolean;
};

export type Monitor = {
  account_id?: number;
  status: string;
  deadline?: string;
  round_id?: string;
  started_at?: string;
  last_heartbeat?: string;
  stop_reason?: string;
};

export type Account = {
  id: number;
  student_id: string;
  masked_student_id: string;
  label: string;
  status: string;
  enabled: boolean;
  has_password: boolean;
  last_verified_at: string;
  last_refresh: string;
  round_name: string;
  course_count: number;
  target_count: number;
  completed_count: number;
  attention_count: number;
  locked: boolean;
  monitor: Monitor;
};

export type Settings = {
  base_url: string;
  login_base_url: string;
  site_name: string;
  site_prefix: string;
  url_validated_at: string;
  deadline: string;
  round_id: string;
  timezone: string;
  min_interval_seconds: number;
  max_interval_seconds: number;
  request_spacing_seconds: number;
  max_captcha_attempts: number;
  locked: boolean;
  max_accounts: number;
};

export type LogEvent = {
  id?: number;
  account_id?: number | null;
  created_at: string;
  level?: string;
  event_type: string;
  message?: string;
  data?: Record<string, unknown>;
};

export type Challenge = {
  challenge_id: string;
  account_id: number;
  account_label: string;
  masked_student_id: string;
  kind: "login" | "selection";
  context: string;
  teaching_class_id: string;
  course_name: string;
  expires_in_seconds: number;
  image_data_url?: string;
};

export type Workspace = {
  account: Account;
  courses: Course[];
  targets: Target[];
  monitor: Monitor;
};

export type DashboardState = {
  settings: Settings;
  accounts: Account[];
  selected_account_id: number | null;
  workspace: Workspace | null;
  events: LogEvent[];
  challenges: Challenge[];
};

export type ApiErrorPayload = {
  code: string;
  message: string;
  image_data_url?: string;
  context?: string;
  challenge_id?: string;
  account_id?: number;
  kind?: "login" | "selection";
  details?: Record<string, unknown>;
};

// Auth types -------------------------------------------------------------

export type User = {
  id: number;
  username: string;
  email: string;
  nickname: string;
  is_admin: number;
  uses_left: number;
  created_at: string;
  updated_at: string;
};

export type AuthResponse = {
  token: string;
  user: User;
};

export type MeResponse = {
  authenticated: boolean;
  user: User | null;
};

export type UserProfileUpdate = {
  nickname?: string | null;
  email?: string | null;
  password?: string | null;
};

// Admin types --------------------------------------------------------------

export type AdminToken = {
  id: number;
  token: string;
  note: string;
  uses: number;
  created_at: string;
  expires_at: string;
  used_by: number | null;
  used_at: string;
  used_by_username?: string | null;
};

export type AdminUser = User & {
  account_count: number;
};

export type AdminAccountData = {
  id: number;
  user_id: number | null;
  student_id: string;
  label: string;
  status: string;
  enabled: number | boolean;
  password: string;
  monitor_status: string;
  course_count: number;
  target_count: number;
  completed_count: number;
  courses: Course[];
  targets: (Course & { priority: number; status: string; message: string })[];
};

export type AdminUserData = {
  user: AdminUser;
  accounts: AdminAccountData[];
};
