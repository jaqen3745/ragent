import axios from "axios";
import { toast } from "sonner";

/** 弹出错误提示。网络和 HTTP 错误在 api 里已经提示过，这里不再弹第二次 */
export function showError(error: unknown, fallback: string) {
  console.error(error);
  if (!axios.isAxiosError(error)) {
    toast.error((error as Error | undefined)?.message || fallback);
  }
}
