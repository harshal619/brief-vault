import { useQuery } from "@tanstack/react-query";
import { auth } from "../api/endpoints";

/** The signed-in user. Cached for the session: the role does not change
 *  mid-visit, and every screen that gates a control on it would otherwise
 *  refetch. What it gates is presentation only — the API refuses a
 *  forbidden action whatever the interface decided to draw. */
export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: auth.me,
    staleTime: Infinity,
  });
}
