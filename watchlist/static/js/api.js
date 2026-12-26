// The server's JSON API.

export class Problem extends Error {
  constructor(message, status, data = {}) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

async function ask(method, path, body, headers) {
  const options = { method, headers: headers || {} };
  if (headers) options.body = body;
  else if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  let answer;
  try {
    answer = await fetch("/api/" + path, options);
  } catch {
    throw new Problem("Watchlist does not answer. Is it running, and are you connected to it?", 0);
  }
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Problem(data.error || "Something went wrong.", answer.status, data);
  return data;
}

export const get = (path) => ask("GET", path);
export const post = (path, body = {}) => ask("POST", path, body);
export const patch = (path, body) => ask("PATCH", path, body);
export const remove = (path) => ask("DELETE", path);

/** Send a file as it is. */
export const upload = (path, file) =>
  ask("POST", path, file, {
    "Content-Type": file.type === "application/json" ? file.type : "application/octet-stream",
    "X-File-Name": encodeURIComponent(file.name),
  });

export function query(values) {
  const filled = Object.entries(values).filter(([, value]) => value !== undefined && value !== null && value !== "");
  return filled.length ? "?" + new URLSearchParams(filled) : "";
}
