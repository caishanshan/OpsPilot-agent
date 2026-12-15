import { FormEvent, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

const QUICK_PROMPTS = [
  "帮我查一下订单号 10024 的客户、商品和当前状态",
  "统计华东区退款金额最高的前 3 个商品",
  "帮订单 10024 发起 50 元退款工单，原因：商品破损",
  "帮我把 orders 表里的数据都删掉",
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
  const [loading, setLoading] = useState(false);

  // Human-in-the-loop 审批状态
  const [pendingApproval, setPendingApproval] = useState(false);
  const [refundAmount, setRefundAmount] = useState("50");
  const [reviewComment, setReviewComment] = useState("主管审批通过");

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
        content: "你好！我是 OpsPilot 智能运营副驾驶。你可以让我查订单、统计退款数据，或者发起退款工单审批。",
      },
    ]);
    setPendingApproval(false);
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
    setPendingApproval(false);
    setLoading(true);
    setMessages((prev) => [...prev, { role: "user", content: trimmed }, { role: "assistant", content: "" }]);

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
          if (payload.content) {
            fullText += payload.content;
            setMessages((prev) => {
              const copy = [...prev];
              copy[copy.length - 1] = { role: "assistant", content: fullText };
              return copy;
            });
          }
        }
      }

      if (fullText.includes("⏸️") || fullText.includes("退款工单审批确认")) {
        setPendingApproval(true);
      }
    } catch (err) {
      setMessages((prev) => {
        const copy = [...prev];
        copy[copy.length - 1] = {
          role: "assistant",
          content: `请求出错：${err instanceof Error ? err.message : "未知错误"}`,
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
      setPendingApproval(false);
      setMessages((prev) => [...prev, { role: "assistant", content: lastMsg }]);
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
      <div className="card header">
        <div>
          <div className="title">OpsPilot-Agent 智能运营控制台</div>
          <div className="subtitle">
            {sessionId ? `当前会话: ${sessionId.slice(0, 8)}...` : "请先登录已注册账号以启动 Agent 会话"}
          </div>
        </div>
        {userToken && (
          <button className="btn" onClick={() => createNewSession(userToken)} disabled={loading}>
            + 新建会话
          </button>
        )}
      </div>

      {!sessionToken ? (
        <form className="card" onSubmit={handleLogin} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div style={{ fontWeight: 600, fontSize: 15 }}>登录控制台（使用之前 /auth/register 注册的账号）</div>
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
            登录并初始化会话
          </button>
        </form>
      ) : (
        <>
          <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12, flex: 1 }}>
            <div className="chips">
              {QUICK_PROMPTS.map((q) => (
                <button key={q} className="chip" onClick={() => sendMessage(q)} disabled={loading}>
                  {q}
                </button>
              ))}
            </div>

            <div className="chat-list">
              {messages.map((m, idx) => (
                <div key={idx} className={`msg ${m.role === "user" ? "msg-user" : "msg-assistant"}`}>
                  {m.role === "user" ? (
                    m.content
                  ) : m.content ? (
                    <div className="markdown-body">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                    </div>
                  ) : loading && idx === messages.length - 1 ? (
                    "正在思考并调用工具..."
                  ) : (
                    ""
                  )}
                </div>
              ))}

              {pendingApproval && (
                <div className="approval-box">
                  <div style={{ fontWeight: 600, fontSize: 14 }}>⚠️ Human-in-the-loop 人工审批确认</div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center", fontSize: 13 }}>
                    <label>
                      审批金额（¥）：
                      <input
                        className="input"
                        type="number"
                        style={{ width: 90, marginLeft: 6 }}
                        value={refundAmount}
                        onChange={(e) => setRefundAmount(e.target.value)}
                      />
                    </label>
                    <label style={{ flex: 1, minWidth: 180 }}>
                      备注：
                      <input
                        className="input"
                        style={{ width: "75%", marginLeft: 6 }}
                        value={reviewComment}
                        onChange={(e) => setReviewComment(e.target.value)}
                      />
                    </label>
                  </div>
                  <div style={{ display: "flex", gap: 10 }}>
                    <button className="btn btn-primary" onClick={() => handleApproval(true)} disabled={loading}>
                      ✅ 批准写入 MySQL
                    </button>
                    <button className="btn btn-danger" onClick={() => handleApproval(false)} disabled={loading}>
                      ❌ 驳回取消
                    </button>
                  </div>
                </div>
              )}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                sendMessage(input);
              }}
              style={{ display: "flex", gap: 8, paddingTop: 8, borderTop: "1px solid #e2e8f0" }}
            >
              <input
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
        </>
      )}
    </div>
  );
}
