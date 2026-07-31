import Redis from "ioredis";
import { config } from "./config.js";

export const redis = new Redis({
  host: config.redis.host,
  port: config.redis.port,
  password: config.redis.password,
});

export const STREAM_KEY_PREFIX = "ui_automation:tasks:";
export const GROUP_NAME = "workers";

export function streamKey(agentId: string): string {
  return `${STREAM_KEY_PREFIX}${agentId}`;
}

/** 对应后端 app/services/ui_agent_queue.py::ensure_group，逻辑必须保持一致 */
export async function ensureGroup(agentId: string): Promise<void> {
  try {
    await redis.xgroup("CREATE", streamKey(agentId), GROUP_NAME, "0", "MKSTREAM");
  } catch (err: any) {
    if (!String(err?.message ?? err).includes("BUSYGROUP")) {
      throw err;
    }
  }
}
