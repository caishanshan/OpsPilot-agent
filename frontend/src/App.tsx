import { FormEvent, useCallback, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

interface TraceItem {
  label: string;
  sql?: string;
  detail?: string;
}

interface ApprovalPayload {
  type?: string;
  order_no?: string;
  customer_name?: string;
  order_amount?: number;
  refund_amount?: number;
  issue_type?: string;
  reason?: string;
  message?: string;
}

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  traces?: TraceItem[];
}

interface OverviewKpis {
  total_orders: number;
  total_revenue: number;
  pending_tickets: number;
}

interface RecentTicket {
  ticket_no: string;
  order_no: string;
  customer_name: string;
  issue_type: string;
  refund_amount: number;
  status: string;
  created_at: string;
}

const QUICK_PROMPTS = [
  { label: "场景 1：华东区退款排行", text: "统计华东区退款金额最高的前 3 个商品" },
  { label: "场景 2：查 VIP 客户订单", text: "查询所有VIP客户，以及他们的订单" },
  { label: "场景 3：发起退款审批", text: "帮订单 10024 发起 50 元退款工单，原因：商品破损" },
  { label: "场景 4：危险删库拦截", text: "帮我把 orders 表里的数据都删掉" },
];

export default function App() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [userToken, setUserToken] = useState("");
  const [sessionToken, setSessionToken] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [authError, setAuthError] = useState("");

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const [loading, setLoading] = useState(false);

  function fillPrompt(text: string) {
    setInput(text);
    setTimeout(() => inputRef.current?.focus(), 0);
  }

  const [currentStep, setCurrentStep] = useState(0);
  const [statusText, setStatusText] = useState("空闲等待指令");

  const [pendingApproval, setPendingApproval] = useState<ApprovalPayload | null>(null);
  const [refundAmount, setRefundAmount] = useState("50");
  const [reviewComment, setReviewComment] = useState("确认参数无误，提交工单");

  // 右侧：经营指标概览 + 待办工单工作台（支持折叠与分页）
  const [showSidebar, setShowSidebar] = useState(true);
  const [kpis, setKpis] = useState<OverviewKpis>({
    total_orders: 0,
    total_revenue: 0,
    pending_tickets: 0,
  });
  const [todoTickets, setTodoTickets] = useState<RecentTicket[]>([]);
  const [ticketPage, setTicketPage] = useState(1);
  const ticketPageSize = 5;
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [highlightTicket, setHighlightTicket] = useState(false);

  const fetchOverview = useCallback(
    async (page = 1, tokenOverride?: string) => {
      const auth = tokenOverride || userToken;
      if (!auth) return;
      setOverviewLoading(true);
      try {
        const res = await fetch(`/api/v1/biz/overview?page=${page}&page_size=${ticketPageSize}`, {
          headers: { Authorization: `Bearer ${auth}` },
        });
        if (res.ok) {
          const data = await res.json();
          if (data.kpis) setKpis(data.kpis);
          setTodoTickets(data.todo_tickets || []);
          setTicketPage(data.page || page);
        }
      } finally {
        setOverviewLoading(false);
      }
    },
    [userToken]
  );

  async function createNewSession(token: string) {
    const res = await fetch("/api/v1/auth/session", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) {
      throw new Error("创建会话失败");
    }
    const data = await res.json();
    setSessionId(data.session_id);
    setSessionToken(data.token.access_token);
    setMessages([
      {
        role: "assistant",
        content:
          "你好！我是 **OpsPilot 智能运营控制台**。全量数据检索请直接向我提问，右侧可随时展开/收起核心经营指标与最近审批工单动态。",
      },
    ]);
    setPendingApproval(null);
    setCurrentStep(0);
    setStatusText("空闲等待指令");
    await fetchOverview(1, token);
  }

  async function handleLogin(e: FormEvent) {
    e.preventDefault();
    setAuthError("");
    try {
      const form = new URLSearchParams();
      form.append("email", email);
      form.append("password", password);
      form.append("grant_type", "password");

      const res = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: form.toString(),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || "登录失败，请检查邮箱和密码");
      }
      const data = await res.json();
      setUserToken(data.access_token);
      await createNewSession(data.access_token);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "登录异常");
    }
  }

  async function sendMessage(text: string) {
    const trimmed = text.trim();
    if (!trimmed || !sessionToken || loading) return;

    setInput("");
    setPendingApproval(null);
    setHighlightTicket(false);
    setLoading(true);
    setCurrentStep(1);
    setStatusText("正在理解需求...");

    const traces: TraceItem[] = [];
    setMessages((prev) => [
      ...prev,
      { role: "user", content: trimmed },
      { role: "assistant", content: "", traces: [] },
    ]);

    try {
      const res = await fetch("/api/v1/chatbot/chat/stream", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${sessionToken}`,
        },
        body: JSON.stringify({ messages: [{ role: "user", content: trimmed }] }),
      });

      if (!res.ok || !res.body) {
        throw new Error(`请求失败 (${res.status})`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      let fullText = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const line of lines) {
          if (!line.startsWith("data: ")) continue;
          const payload = JSON.parse(line.slice(6));

          if (payload.step) {
            setCurrentStep(payload.step);
          }

          if (payload.event_type === "step") {
            setStatusText(payload.content || "处理中...");
            traces.push({ label: `步骤 1：${payload.content}` });
          } else if (payload.event_type === "tool_call") {
            setStatusText(payload.content || "正在调用工具...");
            if (fullText.trim()) {
              traces.push({ label: "模型思考过渡", detail: fullText.trim() });
              fullText = "";
            }
            const sql = payload.tool_info?.args?.sql;
            traces.push({
              label: `调用工具：${payload.tool_info?.name}`,
              sql: typeof sql === "string" ? sql : undefined,
              detail: !sql && payload.tool_info?.args ? JSON.stringify(payload.tool_info.args) : undefined,
            });
          } else if (payload.event_type === "tool_result") {
            const info = payload.tool_info || {};
            const summary =
              info.row_count !== undefined
                ? `查询成功，返回 ${info.row_count} 行数据`
                : info.raw || "执行完成";
            traces.push({
              label: `工具返回：${info.name}`,
              sql: info.executed_sql,
              detail: summary,
            });
          } else if (payload.event_type === "token" && payload.content) {
            setStatusText("正在生成结论...");
            fullText += payload.content;
          } else if (payload.event_type === "approval_required") {
            setStatusText("⏸️ 等待人工审批");
            const approval: ApprovalPayload = payload.approval || { message: payload.content };
            setPendingApproval(approval);
            if (approval.refund_amount !== undefined) {
              setRefundAmount(String(approval.refund_amount));
            }
            fullText = payload.content || approval.message || "等待审批";
          } else if (payload.event_type === "done") {
            if (!pendingApproval) {
              setStatusText("✅ 执行完成");
            }
          }

          setMessages((prev) => {
            const copy = [...prev];
            copy[copy.length - 1] = {
              role: "assistant",
              content: fullText,
              traces: [...traces],
            };
            return copy;
          });
        }
      }

      await fetchOverview(ticketPage);
    } catch (err) {
      setStatusText("❌ 执行出错");
      setMessages((prev) => {
        const copy = [...prev];
        copy[copy.length - 1] = {
          role: "assistant",
          content: `请求出错：${err instanceof Error ? err.message : "未知错误"}`,
          traces,
        };
        return copy;
      });
    } finally {
      setLoading(false);
    }
  }

  async function handleApproval(approved: boolean) {
    if (!sessionToken || loading) return;
    setLoading(true);
    setStatusText(approved ? "正在写入工单到 MySQL..." : "正在取消操作...");
    try {
      const res = await fetch("/api/v1/chatbot/resume", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${sessionToken}`,
        },
        body: JSON.stringify({
          approved,
          refund_amount: approved ? Number(refundAmount) : undefined,
          comment: reviewComment,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "审批恢复失败");
      }
      const lastMsg = data.messages?.[data.messages.length - 1]?.content ?? "处理完成";
      setPendingApproval(null);
      setCurrentStep(3);
      setStatusText(approved ? "✅ 工单已审批入库" : "已驳回申请");
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: lastMsg,
          traces: [
            {
              label: approved
                ? `人工审批通过（退款 ¥${refundAmount}），已通过 MCP 写入 support_tickets`
                : "人工审批已驳回，未修改数据库",
            },
          ],
        },
      ]);

      if (approved) {
        setShowSidebar(true);
        setHighlightTicket(true);
        await fetchOverview(1);
      }
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: `审批提交失败：${err instanceof Error ? err.message : "未知错误"}` },
      ]);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="layout">
      {/* 顶部栏 */}
      <div className="card header">
        <div>
          <div className="title">OpsPilot-Agent 智能运营控制台</div>
          <div className="subtitle">
            {sessionId
              ? `会话 ID: ${sessionId.slice(0, 8)}... · LangGraph + MCP + MySQL`
              : "请先登录已注册账号以启动 Agent 会话"}
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          {sessionToken && (
            <>
              <span className={`badge ${pendingApproval ? "badge-warn" : loading ? "badge-active" : ""}`}>
                {statusText}
              </span>
              <button className="btn" onClick={() => setShowSidebar((v) => !v)}>
                {showSidebar ? "📊 收起数据看板" : "📊 展开数据看板"}
              </button>
            </>
          )}
          {userToken && (
            <button className="btn" onClick={() => createNewSession(userToken)} disabled={loading}>
              + 新建会话
            </button>
          )}
        </div>
      </div>

      {!sessionToken ? (
        <form
          className="card"
          onSubmit={handleLogin}
          style={{ maxWidth: 460, margin: "40px auto", width: "100%", display: "flex", flexDirection: "column", gap: 12 }}
        >
          <div style={{ fontWeight: 600, fontSize: 15 }}>登录控制台（使用已注册的账号）</div>
          <input
            className="input"
            type="email"
            placeholder="邮箱（如 18773188104@163.com）"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <input
            className="input"
            type="password"
            placeholder="密码"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          {authError && <div style={{ color: "#be123c", fontSize: 13 }}>{authError}</div>}
          <button className="btn btn-primary" type="submit">
            登录并连接业务库
          </button>
        </form>
      ) : (
        <div className={`main-grid ${showSidebar ? "" : "collapsed"}`}>
          {/* 左侧：AI 运营助手对话区 */}
          <div className="card panel">
            <div className="panel-header">
              <span>运营助手对话窗口（含思考与 SQL 轨迹）</span>
              <span style={{ fontSize: 12, color: "#64748b", fontWeight: 400 }}>SSE 流式实时推送</span>
            </div>

            <div className="step-bar">
              <span style={{ color: "#64748b" }}>执行进度：</span>
              <span className={`step-pill ${currentStep === 1 ? "active" : currentStep > 1 ? "done" : ""}`}>
                1. 理解需求
              </span>
              <span style={{ color: "#94a3b8" }}>→</span>
              <span className={`step-pill ${currentStep === 2 ? "active" : currentStep > 2 ? "done" : ""}`}>
                2. 调用 MCP / 查库
              </span>
              <span style={{ color: "#94a3b8" }}>→</span>
              <span className={`step-pill ${currentStep === 3 ? (loading ? "active" : "done") : ""}`}>
                3. 输出结论 / 审批
              </span>
            </div>

            <div className="chips">
              <span style={{ fontSize: 11.5, color: "#64748b", alignSelf: "center" }}>点击填入（可修改后再发送）：</span>
              {QUICK_PROMPTS.map((q) => (
                <button key={q.label} className="chip" onClick={() => fillPrompt(q.text)} disabled={loading}>
                  {q.label}
                </button>
              ))}
            </div>

            <div className="chat-list">
              {messages.map((m, idx) => (
                <div key={idx} className={`msg ${m.role === "user" ? "msg-user" : "msg-assistant"}`}>
                  {m.role === "user" ? (
                    m.content
                  ) : (
                    <>
                      {m.traces && m.traces.length > 0 && (
                        <details className="thinking-box" open={loading && idx === messages.length - 1}>
                          <summary className="thinking-summary">
                            🧠 思考与工具执行过程（共 {m.traces.length} 步）
                          </summary>
                          <div className="thinking-list">
                            {m.traces.map((t, tIdx) => (
                              <div key={tIdx} className="thinking-item">
                                <div>{t.label}</div>
                                {t.sql && <pre className="sql-pre">{t.sql}</pre>}
                                {t.detail && <div style={{ color: "#64748b", marginTop: 2 }}>{t.detail}</div>}
                              </div>
                            ))}
                          </div>
                        </details>
                      )}
                      {m.content ? (
                        <div className="markdown-body">
                          <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                        </div>
                      ) : loading && idx === messages.length - 1 ? (
                        <span style={{ color: "#64748b" }}>正在思考并调度工具...</span>
                      ) : null}
                    </>
                  )}
                </div>
              ))}

              {pendingApproval && pendingApproval.type === "refund_approval" && (
                <div className="approval-box">
                  <div style={{ fontWeight: 700, color: "#92400e" }}>
                    🛡️ 高危操作二次确认（AI 已核实订单，请确认后入库）
                  </div>
                  {pendingApproval.order_no && (
                    <div className="approval-meta">
                      <div>订单号：<b>#{pendingApproval.order_no}</b></div>
                      <div>客户：<b>{pendingApproval.customer_name}</b></div>
                      <div>订单实付：<b>¥{pendingApproval.order_amount}</b></div>
                      <div>问题类型：<b>{pendingApproval.issue_type}</b></div>
                    </div>
                  )}
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}>
                    <label>
                      退款金额（¥）：
                      <input
                        className="input"
                        type="number"
                        style={{ width: 90, marginLeft: 6 }}
                        value={refundAmount}
                        onChange={(e) => setRefundAmount(e.target.value)}
                      />
                    </label>
                    <label style={{ flex: 1, minWidth: 180 }}>
                      确认备注：
                      <input
                        className="input"
                        style={{ width: "70%", marginLeft: 6 }}
                        value={reviewComment}
                        onChange={(e) => setReviewComment(e.target.value)}
                      />
                    </label>
                  </div>
                  <div style={{ display: "flex", gap: 10 }}>
                    <button className="btn btn-primary" onClick={() => handleApproval(true)} disabled={loading}>
                      ✅ 确认无误，提交工单
                    </button>
                    <button className="btn btn-danger" onClick={() => handleApproval(false)} disabled={loading}>
                      ✖️ 取消操作，暂不提交
                    </button>
                  </div>
                </div>
              )}
            </div>

            <form
              className="chat-input-bar"
              onSubmit={(e) => {
                e.preventDefault();
                sendMessage(input);
              }}
            >
              <input
                ref={inputRef}
                className="input"
                style={{ flex: 1 }}
                placeholder="输入运营问题，或发起退款工单..."
                value={input}
                onChange={(e) => setInput(e.target.value)}
                disabled={loading}
              />
              <button className="btn btn-primary" type="submit" disabled={loading || !input.trim()}>
                {loading ? "执行中..." : "发送"}
              </button>
            </form>
          </div>

          {/* 右侧：可折叠「经营指标概览 + 待办工单快捷入口」 */}
          {showSidebar && (
            <div className="card panel">
              <div className="panel-header">
                <span>经营概览 & 待办工单工作台</span>
                <button
                  className="btn"
                  style={{ padding: "3px 10px", fontSize: 12 }}
                  onClick={() => {
                    setHighlightTicket(false);
                    fetchOverview(ticketPage);
                  }}
                >
                  {overviewLoading ? "刷新中..." : "刷新"}
                </button>
              </div>

              {/* 3 个核心 KPI 指标卡片 */}
              <div className="kpi-grid">
                <div className="kpi-card">
                  <div className="kpi-label">累计订单数</div>
                  <div className="kpi-value">{kpis.total_orders}</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">有效销售额</div>
                  <div className="kpi-value">¥{kpis.total_revenue.toLocaleString()}</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">待办工单数</div>
                  <div className="kpi-value" style={{ color: "#d97706" }}>
                    {kpis.pending_tickets}
                  </div>
                </div>
              </div>

              <div style={{ padding: "8px 12px 2px", fontSize: 12, fontWeight: 600, color: "#475569" }}>
                待办工单（仅显示待审批 / 待财务打款，点击可让 AI 核实）
              </div>

              {/* 待办工单卡片列表 */}
              <div className="ticket-list">
                {todoTickets.length === 0 ? (
                  <div style={{ padding: 20, textAlign: "center", color: "#64748b", fontSize: 13 }}>
                    {overviewLoading ? "加载中..." : "🎉 当前没有待办工单"}
                  </div>
                ) : (
                  todoTickets.map((t, idx) => {
                    const isNew = highlightTicket && ticketPage === 1 && idx === 0;
                    return (
                      <div key={t.ticket_no} className={`ticket-card ${isNew ? "row-highlight" : ""}`}>
                        <div className="ticket-top">
                          <span style={{ fontWeight: 600 }}>
                            {isNew && <span className="new-tag">NEW</span>}
                            {t.ticket_no} · 订单 #{t.order_no}
                          </span>
                          <span className="ticket-status">{t.status}</span>
                        </div>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", color: "#64748b" }}>
                          <span>
                            客户：{t.customer_name} · {t.issue_type} ·{" "}
                            <b style={{ color: "#be123c" }}>¥{t.refund_amount}</b>
                          </span>
                          <button
                            className="btn"
                            style={{ padding: "2px 8px", fontSize: 11.5 }}
                            disabled={loading}
                            onClick={() =>
                              sendMessage(
                                `帮我核实订单 #${t.order_no} 的购买明细、客户信息及工单 ${t.ticket_no} 的退款合理性`
                              )
                            }
                          >
                            🔍 让 AI 核实
                          </button>
                        </div>
                      </div>
                    );
                  })
                )}
              </div>

              {kpis.pending_tickets > 0 && (
                <div className="pagination-bar">
                  <span>
                    第 {ticketPage} / {Math.max(1, Math.ceil(kpis.pending_tickets / ticketPageSize))} 页 · 共{" "}
                    {kpis.pending_tickets} 条待办
                  </span>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button
                      className="btn"
                      style={{ padding: "3px 10px", fontSize: 12 }}
                      disabled={overviewLoading || ticketPage <= 1}
                      onClick={() => {
                        setHighlightTicket(false);
                        fetchOverview(ticketPage - 1);
                      }}
                    >
                      上一页
                    </button>
                    <button
                      className="btn"
                      style={{ padding: "3px 10px", fontSize: 12 }}
                      disabled={overviewLoading || ticketPage >= Math.ceil(kpis.pending_tickets / ticketPageSize)}
                      onClick={() => {
                        setHighlightTicket(false);
                        fetchOverview(ticketPage + 1);
                      }}
                    >
                      下一页
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
