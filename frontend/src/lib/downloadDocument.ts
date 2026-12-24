import { fetchDocumentFile, type KnowledgeDocument } from "@/services/knowledgeService";
import { showError } from "@/utils/error";

/** 下载源文件。文件名没有后缀时按文件类型补上 */
export async function downloadDocument({ id, docName, fileType }: Pick<KnowledgeDocument, "id" | "docName" | "fileType">) {
  try {
    const url = URL.createObjectURL(new Blob([await fetchDocumentFile(id)]));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = /\.[^./\\]+$/.test(docName) || !fileType ? docName : `${docName}.${fileType.toLowerCase()}`;
    anchor.click();
    URL.revokeObjectURL(url);
  } catch (error) {
    showError(error, "下载失败");
  }
}
