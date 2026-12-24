import { useCallback, useEffect, useState } from "react";

import type { PageResult } from "@/services/api";
import { showError } from "@/utils/error";

type FetchPage<T, Q> = (pageNo: number, pageSize: number, query: Q) => Promise<PageResult<T>>;

/**
 * 列表页的取数：页码、筛选条件、刷新都从这里走，每次变化只请求一次，慢的旧请求回来也不会盖掉新的
 *
 * fetchPage 的引用要稳定，它变了会重新取数。页码默认自己管，要存到别处时传 pageState
 */
export function usePagedList<T, Q>(
  fetchPage: FetchPage<T, Q>,
  initialQuery: NoInfer<Q>,
  errorText: string,
  pageState?: [number, (pageNo: number) => void]
) {
  const localPage = useState(1);
  const [pageNo, setPageNo] = pageState ?? localPage;
  const [pageSize, setPageSize] = useState(10);
  // 每次都换新对象，条件没变也会重新取数，刷新靠的就是这个
  const [request, setRequest] = useState({ query: initialQuery });
  const [page, setPage] = useState<PageResult<T> | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setLoading(true);
    fetchPage(pageNo, pageSize, request.query)
      .then((result) => active && setPage(result))
      .catch((error) => active && showError(error, errorText))
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [fetchPage, pageNo, pageSize, request, errorText]);

  const reload = useCallback(() => setRequest((prev) => ({ ...prev })), []);

  const search = (query: Q) => {
    setPageNo(1);
    setRequest({ query });
  };

  return {
    page,
    records: page?.records ?? [],
    loading,
    query: request.query,
    setPageNo,
    /** 换每页条数，回到第一页 */
    setPageSize: (size: number) => {
      setPageNo(1);
      setPageSize(size);
    },
    /** 换条件，回到第一页 */
    search,
    /** 重新取当前页 */
    reload,
    /** 回到第一页重新取，新增和删除之后用 */
    reloadFirst: () => search(request.query)
  };
}
