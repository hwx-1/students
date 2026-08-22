import { useCallback } from "react";
import {
  BadgeCheck,
  BookOpenCheck,
  Eye,
  KeyRound,
  ListOrdered,
  Lock,
  MapPin,
  MonitorPlay,
  MousePointerClick,
  Play,
  Radar,
  ScrollText,
  Server,
  Settings2,
  ShieldCheck,
  ScanLine,
  Sparkles,
  Timer,
  UserPlus,
  Users,
} from "lucide-react";
import { navigate } from "../router";

const FEATURES = [
  {
    icon: Users,
    title: "多账号独立监控",
    desc: "每个教务账号拥有独立课程表、Cookie 会话与监控状态，最多可同时管理 10 个账号。一个账号登录失效，不会暂停其他账号。",
  },
  {
    icon: ListOrdered,
    title: "目标优先级",
    desc: "每个账号最多设 5 门目标课，拖动卡片即可排序。排在前面的课程优先提交，但没有名额时不会阻塞后面的课程。",
  },
  {
    icon: ScanLine,
    title: "验证码自动识别",
    desc: "登录与选课验证码先由本机 ddddocr 识别；识别错误自动换图重试 3 次，仍失败才进入页面人工处理队列。",
  },
  {
    icon: BadgeCheck,
    title: "双重结果核验",
    desc: "提交成功后同时核验“选课结果查看及退选”与“本学期课表”，两处确认才算成功；页面结构无法判断时禁止重复提交。",
  },
  {
    icon: KeyRound,
    title: "令牌多用户体系",
    desc: "管理员生成注册令牌，使用者凭令牌注册并按授予的次数操作。不同用户的教务账号、课程与日志完全隔离。",
  },
  {
    icon: Timer,
    title: "智能退避策略",
    desc: "网络异常按 5 / 10 / 20 / 60 秒退避；提交结果不明确时先检查已选结果再决定，绝不盲目重复提交。",
  },
];

const STEPS = [
  {
    icon: Settings2,
    title: "配置选课中心",
    desc: "在全局设置粘贴选课中心根地址或完整页面地址。保存前自动检测登录与验证码接口，检测失败不会覆盖旧地址。",
  },
  {
    icon: UserPlus,
    title: "添加教务账号",
    desc: "填写学号、密码和备注，系统立即验证登录；密码由 macOS 钥匙串保管，不落明文。OCR 失败时在页面输入验证码。",
  },
  {
    icon: MousePointerClick,
    title: "挑选目标课程",
    desc: "刷新课程信息表，从全部公选课中勾选最多 5 门目标课，拖动或用箭头调整优先级。已满课程也可以加入监控。",
  },
  {
    icon: Play,
    title: "启动监控",
    desc: "单独启动或“全部启动”。所有账号错峰轮询，发现名额自动获取验证码并提交，结果与异常实时推送通知。",
  },
];

const PRIVACY = [
  {
    icon: KeyRound,
    title: "钥匙串保管密码",
    desc: "教务密码分别保存在 macOS 钥匙串，明文不出现在任何配置文件里。",
  },
  {
    icon: Server,
    title: "数据只在本机",
    desc: "课程、目标、设置和日志保存在本机 SQLite 数据库，不上传云端。",
  },
  {
    icon: Lock,
    title: "只监听本机地址",
    desc: "网页服务只监听 127.0.0.1，仅本机浏览器可以访问。",
  },
  {
    icon: ShieldCheck,
    title: "用户数据隔离",
    desc: "普通用户只能看到归属自己的账号；访问他人账号一律返回 404，不泄露存在性。",
  },
];

const MOCK_ACTIVITIES = [
  { level: "success", text: "《影视鉴赏》提交成功，已选人数 118/120" },
  { level: "success", text: "《普通话实训》发现名额，已提交选课" },
  { level: "warning", text: "《篮球》暂满员，继续监控中" },
];

export default function LandingPage() {
  const scrollTo = useCallback((id: string) => {
    const el = document.getElementById(id);
    if (!el) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
  }, []);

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
        <nav className="landing-nav" aria-label="官网导航">
          <div className="landing-nav-links">
            <button type="button" onClick={() => scrollTo("features")}>功能特性</button>
            <button type="button" onClick={() => scrollTo("how-it-works")}>工作原理</button>
            <button type="button" onClick={() => scrollTo("privacy")}>安全与隐私</button>
            <button type="button" onClick={() => scrollTo("boundary")}>使用边界</button>
          </div>
          <button className="ghost-button" onClick={() => navigate("/login")}>
            登录
          </button>
          <button className="primary-button" onClick={() => navigate("/register")}>
            凭令牌注册
          </button>
        </nav>
      </header>

      <main className="landing-main">
        {/* Hero */}
        <section className="landing-hero" aria-labelledby="hero-title">
          <div className="landing-hero-copy">
            <span className="eyebrow">
              <MapPin size={12} strokeWidth={2.6} />
              本地运行 · 数据不出本机
            </span>
            <h1 id="hero-title">
              公选课名额，
              <br />
              交给课巡盯着
            </h1>
            <p>
              沈阳大学公选课本地监控台。多教务账号、目标优先级、验证码自动识别——
              满员课程一旦放出名额，即刻替你提交。
            </p>
            <ul className="hero-bullets">
              <li>
                <ShieldCheck size={15} strokeWidth={2.4} />
                macOS 钥匙串加密
              </li>
              <li>
                <Server size={15} strokeWidth={2.4} />
                本地 SQLite 存储
              </li>
              <li>
                <ScanLine size={15} strokeWidth={2.4} />
                ddddocr 验证码识别
              </li>
              <li>
                <Radar size={15} strokeWidth={2.4} />
                账号错峰轮询
              </li>
            </ul>
            <div className="hero-actions">
              <button className="primary-button" onClick={() => navigate("/login")}>
                <MonitorPlay size={15} strokeWidth={2.4} />
                进入控制台
              </button>
              <button className="secondary-button" onClick={() => scrollTo("how-it-works")}>
                查看工作原理
              </button>
            </div>
          </div>

          <div className="landing-hero-card">
            <div className="monitor-card">
              <div className="monitor-card-head">
                <div>
                  <span className="section-kicker">监控总览</span>
                  <h2>全部账号运行中</h2>
                </div>
                <span className="status-badge status-active">
                  <i />
                  监控中
                </span>
              </div>
              <div className="monitor-stats">
                <div>
                  <strong>4</strong>
                  <span>监控账号</span>
                </div>
                <div>
                  <strong>12</strong>
                  <span>目标课程</span>
                </div>
                <div>
                  <strong>8–12s</strong>
                  <span>轮询间隔</span>
                </div>
              </div>
              <div className="hero-mock-activity" aria-hidden="true">
                {MOCK_ACTIVITIES.map((item) => (
                  <div key={item.text} className={`hero-mock-row level-${item.level}`}>
                    <i className="hero-mock-dot" />
                    <p>{item.text}</p>
                  </div>
                ))}
              </div>
              <div className="monitor-note">
                <Sparkles size={14} strokeWidth={2.4} />
                <p>名额、资格限制与最终结果均由教务系统裁决；课巡只负责低频发现名额与提交。</p>
              </div>
            </div>
          </div>
        </section>

        {/* 数据速览 */}
        <section className="stats-row" aria-label="核心数据">
          <div className="stat-card">
            <Users size={35} strokeWidth={2} />
            <div>
              <span>每用户最多</span>
              <strong>10 个账号</strong>
            </div>
          </div>
          <div className="stat-card">
            <BookOpenCheck size={35} strokeWidth={2} />
            <div>
              <span>每账号最多</span>
              <strong>5 门目标课</strong>
            </div>
          </div>
          <div className="stat-card">
            <Radar size={35} strokeWidth={2} />
            <div>
              <span>错峰轮询间隔</span>
              <strong>8–12 秒</strong>
            </div>
          </div>
          <div className="stat-card stat-accent">
            <ScanLine size={35} strokeWidth={2} />
            <div>
              <span>验证码自动重试</span>
              <strong>3 次</strong>
            </div>
          </div>
        </section>

        {/* 功能特性 */}
        <section id="features" className="landing-features" aria-labelledby="features-title">
          <div className="section-head">
            <span className="section-kicker">功能特性</span>
            <h2 id="features-title">盯课这件事，交给可靠的机制</h2>
            <p className="section-lead">
              从发现名额到确认结果，每一步都有明确的规则与兜底——不猜课程名、不盲目重试、不绕过学校限制。
            </p>
          </div>
          <div className="features-grid">
            {FEATURES.map((feature) => (
              <article key={feature.title} className="feature-card">
                <span className="feature-icon">
                  <feature.icon size={21} strokeWidth={2.2} />
                </span>
                <h3>{feature.title}</h3>
                <p>{feature.desc}</p>
              </article>
            ))}
          </div>
        </section>

        {/* 工作原理 */}
        <section id="how-it-works" className="landing-features" aria-labelledby="how-title">
          <div className="section-head">
            <span className="section-kicker">工作原理</span>
            <h2 id="how-title">四步开始监控</h2>
            <p className="section-lead">
              首次使用约需十分钟：配置地址、添加账号、挑好目标，剩下的交给课巡。
            </p>
          </div>
          <div className="steps-flow">
            {STEPS.map((step, index) => (
              <article key={step.title} className="step-card">
                <div className="step-head">
                  <span className="step-index">{String(index + 1).padStart(2, "0")}</span>
                  <span className="feature-icon">
                    <step.icon size={19} strokeWidth={2.2} />
                  </span>
                </div>
                <h3>{step.title}</h3>
                <p>{step.desc}</p>
              </article>
            ))}
          </div>
        </section>

        {/* 安全与隐私 */}
        <section id="privacy" className="landing-features" aria-labelledby="privacy-title">
          <div className="section-head">
            <span className="section-kicker">安全与隐私</span>
            <h2 id="privacy-title">密码和数据，都留在你的 Mac 上</h2>
            <p className="section-lead">
              课巡不需要服务器、不连接云端。所有敏感数据只存在本机，服务重启后令牌重新签发。
            </p>
          </div>
          <div className="privacy-grid">
            {PRIVACY.map((item) => (
              <article key={item.title} className="privacy-card">
                <span className="privacy-icon">
                  <item.icon size={19} strokeWidth={2.2} />
                </span>
                <div>
                  <h3>{item.title}</h3>
                  <p>{item.desc}</p>
                </div>
              </article>
            ))}
          </div>
        </section>

        {/* 使用边界 */}
        <section id="boundary" className="landing-features" aria-labelledby="boundary-title">
          <div className="section-head">
            <span className="section-kicker">使用边界</span>
            <h2 id="boundary-title">工具守规矩，才能一直用</h2>
          </div>
          <div className="boundary-card">
            <div className="boundary-head">
              <ScrollText size={20} strokeWidth={2.2} />
              <strong>开始使用前，请确认以下原则</strong>
            </div>
            <ul className="boundary-list">
              <li>只添加本人账号，或账号持有人明确授权的账号，并遵守学校选课规定。</li>
              <li>程序不会绕过课程资格、时间冲突或学校权限限制——名额与最终结果均由教务系统裁决。</li>
              <li>课程提交使用唯一教学班 ID 精确匹配，不按课程名称猜测；地址变更后需人工重新确认目标。</li>
              <li>课巡只负责低频发现名额与提交，不能保证一定选上。</li>
            </ul>
          </div>
        </section>

        {/* CTA */}
        <section className="landing-cta" aria-labelledby="cta-title">
          <div className="cta-card">
            <div>
              <span className="section-kicker">即刻开始</span>
              <h2 id="cta-title">把盯课的时间，还给生活</h2>
              <p>
                登录控制台添加账号与目标；新用户请向管理员索取注册令牌（形如 SYU-XXXXX-XXXXX-XXXXX）。
              </p>
            </div>
            <div className="cta-actions">
              <button className="primary-button" onClick={() => navigate("/login")}>
                <MonitorPlay size={15} strokeWidth={2.4} />
                登录控制台
              </button>
              <button className="ghost-button" onClick={() => navigate("/register")}>
                凭令牌注册
              </button>
            </div>
          </div>
        </section>
      </main>

      <footer className="landing-footer">
        <p>沈大 · 课巡 — 沈阳大学公选课本地监控台</p>
        <span>面向沈阳大学强智教务系统 · 本地运行 · 仅供学习交流，请遵守学校选课规定</span>
      </footer>
    </div>
  );
}
