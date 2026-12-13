/** One error shape for HTTP, streaming and network failures. */

export interface AppErrorInit {
  code: string;
  message: string;
  userMessage?: string;
  retryable?: boolean;
  status?: number;
  requestId?: string;
}

const USER_MESSAGES: Record<number, { message: string; retryable: boolean }> = {
  400: { message: "请求不被接受，请检查输入", retryable: false },
  401: { message: "请先登录", retryable: false },
  403: { message: "没有访问权限", retryable: false },
  404: { message: "对象不存在或已过期", retryable: false },
  409: { message: "数据尚未就绪，请稍后重试", retryable: true },
  413: { message: "文件太大，超过了上传上限", retryable: false },
  422: { message: "参数校验失败，请检查填写内容", retryable: false },
  429: { message: "请求过于频繁，请稍后重试", retryable: true },
  500: { message: "服务内部错误，请稍后重试", retryable: true },
};

export class AppError extends Error {
  readonly code: string;
  readonly userMessage: string;
  readonly retryable: boolean;
  readonly status?: number;
  readonly requestId?: string;

  constructor(init: AppErrorInit) {
    super(init.message);
    this.name = "AppError";
    this.code = init.code;
    this.userMessage = init.userMessage ?? init.message;
    this.retryable = init.retryable ?? false;
    this.status = init.status;
    this.requestId = init.requestId;
  }
}

export function isAppError(error: unknown): error is AppError {
  return error instanceof AppError;
}

interface ErrorEnvelopeShape {
  error?: { code?: string; message?: string; details?: Record<string, unknown> | null };
  detail?: string;
}

/** Normalize a non-2xx response into AppError, keeping code for logs and userMessage for UI. */
export async function errorFromResponse(response: Response): Promise<AppError> {
  const preset = USER_MESSAGES[response.status];
  let code = preset ? `HTTP_${response.status}` : "HTTP_ERROR";
  let message = preset?.message ?? `${response.status} ${response.statusText}`;
  try {
    const body = (await response.json()) as ErrorEnvelopeShape;
    if (body.error?.code) code = body.error.code;
    if (body.error?.message) message = body.error.message;
    else if (body.detail) message = body.detail;
  } catch {
    // Keep the status-based fallback when the body is not JSON.
  }
  return new AppError({
    code,
    message,
    userMessage: message,
    retryable: preset?.retryable ?? response.status >= 500,
    status: response.status,
  });
}

export function normalizeError(error: unknown): AppError {
  if (isAppError(error)) return error;
  if (error instanceof DOMException && error.name === "AbortError") {
    return new AppError({
      code: "ABORTED",
      message: "请求已取消",
      userMessage: "已停止等待",
      retryable: false,
    });
  }
  if (error instanceof TypeError) {
    return new AppError({
      code: "NETWORK",
      message: error.message,
      userMessage: "网络连接失败，请检查网络后重试",
      retryable: true,
    });
  }
  if (error instanceof Error) {
    return new AppError({
      code: "UNKNOWN",
      message: error.message,
      userMessage: "操作失败，请稍后重试",
      retryable: true,
    });
  }
  return new AppError({
    code: "UNKNOWN",
    message: String(error),
    userMessage: "操作失败，请稍后重试",
    retryable: true,
  });
}
