import { createContext, useContext } from "react";
import type { Settings } from "./api";

export interface AppCtx {
  settings: Settings | null;
  refreshSettings: () => Promise<void>;
  navigate: (page: string) => void;
  authRequired: boolean;
  authenticated: boolean;
  logout: () => Promise<void>;
}

export const AppContext = createContext<AppCtx>({
  settings: null,
  refreshSettings: async () => {},
  navigate: () => {},
  authRequired: false,
  authenticated: false,
  logout: async () => {},
});

export const useApp = () => useContext(AppContext);
