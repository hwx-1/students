import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BookOpen,
  Check,
  ChevronDown,
  CircleHelp,
  CircleStop,
  Clock3,
  Download,
  Eye,
  EyeOff,
  Filter,
  GripVertical,
  KeyRound,
  ListFilter,
  LoaderCircle,
  LockKeyhole,
  LogOut,
  MapPin,
  Network,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  UserRound,
  UsersRound,
  Wifi,
  X,
  Zap,
} from "lucide-react";
import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { DashboardApiError, api, getStoredToken, getState, logout, postJson, putJson } from "../api";
import { navigate } from "../router";
import { useAuthContext } from "../App";
import type {
  Account,
  Challenge,
  Course,
  DashboardState,
  LogEvent,
  Settings,
  Target,
  Workspace,
} from "../types";

type Toast = { tone: "success" | "error" | "info"; message: string };
type AccountModalState = { mode: "add" } | { mode: "edit"; account: Account };

const monitorActive = (status?: string) =>
  ["running", "waiting_manual_login", "backing_off", "stopping"].includes(status ?? "");

const statusMeta: Record<string, { label: string; tone: string }> = {
  idle: { label: "尚未启动", tone: "neutral" },
  running: { label: "监控中", tone: "active" },
  waiting_manual_login: { label: "等待登录验证", tone: "warning" },
  backing_off: { label: "网络退避", tone: "warning" },
  stopping: { label: "正在停止", tone: "warning" },
  stopped: { label: "已停止", tone: "neutral" },
  interrupted: { label: "意外中断", tone: "danger" },
  expired: { label: "已到截止时间", tone: "warning" },
  completed: { label: "全部完成", tone: "success" },
  completed_with_errors: { label: "完成，有异常", tone: "warning" },
};

const targetStatusMeta: Record<string, { label: string; tone: string }> = {
  pending: { label: "等待名额", tone: "neutral" },
  waiting_manual: { label: "需要验证码", tone: "warning" },
  verifying: { label: "等待双重复核", tone: "warning" },
  needs_remap: { label: "待重新匹配", tone: "danger" },
  remap_ready: { label: "待确认匹配", tone: "warning" },
  done: { label: "已确认成功", tone: "success" },
  done_unverified: { label: "接口成功", tone: "success" },
  failed: { label: "无法选择", tone: "danger" },
  paused: { label: "已暂停", tone: "warning" },
};

const weekdayOptions = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"];

function shortTime(value?: string) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value.replace("T", " ").slice(0, 16);
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(parsed);
}

function eventTime(value: string) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value.slice(11, 19);
  return parsed.toLocaleTimeString("zh-CN", { hour12: false });
}

function capacityPercent(course: Course) {
  if (!course.capacity) return 0;
  return Math.min(100, Math.round((course.enrolled / course.capacity) * 100));
}

type DashboardPageProps = Record<string, never>;

export default function DashboardPage(_props: DashboardPageProps = {}) {
  const { user, logout: authLogout, refresh: refreshUser } = useAuthContext();
  const [state, setState] = useState<DashboardState | null>(null);
  const [selectedAccountId, setSelectedAccountId] = useState<number | null>(null);
  const selectedRef = useRef<number | null>(null);
  const [initialLoading, setInitialLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [principleOpen, setPrincipleOpen] = useState(false);
  const [accountModal, setAccountModal] = useState<AccountModalState | null>(null);
  const [captcha, setCaptcha] = useState<Challenge | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);
  const [userMenuOpen, setUserMenuOpen] = useState(false);

  const showToast = useCallback((tone: Toast["tone"], message: string) => {
    setToast({ tone, message });
    window.setTimeout(() => setToast(null), 3800);
  }, []);

  const loadState = useCallback(async (accountId?: number | null, quiet = false) => {
    try {
      const requested = accountId === undefined ? selectedRef.current : accountId;
      const next = await getState(requested);
      setState(next);
      selectedRef.current = next.selected_account_id;
      setSelectedAccountId(next.selected_account_id);
    } catch (error) {
      if (!quiet) {
        showToast("error", error instanceof Error ? error.message : "无法读取本地状态");
      }
    } finally {
      setInitialLoading(false);
    }
  }, [showToast]);

  const showError = useCallback(
    (error: unknown) => {
      if (error instanceof DashboardApiError) {
        if (error.code === "manual_login_required" && error.imageDataUrl && error.challengeId) {
          const account = state?.accounts.find((item) => item.id === error.accountId);
          setCaptcha({
            challenge_id: error.challengeId,
            account_id: error.accountId ?? 0,
            account_label: account?.label ?? "账号",
            masked_student_id: account?.masked_student_id ?? "",
            kind: "login",
            context: error.context ?? "verify",
            teaching_class_id: "",
            course_name: "",
            expires_in_seconds: 120,
            image_data_url: error.imageDataUrl,
          });
          void loadState(error.accountId, true);
          return;
        }
        showToast("error", error.message);
        return;
      }
      showToast("error", error instanceof Error ? error.message : "发生未知错误");
    },
    [loadState, showToast, state?.accounts],
  );

  useEffect(() => {
    void loadState(null);
    const sseToken = getStoredToken();
    const source = new EventSource(
      sseToken ? `/api/events?token=${encodeURIComponent(sseToken)}` : "/api/events",
    );
    source.addEventListener("update", (raw) => {
      try {
        const event = JSON.parse((raw as MessageEvent).data) as LogEvent;
        if (event.event_type !== "keepalive") void loadState(undefined, true);
      } catch {
        // 下一次事件或手动操作会重新同步完整状态。
      }
    });
    return () => source.close();
  }, [loadState]);

  async function runAction(name: string, action: () => Promise<unknown>, success?: string) {
    setBusy(name);
    try {
      await action();
      await loadState(undefined, true);
      void refreshUser(); // 同步最新剩余使用次数
      if (success) showToast("success", success);
    } catch (error) {
      showError(error);
      if (error instanceof DashboardApiError && error.code === "quota_exhausted") {
        void refreshUser();
      }
    } finally {
      setBusy("");
    }
  }

  async function chooseAccount(accountId: number) {
    selectedRef.current = accountId;
    setSelectedAccountId(accountId);
    await loadState(accountId, true);
  }

  async function openChallenge(item: Challenge) {
    setBusy("challenge-open");
    try {
      let full: Challenge;
      if (item.challenge_id) {
        full = await api<Challenge>(`/api/challenges/${item.challenge_id}`);
      } else {
        full = await postJson<Challenge>(
          `/api/accounts/${item.account_id}/targets/${encodeURIComponent(item.teaching_class_id)}/captcha`,
        );
      }
      setCaptcha(full);
    } catch (error) {
      showError(error);
    } finally {
      setBusy("");
    }
  }

  function handleLogout() {
    logout(); // 清除 localStorage token
    authLogout(); // 同步上下文状态
    navigate("/"); // 回到首页
  }

  if (initialLoading || !state || !user) return <LoadingScreen />;

  const anyActive = state.accounts.some((account) => monitorActive(account.monitor.status));
  const workspace = state.workspace;
  const displayName = user.nickname || user.username;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-block">
          <div className="brand-mark" aria-hidden="true"><Eye size={21} strokeWidth={2.4} /></div>
          <div><div className="brand-name">沈大 · 课巡</div><div className="brand-subtitle">公选课多账号本地监控台</div></div>
        </div>
        <div className="topbar-actions">
          {state.challenges.length > 0 && (
            <button className="attention-button" onClick={() => void openChallenge(state.challenges[0])}>
              <KeyRound size={15} /> {state.challenges.length} 项待处理
            </button>
          )}
          <button className="principle-button" onClick={() => setPrincipleOpen(true)}><CircleHelp size={15} /> 选课原理</button>
          {!user.is_admin && (
            <div className={`local-pill quota-pill${user.uses_left <= 0 ? " quota-empty" : ""}`}>
              <Zap size={14} />
              {user.uses_left > 0 ? `剩余 ${user.uses_left} 次` : "次数已用完"}
            </div>
          )}
          <div className="local-pill"><Wifi size={14} /> 仅本机可见</div>
          <button className="icon-button" onClick={() => setSettingsOpen(true)} aria-label="打开全局设置"><Settings2 size={19} /></button>
          <div className="user-menu-wrap">
            <button
              className="account-chip user-menu-trigger"
              onClick={() => setUserMenuOpen((v) => !v)}
              aria-haspopup="menu"
              aria-expanded={userMenuOpen}
            >
              <div className="account-avatar"><UserRound size={16} /></div>
              <div>
                <span>登录用户</span>
                <strong>{displayName}</strong>
              </div>
            </button>
            {userMenuOpen && (
              <>
                <div className="menu-backdrop" onClick={() => setUserMenuOpen(false)} />
                <div className="user-menu" role="menu">
                  <div className="user-menu-head">
                    <strong>{displayName}</strong>
                    <span>@{user.username}{user.is_admin ? " · 管理员" : ""}</span>
                  </div>
                  {!!user.is_admin && (
                    <button
                      role="menuitem"
                      className="user-menu-item"
                      onClick={() => navigate("/admin")}
                    >
                      <ShieldCheck size={16} /> 管理面板
                    </button>
                  )}
                  <button role="menuitem" className="user-menu-item danger" onClick={handleLogout}>
                    <LogOut size={16} /> 退出登录
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      </header>

      <main>
        <section className="multi-hero">
          <div className="hero-copy">
            <div className="eyebrow"><Sparkles size={15} /> 多账号错峰守候</div>
            <h1>每个账号各自选课，<br />彼此互不打扰。</h1>
            <p>共享一个选课中心网址，每个账号保存自己的课程表、优先队列与登录会话。一个任务遇到验证码，其他任务继续运行。</p>
          </div>
          <GlobalControlCard
            state={state}
            anyActive={anyActive}
            busy={busy}
            onStart={() => void runAction("start-all", () => postJson("/api/monitors/start-all"), "已启动所有就绪账号")}
            onStop={() => void runAction("stop-all", () => postJson("/api/monitors/stop-all"), "正在停止全部账号")}
            onRefresh={() => void runAction("refresh-all", () => postJson("/api/accounts/refresh-all"), "已完成批量刷新")}
            onSettings={() => setSettingsOpen(true)}
          />
        </section>

        {state.challenges.length > 0 && (
          <ChallengeBanner challenges={state.challenges} onOpen={(item) => void openChallenge(item)} />
        )}

        <AccountOverview
          accounts={state.accounts}
          selectedId={selectedAccountId}
          onSelect={(id) => void chooseAccount(id)}
        />

        <section className="account-layout">
          <AccountSidebar
            accounts={state.accounts}
            selectedId={selectedAccountId}
            maxAccounts={state.settings.max_accounts}
            onSelect={(id) => void chooseAccount(id)}
            onAdd={() => setAccountModal({ mode: "add" })}
          />
          <div className="account-workspace">
            {!workspace ? (
              <NoAccount onAdd={() => setAccountModal({ mode: "add" })} />
            ) : (
              <WorkspaceView
                workspace={workspace}
                settings={state.settings}
                busy={busy}
                onEdit={() => setAccountModal({ mode: "edit", account: workspace.account })}
                onDelete={() => {
                  if (!window.confirm(`确定删除「${workspace.account.label}」？课程目标和钥匙串密码也会删除。`)) return;
                  void runAction("delete-account", () => api(`/api/accounts/${workspace.account.id}`, { method: "DELETE" }), "账号已删除");
                }}
                onVerify={() => void runAction("verify", () => postJson(`/api/accounts/${workspace.account.id}/verify`), "账号验证成功")}
                onRefresh={() => void runAction("refresh", () => postJson(`/api/accounts/${workspace.account.id}/courses/refresh`), "课程信息已经刷新")}
                onStart={() => void runAction("start", () => postJson(`/api/accounts/${workspace.account.id}/monitor/start`), "该账号监控已启动")}
                onResume={() => void runAction("resume", () => postJson(`/api/accounts/${workspace.account.id}/monitor/resume`), "该账号监控已恢复")}
                onStop={() => void runAction("stop", () => postJson(`/api/accounts/${workspace.account.id}/monitor/stop`), "正在安全停止")}
                onTargets={(ids) => void runAction("targets", () => putJson(`/api/accounts/${workspace.account.id}/targets`, { teaching_class_ids: ids }))}
                onConfirmRemap={() => void runAction("remap", () => postJson(`/api/accounts/${workspace.account.id}/targets/confirm-remap`), "旧目标匹配已经确认")}
                onManualCaptcha={(target) => void openChallenge({
                  challenge_id: "",
                  account_id: workspace.account.id,
                  account_label: workspace.account.label,
                  masked_student_id: workspace.account.masked_student_id,
                  kind: "selection",
                  context: "monitor",
                  teaching_class_id: target.teaching_class_id,
                  course_name: target.name,
                  expires_in_seconds: 0,
                })}
              />
            )}
          </div>
        </section>

        <ActivityLog events={state.events} accounts={state.accounts} />
      </main>

      {settingsOpen && (
        <GlobalSettingsModal
          settings={state.settings}
          saving={busy === "settings"}
          onClose={() => setSettingsOpen(false)}
          onValidate={async (baseUrl) => api("/api/settings/validate-url", { method: "POST", body: JSON.stringify({ base_url: baseUrl }), headers: { "Content-Type": "application/json", "X-SYU-Client": "dashboard" } })}
          onSave={async (values) => {
            setBusy("settings");
            try {
              await putJson("/api/settings", values);
              await loadState(undefined, true);
              setSettingsOpen(false);
              showToast("success", "全局设置已保存");
            } catch (error) {
              showError(error);
            } finally {
              setBusy("");
            }
          }}
        />
      )}

      {principleOpen && <SelectionPrincipleModal onClose={() => setPrincipleOpen(false)} />}

      {accountModal && (
        <AccountModal
          value={accountModal}
          saving={busy === "account-save"}
          onClose={() => setAccountModal(null)}
          onSave={async (values) => {
            setBusy("account-save");
            try {
              if (accountModal.mode === "add") {
                const next = await postJson<DashboardState>("/api/accounts", values);
                const id = next.selected_account_id ?? next.accounts.at(-1)?.id ?? null;
                if (id) selectedRef.current = id;
              } else {
                await putJson(`/api/accounts/${accountModal.account.id}`, values);
              }
              await loadState(undefined, true);
              setAccountModal(null);
              showToast("success", accountModal.mode === "add" ? "账号已添加" : "账号已更新");
            } catch (error) {
              showError(error);
            } finally {
              setBusy("");
            }
          }}
        />
      )}

      {captcha && captcha.image_data_url && (
        <CaptchaModal
          value={captcha}
          submitting={busy === "captcha-submit"}
          onClose={() => setCaptcha(null)}
          onRefresh={async () => {
            try {
              const fresh = await postJson<Challenge>(`/api/challenges/${captcha.challenge_id}/refresh`);
              setCaptcha(fresh);
            } catch (error) {
              showError(error);
            }
          }}
          onSubmit={async (code) => {
            setBusy("captcha-submit");
            try {
              await postJson(`/api/challenges/${captcha.challenge_id}`, { code });
              setCaptcha(null);
              if (captcha.kind === "login" && captcha.context === "verify") {
                setAccountModal(null);
              }
              await loadState(captcha.account_id, true);
              showToast("success", "验证码已提交，对应任务继续运行");
            } catch (error) {
              showError(error);
              if (error instanceof DashboardApiError && ["captcha_invalid", "captcha_expired"].includes(error.code)) {
                try {
                  const fresh = await api<Challenge>(`/api/challenges/${captcha.challenge_id}`);
                  setCaptcha(fresh);
                } catch {
                  await loadState(undefined, true);
                }
              }
            } finally {
              setBusy("");
            }
          }}
        />
      )}

      {toast && <div className={`toast toast-${toast.tone}`}>{toast.message}</div>}
    </div>
  );
}

function LoadingScreen() {
  return <div className="loading-screen"><div className="brand-mark"><Eye size={22} /></div><div className="loading-line"><span /></div><p>正在打开课巡控制台…</p></div>;
}

function GlobalControlCard({ state, anyActive, busy, onStart, onStop, onRefresh, onSettings }: { state: DashboardState; anyActive: boolean; busy: string; onStart: () => void; onStop: () => void; onRefresh: () => void; onSettings: () => void }) {
  const running = state.accounts.filter((account) => monitorActive(account.monitor.status)).length;
  const ready = state.accounts.filter((account) => account.status === "verified" && account.target_count > 0).length;
  return (
    <aside className="global-control-card">
      <div className="global-control-head"><div><span className="section-kicker">全部账号</span><h2>统一控制</h2></div><span className={`status-badge status-${anyActive ? "active" : "neutral"}`}><i /> {anyActive ? `${running} 个运行中` : "当前静止"}</span></div>
      <div className="global-metrics"><div><span>账号</span><strong>{state.accounts.length}<small> / {state.settings.max_accounts}</small></strong></div><div><span>可启动</span><strong>{ready}</strong></div><div><span>统一截止</span><strong>{shortTime(state.settings.deadline)}</strong></div></div>
      <div className="monitor-note"><Network size={16} /><p>账号会错峰请求并保持独立 Cookie；浏览器关闭后后台仍继续。</p></div>
      <div className="monitor-actions">
        {anyActive ? <button className="danger-button" onClick={onStop} disabled={busy !== ""}>{busy === "stop-all" ? <LoaderCircle className="spin" size={17} /> : <CircleStop size={17} />} 全部停止</button> : <button className="primary-button" onClick={onStart} disabled={busy !== "" || ready === 0}>{busy === "start-all" ? <LoaderCircle className="spin" size={17} /> : <Play size={17} />} 全部启动</button>}
        <button className="ghost-button" onClick={onRefresh} disabled={busy !== "" || anyActive || state.accounts.length === 0}><RefreshCw size={16} /> 刷新全部</button>
        <button className="ghost-button" onClick={onSettings} disabled={anyActive}><Settings2 size={16} /> 全局设置</button>
      </div>
    </aside>
  );
}

function ChallengeBanner({ challenges, onOpen }: { challenges: Challenge[]; onOpen: (item: Challenge) => void }) {
  return (
    <section className="challenge-banner">
      <div className="challenge-banner-icon"><KeyRound size={20} /></div>
      <div><strong>{challenges.length} 项验证码等待处理</strong><p>失败任务已隔离，其他账号和课程仍在继续。</p></div>
      <div className="challenge-pills">{challenges.slice(0, 4).map((item, index) => <button key={item.challenge_id || `${item.account_id}-${item.teaching_class_id}-${index}`} onClick={() => onOpen(item)}><span>{item.account_label}</span>{item.kind === "login" ? "登录验证" : item.course_name}</button>)}</div>
    </section>
  );
}

function AccountOverview({ accounts, selectedId, onSelect }: { accounts: Account[]; selectedId: number | null; onSelect: (id: number) => void }) {
  if (accounts.length === 0) return null;
  return (
    <section className="overview-section">
      <div className="section-heading-inline"><div><span className="section-kicker">运行总览</span><h2>账号状态一眼看清</h2></div><span>{accounts.length} 个账号</span></div>
      <div className="account-overview-grid">{accounts.map((account) => {
        const meta = statusMeta[account.monitor.status] ?? statusMeta.idle;
        return <button key={account.id} className={`account-overview-card ${selectedId === account.id ? "selected" : ""}`} onClick={() => onSelect(account.id)}><div className="overview-card-head"><div className="account-avatar"><UserRound size={16} /></div><div><strong>{account.label}</strong><span>{account.masked_student_id}</span></div><i className={`overview-status status-${meta.tone}`} /></div><div className="overview-progress"><span>目标进度</span><strong>{account.completed_count}/{account.target_count}</strong></div><div className="overview-track"><i style={{ width: `${account.target_count ? (account.completed_count / account.target_count) * 100 : 0}%` }} /></div><small>{meta.label}{account.attention_count > 0 ? ` · ${account.attention_count} 项待处理` : ""}</small></button>;
      })}</div>
    </section>
  );
}

function AccountSidebar({ accounts, selectedId, maxAccounts, onSelect, onAdd }: { accounts: Account[]; selectedId: number | null; maxAccounts: number; onSelect: (id: number) => void; onAdd: () => void }) {
  return (
    <aside className="account-sidebar panel">
      <div className="account-sidebar-head"><div><span className="section-kicker">账号工作区</span><h2>账号列表</h2></div><span>{accounts.length}/{maxAccounts}</span></div>
      <div className="account-nav">{accounts.map((account) => {
        const meta = statusMeta[account.monitor.status] ?? statusMeta.idle;
        return <button key={account.id} className={selectedId === account.id ? "active" : ""} onClick={() => onSelect(account.id)}><div className="account-avatar"><UserRound size={16} /></div><div><strong>{account.label}</strong><span>{account.masked_student_id} · {meta.label}</span></div>{account.attention_count > 0 && <em>{account.attention_count}</em>}</button>;
      })}</div>
      <button className="add-account-button" onClick={onAdd} disabled={accounts.length >= maxAccounts}><Plus size={17} /> 添加账号</button>
      <div className="sidebar-security"><ShieldCheck size={15} /><span>每个密码分别保存于 macOS 钥匙串。</span></div>
    </aside>
  );
}

function NoAccount({ onAdd }: { onAdd: () => void }) {
  return <section className="panel no-account"><div className="empty-icon"><UsersRound size={30} /></div><h2>添加第一个账号</h2><p>账号只需要学号、密码和备注。登录验证成功后即可获取它自己的公选课列表。</p><button className="primary-button" onClick={onAdd}><Plus size={17} /> 添加账号</button></section>;
}

function WorkspaceView({ workspace, settings, busy, onEdit, onDelete, onVerify, onRefresh, onStart, onResume, onStop, onTargets, onConfirmRemap, onManualCaptcha }: { workspace: Workspace; settings: Settings; busy: string; onEdit: () => void; onDelete: () => void; onVerify: () => void; onRefresh: () => void; onStart: () => void; onResume: () => void; onStop: () => void; onTargets: (ids: string[]) => void; onConfirmRemap: () => void; onManualCaptcha: (target: Target) => void }) {
  const account = workspace.account;
  const active = monitorActive(workspace.monitor.status);
  const selectedIds = workspace.targets.map((target) => target.teaching_class_id);
  const remapReady = workspace.targets.some((target) => target.status === "remap_ready");
  const needsRemap = workspace.targets.some((target) => target.status === "needs_remap");
  return (
    <>
      <WorkspaceHeader workspace={workspace} settings={settings} busy={busy} onEdit={onEdit} onDelete={onDelete} onVerify={onVerify} onRefresh={onRefresh} onStart={onStart} onResume={onResume} onStop={onStop} />
      {(remapReady || needsRemap) && <div className={`remap-banner ${remapReady ? "ready" : ""}`}><AlertTriangle size={18} /><div><strong>{remapReady ? "旧目标已找到精确匹配" : "旧目标等待重新匹配"}</strong><p>{remapReady ? "请确认课程编号、教学班编号和上课时间后恢复监控。" : "先刷新该账号课程；无法精确匹配的目标需要重新选择。"}</p></div>{remapReady && <button className="primary-button" onClick={onConfirmRemap} disabled={busy !== ""}><Check size={16} /> 确认匹配</button>}</div>}
      <StatsRow workspace={workspace} />
      <section className="workspace-grid">
        <CourseBrowser courses={workspace.courses} targets={workspace.targets} selectedIds={selectedIds} disabled={active || busy === "targets" || needsRemap || remapReady} onSelect={(course) => onTargets([...selectedIds, course.teaching_class_id])} />
        <TargetQueue targets={workspace.targets} disabled={active || busy === "targets" || needsRemap || remapReady} onChange={onTargets} onManualCaptcha={onManualCaptcha} />
      </section>
    </>
  );
}

function WorkspaceHeader({ workspace, settings, busy, onEdit, onDelete, onVerify, onRefresh, onStart, onResume, onStop }: { workspace: Workspace; settings: Settings; busy: string; onEdit: () => void; onDelete: () => void; onVerify: () => void; onRefresh: () => void; onStart: () => void; onResume: () => void; onStop: () => void }) {
  const account = workspace.account;
  const monitor = workspace.monitor;
  const meta = statusMeta[monitor.status] ?? statusMeta.idle;
  const active = monitorActive(monitor.status);
  const resumable = ["interrupted", "stopped"].includes(monitor.status);
  const canStart = account.status === "verified" && account.has_password && workspace.targets.length > 0 && Boolean(settings.deadline) && !workspace.targets.some((target) => ["needs_remap", "remap_ready"].includes(target.status));
  return (
    <section className="workspace-header panel">
      <div className="workspace-identity"><div className="large-account-avatar"><UserRound size={23} /></div><div><span className="section-kicker">当前账号</span><h2>{account.label}</h2><p>{account.masked_student_id} · {account.status === "verified" ? "登录已验证" : "等待验证"}{account.round_name ? ` · ${account.round_name}` : ""}</p></div></div>
      <div className="workspace-status"><span className={`status-badge status-${meta.tone}`}><i /> {meta.label}</span><small>最后刷新 {shortTime(account.last_refresh)}</small></div>
      <div className="workspace-actions">
        {account.status !== "verified" && <button className="primary-button" onClick={onVerify} disabled={busy !== ""}>{busy === "verify" ? <LoaderCircle className="spin" size={16} /> : <ShieldCheck size={16} />} 验证账号</button>}
        <button className="ghost-button" onClick={onRefresh} disabled={busy !== "" || active || account.status !== "verified"}>{busy === "refresh" ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} 刷新课程</button>
        {active ? <button className="danger-button" onClick={onStop} disabled={busy !== "" || monitor.status === "stopping"}><CircleStop size={16} /> 停止</button> : resumable ? <button className="primary-button" onClick={onResume} disabled={busy !== "" || !canStart}><RotateCcw size={16} /> 恢复</button> : <button className="primary-button" onClick={onStart} disabled={busy !== "" || !canStart}><Play size={16} /> 启动</button>}
        <button className="icon-button" onClick={onEdit} disabled={active} aria-label="编辑账号"><Pencil size={17} /></button>
        <button className="icon-button danger-icon" onClick={onDelete} disabled={active} aria-label="删除账号"><Trash2 size={17} /></button>
      </div>
    </section>
  );
}

function StatsRow({ workspace }: { workspace: Workspace }) {
  const available = workspace.courses.filter((course) => course.remaining > 0).length;
  const full = workspace.courses.filter((course) => course.remaining <= 0).length;
  const completed = workspace.targets.filter((target) => target.status.startsWith("done")).length;
  return <section className="stats-row" aria-label="课程概览"><div className="stat-card"><BookOpen /><span>已解析教学班</span><strong>{workspace.courses.length}</strong></div><div className="stat-card"><Activity /><span>当前有余量</span><strong>{available}</strong></div><div className="stat-card"><Clock3 /><span>已满待监控</span><strong>{full}</strong></div><div className="stat-card stat-accent"><ShieldCheck /><span>目标进度</span><strong>{completed}/{workspace.targets.length}</strong></div></section>;
}

function CourseBrowser({ courses, targets, selectedIds, disabled, onSelect }: { courses: Course[]; targets: Target[]; selectedIds: string[]; disabled: boolean; onSelect: (course: Course) => void }) {
  const [query, setQuery] = useState("");
  const [weekday, setWeekday] = useState("");
  const [category, setCategory] = useState("");
  const [campus, setCampus] = useState("");
  const [availability, setAvailability] = useState("all");
  const [sort, setSort] = useState("code");
  const categories = useMemo(() => [...new Set(courses.map((course) => course.category).filter(Boolean))].sort(), [courses]);
  const campuses = useMemo(() => [...new Set(courses.map((course) => course.campus).filter(Boolean))].sort(), [courses]);
  const filtered = useMemo(() => {
    const normalized = query.trim().toLowerCase();
    const result = courses.filter((course) => {
      const haystack = `${course.course_code} ${course.name} ${course.teacher}`.toLowerCase();
      if (normalized && !haystack.includes(normalized)) return false;
      if (weekday && !course.schedule.includes(weekday)) return false;
      if (category && course.category !== category) return false;
      if (campus && course.campus !== campus) return false;
      if (availability === "available" && course.remaining <= 0) return false;
      if (availability === "full" && course.remaining > 0) return false;
      return true;
    });
    return result.sort((left, right) => sort === "remaining" ? right.remaining - left.remaining : sort === "schedule" ? left.schedule.localeCompare(right.schedule, "zh-CN") : left.course_code.localeCompare(right.course_code, "zh-CN"));
  }, [availability, campus, category, courses, query, sort, weekday]);
  return (
    <section className="panel course-panel"><div className="panel-heading"><div><span className="section-kicker">课程信息表</span><h2>挑选这个账号想守候的课</h2></div><span className="result-count">{filtered.length} 个教学班</span></div><div className="filter-bar"><label className="search-field"><Search size={17} /><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索课程、编号或教师" /></label><Select value={weekday} onChange={setWeekday} icon={<Clock3 size={15} />} label="全部星期" options={weekdayOptions} /><Select value={category} onChange={setCategory} icon={<ListFilter size={15} />} label="全部类别" options={categories} /><Select value={campus} onChange={setCampus} icon={<MapPin size={15} />} label="全部校区" options={campuses} /><Select value={availability} onChange={setAvailability} icon={<Filter size={15} />} label="全部余量" options={["available", "full"]} optionLabels={{ available: "只看有余量", full: "只看已满" }} /><Select value={sort} onChange={setSort} icon={<ArrowDown size={15} />} label="按课程编号" options={["remaining", "schedule"]} optionLabels={{ remaining: "按余量排序", schedule: "按上课时间" }} /></div>
      {courses.length === 0 ? <div className="empty-state"><div className="empty-icon"><BookOpen size={28} /></div><h3>还没有课程信息</h3><p>验证账号后，点击上方“刷新课程”。</p></div> : filtered.length === 0 ? <div className="empty-state compact"><Search size={26} /><h3>没有匹配的课程</h3><p>试试清空筛选条件。</p></div> : <div className="course-table-wrap"><table className="course-table"><thead><tr><th>课程</th><th>教师与时间</th><th>地点</th><th>容量</th><th><span className="sr-only">选择</span></th></tr></thead><tbody>{filtered.map((course) => {
        const selected = selectedIds.includes(course.teaching_class_id); const atLimit = targets.length >= 5 && !selected; const blocked = !course.selectable;
        return <tr key={course.teaching_class_id} className={selected ? "row-selected" : blocked ? "row-blocked" : ""}><td><div className="course-title-cell"><span className="course-code">{course.course_code}</span><strong>{course.name}</strong><div className="course-tags"><span>{course.credits || "—"} 学分</span>{course.category && <span>{course.category}</span>}{blocked && <span className="tag-warning">{course.conflict_message || course.restriction_message}</span>}</div></div></td><td><div className="course-meta"><strong>{course.teacher || "教师待定"}</strong><span>{course.schedule || "时间待定"}</span></div></td><td><div className="course-meta"><strong>{course.campus || "—"}</strong><span>{course.location || "地点待定"}</span></div></td><td><div className="capacity-cell"><div className="capacity-number"><strong className={course.remaining > 0 ? "has-seats" : "is-full"}>{course.remaining}</strong><span>余 / {course.capacity}</span></div><div className="capacity-track"><i style={{ width: `${capacityPercent(course)}%` }} /></div></div></td><td><button className={`select-course-button ${selected ? "selected" : ""}`} disabled={disabled || selected || atLimit || blocked} onClick={() => onSelect(course)} title={blocked ? course.conflict_message || course.restriction_message : atLimit ? "最多选择 5 门" : "加入监控"} aria-label={`${selected ? "已选择" : "选择"}${course.name}`}>{selected ? <Check size={17} /> : <span>+</span>}</button></td></tr>;
      })}</tbody></table></div>}
    </section>
  );
}

function Select({ value, onChange, icon, label, options, optionLabels = {} }: { value: string; onChange: (value: string) => void; icon: React.ReactNode; label: string; options: string[]; optionLabels?: Record<string, string> }) {
  return <label className="select-field">{icon}<select value={value} onChange={(event) => onChange(event.target.value)} aria-label={label}><option value="">{label}</option>{options.map((option) => <option value={option} key={option}>{optionLabels[option] ?? option}</option>)}</select><ChevronDown size={14} className="select-arrow" /></label>;
}

function TargetQueue({ targets, disabled, onChange, onManualCaptcha }: { targets: Target[]; disabled: boolean; onChange: (ids: string[]) => void; onManualCaptcha: (target: Target) => void }) {
  const [dragging, setDragging] = useState<string | null>(null);
  const ids = targets.map((target) => target.teaching_class_id);
  function move(index: number, direction: -1 | 1) { const next = [...ids]; const destination = index + direction; if (destination < 0 || destination >= next.length) return; [next[index], next[destination]] = [next[destination], next[index]]; onChange(next); }
  function drop(targetId: string) { if (!dragging || dragging === targetId) return; const next = [...ids]; const from = next.indexOf(dragging); const to = next.indexOf(targetId); next.splice(from, 1); next.splice(to, 0, dragging); setDragging(null); onChange(next); }
  return (
    <aside className="panel target-panel"><div className="panel-heading"><div><span className="section-kicker">目标队列</span><h2>独立优先级</h2></div><span className="queue-count">{targets.length} / 5</span></div><p className="panel-description">每轮检查全部未完成课程；同时有余量时，上面的先提交。</p>
      {targets.length === 0 ? <div className="target-empty"><div className="target-empty-stack"><span /><span /><span /></div><h3>从左侧选择课程</h3><p>已满课程也可以加入，课巡会等待名额出现。</p></div> : <div className="target-list">{targets.map((target, index) => { const meta = targetStatusMeta[target.status] ?? targetStatusMeta.pending; return <article className={`target-card ${dragging === target.teaching_class_id ? "dragging" : ""}`} key={target.teaching_class_id} draggable={!disabled} onDragStart={() => setDragging(target.teaching_class_id)} onDragOver={(event) => event.preventDefault()} onDrop={() => drop(target.teaching_class_id)}><div className="target-priority">{index + 1}</div><div className="drag-handle" aria-hidden="true"><GripVertical size={16} /></div><div className="target-main"><div className="target-title"><strong>{target.name}</strong><span className={`mini-status status-${meta.tone}`}>{meta.label}</span></div><span>{target.course_code} · {target.teacher}</span><p>{target.schedule}</p>{target.message && <small>{target.message}</small>}{target.status === "waiting_manual" && <button className="captcha-action" onClick={() => onManualCaptcha(target)}><KeyRound size={14} /> 人工验证</button>}</div><div className="target-side"><div className={target.remaining > 0 ? "target-seats available" : "target-seats"}><strong>{target.remaining}</strong><span>余量</span></div><div className="target-controls"><button onClick={() => move(index, -1)} disabled={disabled || index === 0} aria-label="上移"><ArrowUp size={14} /></button><button onClick={() => move(index, 1)} disabled={disabled || index === targets.length - 1} aria-label="下移"><ArrowDown size={14} /></button><button className="remove" onClick={() => onChange(ids.filter((id) => id !== target.teaching_class_id))} disabled={disabled} aria-label="移除"><Trash2 size={14} /></button></div></div></article>; })}</div>}
      <div className="queue-footnote"><ShieldCheck size={15} /><span>时间冲突或资格限制课程不能加入队列。</span></div>
    </aside>
  );
}

function ActivityLog({ events, accounts }: { events: LogEvent[]; accounts: Account[] }) {
  const labels = new Map(accounts.map((account) => [account.id, account.label]));
  const latest = events.slice(-20).reverse();
  return <section className="panel activity-panel"><div className="panel-heading"><div><span className="section-kicker">实时记录</span><h2>全部账号动态</h2></div><span className="live-indicator"><i /> 实时</span></div>{latest.length === 0 ? <div className="activity-empty">添加账号或刷新课程后，运行记录会出现在这里。</div> : <div className="activity-list">{latest.map((event, index) => <div className={`activity-item level-${event.level ?? "info"}`} key={event.id ?? `${event.created_at}-${index}`}><span className="activity-dot" /><time>{eventTime(event.created_at)}</time>{event.account_id && <em>{labels.get(event.account_id) ?? "账号"}</em>}<p>{event.message || event.event_type}</p></div>)}</div>}</section>;
}

function GlobalSettingsModal({ settings, saving, onClose, onValidate, onSave }: { settings: Settings; saving: boolean; onClose: () => void; onValidate: (baseUrl: string) => Promise<unknown>; onSave: (values: Record<string, unknown>) => Promise<void> }) {
  const [baseUrl, setBaseUrl] = useState(settings.base_url);
  const [deadline, setDeadline] = useState(settings.deadline.replace(" ", "T").slice(0, 16));
  const [roundId, setRoundId] = useState(settings.round_id);
  const [minInterval, setMinInterval] = useState(settings.min_interval_seconds);
  const [maxInterval, setMaxInterval] = useState(settings.max_interval_seconds);
  const [validating, setValidating] = useState(false);
  const [validation, setValidation] = useState<string>("");
  async function validate() { setValidating(true); setValidation(""); try { await onValidate(baseUrl); setValidation("已识别强智教务系统，关键登录接口可用"); } catch (error) { setValidation(error instanceof Error ? error.message : "网址检测失败"); } finally { setValidating(false); } }
  async function submit(event: FormEvent) { event.preventDefault(); await onSave({ base_url: baseUrl, deadline: deadline.replace("T", " "), round_id: roundId, min_interval_seconds: minInterval, max_interval_seconds: maxInterval, request_spacing_seconds: settings.request_spacing_seconds, max_captcha_attempts: settings.max_captcha_attempts }); }
  return <div className="modal-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && onClose()}><form className="modal-card settings-modal" onSubmit={(event) => void submit(event)}><div className="modal-head"><div><span className="section-kicker">共享配置</span><h2>选课中心与监控设置</h2></div><button type="button" className="icon-button" onClick={onClose} aria-label="关闭"><X size={19} /></button></div><div className="security-note"><Network size={18} /><div><strong>所有账号共享一个选课中心网址</strong><p>可粘贴系统根地址或浏览器地址栏中的完整选课中心页面。</p></div></div><label className="url-field"><span>选课中心网址</span><div className="url-input-row"><div className="input-with-icon"><Network size={16} /><input value={baseUrl} onChange={(event) => { setBaseUrl(event.target.value); setValidation(""); }} required disabled={settings.locked} placeholder="https://sdjwxt.syu.edu.cn/jsxsd/…" /></div><button type="button" className="ghost-button" onClick={() => void validate()} disabled={validating || settings.locked}>{validating ? <LoaderCircle className="spin" size={16} /> : <ShieldCheck size={16} />} 检测</button></div>{validation && <small className={validation.startsWith("已识别") ? "validation-success" : "validation-error"}>{validation}</small>}</label><div className="form-grid"><label><span>统一监控截止时间</span><div className="input-with-icon"><Clock3 size={16} /><input type="datetime-local" value={deadline} onChange={(event) => setDeadline(event.target.value)} required disabled={settings.locked} /></div></label><label><span>选课轮次 ID <em>通常自动识别</em></span><div className="input-with-icon"><BookOpen size={16} /><input value={roundId} onChange={(event) => setRoundId(event.target.value)} placeholder="留空自动选择" disabled={settings.locked} /></div></label></div><div className="interval-block"><div><span>随机轮询间隔</span><p>账号之间会自动错峰并加入少量随机抖动。</p></div><label><input type="number" min="5" max="300" step="1" value={minInterval} onChange={(event) => setMinInterval(Number(event.target.value))} disabled={settings.locked} /><span>至</span><input type="number" min="5" max="600" step="1" value={maxInterval} onChange={(event) => setMaxInterval(Number(event.target.value))} disabled={settings.locked} /><span>秒</span></label></div>{baseUrl !== settings.base_url && <div className="inline-warning"><AlertTriangle size={15} /> 修改网址会清除课程缓存，旧目标必须刷新并确认精确匹配。</div>}{settings.locked && <div className="inline-warning"><LockKeyhole size={15} /> 仍有账号运行，全部停止后才能修改全局设置。</div>}<div className="modal-actions"><button type="button" className="ghost-button" onClick={onClose}>取消</button><button className="primary-button" type="submit" disabled={saving || settings.locked}>{saving ? <LoaderCircle className="spin" size={17} /> : <Check size={17} />} 保存设置</button></div></form></div>;
}

function SelectionPrincipleModal({ onClose }: { onClose: () => void }) {
  const steps = [
    { number: "01", title: "独立登录", text: "每个账号单独登录教务系统并维护自己的 Cookie。登录验证码优先本机 OCR，失败后只暂停对应账号。" },
    { number: "02", title: "解析公选课", text: "进入当前公选课轮次，自动读取全部分页；已满课程也会保留。页面展示课程编号，真正提交使用唯一的教学班 ID。" },
    { number: "03", title: "错峰轮询", text: "按统一间隔检查每个账号的未完成目标。单个账号按优先级从上到下处理，但第一门没名额不会阻塞后面的课程。" },
    { number: "04", title: "检测名额", text: "课程剩余名额大于 0 时才进入提交阶段。名额只是教务系统当时的快照，最终是否成功仍由服务器裁决。" },
    { number: "05", title: "验证码与提交", text: "获取与当前会话绑定的选课验证码，OCR 识别后携带教学班 ID 提交。同一账号任何时刻只提交一门，避免重复请求。" },
    { number: "06", title: "双重确认", text: "接口返回成功后，同时检查“选课结果查看及退选”和“本学期课表”。任一页面出现该课程，才标记为已确认成功。" },
  ];
  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <section className="modal-card principle-modal" role="dialog" aria-modal="true" aria-labelledby="principle-title">
        <div className="modal-head"><div><span className="section-kicker">工作机制</span><h2 id="principle-title">公选课是怎样被选上的</h2></div><button type="button" className="icon-button" onClick={onClose} aria-label="关闭"><X size={19} /></button></div>
        <div className="principle-lead"><ShieldCheck size={20} /><div><strong>课巡负责发现机会并提交，教务系统始终拥有最终决定权</strong><p>程序不会绕过时间冲突、资格限制、学分上限或学校权限，也不能保证一定抢到名额。</p></div></div>
        <div className="principle-flow">{steps.map((step) => <article key={step.number}><span>{step.number}</span><div><h3>{step.title}</h3><p>{step.text}</p></div></article>)}</div>
        <div className="principle-rules">
          <div><strong>人数已满</strong><span>继续低频监控，不提交</span></div>
          <div><strong>kaptcha.incorrect</strong><span>换图重试 3 次，再进入人工验证</span></div>
          <div><strong>网络或系统繁忙</strong><span>按 5、10、20、60 秒逐级退避</span></div>
          <div><strong>明确冲突或限选</strong><span>停止对应课程，其他任务继续</span></div>
          <div><strong>提交结果不明确</strong><span>先查结果页和课表，禁止立即重复提交</span></div>
          <div><strong>两处持续未发现</strong><span>延迟复核后才恢复名额监控</span></div>
        </div>
        <div className="principle-footnote"><AlertTriangle size={16} /><p>显示“接口成功但未确认”时，先人工查看教务系统，不要立刻重新启动该课程。关闭浏览器不会停止后台任务，关闭本地服务才会停止。</p></div>
        <div className="modal-actions"><button className="primary-button" type="button" onClick={onClose}><Check size={17} /> 我明白了</button></div>
      </section>
    </div>
  );
}

function AccountModal({ value, saving, onClose, onSave }: { value: AccountModalState; saving: boolean; onClose: () => void; onSave: (values: Record<string, unknown>) => Promise<void> }) {
  const editing = value.mode === "edit";
  const account = editing ? value.account : null;
  const [studentId, setStudentId] = useState(account?.student_id ?? "");
  const [label, setLabel] = useState(account?.label ?? "");
  const [password, setPassword] = useState("");
  const [enabled, setEnabled] = useState(account?.enabled ?? true);
  const [showPassword, setShowPassword] = useState(false);
  async function submit(event: FormEvent) { event.preventDefault(); await onSave(editing ? { label, enabled, password } : { student_id: studentId, label, password }); }
  return <div className="modal-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && onClose()}><form className="modal-card account-modal" onSubmit={(event) => void submit(event)}><div className="modal-head"><div><span className="section-kicker">{editing ? "账号设置" : "新工作区"}</span><h2>{editing ? `编辑「${account?.label}」` : "添加教务账号"}</h2></div><button type="button" className="icon-button" onClick={onClose} aria-label="关闭"><X size={19} /></button></div><div className="security-note"><ShieldCheck size={18} /><div><strong>仅添加本人或已获明确授权的账号</strong><p>密码分别写入 macOS 钥匙串，页面和数据库都不会保存明文。</p></div></div><div className="form-grid single"><label><span>账号备注</span><div className="input-with-icon"><UserRound size={16} /><input value={label} onChange={(event) => setLabel(event.target.value)} placeholder="例如：我的账号" required /></div></label>{!editing && <label><span>学号</span><div className="input-with-icon"><UserRound size={16} /><input value={studentId} onChange={(event) => setStudentId(event.target.value)} required autoComplete="username" /></div></label>}<label><span>教务系统密码 {editing && <em>留空不修改</em>}</span><div className="input-with-icon"><KeyRound size={16} /><input type={showPassword ? "text" : "password"} value={password} onChange={(event) => setPassword(event.target.value)} required={!editing} placeholder={editing ? "••••••••" : "输入密码"} autoComplete={editing ? "new-password" : "current-password"} /><button type="button" className="reveal-button" onClick={() => setShowPassword(!showPassword)} aria-label="显示或隐藏密码">{showPassword ? <EyeOff size={16} /> : <Eye size={16} />}</button></div></label>{editing && <label className="toggle-row"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /><span><strong>参与“全部启动”</strong><small>关闭后仍可单独启动该账号。</small></span></label>}</div><div className="modal-actions"><button type="button" className="ghost-button" onClick={onClose}>取消</button><button className="primary-button" type="submit" disabled={saving}>{saving ? <LoaderCircle className="spin" size={17} /> : <ShieldCheck size={17} />} {editing ? "保存账号" : "验证并添加"}</button></div></form></div>;
}

function CaptchaModal({ value, onClose, onRefresh, onSubmit, submitting }: { value: Challenge; onClose: () => void; onRefresh: () => Promise<void>; onSubmit: (code: string) => Promise<void>; submitting: boolean }) {
  const [code, setCode] = useState("");
  return <div className="modal-backdrop"><form className="modal-card captcha-modal" onSubmit={(event) => { event.preventDefault(); void onSubmit(code); }}><div className="modal-head"><div><span className="section-kicker">{value.account_label} · {value.masked_student_id}</span><h2>{value.kind === "login" ? "输入登录验证码" : `验证「${value.course_name}」`}</h2></div><button type="button" className="icon-button" onClick={onClose} aria-label="关闭"><X size={19} /></button></div><p className="captcha-copy">自动识别连续失败。这里只恢复对应账号或课程，其他任务不会暂停。</p><div className="captcha-image-wrap"><img src={value.image_data_url} alt="教务系统验证码" /><button type="button" onClick={() => void onRefresh()}><RefreshCw size={15} /> 换一张</button></div><label className="captcha-input"><span>验证码</span><input autoFocus autoComplete="off" minLength={4} maxLength={5} pattern="[0-9A-Za-z]+" value={code} onChange={(event) => setCode(event.target.value.replace(/[^0-9A-Za-z]/g, ""))} placeholder="输入 4–5 位字符" required /></label><div className="modal-actions"><button type="button" className="ghost-button" onClick={onClose}>稍后处理</button><button className="primary-button" disabled={submitting || code.length < 4}>{submitting ? <LoaderCircle className="spin" size={17} /> : <KeyRound size={17} />} 立即提交</button></div></form></div>;
}
