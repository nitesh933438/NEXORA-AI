import { contextBridge, ipcRenderer } from 'electron';

export const ALLOWED_INVOKE_CHANNELS: readonly string[] = [
  'nexora:backend-status',
  'nexora:restart-backend',
  'nexora:get-app-version',
  'nexora:open-external-url',
  'nexora:get-mic-permission-status',
  'nexora:show-desktop-notification',
  'nexora:cancel-desktop-notification',
];

export const ALLOWED_SEND_CHANNELS: readonly string[] = [
  'nexora:window-minimize',
  'nexora:window-maximize',
  'nexora:window-close',
];

export const ALLOWED_EVENT_CHANNELS: readonly string[] = [
  'nexora:backend-status-changed',
  'nexora:window-visibility-changed',
];

function isAllowedInvokeChannel(channel: string): boolean {
  return typeof channel === 'string' && ALLOWED_INVOKE_CHANNELS.includes(channel);
}

function isAllowedSendChannel(channel: string): boolean {
  return typeof channel === 'string' && ALLOWED_SEND_CHANNELS.includes(channel);
}

function isAllowedEventChannel(channel: string): boolean {
  return typeof channel === 'string' && ALLOWED_EVENT_CHANNELS.includes(channel);
}

function createIpcListenerSubscription<T extends (...args: any[]) => void>(
  subscribe: (listener: T) => void,
  unsubscribe: (listener: T) => void,
  listener: T,
): () => void {
  let active = true;
  subscribe(listener);
  return () => {
    if (!active) return;
    active = false;
    unsubscribe(listener);
  };
}

contextBridge.exposeInMainWorld('nexoraAPI', {
  invoke: async (channel: string, ...args: unknown[]) => {
    if (!isAllowedInvokeChannel(channel)) {
      throw new Error(`Unauthorized IPC invoke channel: ${channel}`);
    }
    return ipcRenderer.invoke(channel, ...args);
  },
  send: (channel: string, ...args: unknown[]) => {
    if (!isAllowedSendChannel(channel)) {
      throw new Error(`Unauthorized IPC send channel: ${channel}`);
    }
    ipcRenderer.send(channel, ...args);
  },
  on: (channel: string, listener: (...args: unknown[]) => void) => {
    if (!isAllowedEventChannel(channel)) {
      throw new Error(`Unauthorized IPC event listener channel: ${channel}`);
    }
    const wrappedListener = (_event: Electron.IpcRendererEvent, ...args: unknown[]) => listener(...args);
    return createIpcListenerSubscription(
      (handler) => ipcRenderer.on(channel, handler),
      (handler) => ipcRenderer.removeListener(channel, handler),
      wrappedListener,
    );
  },
});

