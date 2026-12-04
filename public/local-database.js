let connection;
let writing = false;
const pendingWrites = [];

function openDatabase() {
  if (!connection) {
    connection = new Promise((resolve, reject) => {
      const request = indexedDB.open('webintentos-local', 1);
      request.onupgradeneeded = () => request.result.createObjectStore('workspace');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error('Local storage is busy.'));
    }).catch((error) => {
      connection = undefined;
      throw error;
    });
  }
  return connection;
}

export async function readLocalWorkspace() {
  try {
    const db = await openDatabase();
    return await new Promise((resolve, reject) => {
      const request = db.transaction('workspace', 'readonly').objectStore('workspace').get('active');
      request.onsuccess = () => resolve(request.result ?? null);
      request.onerror = () => reject(request.error);
    });
  } catch {
    return null;
  }
}

async function persistWorkspace(workspaceId, changes, verified) {
  try {
    const db = await openDatabase();
    await new Promise((resolve, reject) => {
      const transaction = db.transaction('workspace', 'readwrite');
      const store = transaction.objectStore('workspace');
      if (workspaceId === null) {
        store.delete('active');
        transaction.oncomplete = resolve;
        transaction.onerror = transaction.onabort = reject;
        return;
      }
      const request = store.get('active');
      request.onsuccess = () => {
        const current = request.result;
        if (current?.workspaceId !== workspaceId && !verified) return;
        const previous = current?.workspaceId === workspaceId ? current : { workspaceId };
        store.put({ ...previous, ...changes }, 'active');
      };
      transaction.oncomplete = resolve;
      transaction.onerror = () => reject(transaction.error);
      transaction.onabort = () => reject(transaction.error);
    });
  } catch {
    // The online workspace is usable when the browser disables private storage.
  }
}

async function flushWrites() {
  writing = true;
  while (pendingWrites.length) {
    const { workspaceId, changes, verified, complete } = pendingWrites.shift();
    await persistWorkspace(workspaceId, changes, verified);
    for (const resolve of complete) resolve();
  }
  writing = false;
}

export async function updateLocalWorkspace(workspaceId, changes, verified = false) {
  if (!workspaceId) return;
  await new Promise((resolve) => {
    const last = pendingWrites.at(-1);
    if (last?.workspaceId === workspaceId) {
      Object.assign(last.changes, changes);
      last.verified ||= verified;
      last.complete.push(resolve);
    } else {
      pendingWrites.push({ workspaceId, changes: { ...changes }, verified, complete: [resolve] });
    }
    if (!writing) void flushWrites();
  });
}

export async function clearLocalWorkspace() {
  await new Promise((resolve) => {
    pendingWrites.push({ workspaceId: null, complete: [resolve] });
    if (!writing) void flushWrites();
  });
}
