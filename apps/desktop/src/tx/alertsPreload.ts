import { contextBridge, ipcRenderer } from "electron";

import { GET_ALERTS_CHANNEL, SET_ALERTS_CHANNEL } from "./alertsChannels.ts";

contextBridge.exposeInMainWorld("txAlerts", {
  get: (): unknown => ipcRenderer.sendSync(GET_ALERTS_CHANNEL),
  set: (choices: unknown) => ipcRenderer.invoke(SET_ALERTS_CHANNEL, choices),
});
