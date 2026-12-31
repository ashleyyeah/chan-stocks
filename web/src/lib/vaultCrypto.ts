/**
 * Zero-knowledge client-side vault crypto (Chunk 21).
 *
 * Everything here runs 100% in the browser via the native Web Crypto API:
 * PBKDF2-SHA256 key derivation (600,000 iterations by default) feeding a
 * 256-bit AES-GCM cipher with a fresh random 16-byte salt and 12-byte IV on
 * every save. The passphrase NEVER leaves the call stack — it is never stored,
 * logged, or transmitted. The server only ever sees the opaque base64 blob
 * returned by `encryptVaultJson`, so no dollar/share number is mathematically
 * readable to the backend, a DB admin, or any AI agent.
 */

/** OWASP-aligned default for PBKDF2-SHA256 (2023+ guidance). */
export const DEFAULT_PBKDF2_ITERATIONS = 600_000;

const SALT_BYTES = 16;
const IV_BYTES = 12; // 96-bit IV, the AES-GCM standard
const KEY_BITS = 256;
const MIN_PASSPHRASE_LENGTH = 8;
const BASE64_CHUNK = 0x8000; // 32 KiB — keeps String.fromCharCode spreads stack-safe

/** Opaque blob shape the backend stores verbatim (versioned for future formats). */
export interface EncryptedVaultBlob {
  version: 1;
  kdf_iterations: number;
  salt_b64: string;
  iv_b64: string;
  ciphertext_b64: string;
}

/** True when the native Web Crypto subtle API is available (all modern browsers). */
export function isWebCryptoAvailable(): boolean {
  return (
    typeof globalThis !== "undefined" && Boolean(globalThis.crypto?.subtle)
  );
}

function assertUsableWebCrypto(): void {
  if (!isWebCryptoAvailable()) {
    throw new Error(
      "Web Crypto is unavailable in this browser — encrypted vault sync is disabled here.",
    );
  }
}

/** Chunked base64 encode: never spreads a huge Uint8Array into the call stack. */
function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  for (let i = 0; i < bytes.length; i += BASE64_CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(i, i + BASE64_CHUNK));
  }
  return btoa(binary);
}

function base64ToBytes(b64: string): Uint8Array<ArrayBuffer> {
  const binary = atob(b64.trim());
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

function normalizePassphrase(passphrase: string): string {
  const clean = passphrase ?? "";
  if (clean.trim().length < MIN_PASSPHRASE_LENGTH) {
    throw new Error(
      `Passphrase must be at least ${MIN_PASSPHRASE_LENGTH} characters.`,
    );
  }
  return clean;
}

async function deriveAesKey(
  passphrase: string,
  salt: Uint8Array<ArrayBuffer>,
  iterations: number,
): Promise<CryptoKey> {
  const keyMaterial = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(passphrase),
    "PBKDF2",
    false,
    ["deriveKey"],
  );
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations, hash: "SHA-256" },
    keyMaterial,
    { name: "AES-GCM", length: KEY_BITS },
    false,
    ["encrypt", "decrypt"],
  );
}

/**
 * Encrypt arbitrary JSON-serializable data with the given passphrase.
 * Returns only the opaque blob — safe to send to `/api/vault`.
 */
export async function encryptVaultJson(
  data: unknown,
  passphrase: string,
  iterations = DEFAULT_PBKDF2_ITERATIONS,
): Promise<EncryptedVaultBlob> {
  assertUsableWebCrypto();
  normalizePassphrase(passphrase);

  const salt = crypto.getRandomValues(new Uint8Array(SALT_BYTES));
  const iv = crypto.getRandomValues(new Uint8Array(IV_BYTES));
  const key = await deriveAesKey(passphrase, salt, iterations);
  const plaintext = new TextEncoder().encode(JSON.stringify(data));
  const ciphertext = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    plaintext,
  );

  return {
    version: 1,
    kdf_iterations: iterations,
    salt_b64: bytesToBase64(salt),
    iv_b64: bytesToBase64(iv),
    ciphertext_b64: bytesToBase64(new Uint8Array(ciphertext)),
  };
}

/**
 * Decrypt a blob produced by `encryptVaultJson`. Throws
 * "Incorrect passphrase or unreadable vault." on any key/IV/ciphertext failure.
 */
export async function decryptVaultJson<T = unknown>(
  blob: EncryptedVaultBlob,
  passphrase: string,
): Promise<T> {
  assertUsableWebCrypto();
  normalizePassphrase(passphrase);

  try {
    const salt = base64ToBytes(blob.salt_b64);
    const iv = base64ToBytes(blob.iv_b64);
    const ciphertext = base64ToBytes(blob.ciphertext_b64);
    const key = await deriveAesKey(passphrase, salt, blob.kdf_iterations);
    const plaintext = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv },
      key,
      ciphertext,
    );
    return JSON.parse(new TextDecoder().decode(plaintext)) as T;
  } catch {
    // Covers OperationError (wrong passphrase / tampered ciphertext),
    // malformed base64, and non-JSON plaintext alike.
    throw new Error("Incorrect passphrase or unreadable vault.");
  }
}