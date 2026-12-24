import { useEffect, useState } from "react";

const REPOSITORY_API = "https://api.github.com/repos/nageoffer/ragent";
const CACHE_KEY = "ragent.github-stars";
const CACHE_TTL = 3 * 60 * 60 * 1000;

const readCache = (): { count: number; at: number } | null => {
  try {
    return JSON.parse(localStorage.getItem(CACHE_KEY) ?? "null");
  } catch {
    return null;
  }
};

/** 仓库的 Star 数，进页面时取一次，三小时内用缓存 */
export function useGitHubStars() {
  const [count, setCount] = useState(() => readCache()?.count ?? null);

  useEffect(() => {
    const cache = readCache();
    if (cache && Date.now() - cache.at < CACHE_TTL) return;
    fetch(REPOSITORY_API)
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (typeof data?.stargazers_count !== "number") return;
        setCount(data.stargazers_count);
        localStorage.setItem(CACHE_KEY, JSON.stringify({ count: data.stargazers_count, at: Date.now() }));
      })
      // 取不到就不显示数字
      .catch(() => undefined);
  }, []);

  return count;
}
