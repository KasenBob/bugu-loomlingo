"use client";

/**
 * 全站登录态 Context（client component）
 *
 * 位置：由 app/layout.tsx 包住所有页面，是前端唯一的“当前用户”来源。
 * 输入：children。
 * 输出：AuthContext.Provider；对外暴露 user / loading / login / register / logout /
 *       refresh / canReview / isAdmin，页面通过 useAuth() 读取。
 * 依赖：lib/api.ts 的 getMe/login/register/logout 与 localStorage token。
 * 阅读顺序：先看 refresh 的“有 token 才请求 /me”，再看 login/register 如何落 token，
 *           最后看 canReview/isAdmin 如何派生权限；页面级权限判断在各自 page 里。
 *
 * 坑 1：Provider 必须是 client component，否则 useState/useEffect 不可用。
 * 坑 2：首次渲染 loading=true，页面不能把“还没查到用户”当成“未登录”直接跳转，
 *       否则每次刷新都会闪一下登录页。
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import {
  getMe,
  getToken,
  login as loginRequest,
  logout as logoutRequest,
  register as registerRequest,
  setToken,
  type User,
} from "@/lib/api";

type AuthContextValue = {
  user: User | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<User>;
  register: (input: {
    username: string;
    display_name: string;
    password: string;
  }) => Promise<User>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  canReview: boolean;
  isAdmin: boolean;
};

const AuthContext = createContext<AuthContextValue | null>(null);

/**
 * 全局登录态 Provider：应用根部（app/layout.tsx）包住所有页面。
 * - 初始化：读 localStorage token → 拉 /auth/me；没有 token 时立即结束 loading。
 * - 401：lib/api.ts 广播 bugu:unauthorized，这里监听并清 token/user；
 *        同时 AuthRequiredNotice 监听同一事件显示“请重新登录”提示条。
 * - 对外暴露 user/loading/login/register/logout/refresh 与派生权限 canReview/isAdmin。
 * 注意：权限判断只用于“显示/隐藏入口”，接口鉴权必须由后端再做一次。
 */
export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  // 刷新会话：localStorage 里没有 token 就立即结束 loading；
  // 有 token 才请求 /auth/me。请求失败（401 或网络错误）都清 token，
  // 避免过期登录让页面永远停在 loading。
  const refresh = useCallback(async () => {
    if (!getToken()) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      setUser(await getMe());
    } catch {
      setToken(null);
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  // 首次挂载刷新会话。用 setTimeout(0) 把状态写入推迟到下一个宏任务，
  // 避免 Provider 首帧同步 setState 引起水合/首屏抖动；卸载时清掉定时器防止泄漏。
  useEffect(() => {
    // Defer to a task so the first paint is not blocked by auth state writes.
    const timer = window.setTimeout(() => void refresh(), 0);
    return () => window.clearTimeout(timer);
  }, [refresh]);

  // 任意 API 请求收到 401 时，api.ts 会 window.dispatchEvent("bugu:unauthorized")。
  // 必须在这里清掉 localStorage token 与内存里的 user，否则登录页仍会看到旧 user，
  // 一进入 /login 就被“已登录”effect 自动跳回原页面，用户永远看不到登录表单（F-01）。
  // 只监听不跳转：跳转交给 AuthRequiredNotice 的“去登录”链接，保留用户当前路径作为 next。
  useEffect(() => {
    const handleUnauthorized = () => {
      setToken(null);
      setUser(null);
    };
    window.addEventListener("bugu:unauthorized", handleUnauthorized);
    return () => window.removeEventListener("bugu:unauthorized", handleUnauthorized);
  }, []);

  // 登录成功后先 setToken 再 setUser：保证后续请求立即带上 Authorization，
  // 刷新页面时 refresh() 也能从 localStorage 恢复会话。register 同理。
  const login = useCallback(async (username: string, password: string) => {
    const result = await loginRequest(username, password);
    setToken(result.access_token);
    setUser(result.user);
    return result.user;
  }, []);

  const register = useCallback(
    async (input: { username: string; display_name: string; password: string }) => {
      const result = await registerRequest(input);
      setToken(result.access_token);
      setUser(result.user);
      return result.user;
    },
    [],
  );

  // 即使后端 logout 失败也要清本地 token（finally），
  // 否则用户会卡在“点了退出却还是登录状态”的矛盾里。
  const logout = useCallback(async () => {
    try {
      await logoutRequest();
    } finally {
      setToken(null);
      setUser(null);
    }
  }, []);

  // value 用 useMemo 固定引用，避免每次渲染都让所有消费组件重渲染。
  // canReview 把“复核员/管理员”这个业务判断收口在这里，
  // 页面不要各自写 role === "reviewer" 之类的字符串，改权限规则时只改一处。
  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      loading,
      login,
      register,
      logout,
      refresh,
      canReview: user?.role === "reviewer" || user?.role === "admin",
      isAdmin: user?.role === "admin",
    }),
    [user, loading, login, register, logout, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/**
 * 读取登录上下文；必须位于 <AuthProvider> 内。
 * 返回 { user, loading, login, register, logout, refresh, canReview, isAdmin }。
 * Context 为 null 说明忘了包 Provider，这里直接抛错比返回 undefined 更早暴露问题。
 */
export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used inside <AuthProvider>");
  }
  return context;
}
