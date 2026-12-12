import { X509Certificate } from 'node:crypto';
import { request } from 'node:https';

// One private host, one leaf certificate. Do not change the machine's trust store.
export function lanTransport(origin, certificate) {
  const leaf = new X509Certificate(Buffer.from(certificate, 'base64url'));
  const target = new URL(origin);
  if (target.protocol !== 'https:' || leaf.ca || leaf.checkIP(target.hostname) !== target.hostname)
    throw new Error('Invalid LAN certificate');
  return (url, options) => new Promise((resolve, reject) => {
    if (new URL(url).origin !== target.origin) return reject(new Error('Different Team host'));
    const req = request(url, { method: options.method ?? 'GET', signal: options.signal, agent: false,
      ca: leaf.toString(), headers: options.headers }, res => {
      const data = [];
      let size = 0;
      res.on('error', reject);
      res.on('data', chunk => {
        size += chunk.length;
        if (size > 8 * 1024 * 1024) res.destroy(new Error('Team response too large'));
        else data.push(chunk);
      });
      res.on('end', () => resolve({ status: res.statusCode, ok: res.statusCode === 200,
        json: async () => JSON.parse(Buffer.concat(data).toString('utf8')) }));
    });
    req.on('error', reject);
    req.end(options.body);
  });
}
