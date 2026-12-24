import { create } from "zustand";
import { toast } from "sonner";

import type { User } from "@/types";
import { getCurrentUser, login as loginRequest, logout as logoutRequest } from "@/services/authService";
import { useAgentChatStore } from "@/stores/agentChatStore";
import { showError } from "@/utils/error";
import { storage } from "@/utils/storage";

interface AuthState {
  user: User | null;
  isAuthenticated: boolean;
  isLoading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  /** 已登录时向后端取一次最新的用户信息 */
  fetchCurrentUser: () => Promise<void>;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  user: storage.getUser(),
  isAuthenticated: Boolean(storage.getToken()),
  isLoading: false,
  login: async (username, password) => {
    set({ isLoading: true });
    try {
      const user = { ...(await loginRequest(username, password)), username };
      useAgentChatStore.getState().reset();
      storage.setToken(user.token);
      storage.setUser(user);
      set({ user, isAuthenticated: true });
      void get().fetchCurrentUser();
      toast.success("登录成功");
    } catch (error) {
      showError(error, "登录失败");
      throw error;
    } finally {
      set({ isLoading: false });
    }
  },
  logout: async () => {
    useAgentChatStore.getState().reset();
    try {
      await logoutRequest();
    } catch {
      // 退出时网络不通也照样清掉本地登录状态
    }
    storage.clearAuth();
    set({ user: null, isAuthenticated: false });
    toast.success("已退出登录");
  },
  fetchCurrentUser: async () => {
    const token = storage.getToken();
    if (!token) return;
    try {
      const user = { ...(await getCurrentUser()), token };
      storage.setUser(user);
      set({ user, isAuthenticated: true });
    } catch {
      // 登录过期由请求拦截器处理
    }
  }
}));
