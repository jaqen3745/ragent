import axios, { type AxiosInstance, type AxiosRequestConfig } from "axios";
import { toast } from "sonner";

import { storage } from "@/utils/storage";

export interface PageResult<T> {
  records: T[];
  total: number;
  size: number;
  current: number;
  pages: number;
}

/** 响应拦截器已经取出 data，拿到的直接是业务数据 */
interface Api {
  defaults: AxiosInstance["defaults"];
  interceptors: AxiosInstance["interceptors"];
  get<T>(url: string, config?: AxiosRequestConfig): Promise<T>;
  delete<T = void>(url: string, config?: AxiosRequestConfig): Promise<T>;
  post<T = void>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T>;
  put<T = void>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T>;
  patch<T = void>(url: string, body?: unknown, config?: AxiosRequestConfig): Promise<T>;
}

export const api: Api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || "",
  timeout: 60000
});

const redirectToLogin = () => {
  storage.clearAuth();
  if (window.location.pathname !== "/login") {
    window.location.href = "/login";
  }
};

api.interceptors.request.use((config) => {
  const token = storage.getToken();
  if (token) {
    config.headers.Authorization = token;
  }
  return config;
});

api.interceptors.response.use(
  (response) => {
    const payload = response.data;
    if (!payload || typeof payload !== "object" || !("code" in payload)) return payload;
    if (payload.code === "0") return payload.data;
    const message = String(payload.message || "请求失败");
    if (message.includes("未登录")) redirectToLogin();
    return Promise.reject(new Error(message));
  },
  (error) => {
    if (error?.response?.status === 401) redirectToLogin();
    const offline = error?.code === "ERR_NETWORK" ? "网络错误，请检查网络连接" : error?.message || "网络错误";
    toast.error(error?.response?.data?.message || offline);
    return Promise.reject(error);
  }
);
