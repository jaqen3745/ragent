import { api } from "@/services/api";
import type { CurrentUser, User } from "@/types";

export async function login(username: string, password: string) {
  return api.post<Omit<User, "username">>("/auth/login", { username, password });
}

export async function logout() {
  return api.post("/auth/logout");
}

export async function getCurrentUser() {
  return api.get<CurrentUser>("/user/me");
}
