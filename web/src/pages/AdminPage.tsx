import { ReactNode, useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  BadgeCheck,
  BookOpen,
  Copy,
  Eye,
  LoaderCircle,
  LogOut,
  Plus,
  RefreshCw,
  ShieldCheck,
  Ticket,
  Trash2,
  UserRound,
  UsersRound,
  Zap,
} from "lucide-react";
import {
  DashboardApiError,
  adminCreateToken,
  adminDeleteToken,
  adminGetUserData,
  adminListTokens,
  adminListUsers,
  adminUpdateUser,
  logout,
} from "../api";
import { navigate } from "../router";
import { useAuthContext } from "../App";
import type { AdminToken, AdminUser, AdminUserData } from "../types";

type AdminTab = "tokens" | "users" | "data";

type Toast = { tone: "success" | "error"; message: string };

function shortTime(value: string) {
  if (!value) return "—";
  return value.replace("T", " ").slice(0, 19);
}

export default function AdminPage(): ReactNode {
  const { user, logout: authLogout } = useAuthContext();
  const [tab, setTab] = useState<AdminTab>("tokens");
  const [toast, setToast] = useState<Toast | null>(null);
  const [busy, setBusy] = useState(false);

  const showToast = useCallback((tone: Toast["tone"], message: string) => {
    setToast({ tone, message });
    window.setTimeout(() => setToast(null), 3600);
  }, []);

  // ---- 令牌管理 ----
  const [tokens, setTokens] = useState<AdminToken[] | null>(null);
  const [usesInput, setUsesInput] = useState("30");
  const [noteInput, setNoteInput] = useState("");
  const [created, setCreated] = useState<AdminToken | null>(null);
  const [creating, setCreating] = useState(false);

  const loadTokens = useCallback(async () => {
    try {
      setTokens(await adminListTokens());
    } catch (error) {
      showToast("error", error instanceof Error ? error.message : "无法加载令牌列表");
    }
  }, [showToast]);

  async function handleCreateToken() {
    const uses = Math.max(1, Math.floor(Number(usesInput) || 0));
    setCreating(true);
    try {
      const row = await adminCreateToken(uses, noteInput.trim());
      setCreated(row);
      showToast("success", "令牌已生成，可复制发给使用者");
      await loadTokens();
    } catch (error) {
      showToast("error", error instanceof Error ? error.message : "生成失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleCopy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      showToast("success", "已复制到剪贴板");
    } catch {
      showToast("error", "复制失败，请手动选择复制");
    }
  }

  async function handleDeleteToken(id: number) {
    if (!window.confirm("确定删除这条令牌吗？删除后未使用的令牌将无法再用于注册。")) return;
    setBusy(true);
    try {
      await adminDeleteToken(id);
      showToast("success", "令牌已删除");
      await loadTokens();
    } catch (error) {
      showToast("error", error instanceof Error ? error.message : "删除失败");
    } finally {
      setBusy(false);
    }
  }

  // ---- 用户管理 ----
  const [users, setUsers] = useState<AdminUser[] | null>(null);

  const loadUsers = useCallback(async () => {
    try {
      setUsers(await adminListUsers());
    } catch (error) {
      showToast("error", error instanceof Error ? error.message : "无法加载用户列表");
    }
  }, [showToast]);

  async function handleUpdateUser(
    id: number,
    patch: { uses_left?: number; is_admin?: boolean },
    label: string,
  ) {
    setBusy(true);
    try {
      await adminUpdateUser(id, patch);
      showToast("success", label);
      await loadUsers();
    } catch (error) {
      showToast("error", error instanceof Error ? error.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  // ---- 使用者数据 ----
  const [selectedUserId, setSelectedUserId] = useState<number | null>(null);
  const [userData, setUserData] = useState<AdminUserData | null>(null);
  const [loadingData, setLoadingData] = useState(false);

  async function handleLoadData(userId: number) {
    setLoadingData(true);
    setUserData(null);
    try {
      const data = await adminGetUserData(userId);
      setUserData(data);
    } catch (error) {
      if (error instanceof DashboardApiError) {
        showToast("error", error.message);
      } else {
        showToast("error", "无法加载用户数据");
      }
    } finally {
      setLoadingData(false);
    }
  }

  useEffect(() => {
    void loadTokens();
    void loadUsers();
  }, [loadTokens, loadUsers]);

  const displayName = user ? user.nickname || user.username : "";

  function handleLogout() {
    logout();
    authLogout();
    navigate("/");
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-block">
          <div className="brand-mark admin-mark" aria-hidden="true"><ShieldCheck size={21} strokeWidth={2.4} /></div>
          <div>
            <div className="brand-name">沈大 · 课巡 管理面板</div>
            <div className="brand-subtitle">令牌发放 · 次数管理 · 使用者数据</div>
          </div>
        </div>
        <div className="topbar-actions">
          <button className="ghost-button" onClick={() => navigate("/dashboard")}>
            <ArrowLeft size={15} /> 返回控制台
          </button>
          <div className="user-menu-wrap">
            <div className="account-chip">
              <div className="account-avatar"><UserRound size={16} /></div>
              <div>
                <span>管理员</span>
                <strong>{displayName}</strong>
              </div>
            </div>
          </div>
          <button className="icon-button" onClick={handleLogout} aria-label="退出登录"><LogOut size={19} /></button>
        </div>
      </header>

      <nav className="admin-tabs">
        <button
          className={`admin-tab${tab === "tokens" ? " active" : ""}`}
          onClick={() => setTab("tokens")}
        >
          <Ticket size={16} /> 注册令牌
        </button>
        <button
          className={`admin-tab${tab === "users" ? " active" : ""}`}
          onClick={() => setTab("users")}
        >
          <UsersRound size={16} /> 用户与次数
        </button>
        <button
          className={`admin-tab${tab === "data" ? " active" : ""}`}
          onClick={() => setTab("data")}
        >
          <BookOpen size={16} /> 使用者数据
        </button>
      </nav>

      <main className="admin-main">
        {tab === "tokens" && (
          <>
            <section className="admin-card">
              <h3><Ticket size={16} /> 生成注册令牌</h3>
              <p className="admin-hint">
                令牌由系统随机生成，注册时一次性使用；「使用次数」为该令牌注册用户可获得的功能操作次数，
                次数用完后该用户将被禁止使用任何功能。
              </p>
              <div className="admin-form-row">
                <label>
                  使用次数
                  <input
                    type="number"
                    min={1}
                    value={usesInput}
                    onChange={(e) => setUsesInput(e.target.value)}
                    disabled={creating}
                  />
                </label>
                <label className="grow">
                  备注（发给谁 / 用途）
                  <input
                    type="text"
                    placeholder="例如：张三 · 2026 春季学期"
                    value={noteInput}
                    onChange={(e) => setNoteInput(e.target.value)}
                    disabled={creating}
                  />
                </label>
                <button className="primary-button" onClick={() => void handleCreateToken()} disabled={creating}>
                  {creating ? <LoaderCircle className="spin" size={15} /> : <Plus size={15} />}
                  {creating ? "生成中…" : "生成令牌"}
                </button>
              </div>
              {created && (
                <div className="token-result">
                  <div className="token-result-main">
                    <code>{created.token}</code>
                    <span className="token-uses"><Zap size={13} /> {created.uses} 次</span>
                  </div>
                  <button className="ghost-button" onClick={() => void handleCopy(created.token)}>
                    <Copy size={14} /> 复制令牌
                  </button>
                </div>
              )}
            </section>

            <section className="admin-card">
              <h3>
                令牌列表
                <button className="ghost-button" onClick={() => void loadTokens()}>
                  <RefreshCw size={14} /> 刷新
                </button>
              </h3>
              {!tokens ? (
                <div className="admin-empty"><LoaderCircle className="spin" size={18} /> 加载中…</div>
              ) : tokens.length === 0 ? (
                <div className="admin-empty">还没有生成过令牌。</div>
              ) : (
                <div className="admin-table-wrap">
                  <table className="admin-table">
                    <thead>
                      <tr>
                        <th>令牌</th>
                        <th>使用次数</th>
                        <th>状态</th>
                        <th>备注</th>
                        <th>生成时间</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tokens.map((row) => (
                        <tr key={row.id}>
                          <td><code className="token-code">{row.token}</code></td>
                          <td><span className="token-uses"><Zap size={13} /> {row.uses}</span></td>
                          <td>
                            {row.used_by != null ? (
                              <span className="badge used">已绑定 @{row.used_by_username ?? row.used_by}</span>
                            ) : (
                              <span className="badge free">未使用</span>
                            )}
                          </td>
                          <td>{row.note || "—"}</td>
                          <td>{shortTime(row.created_at)}</td>
                          <td>
                            <div className="row-actions">
                              <button className="ghost-button" onClick={() => void handleCopy(row.token)}>
                                <Copy size={13} /> 复制
                              </button>
                              <button
                                className="ghost-button danger"
                                onClick={() => void handleDeleteToken(row.id)}
                                disabled={busy}
                              >
                                <Trash2 size={13} /> 删除
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}

        {tab === "users" && (
          <section className="admin-card">
            <h3>
              用户与剩余次数
              <button className="ghost-button" onClick={() => void loadUsers()}>
                <RefreshCw size={14} /> 刷新
              </button>
            </h3>
            <p className="admin-hint">
              次数归零后该用户所有功能被禁用；「+10」为常用充值，也可以直接设置为指定次数或「不限次数」。
            </p>
            {!users ? (
              <div className="admin-empty"><LoaderCircle className="spin" size={18} /> 加载中…</div>
            ) : (
              <div className="admin-table-wrap">
                <table className="admin-table">
                  <thead>
                    <tr>
                      <th>用户</th>
                      <th>昵称 / 邮箱</th>
                      <th>剩余次数</th>
                      <th>教务账号</th>
                      <th>角色</th>
                      <th>注册时间</th>
                      <th>次数操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.map((row) => (
                      <tr key={row.id}>
                        <td><strong>@{row.username}</strong></td>
                        <td>
                          {row.nickname || "—"}
                          {row.email ? <span className="muted"> · {row.email}</span> : null}
                        </td>
                        <td>
                          {row.is_admin ? (
                            <span className="badge free">不限（管理员）</span>
                          ) : row.uses_left <= 0 ? (
                            <span className="badge used">已用完</span>
                          ) : (
                            <span className="token-uses"><Zap size={13} /> {row.uses_left} 次</span>
                          )}
                        </td>
                        <td>{row.account_count}</td>
                        <td>
                          {row.is_admin ? (
                            <span className="badge admin"><BadgeCheck size={12} /> 管理员</span>
                          ) : (
                            <span className="muted">普通用户</span>
                          )}
                        </td>
                        <td>{shortTime(row.created_at)}</td>
                        <td>
                          <div className="row-actions">
                            <button
                              className="ghost-button"
                              disabled={busy}
                              onClick={() =>
                                void handleUpdateUser(
                                  row.id,
                                  { uses_left: row.uses_left <= 0 ? 10 : row.uses_left + 10 },
                                  "已充值 10 次",
                                )
                              }
                            >
                              <Zap size={13} /> +10
                            </button>
                            <button
                              className="ghost-button"
                              disabled={busy}
                              onClick={() =>
                                void handleUpdateUser(row.id, { uses_left: -1 }, "已设为不限次数")
                              }
                            >
                              不限
                            </button>
                            <button
                              className="ghost-button danger"
                              disabled={busy}
                              onClick={() => void handleUpdateUser(row.id, { uses_left: 0 }, "次数已归零")}
                            >
                              归零
                            </button>
                            <button
                              className="ghost-button"
                              disabled={busy}
                              onClick={() =>
                                void handleUpdateUser(
                                  row.id,
                                  { is_admin: !row.is_admin },
                                  row.is_admin ? "已取消管理员" : "已设为管理员",
                                )
                              }
                            >
                              <ShieldCheck size={13} /> {row.is_admin ? "取消管理" : "设为管理"}
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        )}

        {tab === "data" && (
          <section className="admin-card">
            <h3><Eye size={16} /> 使用者录入的数据</h3>
            <p className="admin-hint">选择用户后可查看其录入的学号、教务密码、已选课程与目标选课。</p>
            <div className="admin-form-row">
              <label className="grow">
                选择用户
                <select
                  value={selectedUserId ?? ""}
                  onChange={(e) => setSelectedUserId(Number(e.target.value) || null)}
                >
                  <option value="">— 请选择 —</option>
                  {(users ?? []).map((row) => (
                    <option key={row.id} value={row.id}>
                      @{row.username}{row.nickname ? `（${row.nickname}）` : ""}
                    </option>
                  ))}
                </select>
              </label>
              <button
                className="primary-button"
                disabled={!selectedUserId || loadingData}
                onClick={() => selectedUserId && void handleLoadData(selectedUserId)}
              >
                {loadingData ? <LoaderCircle className="spin" size={15} /> : <Eye size={15} />}
                {loadingData ? "加载中…" : "查看数据"}
              </button>
            </div>

            {userData && (
              <div className="admin-userdata">
                <div className="admin-userdata-head">
                  <strong>@{userData.user.username}</strong>
                  <span className="muted">
                    {userData.user.nickname || ""}
                    {userData.user.email ? ` · ${userData.user.email}` : ""}
                    {` · 剩余 ${userData.user.is_admin ? "不限" : `${userData.user.uses_left} 次`}`}
                  </span>
                </div>
                {userData.accounts.length === 0 ? (
                  <div className="admin-empty">该用户还没有录入教务账号。</div>
                ) : (
                  userData.accounts.map((account) => (
                    <div className="data-account" key={account.id}>
                      <div className="data-account-head">
                        <div>
                          <strong>学号 <code className="token-code">{account.student_id}</code></strong>
                          <span className="muted">{account.label ? ` · ${account.label}` : ""}</span>
                        </div>
                        <span className="badge free">教务密码 <code className="token-code">{account.password || "（未存）"}</code></span>
                      </div>
                      <div className="data-account-meta">
                        <span>状态：{account.status}</span>
                        <span>监控：{account.monitor_status}</span>
                        <span>已选课程：{account.courses.length}</span>
                        <span>目标课程：{account.targets.length}</span>
                      </div>
                      {account.courses.length > 0 && (
                        <div className="data-block">
                          <h4>已选课程</h4>
                          <ul className="data-list">
                            {account.courses.map((course) => (
                              <li key={course.teaching_class_id}>
                                <strong>{course.name}</strong>
                                <span className="muted">
                                  {course.course_code} · {course.teacher} · {course.schedule}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {account.targets.length > 0 && (
                        <div className="data-block">
                          <h4>目标选课</h4>
                          <ul className="data-list">
                            {account.targets.map((target) => (
                              <li key={target.teaching_class_id}>
                                <strong>
                                  #{target.priority} {target.name}
                                  <span className={`badge ${target.status === "done" || target.status === "done_unverified" ? "free" : "used"}`}>
                                    {target.status}
                                  </span>
                                </strong>
                                <span className="muted">
                                  {target.course_code} · {target.teacher} · {target.schedule}
                                  {target.message ? ` · ${target.message}` : ""}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  ))
                )}
              </div>
            )}
          </section>
        )}
      </main>

      {toast && <div className={`toast toast-${toast.tone}`}>{toast.message}</div>}
    </div>
  );
}
