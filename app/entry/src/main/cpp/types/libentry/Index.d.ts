// Empty string means success or no engine error.
export const prepareRuntime: (filesDir: string) => string;
export const getStartupError: () => string;
export const sendKeyEvent: (action: number, keycode: number, meta: number) => void;
export const isBlenderReady: () => boolean;

/**
 * 由 native 侧在需要打开/关闭子窗口时回调到 UI 线程。
 *  kind: 0 = create, 1 = destroy
 *  id:   窗口 id (主窗口是 0,子窗口从 1 递增)
 *  w/h:  期望的宽高 (destroy 时无意义)
 *  title:窗口标题 (destroy 时为空)
 */
export const registerSubWindowCallback: (
  cb: (kind: number, id: number, w: number, h: number, title: string) => void
) => void;

export const sendKeyEventW: (
  windowId: number, action: number, keyCode: number, metaState: number
) => void;
export const beginWindowDpi: (windowId: number) => number;
export const setWindowDpi: (windowId: number, ticket: number, dpi: number) => void;
export const refreshWindowDpi: (windowId: number) => void;
export const releaseWindowInput: (windowId: number) => void;
export const reportSubWindowFailure: (windowId: number) => void;
