// Canonical publisher side of the shared envelope format
// (paired with jonathanzhuxh.github.io/private/envelope.js).
// Uses ONLY the RSA public key: this process can encrypt but never decrypt.
//
// Usage:
//   node encrypt-envelope.mjs <appId> <key-config.json> <plaintext-file> <out.enc.json> [revision]
import { readFile, writeFile } from 'node:fs/promises';
import { createHash, webcrypto } from 'node:crypto';
import { gzipSync } from 'node:zlib';

const [appId, keyPath, plainPath, outPath, revisionArg] = process.argv.slice(2);
const encoder = new TextEncoder();
const encode = (bytes) => Buffer.from(bytes).toString('base64url');

async function readJson(path) {
  try {
    return JSON.parse(await readFile(path, 'utf8'));
  } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
}

async function main() {
  if (!/^[a-z-]{3,32}$/.test(appId || '') || !plainPath || !outPath) {
    throw new Error('Bad arguments');
  }
  const config = await readJson(keyPath);
  if (!config) {
    console.log(`Waiting for ${keyPath}. Nothing published.`);
    return;
  }
  if (
    config.version !== 1 ||
    config.publicKey?.kty !== 'RSA' ||
    typeof config.publicKey.n !== 'string' ||
    typeof config.publicKey.e !== 'string'
  ) {
    throw new Error('Invalid key configuration');
  }
  const publicKey = await webcrypto.subtle.importKey(
    'jwk',
    { kty: 'RSA', n: config.publicKey.n, e: config.publicKey.e },
    { name: 'RSA-OAEP', hash: 'SHA-256' },
    false,
    ['encrypt'],
  );
  if (publicKey.algorithm.modulusLength < 2048) {
    throw new Error('Public key too small');
  }

  const plaintext = new Uint8Array(await readFile(plainPath));
  if (plaintext.byteLength > 24 * 1024 * 1024) {
    throw new Error('Archive is too large');
  }
  const keyId = createHash('sha256').update(config.publicKey.n).digest('base64url');
  const revision = revisionArg || createHash('sha256').update(plaintext).digest('hex').slice(0, 40);
  if (!/^[A-Za-z0-9._-]{1,64}$/.test(revision)) {
    throw new Error('Invalid revision');
  }

  const compressed = new Uint8Array(gzipSync(plaintext, { level: 9 }));
  const useGzip = compressed.byteLength < plaintext.byteLength;
  const payload = useGzip ? compressed : plaintext;
  const encoding = useGzip ? 'gzip' : undefined;

  const previous = await readJson(outPath);
  if (
    previous?.version === 1
    && previous.keyId === keyId
    && previous.revision === revision
    && previous.encoding === encoding
  ) {
    console.log('Encrypted archive already current.');
    compressed.fill(0);
    plaintext.fill(0);
    return;
  }

  const rawKey = webcrypto.getRandomValues(new Uint8Array(32));
  const iv = webcrypto.getRandomValues(new Uint8Array(12));
  try {
    const contentKey = await webcrypto.subtle.importKey('raw', rawKey, 'AES-GCM', false, ['encrypt']);
    const wrappedKey = await webcrypto.subtle.encrypt({ name: 'RSA-OAEP' }, publicKey, rawKey);
    const ciphertext = await webcrypto.subtle.encrypt(
      {
        name: 'AES-GCM',
        iv,
        additionalData: encoder.encode(`${appId}/obsidian/v1/${keyId}/${revision}`),
      },
      contentKey,
      payload,
    );
    const out = {
      version: 1,
      keyId,
      revision,
      ...(encoding ? { encoding } : {}),
      iv: encode(iv),
      wrappedKey: encode(wrappedKey),
      ciphertext: encode(ciphertext),
    };
    await writeFile(outPath, JSON.stringify(out) + '\n');
  } finally {
    rawKey.fill(0);
    compressed.fill(0);
    plaintext.fill(0);
  }
}

main().catch(() => {
  console.error('Unable to build the encrypted archive. Check the source and key configuration.');
  process.exitCode = 1;
});
