export interface NexoraAPI {
  invoke: (channel: string, ...args: any[]) => Promise<any>;
  send: (channel: string, ...args: any[]) => void;
  on: (channel: string, listener: (...args: any[]) => void) => () => void;
}

declare global {
  interface Window {
    nexoraAPI?: NexoraAPI;
  }
}
