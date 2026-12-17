// The customer app's call for the gym's name and logo, for the top of
// every phone page (the hook itself is src/shared/useBranding.ts). The
// phone's answer also says whether there's a picture of the week's opening
// hours to link to.
import { useBranding as useSharedBranding } from "../shared/useBranding";
import { api, type Schemas } from "./backend/client";

type Branding = Schemas["Branding"];

async function fetchBranding(): Promise<Branding> {
  const { data, response } = await api.GET("/api/branding");
  if (!data) throw new Error(`GET /api/branding failed: ${response.status}`);
  return data;
}

export function useBranding(): Branding | undefined {
  return useSharedBranding(fetchBranding);
}
