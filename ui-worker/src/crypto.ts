// 解密后端下发的任务 payload 里加密过的字段（审计缺口补充：之前 AI 模型 api_key
// 在 Redis 任务队列里是明文，见 backend/app/modules/ui_automation/crypto.py 的说明）。
//
// 用 Node 内置 crypto 模块的 AES-256-GCM，不新增 npm 依赖；密钥格式/加密格式要跟
// 后端 encrypt_for_worker() 完全对齐：
//   - 密钥：UI_TASK_PAYLOAD_ENCRYPTION_KEY，32 字节，.env 里存十六进制字符串
//   - 密文格式：base64(nonce[12字节] + ciphertext + tag[16字节])
//     （Python cryptography 库的 AESGCM.encrypt() 会把 tag 附加在 ciphertext 末尾，
//     Node 这边要手动切出来用 setAuthTag()，两边库的 API 形状不一样，格式约定一致）

import crypto from "node:crypto";
import { config } from "./config.js";

const NONCE_SIZE_BYTES = 12;
const TAG_SIZE_BYTES = 16;

function getKeyBytes(): Buffer | null {
  if (!config.taskPayloadEncryptionKey) return null;
  const key = Buffer.from(config.taskPayloadEncryptionKey, "hex");
  if (key.length !== 32) {
    throw new Error(
      `UI_TASK_PAYLOAD_ENCRYPTION_KEY 长度不对（应为 32 字节/64 位十六进制字符，实际 ${key.length} 字节）`
    );
  }
  return key;
}

/**
 * 解密后端传来的加密字符串。后端没配密钥时会原样传明文过来（本地联调兜底），
 * 这里也做同样的兜底：本地没配密钥就原样返回，不强行按密文解析报错。
 */
export function decryptFromBackend(value: string): string {
  const key = getKeyBytes();
  if (!key) return value;

  let raw: Buffer;
  try {
    raw = Buffer.from(value, "base64");
  } catch {
    return value; // 不是合法 base64，大概率后端也没加密（两边配置没对齐），原样返回好过直接崩
  }
  if (raw.length < NONCE_SIZE_BYTES + TAG_SIZE_BYTES) {
    // 长度不够拆出 nonce+tag，说明这段值本来就不是加密过的（比如后端也没配密钥），
    // 原样返回，不阻断执行——真配错了的话，后面拿这个"解密"结果去调大模型自然会
    // 因为 Key 不对报错，报错信息比这里硬崩更容易定位到底是哪一步的问题
    return value;
  }

  const nonce = raw.subarray(0, NONCE_SIZE_BYTES);
  const tag = raw.subarray(raw.length - TAG_SIZE_BYTES);
  const ciphertext = raw.subarray(NONCE_SIZE_BYTES, raw.length - TAG_SIZE_BYTES);

  const decipher = crypto.createDecipheriv("aes-256-gcm", key, nonce);
  decipher.setAuthTag(tag);
  const plaintext = Buffer.concat([decipher.update(ciphertext), decipher.final()]);
  return plaintext.toString("utf8");
}
