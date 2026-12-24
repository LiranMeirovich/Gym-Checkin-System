// The special groups (app/core/groups.py), read by the Settings panel that
// names them and the customer page's picker.
import { useQuery } from "@tanstack/react-query";
import { api, type Schemas } from "./backend/client";

export const GROUPS_KEY = ["groups"] as const;

async function fetchGroups(): Promise<Schemas["GroupList"]> {
  const { data, response } = await api.GET("/api/groups");
  if (data) return data;
  throw new Error(`GET /api/groups failed: ${response.status}`);
}

export function useGroups() {
  return useQuery({
    queryKey: GROUPS_KEY,
    queryFn: fetchGroups,
    retry: false,
  });
}
