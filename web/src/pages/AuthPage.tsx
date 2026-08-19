import { FormEvent, useState } from "react";
import { ArrowLeft, Eye, EyeOff, Sparkles, Ticket } from "lucide-react";
import { navigate, useRouter } from "../router";
import { DashboardApiError, login, register, setStoredToken } from "../api";
import type { User } from "../types";

type Mode = "login" | "register";

type AuthPageProps = {
  mode: Mode;
  onAuthenticated: (user: User) => void;
};

type FieldErrors = {
  username?: string;
  password?: string;
  confirm?: string;
  nickname?: string;
  email?: string;
  token?: string;
};

export default function AuthPage({ mode, onAuthenticated }: AuthPageProps) {
  const { navigate: go } = useRouter();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [nickname, setNickname] = useState("");
  const [email, setEmail] = useState("");
  const [token, setToken] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [banner, setBanner] = useState<{ tone: "error" | "info"; message: string } | null>(null);

  const isRegister = mode === "register";

  function validate(): FieldErrors {
    const next: FieldErrors = {};
    if (!username.trim()) {
      next.username = "请输入用户名";
    } else if (!/^[A-Za-z0-9_-]{3,32}$/.test(username.trim())) {
      next.username = "用户名 3-32 位，仅限字母、数字、下划线、短横";
    }
    if (!password) {
      next.password = "请输入密码";
    } else if (password.length < 6) {
      next.password = "密码至少 6 位";
    }
    if (isRegister) {
      if (!token.trim()) {
        next.token = "请输入注册令牌";
      }
      if (!confirm) {
        next.confirm = "请再次输入密码";
      } else if (confirm !== password) {
        next.confirm = "两次输入的密码不一致";
      }
      if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
        next.email = "邮箱格式不正确";
      }
    }
    return next;
  }

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBanner(null);
    const validation = validate();
    setErrors(validation);
    if (Object.keys(validation).length > 0) return;

    setSubmitting(true);
    try {
      const payload = isRegister
        ? await register({
            username: username.trim(),
            password,
            token: token.trim(),
            email: email.trim() || undefined,
            nickname: nickname.trim() || undefined,
          })
        : await login({ username: username.trim(), password });
      setStoredToken(payload.token);
      onAuthenticated(payload.user);
      go("/dashboard");
    } catch (err) {
      if (err instanceof DashboardApiError) {
        if (err.code === "invalid_credentials") {
          setErrors({ password: err.message });
        } else if (err.code === "invalid_token") {
          setErrors({ token: err.message });
        } else if (err.code === "invalid_input") {
          setBanner({ tone: "error", message: err.message });
        } else {
          setBanner({ tone: "error", message: err.message || "请求失败，请稍后重试" });
        }
      } else {
        setBanner({ tone: "error", message: "网络异常，请检查本地服务是否启动" });
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-card">
        <button className="auth-back" onClick={() => go("/")}>
          <ArrowLeft size={16} /> 返回首页
        </button>

        <div className="auth-head">
          <div className="brand-mark auth-brand">
            <Sparkles size={20} />
          </div>
          <h1>{isRegister ? "创建新账号" : "欢迎回来"}</h1>
          <p>
            {isRegister
              ? "注册后即可添加教务账号、设置目标课程并启动监控。"
              : "登录以继续使用您的工作区。"}
          </p>
        </div>

        {banner && (
          <div className={`auth-banner auth-banner-${banner.tone}`}>{banner.message}</div>
        )}

        <form className="auth-form" onSubmit={onSubmit} noValidate>
          {isRegister && (
            <div className="field">
              <label htmlFor="token">
                <Ticket size={14} /> 注册令牌
              </label>
              <input
                id="token"
                type="text"
                autoComplete="off"
                placeholder="SYU-XXXXX-XXXXX-XXXXX"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                aria-invalid={!!errors.token}
                disabled={submitting}
              />
              {errors.token ? (
                <span className="field-error">{errors.token}</span>
              ) : (
                <span className="field-hint">注册需持有管理员发放的邀请令牌。</span>
              )}
            </div>
          )}

          <div className="field">
            <label htmlFor="username">用户名</label>
            <input
              id="username"
              type="text"
              autoComplete="username"
              placeholder="3-32 位字母/数字/下划线"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              aria-invalid={!!errors.username}
              disabled={submitting}
            />
            {errors.username && <span className="field-error">{errors.username}</span>}
          </div>

          {isRegister && (
            <>
              <div className="field">
                <label htmlFor="nickname">昵称（可选）</label>
                <input
                  id="nickname"
                  type="text"
                  placeholder="可以留空，使用用户名默认展示"
                  value={nickname}
                  onChange={(e) => setNickname(e.target.value)}
                  disabled={submitting}
                />
              </div>
              <div className="field">
                <label htmlFor="email">邮箱（可选）</label>
                <input
                  id="email"
                  type="email"
                  autoComplete="email"
                  placeholder="example@mail.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  aria-invalid={!!errors.email}
                  disabled={submitting}
                />
                {errors.email && <span className="field-error">{errors.email}</span>}
              </div>
            </>
          )}

          <div className="field">
            <label htmlFor="password">密码</label>
            <div className="password-input">
              <input
                id="password"
                type={showPassword ? "text" : "password"}
                autoComplete={isRegister ? "new-password" : "current-password"}
                placeholder="至少 6 位"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-invalid={!!errors.password}
                disabled={submitting}
              />
              <button
                type="button"
                className="password-toggle"
                onClick={() => setShowPassword((v) => !v)}
                tabIndex={-1}
                aria-label={showPassword ? "隐藏密码" : "显示密码"}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
            {errors.password && <span className="field-error">{errors.password}</span>}
          </div>

          {isRegister && (
            <div className="field">
              <label htmlFor="confirm">确认密码</label>
              <input
                id="confirm"
                type={showPassword ? "text" : "password"}
                autoComplete="new-password"
                placeholder="再次输入密码"
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                aria-invalid={!!errors.confirm}
                disabled={submitting}
              />
              {errors.confirm && <span className="field-error">{errors.confirm}</span>}
            </div>
          )}

          <button type="submit" className="primary-button auth-submit" disabled={submitting}>
            {submitting ? "提交中…" : isRegister ? "创建账号" : "登录"}
          </button>
        </form>

        <div className="auth-switch">
          {isRegister ? (
            <>
              已有账号？
              <button className="link-button" onClick={() => navigate("/login")}>
                去登录
              </button>
            </>
          ) : (
            <>
              还没有账号？
              <button className="link-button" onClick={() => navigate("/register")}>
                立即注册
              </button>
            </>
          )}
        </div>
      </div>

      <p className="auth-tip">
        服务只监听本机 <code>127.0.0.1:8765</code>，请先在终端运行{" "}
        <code>.venv/bin/syu-electives web</code> 启动服务。
      </p>
    </div>
  );
}
