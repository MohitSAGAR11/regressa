/** Short names for unions the generated types write out in full. */
import type { Trial, Verdict } from "../types.ts";

export type VerdictName = Verdict["result"];
export type Event = Trial["events"][number];
