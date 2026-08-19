import { Eye, Sparkles } from "lucide-react";
import { navigate } from "../router";

export default function LandingPage() {
  return (
    <div className="landing-shell">
      <header className="landing-topbar">
        <div className="brand-block">
          <div className="brand-mark">
            <Eye size={20} strokeWidth={2.4} />
          </div>
          <div>
            <div className="brand-name">沈大 · 课巡</div>
            <div className="brand-subtitle">SYU ELECTIVES DASHBOARD</div>
          </div>
        </div>
        <div className="landing-nav">
          <button className="ghost-button" onClick={() => navigate("/login")}>
            登录
          </button>
          <button className="primary-button" onClick={() => navigate("/register")}>
            注册
          </button>
        </div>
      </header>

      <main className="landing-main landing-gate">
        <div className="landing-gate-inner">
          <div className="brand-mark landing-gate-mark">
            <Sparkles size={28} />
          </div>
          <h1>沈大 · 课巡</h1>
          <p>请登录后查看内容。注册需持有管理员发放的邀请令牌。</p>
          <div className="hero-actions">
            <button className="primary-button" onClick={() => navigate("/login")}>
              登录
            </button>
            <button className="secondary-button" onClick={() => navigate("/register")}>
              注册
            </button>
          </div>
        </div>
      </main>
    </div>
  );
}
