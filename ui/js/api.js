export const $ = id => document.getElementById(id);

export class ApiError extends Error {
  constructor(status, detail, savedThread = null) {
    super(detail); this.status = status; this.savedThread = savedThread;
  }
}

export function createApi(token, onUnauthorized) {
  return async function request(path, {method = 'GET', body, signal, raster = false, upload} = {}) {
    // All URLs are app-owned paths; no caller may send credentials off-origin.
    if (!path.startsWith('/api/') || new URL(path, location.href).origin !== location.origin) {
      throw new Error('Invalid API path');
    }
    const headers = {'X-Auth-Token': token};
    if (upload) headers['Content-Type'] = 'application/octet-stream';
    else if (body !== undefined) headers['Content-Type'] = 'application/json';
    const response = await fetch(path, {method, signal, headers, redirect: 'error', cache: 'no-store',
      body: upload ?? (body === undefined ? undefined : JSON.stringify(body))});
    if (response.status === 401) {
      onUnauthorized();
      throw new ApiError(401, 'Token rejected or missing');
    }
    if (raster && response.ok) {
      const type = response.headers.get('content-type')?.split(';')[0];
      if (!['image/png', 'image/jpeg', 'image/webp', 'image/gif', 'image/bmp', 'image/avif'].includes(type)) {
        throw new Error('Unsupported display artwork format');
      }
      return response.blob();
    }
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      const detail = data?.detail;
      const validation = response.status === 422 && Array.isArray(detail) && detail
        .filter(issue => typeof issue?.msg === 'string')
        .map(({loc, msg}) => `${(Array.isArray(loc) ? loc.filter(part => part !== 'body').join('.') : '') || 'Request'}: ${msg}`)
        .join('; ');
      throw new ApiError(response.status, typeof detail === 'string' ? detail : validation || `HTTP ${response.status}`, response.headers.get('X-Companion-Saved-Thread'));
    }
    return data;
  };
}
