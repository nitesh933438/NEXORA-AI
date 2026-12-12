import { contextBridge, ipcRenderer } from 'electron';
import {
  isAllowedEventChannel,
  isAllowedInvokeChannel,
  isAllowedSendChannel,
  createIpcListenerSubscription,
} from './security.js';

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
